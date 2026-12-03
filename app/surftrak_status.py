import collections
import time
from typing import Optional

import pydantic
from loguru import logger

import apm2
import mav_client

MSG_TIMEOUT = 1.0
RATE_WINDOW = 2.0
SENSOR_DISCOVERY_INTERVAL = 5.0

KNOWN_SENSORS: dict[tuple[int, int], str] = {
    (1, 1): 'ArduSub',
    (1, 194): 'Ping rangefinder',
    (244, 25): 'Ping (fast_ping)',
    (255, 0): 'Water Linked DVL',
    (0, 197): 'Water Linked DVL',
}


class SensorModel(pydantic.BaseModel):
    sys_id: int
    comp_id: int
    name: str
    is_autopilot: bool = pydantic.Field(default=False)
    distance: float = pydantic.Field(default=0.0)
    sq: int = pydantic.Field(default=0)
    rate: Optional[float] = pydantic.Field(default=None)


class StatusModel(pydantic.BaseModel):
    # MavClient state
    mav_state: mav_client.MavClient.State = pydantic.Field(default=mav_client.MavClient.State.down)
    reboot_required: bool = pydantic.Field(default=False)

    # Vehicle version: "4.5", "4.7", or None
    vehicle_version: Optional[str] = pydantic.Field(default=None)

    # Sensors that send down-facing DISTANCE_SENSOR messages
    sensors: list[SensorModel] = pydantic.Field(default_factory=list)

    # Errors
    prb_rangefinder_timeout: bool = pydantic.Field(default=False)
    prb_global_position_int_timeout: bool = pydantic.Field(default=False)

    # From GLOBAL_POSITION_INT
    # Convert all distances to meters ("_m")
    relative_alt_m: Optional[float] = pydantic.Field(default=None)

    # From NAMED_VALUE_FLOAT
    rf_target_m: Optional[float] = pydantic.Field(default=None)

    # From RANGEFINDER
    rangefinder_m: Optional[float] = pydantic.Field(default=None)

    # Parameters
    # Assume all parameters are floats
    # Assume that RNGFND1 is dedicated to surftrak
    rngfnd1_type: Optional[float] = pydantic.Field(default=None)
    rngfnd1_min: Optional[float] = pydantic.Field(default=None)
    rngfnd1_max: Optional[float] = pydantic.Field(default=None)
    rngfnd1_min_cm: Optional[float] = pydantic.Field(default=None)
    rngfnd1_max_cm: Optional[float] = pydantic.Field(default=None)
    rngfnd1_orient: Optional[float] = pydantic.Field(default=None)
    surftrak_depth: Optional[float] = pydantic.Field(default=None)
    psc_jerk_z: Optional[float] = pydantic.Field(default=None)
    pilot_accel_z: Optional[float] = pydantic.Field(default=None)
    rngfnd_sq_min: Optional[float] = pydantic.Field(default=None)

    # Button assignments
    btn_surftrak: Optional[str] = pydantic.Field(default=None)

    # Future:
    # firmware version
    # script installed


class FixitModel(pydantic.BaseModel):
    fix: str = pydantic.Field(default='')


class SurftrakStatus:
    def __init__(self, mav: mav_client.MavClient):
        self._status = StatusModel()
        self._mav = mav
        self._mav.set_msg_callback(self.msg_callback)
        self._mav.set_msg_frequency(apm2.MAVLINK_MSG_ID_RANGEFINDER)
        self._mav.set_msg_frequency(apm2.MAVLINK_MSG_ID_GLOBAL_POSITION_INT)
        self._t_global_position_int: Optional[float] = None
        self._t_rangefinder: Optional[float] = None
        self._sensor_samples: dict[tuple[int, int], collections.deque[tuple[float, int]]] = {}
        self._discovered_sensors: list[tuple[int, int]] = []
        self._last_sensor_discovery: Optional[float] = None

    def msg_callback(self, msg: any):
        sys_id = msg['header']['system_id']
        comp_id = msg['header']['component_id']
        msg_body = msg['message']
        msg_name = msg_body['type']

        if sys_id == 1 and comp_id == 1:
            if msg_name == 'RANGEFINDER':
                self._status.rangefinder_m = msg_body['distance']
                self._t_rangefinder = time.time()
            elif msg_name == 'GLOBAL_POSITION_INT':
                self._status.relative_alt_m = msg_body['relative_alt'] * 0.001
                self._t_global_position_int = time.time()

    def scan_buttons(self):
        """
        Look at all 64 (!) BTN params and look for one tied to joystick function 13 (surftrak)
        """
        if self._status.btn_surftrak is not None:
            param_value = self._mav.get_param(self._status.btn_surftrak)
            if param_value == 13:
                # No change
                return
            else:
                # No longer assigned, scan for a new assignment
                self._status.btn_surftrak = None

        for i in range(32):
            param_id = f'BTN{i}_FUNCTION'
            param_value = self._mav.get_param(param_id)
            if param_value == 13:
                self._status.btn_surftrak = param_id
                return

            param_id = f'BTN{i}_SFUNCTION'
            param_value = self._mav.get_param(param_id)
            if param_value == 13:
                self._status.btn_surftrak = param_id
                return

    def _measure_sensor_rate(self, key: tuple[int, int], msg: dict) -> Optional[float]:
        """
        Measure incoming DISTANCE_SENSOR rate (Hz) over a sliding window of RATE_WINDOW seconds
        using mavlink2rest status.time (last_update, counter) samples.
        """
        time_info = msg.get('status', {}).get('time', {})
        last_update_str = time_info.get('last_update')
        counter = time_info.get('counter')
        if last_update_str is None or counter is None:
            return None

        t = mav_client.m2r_datetime_to_epoch(last_update_str)
        samples = self._sensor_samples.setdefault(key, collections.deque())

        if samples:
            prev_t, prev_c = samples[-1]
            if counter < prev_c or t < prev_t or (t - prev_t) > RATE_WINDOW:
                samples.clear()
                samples.append((t, counter))
            elif counter > prev_c and t > prev_t:
                samples.append((t, counter))
        else:
            samples.append((t, counter))

        while len(samples) > 2 and (samples[-1][0] - samples[1][0]) >= RATE_WINDOW:
            samples.popleft()

        if len(samples) < 2:
            return None

        dt = samples[-1][0] - samples[0][0]
        dc = samples[-1][1] - samples[0][1]
        if dt <= 0 or dc <= 0:
            return None

        return round(dc / dt, 2)

    def _discover_sensors(self):
        """
        Periodically query mavlink2rest /mavlink/vehicles to discover (sys_id, comp_id)
        pairs that send DISTANCE_SENSOR messages.
        """
        now = time.time()
        if (
            self._last_sensor_discovery is None
            or now - self._last_sensor_discovery >= SENSOR_DISCOVERY_INTERVAL
        ):
            discovered = self._mav.discover_msg_sources('DISTANCE_SENSOR')
            self._last_sensor_discovery = now
            if discovered is not None:
                self._discovered_sensors = discovered
                discovered_set = set(discovered)
                for key in list(self._sensor_samples.keys()):
                    if key not in discovered_set:
                        del self._sensor_samples[key]

    def get_distance_sensor_msg(self, sys_id: int, comp_id: int) -> Optional[SensorModel]:
        """
        Look for a down-facing DISTANCE_SENSOR msg from (sys_id, comp_id)
        """
        key = (sys_id, comp_id)
        msg = self._mav.get_msg('DISTANCE_SENSOR', sys_id, comp_id, MSG_TIMEOUT)
        if msg is not None and msg['message']['orientation']['type'] == 'MAV_SENSOR_ROTATION_PITCH_270':
            rate = self._measure_sensor_rate(key, msg)
            return SensorModel(
                sys_id=sys_id,
                comp_id=comp_id,
                name=KNOWN_SENSORS.get(key, 'MAVLink rangefinder'),
                is_autopilot=(key == (1, 1)),
                distance=msg['message']['current_distance'],
                sq=msg['message']['signal_quality'],
                rate=rate,
            )
        else:
            self._sensor_samples.pop(key, None)
            return None

    def get_status(self) -> dict[str, any]:
        # Manage timeouts for websocket messages
        self._status.prb_global_position_int_timeout = (
                self._t_global_position_int is None or
                time.time() - self._t_global_position_int > MSG_TIMEOUT)
        self._status.prb_rangefinder_timeout = (
                self._t_rangefinder is None or
                time.time() - self._t_rangefinder > MSG_TIMEOUT)

        self._status.mav_state = self._mav.state()

        if self._status.mav_state == mav_client.MavClient.State.up:
            # Get named floats and parameters
            self._status.rf_target_m = self._mav.get_named_float('RFTarget')
            self._status.rngfnd1_type = self._mav.get_param('RNGFND1_TYPE')
            self._status.surftrak_depth = self._mav.get_param('SURFTRAK_DEPTH')
            self._status.rngfnd_sq_min = self._mav.get_param('RNGFND_SQ_MIN')

            # Get BTN* params and look for surftrak-related assignments
            self.scan_buttons()

            # DISTANCE_SENSOR messages sent via mavlink2rest _may_ not appear on the socket
            # https://github.com/mavlink/mavlink2rest/issues/93
            self._discover_sensors()
            sensors: list[SensorModel] = []
            for sys_id, comp_id in self._discovered_sensors:
                sensor = self.get_distance_sensor_msg(sys_id, comp_id)
                if sensor is not None:
                    sensors.append(sensor)
            sensors.sort(key=lambda s: (s.is_autopilot, s.sys_id, s.comp_id))
            self._status.sensors = sensors

            # Sense ArduSub version: 4.5 uses RNGFND1_MIN_CM, 4.7 uses RNGFND1_MIN
            v45_min = self._mav.get_param('RNGFND1_MIN_CM')
            v47_min = self._mav.get_param('RNGFND1_MIN')

            if v45_min is not None:
                self._status.vehicle_version = '4.5'
                self._status.rngfnd1_min_cm = v45_min
                self._status.rngfnd1_max_cm = self._mav.get_param('RNGFND1_MAX_CM')
                self._status.rngfnd1_min = self._status.rngfnd1_min_cm
                self._status.rngfnd1_max = self._status.rngfnd1_max_cm

                psc_jerk = self._mav.get_param('PSC_JERK_Z')
                self._status.psc_jerk_z = round(psc_jerk, 3) if psc_jerk is not None else None
                pilot_acc = self._mav.get_param('PILOT_ACCEL_Z')
                self._status.pilot_accel_z = round(pilot_acc, 3) if pilot_acc is not None else None
            elif v47_min is not None:
                self._status.vehicle_version = '4.7'
                self._status.rngfnd1_min = round(v47_min, 3)
                max_val = self._mav.get_param('RNGFND1_MAX')
                self._status.rngfnd1_max = round(max_val, 3) if max_val is not None else None
                self._status.rngfnd1_min_cm = None
                self._status.rngfnd1_max_cm = None

                # In 4.7, PSC_JERK_Z is renamed to PSC_D_JERK
                psc_jerk = self._mav.get_param('PSC_D_JERK')
                if psc_jerk is None:
                    psc_jerk = self._mav.get_param('PSC_JERK_Z')
                self._status.psc_jerk_z = round(psc_jerk, 3) if psc_jerk is not None else None

                # In 4.7, PILOT_ACCEL_Z is renamed to PILOT_ACC_Z
                pilot_acc = self._mav.get_param('PILOT_ACC_Z')
                if pilot_acc is None:
                    pilot_acc = self._mav.get_param('PILOT_ACCEL_Z')
                self._status.pilot_accel_z = round(pilot_acc, 3) if pilot_acc is not None else None
            else:
                self._status.vehicle_version = None
                self._status.rngfnd1_min = None
                self._status.rngfnd1_max = None
                self._status.rngfnd1_min_cm = None
                self._status.rngfnd1_max_cm = None

                psc_jerk = self._mav.get_param('PSC_JERK_Z') or self._mav.get_param('PSC_D_JERK')
                self._status.psc_jerk_z = round(psc_jerk, 3) if psc_jerk is not None else None
                pilot_acc = self._mav.get_param('PILOT_ACCEL_Z') or self._mav.get_param('PILOT_ACC_Z')
                self._status.pilot_accel_z = round(pilot_acc, 3) if pilot_acc is not None else None

            if self._status.rngfnd1_type is not None and self._status.rngfnd1_type != 0:
                self._status.rngfnd1_orient = self._mav.get_param('RNGFND1_ORIENT')
            else:
                self._status.relative_alt_m = None
                self._status.rangefinder_m = None
        else:
            self._sensor_samples.clear()
            self._discovered_sensors = []
            self._last_sensor_discovery = None
            self._status.sensors = []
            self._status.vehicle_version = None
            self._status.rngfnd1_min = None
            self._status.rngfnd1_max = None
            self._status.rngfnd1_min_cm = None
            self._status.rngfnd1_max_cm = None
            self._status.psc_jerk_z = None
            self._status.pilot_accel_z = None

        return self._status.model_dump()

    def post_fixit(self, fixit: FixitModel):
        if fixit.fix == 'prb_bad_type':
            logger.info(f'fix {fixit.fix} by setting RNGFND1_TYPE to 10')
            self._mav.set_param('RNGFND1_TYPE', 10)
            self._status.reboot_required = True
        elif fixit.fix == 'prb_bad_orient':
            logger.info(f'fix {fixit.fix} by setting RNGFND1_ORIENT to 25')
            self._mav.set_param('RNGFND1_ORIENT', 25)
        elif fixit.fix == 'prb_bad_max':
            if self._status.vehicle_version == '4.7':
                logger.info(f'fix {fixit.fix} by setting RNGFND1_MAX to 50.0')
                self._mav.set_param('RNGFND1_MAX', 50.0)
            else:
                logger.info(f'fix {fixit.fix} by setting RNGFND1_MAX_CM to 5000')
                self._mav.set_param('RNGFND1_MAX_CM', 5000)
        elif fixit.fix == 'prb_bad_kpv':
            if self._status.vehicle_version == '4.7':
                logger.info(f'fix {fixit.fix} by setting PSC_D_JERK to 8 and PILOT_ACC_Z to 500')
                self._mav.set_param('PSC_D_JERK', 8)
                if self._mav.get_param('PILOT_ACC_Z') is not None:
                    self._mav.set_param('PILOT_ACC_Z', 500)
                else:
                    self._mav.set_param('PILOT_ACCEL_Z', 500)
            else:
                logger.info(f'fix {fixit.fix} by setting PSC_JERK_Z to 8 and PILOT_ACCEL_Z to 500')
                self._mav.set_param('PSC_JERK_Z', 8)
                self._mav.set_param('PILOT_ACCEL_Z', 500)
        elif fixit.fix == 'prb_no_btn':
            logger.info(f'fix {fixit.fix} by setting BTN0_FUNCTION to 13')
            self._mav.set_param('BTN0_FUNCTION', 13)
        elif fixit.fix == 'reboot':
            if self._mav.reboot():
                self._status.reboot_required = False
        else:
            logger.error(f'unrecognized fix {fixit}')
