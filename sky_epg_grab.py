#!/usr/bin/python3

import argparse
import datetime
import json
import logging
import os
import time
import xml.etree.ElementTree as ET
from itertools import islice
from pathlib import Path

import requests

DEFAULT_LOGO_SIZE = 512
REGIONS_URL = "https://epgservices.sky.com/5.1.1/api/2.1/regions/json"
HAWK_API = "https://awk.epgsky.com/hawk/linear"
ATLANTIS_API = "https://atlantis.epgsky.com/as"
SKY_Q_HEADERS = {
    "X-SkyOTT-Territory": "GB",
    "X-SkyOTT-Proposition": "SKYQ",
    "X-SkyOTT-Provider": "SKY",
}
REQUEST_TIMEOUT = 30
logger = logging.getLogger(__name__)


def get_json(uri, headers=None):
    response = requests.get(uri, headers=headers, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    return response.json()


def number_text(value):
    """Sky uses both strings and integers. Leading zeroes distinguish radio slots."""
    text = str(value).strip()
    return text if text.isascii() and text.isdecimal() and text.strip("0") else None


def resolve_bouquet(region):
    # Sky publishes SD and HD bouquets for the same sub-bouquet (region).
    directory = get_json(REGIONS_URL)
    rows = directory.get("regions") if isinstance(directory, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid Sky region directory")
    bouquets = {
        number_text(row.get("b")) for row in rows
        if row.get("t") == "HD" and str(row.get("sb")) == str(region)
    }
    if len(bouquets) != 1 or None in bouquets:
        raise ValueError(f"Expected one HD bouquet for Sky region {region}")
    return int(bouquets.pop())


def read_channels(data, existing=None):
    """Validate one response and return only the channels it contributes."""
    supplemental = existing is not None
    source = "supplemental" if supplemental else "standard"
    rows = data.get("services") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Empty or invalid {source} Sky service list")

    channels = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"Invalid {source} Sky service")
        number = number_text(row.get("c"))
        # Sky Q also lists unnumbered event feeds and unscheduled services.
        if supplemental:
            if not isinstance(row.get("schedule"), bool):
                raise ValueError(f"Invalid Sky Q schedule flag at slot {number}")
            if not number or not row["schedule"]:
                continue
        name = row.get("t")
        sid = number_text(row.get("sid"))
        if not number or not sid or not isinstance(name, str) or not name.strip():
            raise ValueError(f"Invalid {source} Sky service at slot {number}")
        sid = sid.lstrip("0")
        if supplemental and number in existing:
            # The two sources can adopt a seasonal name at different times.
            if existing[number][1] != sid:
                raise ValueError(f"Sky sources disagree on service ID for slot {number}")
            continue
        service = [name.strip(), sid]
        if number in channels and channels[number] != service:
            raise ValueError(f"Conflicting {source} guide slot: {number}")
        channels[number] = service

    # A schedule response carries only the SID. Never let a dict overwrite
    # its destination when the same service appears at two numbers.
    slots = {}
    for number, (_, sid) in {**(existing or {}), **channels}.items():
        if sid in slots:
            raise ValueError(f"Sky service ID {sid} appears at slots {slots[sid]} and {number}")
        slots[sid] = number
    return channels


def get_channel_details(channel_details_uri):
    return read_channels(get_json(channel_details_uri))


def get_supplemental_channels(region, existing, bouquet):
    data = get_json(f"{ATLANTIS_API}/services/{bouquet}/{region}", SKY_Q_HEADERS)
    return read_channels(data, existing)


def service_index(region, bouquet, date, primary, supplemental):
    """Expose explicit SIDs without changing the XMLTV IDs or display names."""
    return {
        "version": 1,
        "region": region,
        "bouquet": bouquet,
        "xmltv_date": date,
        "services": {
            f"{number}.uk": {"service_id": sid, "name": name, "source": source}
            for source, channels in (("hawk", primary), ("atlantis", supplemental))
            for number, (name, sid) in channels.items()
        },
    }


def write_xml(root, filename, index):
    # Stage both files before publishing either. XML is the commit point.
    xml = Path(filename)
    services = xml.with_suffix(".services.json")
    staged_xml = xml.with_name(xml.name + ".tmp")
    staged_index = services.with_name(services.name + ".tmp")
    previous = services.read_bytes() if services.exists() else None
    try:
        ET.ElementTree(root).write(staged_xml)
        staged_index.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(staged_index, services)
        try:
            os.replace(staged_xml, xml)
        except OSError:
            if previous is None:
                services.unlink(missing_ok=True)
            else:
                staged_index.write_bytes(previous)
                os.replace(staged_index, services)
            raise
    finally:
        staged_xml.unlink(missing_ok=True)
        staged_index.unlink(missing_ok=True)


def write_channel_xml(root, channel_details, logo_size=DEFAULT_LOGO_SIZE):
    for channel_number, (channel_name, sid) in channel_details.items():
        channel_xml = ET.SubElement(root, 'channel')
        channel_xml.set('id', f"{channel_number}.uk")
        ET.SubElement(channel_xml, "display-name").text = channel_name
        ET.SubElement(channel_xml, "display-name").text = channel_number
        icon_uri = f"https://d2n0069hmnqmmx.cloudfront.net/epgdata/1.0/newchanlogos/{logo_size}/{logo_size}/skychb{sid}.png"
        ET.SubElement(channel_xml, "icon").set('src', icon_uri)
    return root


def get_listings(uri, headers=None):
    return get_json(uri, headers)


def get_program_image_url(program_id, aspect_ratio="16-9", size="1200"):
    return f"https://images.metadata.sky.com/pd-image/{program_id}/{aspect_ratio}/{size}"


def programs(days_listings, root, sid_to_channel, seen):
    count = duplicates = 0
    schedules = days_listings.get('schedule') if isinstance(days_listings, dict) else None
    if not isinstance(schedules, list):
        raise ValueError("Invalid Sky schedule response")
    for schedule in schedules:
        if not isinstance(schedule, dict) or not isinstance(schedule.get('events'), list):
            raise ValueError("Invalid Sky schedule events")
        sid = (number_text(schedule.get('sid')) or '').lstrip('0')
        if sid not in sid_to_channel:
            raise ValueError(f"Unexpected Sky schedule service ID: {sid}")
        channel_id = sid_to_channel[sid]
        for program in schedule['events']:
            # Sky's daily schedules overlap. Compare the entire source event,
            # including fields like eid that aren't exported to XMLTV.
            key = (channel_id, json.dumps(program, sort_keys=True, ensure_ascii=False))
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)

            start_time = time.strftime('%Y%m%d%H%M%S', time.gmtime(program['st']))
            end_time = time.strftime('%Y%m%d%H%M%S', time.gmtime(program['st'] + program['d']))

            program_xml = ET.SubElement(root, 'programme')
            program_xml.set('start', start_time)
            program_xml.set('stop', end_time)
            program_xml.set('channel', channel_id)

            ET.SubElement(program_xml, "title").text = program.get('t', '')
            if 'sy' in program:
                ET.SubElement(program_xml, "desc").text = program['sy']
            if 'programmeuuid' in program:
                image_url = get_program_image_url(program['programmeuuid'])
                ET.SubElement(program_xml, "icon").set('src', image_url)
            count += 1
    return count, duplicates


def chunks(data, size=10):
    it = iter(data)
    for _ in range(0, len(data), size):
        yield {k: data[k] for k in islice(it, size)}


def get_epg_uris(channel_details, root, days, api_root=HAWK_API, headers=None, batch_size=10):
    count = duplicates = 0
    today = datetime.date.today()
    for sid_chunk in chunks(channel_details, batch_size):
        # Each channel belongs to one batch. Keep its events across all days
        # and release them before processing the next batch.
        seen = set()
        sid_to_channel = {sid: f"{num}.uk" for num, (_, sid) in sid_chunk.items()}
        sid_string = ','.join(sid_to_channel)
        for day_offset in range(days):
            date = (today + datetime.timedelta(days=day_offset)).strftime('%Y%m%d')
            epg_url = f"{api_root}/schedule/{date}/{sid_string}"
            day_listings = get_listings(epg_url, headers)
            added, skipped = programs(day_listings, root, sid_to_channel, seen)
            count += added
            duplicates += skipped
    return count, duplicates


def get_sky_epg_data(filename, days, region, logo_size=DEFAULT_LOGO_SIZE):
    bouquet = resolve_bouquet(region)
    channel_details_uri = f"{HAWK_API}/services/{bouquet}/{region}"
    channel_details = get_channel_details(channel_details_uri)
    supplemental = get_supplemental_channels(region, channel_details, bouquet)
    channels = {**channel_details, **supplemental}
    date = time.strftime('%Y%m%d%H%M%S +0000', time.gmtime())
    root = ET.Element("tv", date=date)
    write_channel_xml(root, channels, logo_size)
    count, duplicates = get_epg_uris(channel_details, root, days)
    if not count:
        raise ValueError("Sky's standard guide returned no programmes")
    # Atlantis serves a service-specific schedule. Do not borrow the HD feed's
    # programmes for a UHD service: their live event selections can differ.
    extra, extra_duplicates = get_epg_uris(
        supplemental, root, days, ATLANTIS_API, SKY_Q_HEADERS, batch_size=1,
    )
    index = service_index(region, bouquet, date, channel_details, supplemental)
    write_xml(root, filename, index)
    radio = sum(number.startswith("0") for number in channels)
    logger.info(
        "Published region=%s bouquet=%s channels=%d tv=%d radio=%d supplemental=%d "
        "programmes=%d duplicates_removed=%d",
        region, bouquet, len(channels), len(channels) - radio, radio, len(supplemental),
        count + extra, duplicates + extra_duplicates,
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="Fetch Sky TV listings as XMLTV.")
    parser.add_argument("filename", nargs="?", default="sky.xml", help="Output XMLTV file (default: sky.xml)")
    parser.add_argument(
        "--logo-size",
        type=int,
        default=os.getenv("LOGO_SIZE", str(DEFAULT_LOGO_SIZE)),
        help="Maximum channel logo width and height in pixels, 1–10000; 0 requests the original. "
             "Overrides LOGO_SIZE (default: 512).",
    )
    args = parser.parse_args()
    if not 0 <= args.logo_size <= 10000:
        parser.error("--logo-size must be between 0 and 10000 (0 requests the original)")

    try:
        region = int(os.getenv("REGION", 1))
        days = int(os.getenv("EPG_DAYS", 7))
        if region < 1 or not 1 <= days <= 7:
            parser.error("REGION must be positive and EPG_DAYS must be between 1 and 7")
        get_sky_epg_data(args.filename, days, region, args.logo_size)
    except (requests.RequestException, OSError, ValueError, KeyError, TypeError) as error:
        logger.error("Refresh failed for region=%s. No new guide published. %s", os.getenv("REGION", 1), error)
        raise SystemExit(1)
