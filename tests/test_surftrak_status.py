import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

# Add app directory to path
sys.path.insert(0, str(Path(__file__).parent.parent / "app"))

import mav_client
from surftrak_status import SurftrakStatus, FixitModel


class TestSurftrakStatusVersionDetection(unittest.TestCase):
    def setUp(self):
        self.mock_mav = MagicMock()
        self.mock_mav.state.return_value = mav_client.MavClient.State.up
        self.mock_mav.get_named_float.return_value = None
        self.mock_mav.get_msg.return_value = None

    def test_version_4_5_detection_and_params(self):
        """Test that vehicle with RNGFND1_MIN_CM is recognized as 4.5."""
        def mock_get_param(param_id):
            params = {
                'RNGFND1_MIN_CM': 20.0,
                'RNGFND1_MAX_CM': 5000.0,
                'RNGFND1_TYPE': 10.0,
                'RNGFND1_ORIENT': 25.0,
                'SURFTRAK_DEPTH': 50.0,
                'PSC_JERK_Z': 8.0,
                'PILOT_ACCEL_Z': 500.0,
                'RNGFND_SQ_MIN': 50.0,
            }
            return params.get(param_id, None)

        self.mock_mav.get_param.side_effect = mock_get_param

        status = SurftrakStatus(self.mock_mav)
        # Mock last message times to avoid timeout errors
        status._t_global_position_int = 1e12
        status._t_rangefinder = 1e12

        status_dict = status.get_status()
        self.assertEqual(status_dict['vehicle_version'], '4.5')
        self.assertEqual(status_dict['rngfnd1_min_cm'], 20.0)
        self.assertEqual(status_dict['rngfnd1_max_cm'], 5000.0)
        self.assertEqual(status_dict['rngfnd1_min'], 20.0)
        self.assertEqual(status_dict['rngfnd1_max'], 5000.0)

        # Test prb_bad_max on 4.5
        status.post_fixit(FixitModel(fix='prb_bad_max'))
        self.mock_mav.set_param.assert_called_with('RNGFND1_MAX_CM', 5000)

    def test_version_4_7_detection_and_params(self):
        """Test that vehicle with RNGFND1_MIN is recognized as 4.7."""
        def mock_get_param(param_id):
            params = {
                'RNGFND1_MIN': 0.20,
                'RNGFND1_MAX': 50.0,
                'RNGFND1_TYPE': 10.0,
                'RNGFND1_ORIENT': 25.0,
                'SURFTRAK_DEPTH': 50.0,
                'PSC_D_JERK': 8.0,
                'PILOT_ACC_Z': 500.0,
                'RNGFND_SQ_MIN': 50.0,
            }
            return params.get(param_id, None)

        self.mock_mav.get_param.side_effect = mock_get_param

        status = SurftrakStatus(self.mock_mav)
        status._t_global_position_int = 1e12
        status._t_rangefinder = 1e12

        status_dict = status.get_status()
        self.assertEqual(status_dict['vehicle_version'], '4.7')
        self.assertIsNone(status_dict['rngfnd1_min_cm'])
        self.assertIsNone(status_dict['rngfnd1_max_cm'])
        self.assertEqual(status_dict['rngfnd1_min'], 0.20)
        self.assertEqual(status_dict['rngfnd1_max'], 50.0)
        self.assertEqual(status_dict['psc_jerk_z'], 8.0)
        self.assertEqual(status_dict['pilot_accel_z'], 500.0)

        # Test prb_bad_max on 4.7
        status.post_fixit(FixitModel(fix='prb_bad_max'))
        self.mock_mav.set_param.assert_called_with('RNGFND1_MAX', 50.0)

        # Test prb_bad_kpv on 4.7
        status.post_fixit(FixitModel(fix='prb_bad_kpv'))
        self.mock_mav.set_param.assert_any_call('PSC_D_JERK', 8)
        self.mock_mav.set_param.assert_any_call('PILOT_ACC_Z', 500)

    def test_version_unknown_when_no_param(self):
        """Test that vehicle version is None when neither parameter is returned."""
        self.mock_mav.get_param.return_value = None

        status = SurftrakStatus(self.mock_mav)
        status_dict = status.get_status()
        self.assertIsNone(status_dict['vehicle_version'])
        self.assertIsNone(status_dict['rngfnd1_min'])
        self.assertIsNone(status_dict['rngfnd1_max'])

    def test_version_reset_when_down(self):
        """Test that vehicle version is None when mav_state is down."""
        self.mock_mav.state.return_value = mav_client.MavClient.State.down

        status = SurftrakStatus(self.mock_mav)
        status_dict = status.get_status()
        self.assertIsNone(status_dict['vehicle_version'])


def make_distance_sensor_msg(
    epoch_ts: float,
    counter: int,
    distance: float = 500.0,
    sq: int = 95,
    orientation: str = 'MAV_SENSOR_ROTATION_PITCH_270',
) -> dict:
    ts_str = datetime.fromtimestamp(epoch_ts, tz=timezone.utc).isoformat().replace('+00:00', 'Z')
    return {
        'message': {
            'current_distance': distance,
            'signal_quality': sq,
            'orientation': {'type': orientation},
        },
        'status': {
            'time': {
                'last_update': ts_str,
                'counter': counter,
            }
        },
    }


class TestSurftrakStatusSensorRate(unittest.TestCase):
    def setUp(self):
        self.mock_mav = MagicMock()
        self.mock_mav.state.return_value = mav_client.MavClient.State.up
        self.mock_mav.get_named_float.return_value = None
        self.mock_mav.get_param.return_value = None
        self.status = SurftrakStatus(self.mock_mav)
        self.status._t_global_position_int = 1e12
        self.status._t_rangefinder = 1e12

    def test_first_message_none_then_steady_rate(self):
        t0 = 1700000000.0
        # 5 Hz -> 0.2s apart
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0, 1)
        sensor = self.status.get_distance_sensor_msg(1, 194)
        self.assertIsNotNone(sensor)
        self.assertIsNone(sensor.rate)

        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 0.2, 2)
        sensor = self.status.get_distance_sensor_msg(1, 194)
        self.assertEqual(sensor.rate, 5.0)

        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 0.4, 3)
        sensor = self.status.get_distance_sensor_msg(1, 194)
        self.assertEqual(sensor.rate, 5.0)

    def test_repeated_polls_same_sample_preserve_rate(self):
        t0 = 1700000000.0
        msg1 = make_distance_sensor_msg(t0, 1)
        self.mock_mav.get_msg.return_value = msg1
        self.assertIsNone(self.status.get_distance_sensor_msg(1, 194).rate)
        # Polling again with same message keeps rate as None
        self.assertIsNone(self.status.get_distance_sensor_msg(1, 194).rate)

        msg2 = make_distance_sensor_msg(t0 + 0.25, 2)
        self.mock_mav.get_msg.return_value = msg2
        self.assertEqual(self.status.get_distance_sensor_msg(1, 194).rate, 4.0)
        # Polling again with same msg2 keeps rate at 4.0
        self.assertEqual(self.status.get_distance_sensor_msg(1, 194).rate, 4.0)

    def test_sliding_window_adaptation(self):
        t = 1700000000.0
        c = 1
        # Feed 2 Hz for 3 seconds (0.5s intervals)
        for _ in range(7):
            self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t, c)
            sensor = self.status.get_distance_sensor_msg(1, 194)
            t += 0.5
            c += 1
        self.assertAlmostEqual(sensor.rate, 2.0, delta=0.1)

        # Switch to 10 Hz for 3 seconds (0.1s intervals)
        t -= 0.5
        for _ in range(30):
            t += 0.1
            c += 1
            self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t, c)
            sensor = self.status.get_distance_sensor_msg(1, 194)
        self.assertAlmostEqual(sensor.rate, 10.0, delta=0.1)

    def test_timeout_clears_history(self):
        t0 = 1700000000.0
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0, 10)
        self.status.get_distance_sensor_msg(1, 194)
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 0.2, 11)
        self.assertEqual(self.status.get_distance_sensor_msg(1, 194).rate, 5.0)

        # Timeout (get_msg returns None)
        self.mock_mav.get_msg.return_value = None
        self.assertIsNone(self.status.get_distance_sensor_msg(1, 194))

        # Resume at 20 Hz
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 2.0, 12)
        self.assertIsNone(self.status.get_distance_sensor_msg(1, 194).rate)
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 2.05, 13)
        self.assertEqual(self.status.get_distance_sensor_msg(1, 194).rate, 20.0)

    def test_counter_reset_resets_history(self):
        t0 = 1700000000.0
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0, 100)
        self.status.get_distance_sensor_msg(1, 194)
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 0.1, 101)
        self.assertEqual(self.status.get_distance_sensor_msg(1, 194).rate, 10.0)

        # Counter drops (e.g. mavlink2rest restarted)
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 0.5, 1)
        self.assertIsNone(self.status.get_distance_sensor_msg(1, 194).rate)
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 0.7, 2)
        self.assertEqual(self.status.get_distance_sensor_msg(1, 194).rate, 5.0)

    def test_non_down_facing_returns_none_and_clears_history(self):
        t0 = 1700000000.0
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0, 1)
        self.status.get_distance_sensor_msg(1, 194)
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 0.1, 2)
        self.assertEqual(self.status.get_distance_sensor_msg(1, 194).rate, 10.0)

        # Forward-facing message
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(
            t0 + 0.2, 3, orientation='MAV_SENSOR_ROTATION_NONE'
        )
        self.assertIsNone(self.status.get_distance_sensor_msg(1, 194))

        # Resuming down-facing starts fresh
        self.mock_mav.get_msg.return_value = make_distance_sensor_msg(t0 + 0.3, 4)
        self.assertIsNone(self.status.get_distance_sensor_msg(1, 194).rate)

    def test_independent_tracking_ping_and_wl_dvl(self):
        t0 = 1700000000.0
        ping_msgs = [
            make_distance_sensor_msg(t0, 1, distance=300),
            make_distance_sensor_msg(t0 + 0.1, 2, distance=305),
        ]
        dvl_msgs = [
            make_distance_sensor_msg(t0, 10, distance=400),
            make_distance_sensor_msg(t0 + 0.25, 11, distance=405),
        ]

        call_idx = {'step': 0}

        def get_msg_side_effect(msg_name, sys_id, comp_id, timeout):
            step = call_idx['step']
            if (sys_id, comp_id) == (1, 194):
                return ping_msgs[step]
            if (sys_id, comp_id) == (255, 0):
                return dvl_msgs[step]
            return None

        self.mock_mav.get_msg.side_effect = get_msg_side_effect

        status1 = self.status.get_status()
        self.assertIsNone(status1['ping']['rate'])
        self.assertIsNone(status1['wl_dvl']['rate'])

        call_idx['step'] = 1
        status2 = self.status.get_status()
        self.assertEqual(status2['ping']['rate'], 10.0)
        self.assertEqual(status2['wl_dvl']['rate'], 4.0)

    def test_missing_status_time_keys_safe(self):
        self.mock_mav.get_msg.return_value = {
            'message': {
                'current_distance': 500,
                'signal_quality': 95,
                'orientation': {'type': 'MAV_SENSOR_ROTATION_PITCH_270'},
            }
        }
        sensor = self.status.get_distance_sensor_msg(1, 194)
        self.assertIsNotNone(sensor)
        self.assertEqual(sensor.distance, 500)
        self.assertEqual(sensor.sq, 95)
        self.assertIsNone(sensor.rate)


if __name__ == "__main__":
    unittest.main()
