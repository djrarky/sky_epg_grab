import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock, patch

import requests
import sky_epg_grab as grab


DIRECTORY = {'regions': [
    {'sb': 7, 'b': 4097, 't': 'SD'},
    {'sb': 7, 'b': 4101, 't': 'HD'},
    {'sb': '35', 'b': '4102', 't': 'HD'},
    {'sb': 71, 'b': 4103, 't': 'HD'},
    {'sb': 32, 'b': 4104, 't': 'HD'},
]}
HAWK = {'services': [{'c': '101', 'sid': '1001', 't': 'BBC One'}]}
SKY_Q = {'services': [
    {'c': '101', 'sid': '1001', 't': 'BBC One', 'schedule': True},
    {'c': '493', 'sid': '1336', 't': 'TNTUltimateUHD', 'schedule': True},
]}


class RegionTests(unittest.TestCase):
    def test_uses_hd_bouquet_for_each_region(self):
        with patch.object(grab, 'get_json', return_value=DIRECTORY) as get:
            for region, bouquet in [(7, 4101), (35, 4102), (71, 4103), (32, 4104)]:
                self.assertEqual(grab.resolve_bouquet(region), bouquet)
            get.assert_called_with(grab.REGIONS_URL)

    def test_unknown_or_ambiguous_region_never_falls_back_to_another_bouquet(self):
        for rows in [[], [DIRECTORY['regions'][0]], DIRECTORY['regions'][2:],
                     [DIRECTORY['regions'][1], {'sb': 7, 'b': 4104, 't': 'HD'}],
                     [{'sb': 7, 'b': 0, 't': 'HD'}]]:
            with self.subTest(rows=rows), patch.object(grab, 'get_json', return_value={'regions': rows}) as get:
                with self.assertRaisesRegex(ValueError, 'HD bouquet'):
                    grab.get_sky_epg_data('unused.xml', 1, 7)
                get.assert_called_once_with(grab.REGIONS_URL)


class SupplementalGuideTests(unittest.TestCase):
    def test_matching_id_survives_a_seasonal_name_change(self):
        hawk = {'services': [{'c': 306, 'sid': 4014, 't': 'IndianaJonesHD'}]}
        q = {'services': [{'c': '306', 'sid': '4014', 't': 'Sky Action HD', 'schedule': True}]}
        primary = grab.read_channels(hawk)
        self.assertEqual(primary, {'306': ['IndianaJonesHD', '4014']})
        self.assertEqual(grab.read_channels(q, primary), {})

    def test_identical_duplicates_are_harmless_and_radio_numbers_stay_distinct(self):
        station = {'c': '0101', 'sid': '2111', 't': 'BBC R1'}
        services = [*HAWK['services'], station, station.copy()]
        self.assertEqual(grab.read_channels({'services': services}), {
            '101': ['BBC One', '1001'], '0101': ['BBC R1', '2111'],
        })

    def test_only_missing_numbered_scheduled_services_are_added(self):
        services = [
            dict(c='101', sid=1001, t='Alternative title', schedule=True),
            dict(c='493', sid='1336', t='TNTUltimateUHD', schedule=True),
            dict(c=None, sid='9002', t='Event feed', schedule=True),
            dict(c='0', sid='x', t='Invalid slot', schedule=True),
            dict(c='500', sid='x', t='No schedule', schedule=False),
        ]
        with patch.object(grab, 'get_json', return_value={'services': services}) as get:
            result = grab.get_supplemental_channels(7, {'101': ['BBC One', '1001']}, 4101)
        self.assertEqual(result, {'493': ['TNTUltimateUHD', '1336']})
        get.assert_called_once_with(grab.ATLANTIS_API + '/services/4101/7', grab.SKY_Q_HEADERS)

    def test_conflicting_supplemental_numbers_fail(self):
        services = [dict(c='493', sid=sid, t='UHD', schedule=True) for sid in ['1001', '1002']]
        with patch.object(grab, 'get_json', return_value={'services': services}):
            with self.assertRaisesRegex(ValueError, 'Conflicting supplemental guide slot'):
                grab.get_supplemental_channels(7, {}, 4101)

    def test_supplemental_programmes_use_their_own_source_and_number(self):
        def listings(url, headers):
            is_uhd = url.startswith(grab.ATLANTIS_API)
            self.assertEqual(headers, grab.SKY_Q_HEADERS if is_uhd else None)
            self.assertTrue(url.endswith('/1336' if is_uhd else '/1001'))
            return {'schedule': [{'sid': '1336' if is_uhd else '1001', 'events': [
                {'st': 1796509800, 'd': 900, 't': 'UHD live event' if is_uhd else 'Regional news'}
            ]}]}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'guide.xml'
            with patch.object(grab, 'get_json', side_effect=[DIRECTORY, HAWK, SKY_Q]) as get, \
                 patch.object(grab, 'get_listings', side_effect=listings), \
                 self.assertLogs(grab.logger, level='INFO') as logs:
                grab.get_sky_epg_data(str(output), 1, 35)
            self.assertEqual([call.args for call in get.call_args_list], [
                (grab.REGIONS_URL,), (grab.HAWK_API + '/services/4102/35',),
                (grab.ATLANTIS_API + '/services/4102/35', grab.SKY_Q_HEADERS),
            ])
            self.assertIn('region=35 bouquet=4102 channels=2 tv=2 radio=0 supplemental=1 programmes=2', logs.output[0])
            tree = ET.parse(output)
            self.assertEqual({c.get('id') for c in tree.findall('channel')}, {'101.uk', '493.uk'})
            self.assertEqual([(p.get('channel'), p.findtext('title')) for p in tree.findall('programme')],
                             [('101.uk', 'Regional news'), ('493.uk', 'UHD live event')])
            self.assertEqual(tree.find("channel[@id='493.uk']/display-name[2]").text, '493')
            index = json.loads(output.with_suffix('.services.json').read_text())
            self.assertEqual(index['xmltv_date'], tree.getroot().get('date'))
            self.assertEqual((index['region'], index['bouquet']), (35, 4102))
            self.assertEqual(index['services'], {
                '101.uk': {'name': 'BBC One', 'service_id': '1001', 'source': 'hawk'},
                '493.uk': {'name': 'TNTUltimateUHD', 'service_id': '1336', 'source': 'atlantis'},
            })

    def test_failed_schedule_fetch_preserves_last_good_guide(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'guide.xml'
            output.write_text('<tv>previous guide</tv>')
            with patch.object(grab, 'get_json', side_effect=[DIRECTORY, HAWK, SKY_Q]), \
                 patch.object(grab, 'get_listings', side_effect=requests.Timeout('unavailable')):
                with self.assertRaises(requests.Timeout):
                    grab.get_sky_epg_data(str(output), 1, 7)
            self.assertEqual(output.read_text(), '<tv>previous guide</tv>')

    def test_failed_publish_preserves_previous_file_and_removes_temporary(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'guide.xml'
            output.write_text('<tv>previous guide</tv>')
            with patch.object(grab.os, 'replace', side_effect=OSError('write failed')):
                with self.assertRaises(OSError):
                    grab.write_xml(ET.Element('tv'), str(output), {})
            self.assertEqual(output.read_text(), '<tv>previous guide</tv>')
            self.assertFalse(Path(str(output) + '.tmp').exists())
            self.assertEqual(list(Path(directory).iterdir()), [output])

    def test_http_errors_are_not_parsed_as_guides(self):
        response = Mock()
        response.raise_for_status.side_effect = requests.HTTPError('failed')
        with patch.object(grab.requests, 'get', return_value=response):
            with self.assertRaises(requests.HTTPError):
                grab.get_json('https://example.test/guide')
        response.json.assert_not_called()


class LastGoodGuideTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.xml = Path(folder.name) / 'region.xml'
        self.index = self.xml.with_suffix('.services.json')
        self.xml.write_text('<tv><channel id="101.uk"/></tv>')
        self.index.write_text('{"version":1}')

    def assert_previous_files(self):
        self.assertEqual(self.xml.read_text(), '<tv><channel id="101.uk"/></tv>')
        self.assertEqual(self.index.read_text(), '{"version":1}')
        self.assertEqual(set(self.xml.parent.iterdir()), {self.xml, self.index})

    def test_empty_and_malformed_responses_fail_before_requesting_schedules(self):
        for bad in (None, {}, {'services': []}, {'services': 'bad'}, {'services': [None]}, {'services': [{}]},
                    {'services': [dict(c='101', sid='', t='Missing ID', schedule=True)]}):
            for primary, supplemental in [(bad, SKY_Q), (HAWK, bad)]:
                with self.subTest(primary=primary, supplemental=supplemental), \
                     patch.object(grab, 'get_json', side_effect=[DIRECTORY, primary, supplemental]), \
                     patch.object(grab, 'get_listings') as schedules:
                    with self.assertRaises(ValueError):
                        grab.get_sky_epg_data(self.xml, 1, 7)
                    schedules.assert_not_called()
                    self.assert_previous_files()

    def test_valid_sky_q_response_with_no_additions_still_publishes(self):
        overlap = {'services': [SKY_Q['services'][0]]}
        schedule = {'schedule': [{'sid': 1001, 'events': [{'st': 1, 'd': 60, 't': 'News'}]}]}
        with patch.object(grab, 'get_json', side_effect=[DIRECTORY, HAWK, overlap, schedule]):
            grab.get_sky_epg_data(self.xml, 1, 7)
        self.assertEqual(ET.parse(self.xml).findtext('programme/title'), 'News')
        self.assertEqual(list(json.loads(self.index.read_text())['services']), ['101.uk'])

    def test_conflicting_numbers_or_ids_cannot_replace_the_previous_guide(self):
        one = HAWK['services'][0]
        other_id = dict(c='101', sid='2002', t='Other service', schedule=True)
        other_slot = dict(c='102', sid=1001, t='Other number', schedule=True)
        for main, extra, reason in [
            ([one, other_id], [], 'Conflicting standard guide slot'),
            ([one, other_slot], [], 'service ID 1001 appears'),
            ([one], [other_id], 'disagree on service ID'),
            ([one], [other_slot], 'service ID 1001 appears'),
        ]:
            with self.subTest(reason=reason), patch.object(grab, 'get_json', side_effect=[
                DIRECTORY, {'services': main}, {'services': extra},
            ]):
                with self.assertRaisesRegex(ValueError, reason):
                    grab.get_sky_epg_data(self.xml, 1, 7)
                self.assert_previous_files()

    def test_empty_guide_or_unknown_schedule_id_does_not_create_orphan_programmes(self):
        for schedules in [None, [], [None], [{'sid': '1001', 'events': {}}],
                          [{'sid': '1336', 'events': [{'st': 1, 'd': 60, 't': 'Wrong batch'}]}]]:
            with self.subTest(schedules=schedules), patch.object(grab, 'get_json', side_effect=[
                DIRECTORY, HAWK, SKY_Q, {'schedule': schedules},
            ]):
                with self.assertRaises(ValueError):
                    grab.get_sky_epg_data(self.xml, 1, 7)
                self.assert_previous_files()

    def test_xml_publish_failure_restores_the_previous_service_index(self):
        replace = os.replace

        def fail_xml(source, target):
            if target == self.xml:
                raise OSError('Cannot replace XML')
            replace(source, target)

        with patch.object(grab.os, 'replace', side_effect=fail_xml):
            with self.assertRaisesRegex(OSError, 'Cannot replace XML'):
                grab.write_xml(ET.Element('tv'), self.xml, {'version': 2})
        self.assert_previous_files()


if __name__ == '__main__':
    unittest.main()
