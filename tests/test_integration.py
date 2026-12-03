import time
import requests
import pytest

APP_URL = "http://localhost:8080"
M2R_URL = "http://localhost:8088/v1"


@pytest.fixture(scope="session", autouse=True)
def ensure_stack_running():
    """Verify that Surftrak Fixit and mavlink2rest are running."""
    max_wait = 15
    start = time.time()
    while time.time() - start < max_wait:
        try:
            r_m2r = requests.get(f"{M2R_URL}/helper/mavlink?name=HEARTBEAT", timeout=1)
            r_app = requests.get(f"{APP_URL}/status", timeout=1)
            if r_m2r.status_code == 200 and r_app.status_code == 200:
                break
        except Exception:
            pass
        time.sleep(0.5)
    else:
        pytest.fail("Dev stack is not running. Please start it with `./dev.py start` before running tests.")


def test_web_ui_and_static_files():
    """Verify that root page and static assets are served properly."""
    r_index = requests.get(f"{APP_URL}/")
    assert r_index.status_code == 200
    assert "Surftrak status" in r_index.text
    assert 'id="sensors"' in r_index.text

    r_css = requests.get(f"{APP_URL}/css/index.css")
    assert r_css.status_code == 200
    assert "status-error" in r_css.text

    r_js = requests.get(f"{APP_URL}/js/index.js")
    assert r_js.status_code == 200
    assert "getStatus" in r_js.text
    assert "Rate (Hz)" in r_js.text
    assert "is_autopilot" in r_js.text


def test_status_endpoint():
    """Verify /status returns ArduSub connection state and parameters."""
    # Allow parameters to synchronize
    for _ in range(10):
        r = requests.get(f"{APP_URL}/status")
        assert r.status_code == 200
        data = r.json()
        if data.get("mav_state") == 1:
            break
        time.sleep(0.5)

    assert data.get("mav_state") == 1, f"Expected mav_state == 1 (Up), got {data.get('mav_state')}"
    assert "surftrak_depth" in data
    assert "psc_jerk_z" in data
    assert "pilot_accel_z" in data
    assert "rngfnd_sq_min" in data


def _post_distance_sensor(
    sys_id: int,
    comp_id: int,
    current_distance: int,
    signal_quality: int,
    time_boot_ms: int = 1000,
    mavtype: str = "MAV_DISTANCE_SENSOR_ULTRASOUND",
):
    r_tpl = requests.get(f"{M2R_URL}/helper/mavlink?name=DISTANCE_SENSOR")
    assert r_tpl.status_code == 200
    msg = r_tpl.json()

    msg["header"]["system_id"] = sys_id
    msg["header"]["component_id"] = comp_id
    msg["message"]["min_distance"] = 22
    msg["message"]["max_distance"] = 4444
    msg["message"]["current_distance"] = current_distance
    msg["message"]["mavtype"] = {"type": mavtype}
    msg["message"]["orientation"] = {"type": "MAV_SENSOR_ROTATION_PITCH_270"}
    msg["message"]["signal_quality"] = signal_quality
    msg["message"]["time_boot_ms"] = time_boot_ms

    r_post = requests.post(f"{M2R_URL}/mavlink", json=msg)
    assert r_post.status_code == 200


def _wait_for_sensors(expected_specs: list[tuple[int, int, int, int]], timeout_s: float = 6.5) -> dict[tuple[int, int], dict]:
    """
    Keep posting DISTANCE_SENSOR messages for expected_specs = [(sys_id, comp_id, dist, sq), ...]
    until all appear in GET /status['sensors'] (up to SENSOR_DISCOVERY_INTERVAL + margin).
    """
    deadline = time.time() + timeout_s
    step = 0
    while time.time() < deadline:
        for sys_id, comp_id, dist, sq in expected_specs:
            _post_distance_sensor(sys_id, comp_id, dist, sq, time_boot_ms=1000 + step * 250)

        r_status = requests.get(f"{APP_URL}/status")
        assert r_status.status_code == 200
        status_data = r_status.json()
        by_key = {(s["sys_id"], s["comp_id"]): s for s in status_data.get("sensors", [])}
        if all((sys_id, comp_id) in by_key for sys_id, comp_id, _, _ in expected_specs):
            return by_key

        step += 1
        time.sleep(0.25)

    pytest.fail(f"Timed out waiting for sensors {[s[:2] for s in expected_specs]} to be discovered")


def test_fake_ping_rangefinder():
    """Verify that fake Ping sonar DISTANCE_SENSOR messages are detected."""
    by_key = _wait_for_sensors([(1, 194, 520, 95)])
    sensor = by_key[(1, 194)]
    assert sensor["name"] == "Ping rangefinder"
    assert sensor["distance"] == 520
    assert sensor["sq"] == 95


def test_fake_wl_dvl_rangefinder():
    """Verify that fake Water Linked DVL DISTANCE_SENSOR messages are detected."""
    by_key = _wait_for_sensors([(255, 0, 650, 90)])
    sensor = by_key[(255, 0)]
    assert sensor["name"] == "Water Linked DVL"
    assert sensor["distance"] == 650
    assert sensor["sq"] == 90


def test_fast_ping_and_unknown_sensor():
    """Verify that fast_ping (244, 25), arbitrary (sys_id, comp_id), and ArduSub (1, 1) are discovered."""
    by_key = _wait_for_sensors([(244, 25, 410, 98), (42, 99, 777, 80), (1, 1, 500, 100)])

    fast_ping = by_key[(244, 25)]
    assert fast_ping["name"] == "Ping (fast_ping)"
    assert fast_ping["is_autopilot"] is False
    assert fast_ping["distance"] == 410
    assert fast_ping["sq"] == 98

    unknown = by_key[(42, 99)]
    assert unknown["name"] == "MAVLink rangefinder"
    assert unknown["is_autopilot"] is False
    assert unknown["distance"] == 777
    assert unknown["sq"] == 80

    ardusub = by_key[(1, 1)]
    assert ardusub["name"] == "ArduSub"
    assert ardusub["is_autopilot"] is True

    r_status = requests.get(f"{APP_URL}/status")
    assert r_status.status_code == 200
    ordered_keys = [(s["sys_id"], s["comp_id"]) for s in r_status.json().get("sensors", [])]
    assert ordered_keys.index((244, 25)) < ordered_keys.index((1, 1))
    assert ordered_keys.index((42, 99)) < ordered_keys.index((1, 1))


def test_fixit_bad_orient():
    """Test fixing RNGFND1_ORIENT."""
    r = requests.post(f"{APP_URL}/fixit", json={"fix": "prb_bad_orient"})
    assert r.status_code == 200

    # Wait for param to update
    time.sleep(0.5)
    r_status = requests.get(f"{APP_URL}/status")
    assert r_status.status_code == 200
    data = r_status.json()
    assert data.get("rngfnd1_orient") == 25


def test_fixit_bad_max():
    """Test fixing RNGFND1_MAX_CM / RNGFND1_MAX."""
    r = requests.post(f"{APP_URL}/fixit", json={"fix": "prb_bad_max"})
    assert r.status_code == 200

    time.sleep(0.5)
    r_status = requests.get(f"{APP_URL}/status")
    assert r_status.status_code == 200
    data = r_status.json()
    if data.get("vehicle_version") == "4.7":
        assert data.get("rngfnd1_max") == 50.0
    else:
        assert data.get("rngfnd1_max_cm") == 5000 or data.get("rngfnd1_max") == 5000


def test_fixit_bad_kpv():
    """Test fixing PSC_JERK_Z and PILOT_ACCEL_Z."""
    r = requests.post(f"{APP_URL}/fixit", json={"fix": "prb_bad_kpv"})
    assert r.status_code == 200

    time.sleep(0.5)
    r_status = requests.get(f"{APP_URL}/status")
    assert r_status.status_code == 200
    data = r_status.json()
    assert data.get("psc_jerk_z") == 8
    assert data.get("pilot_accel_z") == 500


def test_fixit_no_btn():
    """Test fixing BTN0_FUNCTION for Surftrak."""
    r = requests.post(f"{APP_URL}/fixit", json={"fix": "prb_no_btn"})
    assert r.status_code == 200

    time.sleep(0.5)
    r_status = requests.get(f"{APP_URL}/status")
    assert r_status.status_code == 200
    data = r_status.json()
    assert data.get("btn_surftrak") == "BTN0_FUNCTION"


def test_distance_sensor_rate():
    """Verify that DISTANCE_SENSOR incoming rate is measured over the sliding window."""
    r_tpl = requests.get(f"{M2R_URL}/helper/mavlink?name=DISTANCE_SENSOR")
    assert r_tpl.status_code == 200
    msg = r_tpl.json()

    msg["header"]["system_id"] = 1
    msg["header"]["component_id"] = 194
    msg["message"]["min_distance"] = 22
    msg["message"]["max_distance"] = 4444
    msg["message"]["current_distance"] = 520
    msg["message"]["mavtype"] = {"type": "MAV_DISTANCE_SENSOR_ULTRASOUND"}
    msg["message"]["orientation"] = {"type": "MAV_SENSOR_ROTATION_PITCH_270"}
    msg["message"]["signal_quality"] = 95

    for i in range(22):
        msg["message"]["time_boot_ms"] = 2000 + i * 100
        r_post = requests.post(f"{M2R_URL}/mavlink", json=msg)
        assert r_post.status_code == 200
        if (i + 1) % 5 == 0:
            r_status = requests.get(f"{APP_URL}/status")
            assert r_status.status_code == 200
        time.sleep(0.1)

    r_status = requests.get(f"{APP_URL}/status")
    assert r_status.status_code == 200
    status_data = r_status.json()

    by_key = {(s["sys_id"], s["comp_id"]): s for s in status_data.get("sensors", [])}
    assert (1, 194) in by_key
    assert by_key[(1, 194)].get("rate") is not None
    assert 5.0 <= by_key[(1, 194)]["rate"] <= 15.0
