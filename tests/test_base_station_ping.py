import asyncio
import pytest
from unittest.mock import MagicMock

from pyaarlo import (
    ArloBackEnd,
    ArloBaseStation,
    ArloCfg,
    ArloCore,
    ArloObjects,
    ArloStorage,
    ArloTaskManager,
)
from pyaarlo.constant import CONNECTION_KEY


class TrackingLogger:
    def __init__(self):
        self.warnings: list[str] = []
        self.debugs: list[str] = []

    def warning(self, msg: str) -> None:
        self.warnings.append(str(msg))

    def debug(self, msg: str) -> None:
        self.debugs.append(str(msg))

    def vdebug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass


class FakeResponse:
    def __init__(self, status_code: int = 200, json_data: dict | None = None):
        self.status_code = status_code
        self._json_data = json_data or {}
        self.headers = {"Content-Type": "application/json"}
        self.text = str(json_data)

    def json(self):
        return self._json_data


class FakeConnection:
    def __init__(self, responses: list[FakeResponse] | None = None):
        self.responses = list(responses or [])

    def post(self, url, json=None, headers=None, timeout=None, cookies=None):
        if self.responses:
            return self.responses.pop(0)
        return FakeResponse(200, {"success": True, "data": {}})


def create_test_setup():
    log = TrackingLogger()
    cfg = ArloCfg(log, username="testing123")
    core = ArloCore()
    core.log = log
    core.cfg = cfg
    core.tasks = ArloTaskManager(log)
    core.st = ArloStorage(cfg, log)
    core.be = ArloBackEnd(cfg, log, core.tasks)
    objs = ArloObjects()
    return core, objs, log


def make_base(name: str, device_id: str, core: ArloCore, objs: ArloObjects) -> ArloBaseStation:
    device_data = {
        "deviceId": device_id,
        "deviceName": name,
        "deviceType": "basestation",
        "modelId": "VMB4000",
        "parentId": device_id,
        "uniqueId": f"{device_id}-UID",
        "state": "provisioned",
        "properties": {},
    }
    return ArloBaseStation(name, core, objs, device_data)


@pytest.mark.asyncio
async def test_ping_offline_warning_deduplicated_until_recovery():
    core, objs, log = create_test_setup()
    base = make_base("Unused Base Station", "BASE-OFFLINE-01", core, objs)

    offline_resp = FakeResponse(
        200,
        {"success": False, "data": {"error": "2059", "message": "Device is offline"}},
    )
    core.be._req.details.connection = FakeConnection([
        offline_resp,
        offline_resp,
        FakeResponse(200, {"success": True, "data": {}}),
        offline_resp,
        offline_resp,
    ])

    # 1. First ping failure with 2059: emits a warning
    await base.ping()
    assert base.is_unavailable is True
    assert base._load(CONNECTION_KEY, None) == "unavailable"
    assert len(log.warnings) == 1
    assert "2059" in log.warnings[0]
    assert not any("error in response" in d for d in log.debugs)

    # 2. Second ping failure with 2059: suppressed to debug level
    await base.ping()
    assert base.is_unavailable is True
    assert len(log.warnings) == 1
    assert any("error in response" in d and "2059" in d for d in log.debugs)

    # 3. Third ping succeeds: clears offline state
    await base.ping()
    assert base.is_unavailable is False
    assert base._load(CONNECTION_KEY, None) == "available"
    assert base._offline_warned is False
    assert len(log.warnings) == 1

    # 4. Fourth ping fails with 2059 (new outage): warns again
    await base.ping()
    assert base.is_unavailable is True
    assert len(log.warnings) == 2
    assert "2059" in log.warnings[1]

    # 5. Fifth ping failure: suppressed again
    await base.ping()
    assert len(log.warnings) == 2


@pytest.mark.asyncio
async def test_user_action_offline_warning_not_suppressed():
    core, objs, log = create_test_setup()
    base = make_base("Siren Base", "BASE-SIREN-01", core, objs)

    offline_resp = FakeResponse(
        200,
        {"success": False, "data": {"error": "2059", "message": "Device is offline"}},
    )
    core.be._req.details.connection = FakeConnection([offline_resp, offline_resp])

    # Direct notification without on_error (e.g. user requested siren_on)
    await base.siren_on(duration=5, volume=5)
    await asyncio.sleep(0.05)
    assert len(log.warnings) == 1
    assert "2059" in log.warnings[0]

    await base.siren_on(duration=5, volume=5)
    await asyncio.sleep(0.05)
    assert len(log.warnings) == 2
    assert "2059" in log.warnings[1]


@pytest.mark.asyncio
async def test_ping_meta_error_offline_suppressed():
    core, objs, log = create_test_setup()
    base = make_base("Meta Base", "BASE-META-01", core, objs)

    meta_offline = FakeResponse(
        200,
        {"meta": {"code": 400, "error": 2059, "message": "Device is offline"}},
    )
    core.be._req.details.connection = FakeConnection([meta_offline, meta_offline])

    # First attempt warns
    await base.ping()
    assert base.is_unavailable is True
    assert len(log.warnings) == 1
    assert "2059" in log.warnings[0]

    # Second attempt debugs
    await base.ping()
    assert len(log.warnings) == 1
    assert any("2059" in d for d in log.debugs)


@pytest.mark.asyncio
async def test_ping_non_offline_errors_not_suppressed():
    core, objs, log = create_test_setup()
    base = make_base("Error Base", "BASE-ERR-01", core, objs)

    other_error = FakeResponse(
        200,
        {"success": False, "data": {"error": "400", "message": "Bad request"}},
    )
    core.be._req.details.connection = FakeConnection([other_error, other_error])

    await base.ping()
    assert len(log.warnings) == 1

    await base.ping()
    assert len(log.warnings) == 2


@pytest.mark.asyncio
async def test_multi_base_station_offline_warnings_isolated():
    core, objs, log = create_test_setup()
    base_a = make_base("Base A", "BASE-A", core, objs)
    base_b = make_base("Base B", "BASE-B", core, objs)

    offline_resp = FakeResponse(
        200,
        {"success": False, "data": {"error": "2059", "message": "Device is offline"}},
    )
    core.be._req.details.connection = FakeConnection([offline_resp, offline_resp])

    # Base A offline -> 1 warning
    await base_a.ping()
    assert len(log.warnings) == 1
    assert base_a._offline_warned is True
    assert base_b._offline_warned is False

    # Base B offline -> separate warning (not suppressed by Base A's outage)
    await base_b.ping()
    assert len(log.warnings) == 2
    assert base_b._offline_warned is True
