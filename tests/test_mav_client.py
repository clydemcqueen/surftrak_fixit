import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

# Add app directory to path
sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

from mav_client import MavClient, m2r_datetime_to_epoch

class TestMavClientDatetime(unittest.TestCase):
    def test_m2r_datetime_to_epoch_iso_z(self):
        ts_str = "2026-08-31T17:34:28.753936790Z"
        epoch = m2r_datetime_to_epoch(ts_str)
        self.assertGreater(epoch, 0)
        self.assertAlmostEqual(epoch, 1788197668.753936, delta=1.0)

    def test_m2r_datetime_to_epoch_tz_offset(self):
        utc_epoch = m2r_datetime_to_epoch("2026-11-29T17:24:57.622085052Z")
        pst_epoch = m2r_datetime_to_epoch("2026-11-29T09:24:57.622085052-08:00")
        self.assertAlmostEqual(pst_epoch, utc_epoch, places=6)


class TestMavClientDiscoverSources(unittest.TestCase):
    def test_discover_msg_sources_filters_and_sorts(self):
        client = MavClient("http://localhost:8088/v1")
        client.get_json = MagicMock(return_value={
            "244": {
                "id": 244,
                "components": {
                    "25": {"id": 25, "messages": {"DISTANCE_SENSOR": {}}},
                },
            },
            "1": {
                "id": 1,
                "components": {
                    "1": {"id": 1, "messages": {"HEARTBEAT": {}}},
                    "194": {"id": 194, "messages": {"DISTANCE_SENSOR": {}, "HEARTBEAT": {}}},
                },
            },
            "255": {
                "id": 255,
                "components": {
                    "0": {"id": 0, "messages": {"DISTANCE_SENSOR": {}}},
                },
            },
        })
        sources = client.discover_msg_sources("DISTANCE_SENSOR")
        self.assertEqual(sources, [(1, 194), (244, 25), (255, 0)])
        client.get_json.assert_called_once_with("/mavlink/vehicles")

    def test_discover_msg_sources_empty(self):
        client = MavClient("http://localhost:8088/v1")
        client.get_json = MagicMock(return_value={})
        self.assertEqual(client.discover_msg_sources("DISTANCE_SENSOR"), [])

    def test_discover_msg_sources_error_returns_none(self):
        client = MavClient("http://localhost:8088/v1")
        client.get_json = MagicMock(return_value=None)
        self.assertIsNone(client.discover_msg_sources("DISTANCE_SENSOR"))


if __name__ == "__main__":
    unittest.main()
