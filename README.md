# Sky EPG Grabber

This Docker container fetches Sky TV listings for a selected region and serves an XMLTV guide and a JSON index of Sky service IDs over HTTP.

## Features

- Includes numbered UHD channels missing from Sky's standard guide, using Sky's official Sky Q schedule API
- Looks up the region's HD bouquet directly from Sky on each refresh
- Fetches up to 7 days of EPG data
- Includes programme titles, descriptions and images
- Auto-refreshes on a defined schedule
- Serves [sky.xml](http://localhost:8855/sky.xml) and [sky.services.json](http://localhost:8855/sky.services.json) on port 8855
- Configurable region, EPG length, refresh rate, and channel logo size

## Docker Run

```bash
docker run -d \
  --name sky_epg_grab \
  -p 8855:8855 \
  -e REGION=7 \
  -e EPG_DAYS=7 \
  -e REFRESH_HOURS=48 \
  --restart unless-stopped \
  ghcr.io/djrarky/sky_epg_grab:latest
```
## Docker Compose
```yaml
services:
  sky_epg_grab:
    image: ghcr.io/djrarky/sky_epg_grab:latest
    container_name: sky_epg_grab
    ports:
      - "8855:8855"
    environment:
      REGION: 7          # Granada
      EPG_DAYS: 7        # Number of days of guide data to grab (1–7 days) - 7 days is default
      REFRESH_HOURS: 48   # How often to refresh the EPG - 6 hours is the default.
    restart: unless-stopped
```
## Shutdown

The entrypoint handles `SIGTERM` and `SIGINT` by stopping the HTTP server and any
active EPG refresh or refresh timer, waiting for its child processes to exit, and
then exiting. This also works while waiting between refreshes. The default
`SIGTERM` stop signal can be used without a Compose override.

After updating the entrypoint, rebuild the image (or pull a published image
containing the change) and recreate the container to apply it.

## Environment Variables
|    Variable   | Default | Description |
|:-------------:|:-------:|:------------|
| REGION        | 1       | Sky region number (`sb`). Use `1` for London, `7` for Granada or `32` for Wales. |
| EPG_DAYS      | 7       | Number of days of EPG to fetch (1–7) |
| REFRESH_HOURS | 6       | Hours to wait after each refresh attempt |
| LOGO_SIZE     | 512     | Maximum channel logo width and height in pixels. The `--logo-size` option overrides this value. |

## Region selection

Find your region by name (`n`) in [Sky's region directory](https://epgservices.sky.com/5.1.1/api/2.1/regions/json).
Choose the entry with `t` set to `HD` and set `REGION` to its `sb` value.
The grabber requests the directory once per refresh and uses the matching bouquet
(`b`) for both the standard guide and Sky Q. For example, Granada uses `4101`
and Wales uses `4104`. There is no local mapping to maintain.

## Sky service IDs

Keep using `/sky.xml` for XMLTV imports. Channel IDs such as `306.uk` still refer
to guide numbers. Radio numbers keep their leading zeroes. Applications tracking
seasonal names can look up the same channel ID in `/sky.services.json` to read
Sky's service ID directly. A shortened example for Granada follows.

```json
{
  "version": 1,
  "region": 7,
  "bouquet": 4101,
  "xmltv_date": "20261224150814 +0000",
  "services": {
    "306.uk": {"service_id": "4014", "name": "IndianaJonesHD", "source": "hawk"}
  }
}
```

`hawk` identifies the standard guide and `atlantis` identifies an additional
Sky Q service. The index uses the same responses as the guide. With a custom
output name such as `guide.xml`, the index is written to `guide.services.json`.

Each file is replaced atomically in a separate step. If you read both files,
check that `xmltv_date` matches the `date` attribute on the XML `<tv>` element.
If the values differ, keep the last matching pair and fetch both again later.

## Channel logo size

Channel logos default to a **512 × 512 bounding box**. Sky preserves each logo's
aspect ratio and serves the resized image directly. The grabber puts that URL in
the XMLTV file; it does not download or resize the logo itself. Programme artwork
keeps its existing 1200-pixel, 16:9 setting.

Choose a size with `--logo-size` when running the script:

```bash
python3 sky_epg_grab.py sky.xml --logo-size 1024
```

Or pass the argument after the Docker image name:

```bash
docker run -d \
  --name sky_epg_grab \
  -p 8855:8855 \
  -e REGION=7 \
  --restart unless-stopped \
  ghcr.io/djrarky/sky_epg_grab:latest --logo-size 1024
```

For Docker Compose, add `command: ["--logo-size", "1024"]` to the service.
Alternatively, set `LOGO_SIZE=1024` in the environment. The command-line argument
takes precedence over `LOGO_SIZE`; if neither is set, the default is 512.
The chosen size is used on every scheduled refresh.

Accepted values are integers from **1 to 10000**, or **0** for the original image.
Sky does not enlarge images beyond their original resolution. Original and large
images can exceed m3u-editor's image limit; 512 is the recommended setting for
channel logos.

## Credit
Based on [Plebster/sky_epg_grab](https://github.com/Plebster/sky_epg_grab) & [GitHub: jtee3d/sky_epg_grab](https://github.com/jtee3d/sky_epg_grab)

## Numbered UHD channels

The grabber preserves the standard Sky region lineup and supplements missing
numbered channels from Sky's official Sky Q (Atlantis) service list. For example,
region 7 includes TNT Sports Ultimate at `493.uk` through this source. Each added
channel uses its own Sky Q programme schedule; existing channel IDs, numbers and
regional services retain their standard guide source. Unnumbered event services
and services without schedule support are excluded.

## Programme deduplication

Sky sometimes returns the same programme in two daily schedules, especially
when a broadcast crosses midnight. The grabber keeps the first copy on each
channel when every field in the Sky event matches. JSON field order is ignored.
This applies to both the standard guide and Sky Q.

Repeat broadcasts at other times and simulcasts on other channels stay in the
guide. If two entries at the same start time differ in any field, including
Sky's event ID or description, the grabber keeps both. Each refresh starts
with an empty set of events.

## Refresh checks

The grabber keeps the previous files if it cannot resolve a unique HD bouquet,
either service list is empty, channel numbers or service IDs conflict, a request
fails, or the standard guide has no programmes. A valid Sky Q list can contribute
zero additional channels. When the two sources use different names for the same
number and service ID, the standard guide supplies the name.

Successful refreshes log the region, bouquet and counts for channels, TV, radio
and additional Sky Q services. `programmes` counts the entries written to XMLTV
and `duplicates_removed` counts the extra copies skipped during the refresh.
On failure the container logs the error
and waits `REFRESH_HOURS` before trying again. A new container needs one successful
refresh before it can serve a guide. No IPTV provider credentials or playback
connections are used for EPG refreshes.
