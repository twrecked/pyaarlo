from unittest.mock import MagicMock, AsyncMock
import pytest
import asyncio
from tests.devices import *
from pyaarlo import (
    ArloBackEnd,
    ArloTaskManager,
    ArloBaseStation,
    ArloCfg,
    ArloCore,
    ArloDoorBell,
    ArloLogger,
    ArloObjects,
    ArloStorage,
    PyArlo,
)
from pyaarlo.camera import ArloCamera
from pyaarlo.types import ArloTypes

@pytest.fixture
def core_factory():
    """Returns a factory function to create a core object within an active loop."""
    def _create():
        log = ArloLogger(False)
        cfg = ArloCfg(log, username="testing123")
        core_obj = ArloCore()
        core_obj.log = log
        core_obj.cfg = cfg
        core_obj.tasks = ArloTaskManager(log)
        core_obj.st = ArloStorage(cfg, log)
        core_obj.be = ArloBackEnd(cfg, log, core_obj.tasks)
        return core_obj
    return _create

@pytest.fixture
def objs():
    return ArloObjects()

@pytest.mark.asyncio
async def test_doorbell_01(core_factory, objs):
    core = core_factory()
    # Build minimal globals.
    objs.base_stations = [ArloBaseStation("Test Door Bell", core, objs, DOOR_BELL_01)]

    # Create and test device.
    db = ArloDoorBell("Door Bell 01", core, objs, DOOR_BELL_01)

    assert db.name == "Door Bell 01"
    assert db.device_id == "DOOR-BELL-01-ID"
    assert db.device_type == "doorbell"
    assert db.entity_id == "door_bell_01"
    assert db.unique_id == "DOOR-BELL-01-UNIQUE-ID"

    assert db.resource_id == "doorbells/DOOR-BELL-01-ID"
    assert db.resource_type == "doorbells"
    assert db.serial_number == "DOOR-BELL-01-ID"
    assert db.model_id == "AVD2001A"
    assert db.hw_version == "AVD2001Aer1.4"
    assert db.timezone == "America/Bogota"
    assert db.user_id == "USER-ID"
    assert db.user_role == "ADMIN"
    assert db.xcloud_id == "DOOR-BELL-01-XCLOUD-ID"
    assert db.is_own_parent is True
    assert db.is_unavailable is False
    assert db.battery_level == 51
    assert db.battery_tech == "Rechargeable"
    assert db.has_batteries is True
    assert db.charger_type == "None"
    assert db.has_charger is False
    assert db.is_charging is False
    assert db.is_charger_only is False
    assert db.is_corded is False
    assert db.using_wifi is True
    assert db.signal_strength == 3

    assert db.too_cold is False
    assert db.state == "idle"

    assert db.is_video_doorbell is True
    assert db.is_silenced is False
    assert db.calls_are_silenced is True
    assert db.chimes_are_silenced is True
    assert db.siren_state == 'off'

    # Clear out globals.
    objs.base_stations = []

@pytest.mark.asyncio
async def test_doorbell_02(core_factory, objs):
    core = core_factory()
    # Build minimal globals.
    objs.base_stations = [ArloBaseStation("Rear Base Station", core, objs, BASE_STATION_02)]

    # Create and test device.
    db = ArloDoorBell("Door Bell 02", core, objs, DOOR_BELL_02)
    db.update_resources(DOOR_BELL_02_UPDATES)

    assert db.name == "Door Bell 02"
    assert db.device_id == "DOOR-BELL-02-ID"
    assert db.device_type == "doorbell"
    assert db.entity_id == "door_bell_02"
    assert db.unique_id == "DOOR-BELL-02-UNIQUE-ID"

    assert db.resource_id == "doorbells/DOOR-BELL-02-ID"
    assert db.resource_type == "doorbells"
    assert db.serial_number == "DOOR-BELL-02-ID"
    assert db.model_id == "AAD1001"
    assert db.hw_version is None
    assert db.timezone is None
    assert db.user_id == "USER-ID"
    assert db.user_role == "ADMIN"
    assert db.xcloud_id == "BASE-STATION-02-XCLOUD-ID"
    assert db.is_own_parent is False
    assert db.is_unavailable is False
    assert db.battery_level == 50
    assert db.battery_tech == "None"
    assert db.has_batteries is False
    assert db.charger_type == "None"
    assert db.has_charger is False
    assert db.is_charging is False
    assert db.is_charger_only is False
    assert db.is_corded is True
    assert db.using_wifi is False
    assert db.signal_strength == 3

    assert db.too_cold is False
    assert db.state == "idle"

    assert db.is_video_doorbell is False
    assert db.is_silenced is False
    assert db.calls_are_silenced is False
    assert db.chimes_are_silenced is False
    assert db.siren_state == 'off'

    # Clear out globals.
    objs.base_stations = []

@pytest.mark.asyncio
async def test_wired_floodlight_flw2001(core_factory, objs):
    core = core_factory()
    camera_device = {
        "deviceId": "FLOODLIGHT-01-ID",
        "deviceName": "Driveway Floodlight",
        "deviceType": "camera",
        "modelId": "FLW2001",
        "parentId": "FLOODLIGHT-01-ID",
        "uniqueId": "FLOODLIGHT-01-UID",
        "state": "provisioned",
        "properties": {
            "activityState": "idle",
            "batteryLevel": 100,
            "signalStrength": 4,
        },
    }
    cam = ArloCamera("Driveway Floodlight", core, objs, camera_device)
    assert cam.model_id == "FLW2001"
    assert ArloTypes.can_be_own_base_station("FLW2001") is True
    assert cam.has_capability("floodlight") is True
    assert cam.has_capability("sirenState") is True
    assert cam.siren_state == "off"

@pytest.mark.asyncio
async def test_extra_device_states_filtering(core_factory, objs):
    devices = [
        {"deviceId": "CAM-01", "deviceName": "Active Cam", "deviceType": "camera", "modelId": "VMC4040", "state": "provisioned"},
        {"deviceId": "CAM-02", "deviceName": "Deactivated Cam", "deviceType": "camera", "modelId": "VMC4040", "state": "deactivated"},
    ]

    # 1. Without extra_device_states: CAM-02 is skipped
    pyarlo_default = PyArlo.__new__(PyArlo)
    pyarlo_default._core = core_factory()
    pyarlo_default._devices = devices
    pyarlo_default._objs = ArloObjects()
    pyarlo_default.info = lambda *args: None
    pyarlo_default._build_objects()
    assert len(pyarlo_default._objs.cameras) == 1
    assert pyarlo_default._objs.cameras[0].name == "Active Cam"

    # 2. With extra_device_states=["deactivated"]: CAM-02 is accepted
    pyarlo_extra = PyArlo.__new__(PyArlo)
    pyarlo_extra._core = core_factory()
    pyarlo_extra._core.cfg = ArloCfg(pyarlo_extra._core.log, extra_device_states=["deactivated"])
    pyarlo_extra._devices = devices
    pyarlo_extra._objs = ArloObjects()
    pyarlo_extra.info = lambda *args: None
    pyarlo_extra._build_objects()
    assert len(pyarlo_extra._objs.cameras) == 2


@pytest.mark.asyncio
async def test_camera_and_device_normalized_setters_and_properties(core_factory, objs):
    from unittest.mock import AsyncMock
    from pyaarlo.light import ArloLight

    core = core_factory()
    core.be.notify = AsyncMock(return_value=True)

    camera_device = {
        "deviceId": "CAM-NORM-01",
        "deviceName": "Normalized Cam",
        "deviceType": "camera",
        "modelId": "FLW2001",
        "parentId": "CAM-NORM-01",
        "uniqueId": "CAM-NORM-UID",
        "state": "provisioned",
        "properties": {
            "privacyActive": False,
            "sirenState": "off",
            "speaker": {"volume": 75, "mute": False},
            "spotlight": {"enabled": True, "intensity": 80},
            "floodlight": {"on": True, "brightness1": 50},
            "nightLight": {"enabled": True, "brightness": 120},
        },
    }
    cam = ArloCamera("Normalized Cam", core, objs, camera_device)
    cam._event_handler("cameras/" + cam.device_id, {"properties": camera_device["properties"]})
    objs.cameras = [cam]
    objs.base_stations = [cam]

    # Power/privacy
    assert cam.is_on is True
    await cam.set_is_on(False)
    assert core.be.notify.called

    # Siren state
    assert cam.siren_state == "off"
    await cam.set_siren_state("on")
    assert core.be.notify.called
    await cam.set_siren_state("off")

    # Volume
    assert cam.volume == 75
    await cam.set_volume(volume=90)
    assert core.be.notify.called

    # Spotlight
    assert cam.spotlight_state == "on"
    assert cam.spotlight_is_on is True
    assert cam.spotlight_brightness == int(80 / 100 * 255)
    await cam.spotlight_off()
    await cam.spotlight_on()
    await cam.set_spotlight(False)
    await cam.set_spotlight_brightness(128)

    # Floodlight
    assert cam.floodlight_is_on is True
    assert cam.floodlight_brightness == int(50 / 100 * 255)
    await cam.floodlight_off()
    await cam.floodlight_on()
    await cam.set_floodlight(False)
    await cam.set_floodlight_brightness(200)

    # Nightlight
    assert cam.nightlight_is_on is True
    assert cam.nightlight_brightness == 120
    await cam.nightlight_off()
    await cam.nightlight_on()

    # Doorbell
    db = ArloDoorBell("Test DB", core, objs, DOOR_BELL_01)
    db._silence = AsyncMock(return_value=True)
    assert db.is_silenced is False
    await db.set_is_silenced(True)
    assert db._silence.called
    await db.set_siren_state("on")
    assert core.be.notify.called

    # Base Station
    base = ArloBaseStation("Test Base", core, objs, BASE_STATION_02)
    assert base.siren_state == "off"
    await base.set_siren_state("on")
    assert core.be.notify.called

    # Light
    light_device = {
        "deviceId": "LIGHT-01",
        "deviceName": "Test Light",
        "deviceType": "lights",
        "modelId": "AL1101",
        "parentId": "LIGHT-01",
        "uniqueId": "LIGHT-UID",
        "state": "provisioned",
        "properties": {"lampState": "on", "brightness": 180},
    }
    light = ArloLight("Test Light", core, objs, light_device)
    assert light.is_on is True
    await light.set_is_on(False)
    assert core.be.notify.called


@pytest.mark.asyncio
async def test_camera_recent_activity_truthiness_and_deduplication(core_factory, objs):
    from unittest.mock import MagicMock

    core = core_factory()
    camera_device = {
        "deviceId": "CAM-RECENT-01",
        "deviceName": "Recent Cam",
        "deviceType": "camera",
        "modelId": "VMC4040",
        "parentId": "CAM-RECENT-01",
        "uniqueId": "CAM-RECENT-UID",
        "state": "provisioned",
        "properties": {"activityState": "idle"},
    }
    cam = ArloCamera("Recent Cam", core, objs, camera_device)
    callback = MagicMock()
    cam.add_attr_callback("recentActivity", callback)

    # 1. False motionDetected/audioDetected status broadcast should NOT trip recent activity
    cam._event_handler("cameras/" + cam.device_id, {
        "properties": {
            "motionDetected": False,
            "audioDetected": False,
        }
    })
    assert cam.was_recently_active is False
    assert callback.call_count == 0

    # 2. True motionDetected trips recent activity ON exactly once
    cam._event_handler("cameras/" + cam.device_id, {
        "properties": {
            "motionDetected": True,
            "audioDetected": False,
        }
    })
    assert cam.was_recently_active is True
    assert callback.call_count == 1
    callback.assert_called_with(cam, "recentActivity", True)

    # 3. Subsequent triggers while already active must NOT fire duplicate callbacks
    cam._event_handler("cameras/" + cam.device_id, {
        "properties": {
            "motionDetected": True,
            "audioDetected": True,
        }
    })
    assert cam.was_recently_active is True
    assert callback.call_count == 1

    # 4. Clear recent trips recent activity OFF exactly once
    cam._clear_recent()
    assert cam.was_recently_active is False
    assert callback.call_count == 2
    callback.assert_called_with(cam, "recentActivity", False)

    # Calling clear again when already off should not fire again
    cam._clear_recent()
    assert callback.call_count == 2


@pytest.mark.asyncio
async def test_v3_location_mode_propagation_and_force_flag(core_factory, objs):
    from unittest.mock import AsyncMock
    from pyaarlo.location import ArloLocation
    from pyaarlo.constant import MODE_KEY

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"
    core.be.put = AsyncMock(return_value={"revision": 2})

    loc_data = {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["BASE-V3-01"],
    }
    location = ArloLocation(core, objs, loc_data, user=True)
    location._save_and_do_callbacks(MODE_KEY, "armAway")

    base_data = {
        "deviceId": "BASE-V3-01",
        "deviceName": "Main Base",
        "deviceType": "basestation",
        "modelId": "VMB4000",
        "state": "provisioned",
    }
    base = ArloBaseStation("Main Base", core, objs, base_data)
    base._save_and_do_callbacks(MODE_KEY, "armAway")

    objs.locations = [location]
    objs.base_stations = [base]

    assert location.mode == "armAway"
    assert base.mode == "armAway"

    # 1. Location set_mode propagates mode to associated base station
    await location.set_mode("disarmed")
    assert core.be.put.called
    assert location.mode == "disarmed"
    assert base.mode == "disarmed"

    # 2. Simulate base desync (e.g. missed stream event during outage)
    base._save_and_do_callbacks(MODE_KEY, "armed_night")
    assert base.mode == "armed_night"
    assert location.mode == "disarmed"

    # 3. Base set_mode delegates with force=True, bypassing "no mode change needed"
    core.be.put.reset_mock()
    await base.set_mode("disarmed")
    assert core.be.put.called
    assert location.mode == "disarmed"
    assert base.mode == "disarmed"


@pytest.mark.asyncio
async def test_location_exception_sensors_contact_state(core_factory, objs):
    from pyaarlo.location import ArloLocation
    from pyaarlo.sensor import ArloSensor
    from pyaarlo.constant import CONTACT_STATE_KEY, AUTOMATION_EXCEPTION_SENSORS

    core = core_factory()

    loc_data = {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["HUB-SH1001-01"],
    }
    location = ArloLocation(core, objs, loc_data, user=True)

    sensor1_data = {
        "deviceId": "SENSOR-MS1001-01",
        "deviceName": "Deck Door",
        "deviceType": "sensors",
        "modelId": "MS1001",
        "parentId": "HUB-SH1001-01",
        "properties": {CONTACT_STATE_KEY: False},
    }
    sensor1 = ArloSensor("Deck Door", core, objs, sensor1_data)

    sensor2_data = {
        "deviceId": "SENSOR-MS1001-02",
        "deviceName": "Front Door",
        "deviceType": "sensors",
        "modelId": "MS1001",
        "parentId": "HUB-SH1001-01",
        "properties": {CONTACT_STATE_KEY: False},
    }
    sensor2 = ArloSensor("Front Door", core, objs, sensor2_data)

    objs.locations = [location]
    objs.sensors = [sensor1, sensor2]

    assert sensor1.is_open is False
    assert sensor2.is_open is False

    # Simulate Deck Door opening event
    event_open = {
        "resource": AUTOMATION_EXCEPTION_SENSORS,
        "properties": {
            "properties": {
                "exceptionSensors": {
                    "armAway": {"SENSOR-MS1001-01": "open"},
                    "armHome": {"SENSOR-MS1001-01": "open"},
                    "standby": {},
                }
            },
            "source": "HUB-SH1001-01",
        },
    }
    location._event_handler(AUTOMATION_EXCEPTION_SENSORS, event_open)

    assert sensor1.is_open is True
    assert sensor2.is_open is False

    # Simulate Deck Door closing event (exception list empty)
    event_closed = {
        "resource": AUTOMATION_EXCEPTION_SENSORS,
        "properties": {
            "properties": {
                "exceptionSensors": {
                    "armAway": {},
                    "armHome": {},
                    "standby": {},
                }
            },
            "source": "HUB-SH1001-01",
        },
    }
    location._event_handler(AUTOMATION_EXCEPTION_SENSORS, event_closed)

    assert sensor1.is_open is False
    assert sensor2.is_open is False


@pytest.mark.asyncio
async def test_sensor_handle_exception_sensors_direct(core_factory, objs):
    from pyaarlo.sensor import ArloSensor
    from pyaarlo.constant import CONTACT_STATE_KEY

    core = core_factory()
    sensor_data = {
        "deviceId": "SENSOR-DIRECT-01",
        "deviceName": "Direct Sensor",
        "deviceType": "sensors",
        "modelId": "MS1001",
        "parentId": "HUB-01",
        "properties": {CONTACT_STATE_KEY: False},
    }
    sensor = ArloSensor("Direct Sensor", core, objs, sensor_data)
    assert sensor.is_open is False

    # 1. Event with sensor open
    sensor.handle_exception_sensors({
        "properties": {
            "properties": {
                "exceptionSensors": {
                    "armAway": {"SENSOR-DIRECT-01": "open"},
                }
            }
        }
    })
    assert sensor.is_open is True

    # 2. Event with sensor closed
    sensor.handle_exception_sensors({
        "properties": {
            "properties": {
                "exceptionSensors": {
                    "armAway": {},
                }
            }
        }
    })
    assert sensor.is_open is False


@pytest.mark.asyncio
async def test_arlo_siren_operations():
    from pyaarlo.siren import ArloSiren

    core = MagicMock()
    core.be.notify = AsyncMock(return_value=True)
    db = {}
    core.st.get.side_effect = lambda k, d=None: db.get("/".join(k) if isinstance(k, list) else k, d)
    core.st.set.side_effect = lambda k, v, prefix="": db.__setitem__("/".join(k) if isinstance(k, list) else k, v)
    core.cfg.storage_dir = "/tmp"

    objs = ArloObjects()
    attrs = {
        "deviceId": "SIREN-01",
        "deviceName": "Driveway",
        "deviceType": "camera",
        "modelId": "VMC4041PA",
        "xCloudId": "XCLOUD-1",
    }
    siren = ArloSiren("Driveway Siren", core, objs, attrs, parent_name="Driveway")

    assert siren.name == "Driveway Siren"
    assert siren.parent_name == "Driveway"
    assert siren.resource_type == "siren"
    assert siren._siren_resource_id == "siren/SIREN-01"
    assert siren.is_on is False

    # Turn on
    await siren.turn_on(duration=60, volume=5)
    assert core.be.notify.called
    call_args = core.be.notify.call_args[1]
    assert call_args["device_id"] == "SIREN-01"
    assert call_args["body"]["properties"]["sirenState"] == "on"
    assert call_args["body"]["properties"]["duration"] == 60
    assert call_args["body"]["properties"]["volume"] == 5

    # State update
    siren._save_and_do_callbacks("sirenState", "on")
    assert siren.is_on is True

    # Turn off
    core.be.notify.reset_mock()
    await siren.turn_off()
    assert core.be.notify.called
    call_args = core.be.notify.call_args[1]
    assert call_args["body"]["properties"]["sirenState"] == "off"


def test_arlo_siren_lookups():
    from pyaarlo.siren import ArloSiren
    from pyaarlo import PyArlo

    core = MagicMock()
    objs = ArloObjects()

    attrs = {
        "deviceId": "SIREN-02",
        "deviceName": "Front",
        "deviceType": "camera",
        "modelId": "VMC4041PA",
    }
    siren = ArloSiren("Front Siren", core, objs, attrs, parent_name="Front")
    objs.sirens = [siren]

    arlo = MagicMock(spec=PyArlo)
    arlo._objs = objs
    arlo.sirens = objs.sirens
    arlo.lookup_siren_by_id = lambda id: next((s for s in objs.sirens if s.device_id == id), None)
    arlo.lookup_siren_by_name = lambda name: next(
        (s for s in objs.sirens if s.name.lower() == name.lower() or getattr(s, "parent_name", "").lower() == name.lower()),
        None
    )

    assert arlo.lookup_siren_by_id("SIREN-02") == siren
    assert arlo.lookup_siren_by_name("Front Siren") == siren
    assert arlo.lookup_siren_by_name("Front") == siren


def test_pyarlo_build_objects_factory():
    from pyaarlo import PyArlo
    from pyaarlo.objects import ArloObjects

    core = MagicMock()
    core.cfg.extra_device_states = []
    core.st.get.return_value = None

    arlo = MagicMock(spec=PyArlo)
    arlo._core = core
    arlo._objs = ArloObjects()
    arlo.info = MagicMock()
    arlo.all_devices = PyArlo.all_devices.fget(arlo)

    # Catalog of diverse devices
    arlo._devices = [
        # 1. Base Station with Siren
        {
            "deviceId": "BASE-01",
            "deviceName": "Main Base",
            "deviceType": "basestation",
            "modelId": "VMB4000",
            "state": "provisioned",
        },
        # Legacy phantom siren entry from Arlo for VMB4000 sharing same deviceId
        {
            "deviceId": "BASE-01",
            "deviceName": "Main Base Siren",
            "deviceType": "siren",
            "modelId": "VMB4000-siren",
            "state": "provisioned",
        },
        # 2. Standalone camera (own base station + camera + siren)
        {
            "deviceId": "CAM-01",
            "deviceName": "Driveway",
            "deviceType": "camera",
            "modelId": "VMC4041PA",
            "parentId": "CAM-01",
            "state": "provisioned",
        },
        # 3. Classic camera attached to base
        {
            "deviceId": "CAM-02",
            "deviceName": "Back Yard",
            "deviceType": "camera",
            "modelId": "VMC4030",
            "parentId": "BASE-01",
            "state": "provisioned",
        },
        # 4. Smart Light
        {
            "deviceId": "LIGHT-01",
            "deviceName": "Garden Light",
            "deviceType": "lights",
            "modelId": "AL1101",
            "parentId": "BASE-01",
            "state": "provisioned",
        },
        # 5. Sensor
        {
            "deviceId": "SENSOR-01",
            "deviceName": "Front Door Sensor",
            "deviceType": "sensors",
            "modelId": "sensor",
            "parentId": "BASE-01",
            "state": "provisioned",
        },
    ]

    # Run factory
    PyArlo._build_objects(arlo)

    # Verify base stations (BASE-01 and CAM-01, exactly once each)
    base_ids = [b.device_id for b in arlo._objs.base_stations]
    assert base_ids == ["BASE-01", "CAM-01"]

    # Verify cameras (CAM-01 and CAM-02)
    camera_ids = [c.device_id for c in arlo._objs.cameras]
    assert camera_ids == ["CAM-01", "CAM-02"]

    # Verify lights (CAM-01 with spotlight and LIGHT-01)
    light_ids = [l.device_id for l in arlo._objs.lights]
    assert set(light_ids) == {"CAM-01", "LIGHT-01"}
    cam_light = next(l for l in arlo._objs.lights if l.device_id == "CAM-01")
    assert cam_light.name == "Driveway Spotlight"
    assert cam_light.parent_name == "Driveway"

    # Verify sensors (SENSOR-01)
    sensor_ids = [s.device_id for s in arlo._objs.sensors]
    assert sensor_ids == ["SENSOR-01"]

    # Verify sirens (BASE-01 and CAM-01, deduplicated)
    siren_ids = [s.device_id for s in arlo._objs.sirens]
    assert siren_ids == ["BASE-01", "CAM-01"]


@pytest.mark.asyncio
async def test_arlo_light_spotlight_operations():
    from pyaarlo.light import ArloLight

    core = MagicMock()
    core.be.notify = AsyncMock(return_value=True)
    db = {}
    core.st.get.side_effect = lambda k, d=None: db.get("/".join(k) if isinstance(k, list) else k, d)
    core.st.set.side_effect = lambda k, v, prefix="": db.__setitem__("/".join(k) if isinstance(k, list) else k, v)
    core.cfg.storage_dir = "/tmp"

    objs = ArloObjects()
    attrs = {
        "deviceId": "CAM-SPOT-01",
        "deviceName": "Driveway",
        "deviceType": "camera",
        "modelId": "VMC4041PA",
        "parentId": "CAM-SPOT-01",
        "xCloudId": "XCLOUD-1",
        "properties": {
            "spotlight": {"enabled": False, "intensity": 80},
        },
    }
    light = ArloLight("Driveway Spotlight", core, objs, attrs, parent_name="Driveway", light_type="spotlight")

    assert light.name == "Driveway Spotlight"
    assert light.parent_name == "Driveway"
    assert light.resource_type == "cameras"
    assert light.resource_id == "cameras/CAM-SPOT-01"
    assert light.is_spotlight is True
    assert light.is_floodlight is False
    assert light.is_on is False

    # Turn on
    await light.turn_on(brightness=180)
    assert core.be.notify.called
    call_args = core.be.notify.call_args[1]
    assert call_args["device_id"] == "CAM-SPOT-01"
    assert call_args["body"]["resource"] == "cameras/CAM-SPOT-01"
    assert call_args["body"]["properties"]["spotlight"]["enabled"] is True
    assert call_args["body"]["properties"]["spotlight"]["intensity"] == int(180 / 255 * 100)

    # Event update
    light._event_handler("cameras/CAM-SPOT-01", {"properties": {"spotlight": {"enabled": True, "intensity": 90}}})
    assert light.is_on is True
    assert light.brightness == int(90 / 100 * 255)

    # Set brightness
    core.be.notify.reset_mock()
    await light.set_brightness(128)
    assert core.be.notify.called
    call_args = core.be.notify.call_args[1]
    assert call_args["body"]["properties"]["spotlight"]["intensity"] == int(128 / 255 * 100)

    # Turn off
    core.be.notify.reset_mock()
    await light.turn_off()
    assert core.be.notify.called
    call_args = core.be.notify.call_args[1]
    assert call_args["body"]["properties"]["spotlight"]["enabled"] is False


@pytest.mark.asyncio
async def test_arlo_light_floodlight_operations():
    from pyaarlo.light import ArloLight

    core = MagicMock()
    core.be.notify = AsyncMock(return_value=True)
    db = {}
    core.st.get.side_effect = lambda k, d=None: db.get("/".join(k) if isinstance(k, list) else k, d)
    core.st.set.side_effect = lambda k, v, prefix="": db.__setitem__("/".join(k) if isinstance(k, list) else k, v)
    core.cfg.storage_dir = "/tmp"

    objs = ArloObjects()
    attrs = {
        "deviceId": "CAM-FLOOD-01",
        "deviceName": "Backyard",
        "deviceType": "camera",
        "modelId": "FB1001",
        "parentId": "CAM-FLOOD-01",
        "xCloudId": "XCLOUD-2",
        "properties": {
            "floodlight": {"on": False, "brightness1": 50, "brightness2": 50},
        },
    }
    light = ArloLight("Backyard Floodlight", core, objs, attrs, parent_name="Backyard", light_type="floodlight")

    assert light.name == "Backyard Floodlight"
    assert light.parent_name == "Backyard"
    assert light.resource_type == "cameras"
    assert light.is_floodlight is True
    assert light.is_spotlight is False
    assert light.is_on is False

    # Turn on
    await light.turn_on(brightness=200)
    assert core.be.notify.called
    call_args = core.be.notify.call_args[1]
    assert call_args["device_id"] == "CAM-FLOOD-01"
    assert call_args["body"]["properties"]["floodlight"]["on"] is True
    assert call_args["body"]["properties"]["floodlight"]["brightness1"] == int(200 / 255 * 100)

    # Event update
    light._event_handler("cameras/CAM-FLOOD-01", {"properties": {"floodlight": {"on": True, "brightness1": 75}}})
    assert light.is_on is True
    assert light.brightness == int(75 / 100 * 255)

    # Turn off
    core.be.notify.reset_mock()
    await light.turn_off()
    assert core.be.notify.called
    call_args = core.be.notify.call_args[1]
    assert call_args["body"]["properties"]["floodlight"]["on"] is False


@pytest.mark.asyncio
async def test_arlo_camera_delegation_to_light():
    from pyaarlo.camera import ArloCamera
    from pyaarlo.light import ArloLight

    core = MagicMock()
    core.be.notify = AsyncMock(return_value=True)
    db = {}
    core.st.get.side_effect = lambda k, d=None: db.get("/".join(k) if isinstance(k, list) else k, d)
    core.st.set.side_effect = lambda k, v, prefix="": db.__setitem__("/".join(k) if isinstance(k, list) else k, v)
    core.cfg.storage_dir = "/tmp"

    objs = ArloObjects()
    cam_attrs = {
        "deviceId": "CAM-DEL-01",
        "deviceName": "Patio",
        "deviceType": "camera",
        "modelId": "VMC4041PA",
        "parentId": "CAM-DEL-01",
        "properties": {},
    }
    cam = ArloCamera("Patio", core, objs, cam_attrs)
    light = ArloLight("Patio Spotlight", core, objs, cam_attrs, parent_name="Patio", light_type="spotlight")
    objs.cameras = [cam]
    objs.lights = [light]

    light.turn_on = AsyncMock(return_value=True)
    light.turn_off = AsyncMock(return_value=True)
    light.set_brightness = AsyncMock(return_value=True)

    await cam.spotlight_on()
    light.turn_on.assert_awaited_once()

    await cam.spotlight_off()
    light.turn_off.assert_awaited_once()

    await cam.set_spotlight_brightness(200)
    light.set_brightness.assert_awaited_once_with(200)


@pytest.mark.asyncio
async def test_device_shared_and_access_rights(core_factory, objs):
    from pyaarlo.device import ArloDevice

    core = core_factory()

    # 1. Primary owner device (ownerId == userId)
    owner_attrs = {
        "deviceId": "DEV-OWNER-01",
        "deviceName": "Owner Camera",
        "deviceType": "camera",
        "userId": "USER-123",
        "userRole": "ADMIN",
        "owner": {"ownerId": "USER-123"},
    }
    dev_owner = ArloDevice("Owner Camera", core, objs, owner_attrs)
    assert dev_owner.owner_id == "USER-123"
    assert dev_owner.is_shared is False
    assert dev_owner.has_access_rights is True

    # 2. Shared device WITH Admin access rights (ownerId != userId, userRole == ADMIN)
    shared_admin_attrs = {
        "deviceId": "DEV-SHARED-01",
        "deviceName": "Shared Admin Camera",
        "deviceType": "camera",
        "userId": "USER-FRIEND-456",
        "userRole": "ADMIN",
        "owner": {"ownerId": "USER-OWNER-123"},
    }
    dev_shared_admin = ArloDevice("Shared Admin Camera", core, objs, shared_admin_attrs)
    assert dev_shared_admin.owner_id == "USER-OWNER-123"
    assert dev_shared_admin.is_shared is True
    assert dev_shared_admin.has_access_rights is True

    # 3. Shared device WITHOUT access rights (ownerId != userId, userRole != ADMIN)
    shared_guest_attrs = {
        "deviceId": "DEV-SHARED-02",
        "deviceName": "Shared Restricted Light",
        "deviceType": "lights",
        "userId": "USER-FRIEND-456",
        "userRole": "GUEST",
        "owner": {"ownerId": "USER-OWNER-123"},
    }
    dev_shared_guest = ArloDevice("Shared Restricted Light", core, objs, shared_guest_attrs)
    assert dev_shared_guest.owner_id == "USER-OWNER-123"
    assert dev_shared_guest.is_shared is True
    assert dev_shared_guest.has_access_rights is False


@pytest.mark.asyncio
async def test_refresh_devices_restricted_access_warning(core_factory, objs):
    from unittest.mock import AsyncMock, MagicMock
    from pyaarlo import PyArlo

    core = core_factory()
    core.be.devices = AsyncMock(return_value=[
        {
            "deviceId": "DEV-RESTRICTED-01",
            "deviceName": "Restricted Light",
            "deviceType": "lights",
            "userId": "USER-FRIEND-456",
            "userRole": "GUEST",
            "owner": {"ownerId": "USER-OWNER-123"},
        }
    ])
    core.log.warning = MagicMock()

    arlo = PyArlo.__new__(PyArlo)
    arlo._core = core
    arlo._objs = objs
    arlo._devices = []

    await arlo._refresh_devices()

    core.log.warning.assert_called()
    warn_msg = core.log.warning.call_args[0][0]
    assert "Restricted Light" in warn_msg
    assert "Allow Access Rights" in warn_msg


@pytest.mark.asyncio
async def test_v3_base_mode_targets_its_own_base(core_factory, objs):
    """Two bases in one location with same-named custom modes: a base's mode
    change must name that base, never the first base owning the mode name."""
    from unittest.mock import AsyncMock
    from pyaarlo.base_station import ArloBaseStation
    from pyaarlo.location import ArloLocation, CUSTOM_MODE_UUID_KEY
    from pyaarlo.constant import MODE_KEY

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"
    core.be.put = AsyncMock(return_value={"revision": 2})

    loc_data = {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["BASE-A", "BASE-B"],
    }
    location = ArloLocation(core, objs, loc_data, user=True)
    for dev, home_uuid in (("BASE-A", "uuid-a-home"), ("BASE-B", "uuid-b-home")):
        location._save([CUSTOM_MODE_UUID_KEY, dev, "disarmed"], "disarmed")
        location._save([CUSTOM_MODE_UUID_KEY, dev, "Home"], home_uuid)

    bases = []
    for dev in ("BASE-A", "BASE-B"):
        base = ArloBaseStation(dev, core, objs, {
            "deviceId": dev,
            "deviceName": dev,
            "deviceType": "basestation",
            "modelId": "VMB4540",
            "state": "provisioned",
        })
        base._save_and_do_callbacks(MODE_KEY, "armed")
        bases.append(base)
    base_a, base_b = bases
    objs.locations = [location]
    objs.base_stations = bases

    # Disarming the second base names the second base only.
    await base_b.set_mode("disarmed")
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "custom", "custom": {"BASE-B": "disarmed"}}
    assert base_a.mode == "armed"

    # Mode names match regardless of case ("home" from the alarm panel vs "Home").
    core.be.put.reset_mock()
    await base_b.set_mode("home")
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "custom", "custom": {"BASE-B": "uuid-b-home"}}
    assert base_a.mode == "armed"

    # A mode the base does not have is refused, never borrowed from another base.
    core.be.put.reset_mock()
    await base_b.set_mode("night")
    assert not core.be.put.called


@pytest.mark.asyncio
async def test_v3_custom_modes_independent_device_control(core_factory, objs):
    """Setting mode of one base in custom mode targets only that base and preserves other bases."""
    from unittest.mock import AsyncMock
    from pyaarlo.base_station import ArloBaseStation
    from pyaarlo.constant import MODE_KEY
    from pyaarlo.location import ArloLocation, CUSTOM_MODE_UUID_KEY, CUSTOM_MODE_SENTINEL

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"
    core.be.put = AsyncMock(return_value={"revision": 10})

    loc_data = {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["BASE-A", "BASE-B"],
    }
    location = ArloLocation(core, objs, loc_data, user=True)
    location._save_and_do_callbacks(MODE_KEY, CUSTOM_MODE_SENTINEL)

    # Register custom modes for BASE-A and BASE-B
    location._parse_custom_modes({
        "BASE-A": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-a-home": {"name": "Home"},
        },
        "BASE-B": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-b-home": {"name": "Home"},
        },
    })

    base_a = ArloBaseStation("Base A", core, objs, {
        "deviceId": "BASE-A",
        "deviceName": "Base A",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    base_b = ArloBaseStation("Base B", core, objs, {
        "deviceId": "BASE-B",
        "deviceName": "Base B",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    base_a._save_and_do_callbacks(MODE_KEY, "armed")
    base_b._save_and_do_callbacks(MODE_KEY, "armed")

    objs.locations = [location]
    objs.base_stations = [base_a, base_b]

    # Change Base B to Home mode (case-insensitive 'home')
    await base_b.set_mode("home")
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "custom", "custom": {"BASE-B": "uuid-b-home"}}
    assert base_b.mode == "Home"
    assert base_a.mode == "armed"  # Base A is completely untouched

    # Change Base B to disarmed
    core.be.put.reset_mock()
    await base_b.set_mode("disarmed")
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "custom", "custom": {"BASE-B": "disarmed"}}
    assert base_b.mode == "disarmed"
    assert base_a.mode == "armed"

    # Base B refuses an unknown mode not in its custom modes
    core.be.put.reset_mock()
    res = await base_b.set_mode("unknown_mode")
    assert res is False
    assert not core.be.put.called


@pytest.mark.asyncio
async def test_v3_custom_modes_active_mode_refresh_and_events(core_factory, objs):
    """activeMode GET and stream events in Custom Mode properly update each base station distinctly."""
    from unittest.mock import AsyncMock
    from pyaarlo.base_station import ArloBaseStation
    from pyaarlo.constant import MODE_KEY
    from pyaarlo.location import ArloLocation, AUTOMATION_ACTIVE_MODE

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"

    loc_data = {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["BASE-A", "BASE-B"],
    }
    location = ArloLocation(core, objs, loc_data, user=True)

    location._parse_custom_modes({
        "BASE-A": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-a-home": {"name": "Home"},
        },
        "BASE-B": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-b-home": {"name": "Home"},
        },
    })

    base_a = ArloBaseStation("Base A", core, objs, {
        "deviceId": "BASE-A",
        "deviceName": "Base A",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    base_b = ArloBaseStation("Base B", core, objs, {
        "deviceId": "BASE-B",
        "deviceName": "Base B",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    objs.locations = [location]
    objs.base_stations = [base_a, base_b]

    # Simulate live update_mode returning distinct modes for Base A and Base B
    core.be.get = AsyncMock(return_value={
        "revision": 20,
        "properties": {
            "mode": "custom",
            "custom": {
                "BASE-A": "armed",
                "BASE-B": "uuid-b-home",
            },
        },
    })

    await location.update_mode()
    assert location.mode == "custom"
    assert location.is_custom_mode is True
    assert base_a.mode == "armed"
    assert base_b.mode == "Home"
    assert location.active_custom_modes == {"BASE-A": "armed", "BASE-B": "Home"}

    # Simulate incoming stream event updating Base A to disarmed
    location._event_handler(AUTOMATION_ACTIVE_MODE, {
        "properties": {
            "revision": 21,
            "properties": {
                "mode": "custom",
                "custom": {
                    "BASE-A": "disarmed",
                    "BASE-B": "uuid-b-home",
                },
            },
        },
    })

    assert location.mode == "custom"
    assert base_a.mode == "disarmed"
    assert base_b.mode == "Home"


@pytest.mark.asyncio
async def test_v3_custom_modes_enter_and_exit_transitions(core_factory, objs):
    """Switching into Custom Mode sends {'mode': 'custom'} and switching to standard sends standard mode."""
    from unittest.mock import AsyncMock
    from pyaarlo.base_station import ArloBaseStation
    from pyaarlo.constant import MODE_KEY
    from pyaarlo.location import ArloLocation

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"
    core.be.put = AsyncMock(return_value={"revision": 30})
    core.be.get = AsyncMock(return_value={
        "revision": 30,
        "properties": {
            "mode": "custom",
            "custom": {"BASE-A": "armed"},
        },
    })

    location = ArloLocation(core, objs, {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["BASE-A"],
    }, user=True)
    location._save_and_do_callbacks(MODE_KEY, "armHome")

    base = ArloBaseStation("Base A", core, objs, {
        "deviceId": "BASE-A",
        "deviceName": "Base A",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    objs.locations = [location]
    objs.base_stations = [base]

    # Enter custom mode
    await location.set_mode("custom")
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "custom"}
    assert location.mode == "custom"
    assert location.is_custom_mode is True

    # Exit custom mode to standard 'armAway'
    core.be.put.reset_mock()
    await location.set_mode("armAway")
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "armAway"}
    assert location.mode == "armAway"
    assert base.mode == "armAway"
    assert location.is_custom_mode is False


@pytest.mark.asyncio
async def test_v3_child_device_mode_delegation(core_factory, objs):
    """Child doorbell/camera delegates mode queries and commands to its base station."""
    from unittest.mock import AsyncMock
    from pyaarlo.base_station import ArloBaseStation
    from pyaarlo.doorbell import ArloDoorBell
    from pyaarlo.constant import MODE_KEY
    from pyaarlo.location import ArloLocation

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"
    core.be.put = AsyncMock(return_value={"revision": 40})

    location = ArloLocation(core, objs, {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["HUB-01"],
    }, user=True)

    hub = ArloBaseStation("SmartHub", core, objs, {
        "deviceId": "HUB-01",
        "deviceName": "SmartHub",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    hub._save_and_do_callbacks(MODE_KEY, "armed")

    bell = ArloDoorBell("Front Door", core, objs, {
        "deviceId": "BELL-01",
        "deviceName": "Front Door",
        "deviceType": "doorbell",
        "parentId": "HUB-01",
        "modelId": "AVD2001",
    })

    location._parse_custom_modes({
        "HUB-01": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-home": {"name": "Home"},
        },
    })

    objs.locations = [location]
    objs.base_stations = [hub]
    objs.doorbells = [bell]

    # Child bell's mode property reflects the hub's mode
    assert bell.mode == "armed"

    # Setting mode via bell delegates to hub's set_mode
    await bell.set_mode("Home")
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "custom", "custom": {"HUB-01": "uuid-home"}}
    assert hub.mode == "Home"
    assert bell.mode == "Home"


@pytest.mark.asyncio
async def test_v3_base_mode_standard_mode_fallback_when_custom_modes_present(core_factory, objs):
    """Calling base.set_mode with a standard location mode (e.g. armAway, standby)
    sends a location-wide mode change even if the base has custom modes configured."""
    from unittest.mock import AsyncMock
    from pyaarlo.base_station import ArloBaseStation
    from pyaarlo.constant import MODE_KEY
    from pyaarlo.location import ArloLocation, CUSTOM_MODE_SENTINEL

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"
    core.be.put = AsyncMock(return_value={"revision": 50})

    location = ArloLocation(core, objs, {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["BASE-A", "BASE-B"],
    }, user=True)
    location._save_and_do_callbacks(MODE_KEY, CUSTOM_MODE_SENTINEL)

    location._parse_custom_modes({
        "BASE-A": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-a-home": {"name": "Home"},
        },
        "BASE-B": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-b-home": {"name": "Home"},
        },
    })

    base_a = ArloBaseStation("Base A", core, objs, {
        "deviceId": "BASE-A",
        "deviceName": "Base A",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    base_b = ArloBaseStation("Base B", core, objs, {
        "deviceId": "BASE-B",
        "deviceName": "Base B",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    base_a._save_and_do_callbacks(MODE_KEY, "armed")
    base_b._save_and_do_callbacks(MODE_KEY, "Home")

    objs.locations = [location]
    objs.base_stations = [base_a, base_b]

    # 1. Base A requests 'armAway' (standard mode): changes entire location to armAway
    res = await base_a.set_mode("armAway")
    assert res is True
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "armAway"}
    assert location.mode == "armAway"
    assert base_a.mode == "armAway"
    assert base_b.mode == "armAway"

    # 2. Base B requests 'standby' (standard mode): changes entire location to standby
    core.be.put.reset_mock()
    res = await base_b.set_mode("standby")
    assert res is True
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "standby"}
    assert location.mode == "standby"
    assert base_a.mode == "standby"
    assert base_b.mode == "standby"

    # 3. Base A requests an invalid/unknown custom mode: refused, no PUT sent
    core.be.put.reset_mock()
    res = await base_a.set_mode("night_mode")
    assert res is False
    assert not core.be.put.called
    assert location.mode == "standby"


@pytest.mark.asyncio
async def test_v3_sanitized_stream_event_lifecycle(core_factory, objs):
    """Sanitized test based on live Arlo event stream trace.

    Verifies the full stream lifecycle:
    1. Switching location to Custom Mode parses the full device map and sets each device.
    2. Noisy subsequent 'states' events with 'unknown' or rule fragments do not corrupt state.
    3. Changing a single device (e.g. Doorbell -> Home) updates only that device while preserving others.
    4. feedNotification modeChange events update device state.
    5. Switching location back to Standby sets all devices to standby and ignores trailing noise.
    """
    from pyaarlo.base_station import ArloBaseStation
    from pyaarlo.doorbell import ArloDoorBell
    from pyaarlo.location import ArloLocation, AUTOMATION_ACTIVE_MODE

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"

    loc_id = "12fe0b43-b134-45c8-b342-1d028e8869ca"
    location = ArloLocation(core, objs, {
        "locationId": loc_id,
        "locationName": "Home",
        "gatewayDeviceIds": ["BASE-A", "BASE-B", "BELL-01"],
    }, user=True)

    base_a = ArloBaseStation("Front Base", core, objs, {
        "deviceId": "BASE-A",
        "deviceName": "Front Base",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    base_b = ArloBaseStation("Rear Base", core, objs, {
        "deviceId": "BASE-B",
        "deviceName": "Rear Base",
        "deviceType": "basestation",
        "modelId": "VMB4540",
    })
    bell = ArloBaseStation("Front Door Bell", core, objs, {
        "deviceId": "BELL-01",
        "deviceName": "Front Door Bell",
        "deviceType": "basestation",
        "modelId": "AVD2001",
    })

    location._parse_custom_modes({
        "BASE-A": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-a-home": {"name": "Home"},
        },
        "BASE-B": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-b-home": {"name": "Home"},
        },
        "BELL-01": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": "__DEFAULT_ARMED__"},
            "uuid-bell-home": {"name": "Home"},
        },
    })

    objs.locations = [location]
    objs.base_stations = [base_a, base_b, bell]

    # --- Phase 1: Enabling Custom Mode ---
    # Live snapshot: mode='custom', BASE-A is armed, BASE-B is Home, BELL-01 is disarmed
    location._event_handler(AUTOMATION_ACTIVE_MODE, {
        "resource": "automation/activeMode",
        "locationId": loc_id,
        "action": "is",
        "properties": {
            "schemaVersion": 1,
            "properties": {
                "mode": "custom",
                "custom": {
                    "BASE-A": "armed",
                    "BASE-B": "uuid-b-home",
                    "BELL-01": "disarmed",
                },
            },
            "revision": 1796229757895,
        },
    })

    assert location.mode == "custom"
    assert location.is_custom_mode is True
    assert base_a.mode == "armed"
    assert base_b.mode == "Home"
    assert bell.mode == "disarmed"

    # Inbound noise: Arlo emits 'states' packets with activeMode="unknown"
    location._event_handler("states", {"schemaVersion": 1, "activeMode": "unknown", "source": "device"})
    assert location.mode == "custom"
    assert base_a.mode == "armed"
    assert base_b.mode == "Home"
    assert bell.mode == "disarmed"

    # --- Phase 2: Setting single device (BELL-01 -> Home) ---
    location._event_handler(AUTOMATION_ACTIVE_MODE, {
        "resource": "automation/activeMode",
        "locationId": loc_id,
        "action": "is",
        "properties": {
            "schemaVersion": 1,
            "properties": {
                "mode": "custom",
                "custom": {
                    "BASE-A": "armed",
                    "BASE-B": "uuid-b-home",
                    "BELL-01": "uuid-bell-home",
                },
            },
            "revision": 1796229816361,
        },
    })

    assert location.mode == "custom"
    assert base_a.mode == "armed"
    assert base_b.mode == "Home"
    assert bell.mode == "Home"

    # Device feedNotification arrives for BELL-01
    await bell._event_handler("feedNotification", {
        "resource": "feedNotification",
        "type": "modeChange",
        "deviceId": "BELL-01",
        "activeMode": "Home",
    })
    assert bell.mode == "Home"

    # --- Phase 3: Moving location back to Standby ---
    # Live snapshot: mode='standby' with previous custom map preserved
    location._event_handler(AUTOMATION_ACTIVE_MODE, {
        "resource": "automation/activeMode",
        "locationId": loc_id,
        "action": "is",
        "properties": {
            "schemaVersion": 1,
            "properties": {
                "mode": "standby",
                "custom": {
                    "BASE-A": "armed",
                    "BASE-B": "uuid-b-home",
                    "BELL-01": "uuid-bell-home",
                },
            },
            "revision": 1796229880425,
        },
    })

    assert location.mode == "standby"
    assert location.is_custom_mode is False
    assert base_a.mode == "standby"
    assert base_b.mode == "standby"
    assert bell.mode == "standby"

    # Trailing noise: subsequent 'states' packets with activeMode="unknown"
    location._event_handler("states", {"schemaVersion": 1, "activeMode": "unknown", "source": "device"})
    assert location.mode == "standby"
    assert base_a.mode == "standby"
    assert base_b.mode == "standby"
    assert bell.mode == "standby"




@pytest.mark.asyncio
async def test_sensor_water_state(core_factory, objs):
    from pyaarlo.sensor import ArloSensor
    from pyaarlo.constant import WATER_STATE_KEY

    core = core_factory()
    sensor_data = {
        "deviceId": "SENSOR-LEAK-01",
        "deviceName": "Leak Sensor",
        "deviceType": "sensors",
        "modelId": "MS1001",
        "parentId": "HUB-01",
        "properties": {WATER_STATE_KEY: False},
    }
    sensor = ArloSensor("Leak Sensor", core, objs, sensor_data)

    # Capability is advertised so hass-aarlo creates the moisture sensor.
    assert sensor.has_capability(WATER_STATE_KEY) is True
    assert sensor.is_wet is False

    # Leak events from the hub update the state.
    sensor._event_handler("sensors/SENSOR-LEAK-01", {
        "action": "is",
        "properties": {WATER_STATE_KEY: True},
    })
    assert sensor.is_wet is True

    sensor._event_handler("sensors/SENSOR-LEAK-01", {
        "action": "is",
        "properties": {WATER_STATE_KEY: False},
    })
    assert sensor.is_wet is False


@pytest.mark.asyncio
async def test_v3_custom_modes_empty_name_parsing(core_factory, objs):
    """Empty display name on armed or disarmed identifiers must not misclassify modes (issue #1210)."""
    from pyaarlo.location import ArloLocation, CUSTOM_MODE_UUID_KEY

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"

    location = ArloLocation(core, objs, {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["CAM-1", "CAM-2"],
    }, user=True)

    # CAM-1: armed returned first with empty name
    # CAM-2: disarmed returned first with default sentinel, armed with empty name
    location._parse_custom_modes({
        "CAM-1": {
            "armed": {"name": ""},
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "uuid-cam1-night": {"name": "Night"},
        },
        "CAM-2": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": ""},
            "uuid-cam2-yard": {"name": "Yard"},
        },
    })

    for dev in ("CAM-1", "CAM-2"):
        assert location._custom_uuid_for_device(dev, "armed") == "armed"
        assert location._custom_uuid_for_device(dev, "disarmed") == "disarmed"
        assert location._uuid_to_custom_name(dev, "armed") == "armed"
        assert location._uuid_to_custom_name(dev, "disarmed") == "disarmed"

    modes_1 = location.custom_modes_for_device("CAM-1")
    assert modes_1 == {"armed": "armed", "disarmed": "disarmed", "Night": "uuid-cam1-night"}

    modes_2 = location.custom_modes_for_device("CAM-2")
    assert modes_2 == {"armed": "armed", "disarmed": "disarmed", "Yard": "uuid-cam2-yard"}


@pytest.mark.asyncio
async def test_v3_custom_modes_recovers_from_corrupted_cached_mapping(core_factory, objs):
    """Corrupted persistent cache (disarmed mapped to armed) is healed automatically (issue #1210)."""
    from pyaarlo.location import ArloLocation, CUSTOM_MODE_UUID_KEY

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"

    location = ArloLocation(core, objs, {
        "locationId": "loc-uuid-1",
        "locationName": "Home",
        "gatewayDeviceIds": ["CAM-1"],
    }, user=True)

    # Simulate corrupted cache as reported in issue #1210
    location._save([CUSTOM_MODE_UUID_KEY, "CAM-1", "disarmed"], "armed")
    location._save([CUSTOM_MODE_UUID_KEY, "CAM-1", "armed"], "armed")
    location._save([CUSTOM_MODE_UUID_KEY, "CAM-1", "Home"], "uuid-cam1-home")

    # Defensive translation must prioritize explicit identifiers even before cache cleanup
    assert location._uuid_to_custom_name("CAM-1", "armed") == "armed"
    assert location._uuid_to_custom_name("CAM-1", "disarmed") == "disarmed"
    assert location._custom_uuid_for_device("CAM-1", "armed") == "armed"
    assert location._custom_uuid_for_device("CAM-1", "disarmed") == "disarmed"
    assert location._custom_uuid_for_device("CAM-1", "Home") == "uuid-cam1-home"

    # Re-parsing device definitions repairs persistent storage
    location._parse_custom_modes({
        "CAM-1": {
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
            "armed": {"name": ""},
            "uuid-cam1-home": {"name": "Home"},
        },
    })

    stored = dict(location._load_matching([CUSTOM_MODE_UUID_KEY, "CAM-1", "*"]))
    # Ensure keys format: '<location_name>/customModeUuid/CAM-1/<name>'
    stored_names_to_uuids = {k.split("/")[-1]: v for k, v in stored.items()}
    assert stored_names_to_uuids == {
        "disarmed": "disarmed",
        "armed": "armed",
        "Home": "uuid-cam1-home",
    }


@pytest.mark.asyncio
async def test_v3_custom_modes_empty_name_set_and_event_integration(core_factory, objs):
    """Full arm/disarm and stream event cycle with empty mode display names (issue #1210)."""
    from unittest.mock import AsyncMock
    from pyaarlo.base_station import ArloBaseStation
    from pyaarlo.constant import MODE_KEY
    from pyaarlo.location import ArloLocation, AUTOMATION_ACTIVE_MODE, CUSTOM_MODE_SENTINEL

    core = core_factory()
    core.cfg._kw["mode_api"] = "v3"
    core.be.put = AsyncMock(return_value={"revision": 100})

    loc_id = "loc-test-v3-1210"
    location = ArloLocation(core, objs, {
        "locationId": loc_id,
        "locationName": "Home",
        "gatewayDeviceIds": ["CAM-1", "CAM-2"],
    }, user=True)
    location._save_and_do_callbacks(MODE_KEY, CUSTOM_MODE_SENTINEL)

    # Register custom modes where CAM-1 has empty armed name
    location._parse_custom_modes({
        "CAM-1": {
            "armed": {"name": ""},
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
        },
        "CAM-2": {
            "armed": {"name": "__DEFAULT_ARMED__"},
            "disarmed": {"name": "__DEFAULT_DISARMED__"},
        },
    })

    cam1 = ArloBaseStation("Camera 1", core, objs, {
        "deviceId": "CAM-1",
        "deviceName": "Camera 1",
        "deviceType": "camera",
        "modelId": "VMC4040P",
    })
    cam2 = ArloBaseStation("Camera 2", core, objs, {
        "deviceId": "CAM-2",
        "deviceName": "Camera 2",
        "deviceType": "camera",
        "modelId": "VMC4040P",
    })
    cam1._save_and_do_callbacks(MODE_KEY, "disarmed")
    cam2._save_and_do_callbacks(MODE_KEY, "disarmed")

    objs.locations = [location]
    objs.base_stations = [cam1, cam2]

    # Arm Camera 1
    await cam1.set_mode("armed")
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "custom", "custom": {"CAM-1": "armed"}}
    assert cam1.mode == "armed"
    assert cam2.mode == "disarmed"

    # Stream event confirms Camera 1 is armed
    location._event_handler(AUTOMATION_ACTIVE_MODE, {
        "resource": "automation/activeMode",
        "locationId": loc_id,
        "action": "is",
        "properties": {
            "schemaVersion": 1,
            "properties": {
                "mode": "custom",
                "custom": {
                    "CAM-1": "armed",
                    "CAM-2": "disarmed",
                },
            },
            "revision": 101,
        },
    })
    # Must remain armed, never revert to disarmed
    assert cam1.mode == "armed"
    assert cam2.mode == "disarmed"

    # Disarm Camera 1
    core.be.put.reset_mock()
    await cam1.set_mode("disarmed")
    assert core.be.put.called
    params = core.be.put.call_args.kwargs["params"]
    assert params == {"mode": "custom", "custom": {"CAM-1": "disarmed"}}
    assert cam1.mode == "disarmed"
    assert cam2.mode == "disarmed"
