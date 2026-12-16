"""PTZ capability and notify protocol tests."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from pyaarlo.camera import ArloCamera
from pyaarlo.core.storage import ArloStorage


@pytest.fixture
def camera(monkeypatch):
    core = MagicMock()
    core.cfg.state_file = None
    core.cfg.library_days = 7
    core.st = ArloStorage(core.cfg, core.log)
    core.be.notify = AsyncMock(return_value="transaction")
    caps = {"PanTiltZoom": {"pan": True, "tilt": True}}
    monkeypatch.setattr(
        "pyaarlo.capabilities.get_cached_capabilities", lambda *_: {"Capabilities": caps}
    )
    cam = ArloCamera("Garden", core, MagicMock(), {
        "deviceId": "wifi", "deviceType": "camera", "modelId": "VMC3083A",
        "userId": "owner", "xCloudId": "cloud", "parentId": "wifi",
    })
    return cam, caps, core.be.notify


@pytest.mark.asyncio
async def test_wifi_ptz(camera):
    cam, _, notify = camera
    assert await cam.async_ptz_relative_move(-0.05, 0.05)
    notify.assert_awaited_once_with(
        device_id="wifi", xcloud_id="cloud", wait_for="response",
        body={"resource": "cameras/wifi/ptz", "action": "relativeMove",
              "publishResponse": True, "properties": {
                  "panTiltSpaces": {"translationGenericSpace": {"x": -0.05, "y": 0.05}}
              }},
    )
    notify.return_value = None
    assert not await cam.async_ptz_home()
    assert notify.await_args.kwargs["body"]["action"] == "gotoHomePosition"


@pytest.mark.asyncio
async def test_no_motor_or_invalid_offset(camera):
    cam, caps, notify = camera
    caps["PanTiltZoom"]["tilt"] = False
    for offset in [(0, 0), (0, 0.1), (float("nan"), 0), (1.01, 0), (True, 0)]:
        with pytest.raises(ValueError):
            await cam.async_ptz_relative_move(*offset)
    caps.clear()
    caps["Streaming"] = {"SIPStreaming": {"panTiltZoom": True}}
    with pytest.raises(ValueError):
        await cam.async_ptz_relative_move(0.05, 0)
    with pytest.raises(ValueError):
        await cam.async_ptz_home()
    notify.assert_not_awaited()
