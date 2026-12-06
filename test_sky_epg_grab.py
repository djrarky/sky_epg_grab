import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

import requests
import sky_epg_grab as grab


class SupplementalGuideTests(unittest.TestCase):
    def test_only_missing_numbered_scheduled_services_are_added(self):
        services = [
            dict(c='101', sid='new101', t='Other regional feed', schedule=True),
            dict(c='493', sid='1336', t='TNTUltimateUHD', schedule=True),
            dict(c=None, sid='9002', t='Event feed', schedule=True),
            dict(c='0', sid='x', t='Invalid slot', schedule=True),
            dict(c='500', sid='x', t='No schedule', schedule=False),
            dict(c='501', sid='', t='Missing identity', schedule=True),
        ]
        with patch.object(grab, 'get_json', return_value={'services': services}) as get:
            result = grab.get_supplemental_channels(7, {'101': ['BBC One', 'old101']})
        self.assertEqual(result, {'493': ['TNTUltimateUHD', '1336']})
        get.assert_called_once_with(grab.ATLANTIS_API + '/services/4101/7', grab.SKY_Q_HEADERS)

    def test_conflicting_supplemental_numbers_fail(self):
        services = [dict(c='493', sid=sid, t='UHD', schedule=True) for sid in ['one', 'two']]
        with patch.object(grab, 'get_json', return_value={'services': services}):
            with self.assertRaisesRegex(ValueError, 'Conflicting supplemental guide slot'):
                grab.get_supplemental_channels(7, {})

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
            with patch.object(grab, 'get_channel_details', return_value={'101': ['BBC One', '1001']}), \
                 patch.object(grab, 'get_supplemental_channels', return_value={'493': ['TNTUltimateUHD', '1336']}), \
                 patch.object(grab, 'get_listings', side_effect=listings):
                grab.get_sky_epg_data(str(output), 1, 7)
            tree = ET.parse(output)
            self.assertEqual({c.get('id') for c in tree.findall('channel')}, {'101.uk', '493.uk'})
            self.assertEqual([(p.get('channel'), p.findtext('title')) for p in tree.findall('programme')],
                             [('101.uk', 'Regional news'), ('493.uk', 'UHD live event')])
            self.assertEqual(tree.find("channel[@id='493.uk']/display-name[2]").text, '493')

    def test_failed_schedule_fetch_preserves_last_good_guide(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'guide.xml'
            output.write_text('<tv>previous guide</tv>')
            with patch.object(grab, 'get_channel_details', return_value={}), \
                 patch.object(grab, 'get_supplemental_channels', return_value={'493': ['UHD', '1336']}), \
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
                    grab.write_xml(ET.Element('tv'), str(output))
            self.assertEqual(output.read_text(), '<tv>previous guide</tv>')
            self.assertFalse(Path(str(output) + '.tmp').exists())

    def test_http_errors_are_not_parsed_as_guides(self):
        response = Mock()
        response.raise_for_status.side_effect = requests.HTTPError('failed')
        with patch.object(grab.requests, 'get', return_value=response):
            with self.assertRaises(requests.HTTPError):
                grab.get_json('https://example.test/guide')
        response.json.assert_not_called()


if __name__ == '__main__':
    unittest.main()
