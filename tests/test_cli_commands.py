from unittest.mock import patch
from click.testing import CliRunner

from pyaarlo.cli.main_cmd import cli as pyaarlo_cli
from pyaarlo.cli.monitor_cmd import cli as monitor_cli
from pyaarlo.cli.utils_cmd import (
    cli as utils_cli,
    encrypt_to_string,
    decrypt_from_string,
    anonymize_text,
    BEGIN_PYAARLO_DUMP,
    END_PYAARLO_DUMP,
)


def test_pyaarlo_help():
    runner = CliRunner()
    result = runner.invoke(pyaarlo_cli, ["--help"])
    assert result.exit_code == 0
    assert "--backend" in result.output
    assert "--inline" in result.output
    assert "login" in result.output
    assert "cache" in result.output
    assert "light" in result.output
    assert "location" in result.output
    assert "camera" in result.output
    assert "config" in result.output
    assert "media" in result.output
    assert "local-media" in result.output
    assert "feed" in result.output
    assert "list" in result.output


def test_pyaarlo_feed_help():
    runner = CliRunner()
    result = runner.invoke(pyaarlo_cli, ["feed", "--help"])
    assert result.exit_code == 0
    assert "items" in result.output
    assert "labels" in result.output
    assert "captions" in result.output

    res_items = runner.invoke(pyaarlo_cli, ["feed", "items", "--help"])
    assert res_items.exit_code == 0
    assert "--camera" in res_items.output
    assert "--date" in res_items.output

    res_labels = runner.invoke(pyaarlo_cli, ["feed", "labels", "--help"])
    assert res_labels.exit_code == 0
    assert "--owner" in res_labels.output

    res_captions = runner.invoke(pyaarlo_cli, ["feed", "captions", "--help"])
    assert res_captions.exit_code == 0
    assert "--camera" in res_captions.output
    assert "--days" in res_captions.output
    assert "--follow" in res_captions.output


def test_pyaarlo_media_help():
    runner = CliRunner()
    result = runner.invoke(pyaarlo_cli, ["media", "--help"])
    assert result.exit_code == 0
    assert "list" in result.output
    assert "download" in result.output

    res_list = runner.invoke(pyaarlo_cli, ["media", "list", "--help"])
    assert res_list.exit_code == 0
    assert "--camera" in res_list.output
    assert "--days" in res_list.output
    assert "--object" in res_list.output
    assert "--captions" in res_list.output

    res_down = runner.invoke(pyaarlo_cli, ["media", "download", "--help"])
    assert res_down.exit_code == 0
    assert "--output-dir" in res_down.output
    assert "--thumbnails" in res_down.output


def test_pyaarlo_local_media_help():
    runner = CliRunner()
    result = runner.invoke(pyaarlo_cli, ["local-media", "--help"])
    assert result.exit_code == 0
    assert "status" in result.output
    assert "list" in result.output
    assert "download" in result.output

    res_stat = runner.invoke(pyaarlo_cli, ["local-media", "status", "--help"])
    assert res_stat.exit_code == 0
    assert "--public" in res_stat.output

    res_list = runner.invoke(pyaarlo_cli, ["local-media", "list", "--help"])
    assert res_list.exit_code == 0
    assert "--base" in res_list.output
    assert "--camera" in res_list.output
    assert "--public" in res_list.output

    res_down = runner.invoke(pyaarlo_cli, ["local-media", "download", "--help"])
    assert res_down.exit_code == 0
    assert "--base" in res_down.output
    assert "--output-dir" in res_down.output


def test_media_date_and_filter_helpers():
    from types import SimpleNamespace
    from pyaarlo.cli.main_cmd import _resolve_date_range, _filter_videos

    # Single date
    d_from, d_to = _resolve_date_range(None, "2026-10-15", None, None)
    assert d_from == "20261015"
    assert d_to == "20261015"

    # From-To
    d_from, d_to = _resolve_date_range(None, None, "2026-10-01", "2026-10-05")
    assert d_from == "20261001"
    assert d_to == "20261005"

    # Days
    d_from, d_to = _resolve_date_range(1, None, None, None)
    assert len(d_from) == 8
    assert len(d_to) == 8

    # Filter videos
    cam1 = SimpleNamespace(name="Front Door", device_id="CAM1")
    cam2 = SimpleNamespace(name="Driveway", device_id="CAM2")

    v1 = SimpleNamespace(camera=cam1, object_type="person", triggered_by="motion", created_at=100)
    v2 = SimpleNamespace(camera=cam2, object_type="vehicle", triggered_by="motion", created_at=200)
    v3 = SimpleNamespace(camera=cam1, object_type="animal", triggered_by="motion", created_at=300)

    videos = [v1, v2, v3]

    # Camera filter
    res = _filter_videos(videos, ["CAM1"], None)
    assert res == [v3, v1]  # Sorted newest first (300, 100)

    # Object filter
    res = _filter_videos(videos, [], "vehicle")
    assert res == [v2]

    # Combined
    res = _filter_videos(videos, ["Front Door"], "animal")
    assert res == [v3]


def test_pyaarlo_login_help():
    runner = CliRunner()
    result = runner.invoke(pyaarlo_cli, ["login", "--help"])
    assert result.exit_code == 0
    assert "--tfa" in result.output
    assert "--push" in result.output
    assert "--force" in result.output


def test_clear_user_session(tmp_path):
    from pyaarlo.cli.common import clear_user_session
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir()

    session_file = storage_dir / "test_user_gmail_com.session"
    cookies_file = storage_dir / "test_user_gmail_com.cookies"
    session_file.write_text("session_content")
    cookies_file.write_text("cookie_content")

    cfg = {
        "username": "test.user@gmail.com",
        "storage_dir": str(storage_dir),
    }

    clear_user_session(cfg)
    assert not session_file.exists()
    assert not cookies_file.exists()


def test_pyaarlo_cache_commands(tmp_path):
    runner = CliRunner()
    cache_file = tmp_path / "cache.json"

    with patch("pyaarlo.cli.main_cmd.get_default_cache_path", return_value=cache_file):
        # Cache show when no cache
        res = runner.invoke(pyaarlo_cli, ["cache", "show"])
        assert res.exit_code == 0
        assert "No cache found" in res.output

        # Cache clear
        res = runner.invoke(pyaarlo_cli, ["cache", "clear"])
        assert res.exit_code == 0


def test_pyaarlo_monitor_help():
    runner = CliRunner()
    result = runner.invoke(monitor_cli, ["--help"])
    assert result.exit_code == 0
    assert "--filter-device" in result.output
    assert "--filter-event" in result.output
    assert "--compact" in result.output
    assert "--captions" in result.output
    assert "--length" in result.output
    assert "--sse" in result.output
    assert "--backend" in result.output
    assert "--json" in result.output


def test_pyaarlo_utils_help():
    runner = CliRunner()
    result = runner.invoke(utils_cli, ["--help"])
    assert result.exit_code == 0
    assert "anonymize" in result.output
    assert "encrypt" in result.output
    assert "decrypt" in result.output
    assert "dump" in result.output


def test_pyaarlo_utils_anonymize():
    devices = [
        {"deviceId": "DEV123456", "userId": "USR987654", "name": "Front Cam"}
    ]
    raw_text = "Device DEV123456 owned by user USR987654 account test@example.com"
    anon = anonymize_text(raw_text, devices=devices, username="test@example.com")

    assert "DEV123456" not in anon
    assert "USR987654" not in anon
    assert "test@example.com" not in anon
    assert "DEV_01_ID" in anon
    assert "USER_01_ID" in anon
    assert "USERNAME" in anon


def test_pyaarlo_utils_encrypt_command():
    runner = CliRunner()
    result = runner.invoke(utils_cli, ["encrypt"], input="Hello PyArlo Secret!")
    assert result.exit_code == 0
    assert BEGIN_PYAARLO_DUMP in result.output
    assert END_PYAARLO_DUMP in result.output


def test_auth_status_formatting(tmp_path):
    import time
    import pickle
    from pyaarlo.cli.common import get_auth_status, print_auth_status, format_time_delta

    assert "in 1 hour" in format_time_delta(3600)
    assert "ago" in format_time_delta(-3600)

    storage_dir = tmp_path / "storage"
    storage_dir.mkdir()

    # Create dummy session with future expiry
    now = time.time()
    session_file = storage_dir / "user_test_com.session"
    with open(session_file, "wb") as f:
        pickle.dump({"token": "tok123", "expires_in": str(now + 7200)}, f)

    cfg = {"username": "user@test.com", "storage_dir": str(storage_dir)}
    status = get_auth_status(cfg)

    assert status["has_session"] is True
    assert status["session_valid"] is True
    assert status["has_browser_trust"] is False


def test_pyaarlo_login_status_cli(tmp_path):
    runner = CliRunner()
    empty_cfg = tmp_path / "empty.json"
    # Test with no session
    result = runner.invoke(pyaarlo_cli, ["--config", str(empty_cfg), "login", "--status"])
    assert result.exit_code == 1
    assert "Authentication Status:" in result.output
    assert "Session Token:            NOT FOUND" in result.output


def test_pyaarlo_config_show_and_set(tmp_path):
    runner = CliRunner()
    cfg_file = tmp_path / "config.json"

    # Set username
    res = runner.invoke(pyaarlo_cli, ["--config", str(cfg_file), "config", "set", "username", "alice@example.com"])
    assert res.exit_code == 0
    assert "alice@example.com" in res.output

    # Set tfa compound spec
    res = runner.invoke(pyaarlo_cli, ["--config", str(cfg_file), "config", "set", "tfa", "push"])
    assert res.exit_code == 0
    assert "tfa='push'" in res.output

    # Show config (masked)
    runner.invoke(pyaarlo_cli, ["--config", str(cfg_file), "config", "set", "password", "supersecret"])
    res = runner.invoke(pyaarlo_cli, ["--config", str(cfg_file), "config", "show"])
    assert res.exit_code == 0
    assert "********" in res.output
    assert "supersecret" not in res.output

    # Show config (unmasked)
    res_unmasked = runner.invoke(pyaarlo_cli, ["--config", str(cfg_file), "config", "show", "--unmask"])
    assert res_unmasked.exit_code == 0
    assert "supersecret" in res_unmasked.output


def test_pyaarlo_config_create_and_update_wizard(tmp_path):
    runner = CliRunner()
    cfg_file = tmp_path / "wizard_config.json"

    # 1. Create with push
    # Inputs: username, password, tfa_type (push), backend (auto), test auth? (no)
    user_inputs = "bob@example.com\nmypassword\npush\nauto\nn\n"
    res = runner.invoke(pyaarlo_cli, ["--config", str(cfg_file), "config", "create"], input=user_inputs)
    assert res.exit_code == 0
    assert cfg_file.is_file()

    from pyaarlo.cli.config import read_config_file
    saved = read_config_file(cfg_file)
    assert saved["username"] == "bob@example.com"
    assert saved["tfa"] == "push"

    # 2. Update to email:imap
    # Inputs:
    # username (enter to keep bob@example.com)
    # keep password? (y)
    # 2fa method (email)
    # email code entry (imap)
    # imap host (enter for default imap.example.com)
    # imap user (enter for bob@example.com)
    # imap pass (imappass)
    # backend (enter for auto)
    # test auth? (n)
    update_inputs = "\ny\nemail\nimap\n\n\nimappass\n\nn\n"
    res_up = runner.invoke(pyaarlo_cli, ["--config", str(cfg_file), "config", "update"], input=update_inputs)
    assert res_up.exit_code == 0

    saved_up = read_config_file(cfg_file)
    assert saved_up["username"] == "bob@example.com"
    assert saved_up["tfa"] == "email:imap"
    assert saved_up["tfa_password"] == "imappass"


def test_pyaarlo_capabilities_help():
    runner = CliRunner()
    result = runner.invoke(pyaarlo_cli, ["capabilities", "--help"])
    assert result.exit_code == 0
    assert "--built-in" in result.output
    assert "--static" in result.output


def test_pyaarlo_capabilities_command():
    from unittest.mock import AsyncMock, MagicMock
    runner = CliRunner()
    mock_dev = MagicMock()
    mock_dev.name = "Front"
    mock_dev.device_id = "cam_front"
    mock_dev.serial_number = "sn_front"
    mock_dev.model_id = "VMC4040"
    mock_dev.interface_version = "i001"
    mock_dev.device_type = "camera"

    mock_arlo = MagicMock()
    mock_arlo._core = MagicMock()
    mock_arlo.stop = AsyncMock()
    mock_arlo.all_devices = [mock_dev]

    doc = {
        "Capabilities": {
            "Automation3.0": {
                "AutomationTriggers": {"motionStart": {}},
                "AutomationActions": {"sirenOn": {}},
            },
            "PowerSource": {
                "Battery": {"batteryTech": ["Rechargeable"]},
            },
            "Streaming": {
                "SIPStreaming": True,
            },
            "PushToTalk": {
                "signal": ["sip"],
                "fullDuplex": True,
            },
        }
    }

    with patch("pyaarlo.cli.main_cmd.create_pyarlo", return_value=mock_arlo):
        with patch("pyaarlo.capabilities.get_capabilities", return_value=doc):
            res = runner.invoke(pyaarlo_cli, ["capabilities", "Front", "--built-in"])
            assert res.exit_code == 0
            assert "Calculated capabilities:" in res.output
            assert "Motion Detection: True [built-in: True]" in res.output
            assert "SIP Streaming: True [built-in: False]" in res.output
            assert "SIP Push-To-Talk: True [built-in: False]" in res.output
            assert "Full Duplex Talk: True [built-in: False]" in res.output


def test_pyaarlo_hass_option(tmp_path):
    import json
    from unittest.mock import AsyncMock, MagicMock

    storage_dir = tmp_path / ".storage"
    storage_dir.mkdir(parents=True)
    entries_file = storage_dir / "core.config.entries"

    sample_entries = {
        "version": 1,
        "key": "core.config.entries",
        "data": {
            "entries": [
                {
                    "domain": "aarlo",
                    "data": {
                        "username": "ha_user@example.com",
                        "password": "ha_password",
                        "tfa": "push"
                    },
                    "options": {}
                }
            ]
        }
    }
    with open(entries_file, "w") as f:
        json.dump(sample_entries, f)

    runner = CliRunner()
    mock_arlo = MagicMock()
    mock_arlo._core = MagicMock()
    mock_arlo.stop = AsyncMock()
    mock_arlo.is_connected = True
    mock_arlo.all_devices = []

    with patch("pyaarlo.cli.main_cmd.create_pyarlo", return_value=mock_arlo) as mock_create:
        res = runner.invoke(pyaarlo_cli, ["--hass-dir", str(tmp_path), "cache", "clear"])
        assert res.exit_code == 0
        # Check that cache path cleared is in tmp_path/.aarlo
        assert str(tmp_path / ".aarlo") in res.output

        # Test --hass as pure flag followed by command
        with patch("pyaarlo.cli.common.load_config", return_value={}) as mock_load:
            res_flag = runner.invoke(pyaarlo_cli, ["--hass", "cache", "clear"])
            assert res_flag.exit_code == 0
            mock_load.assert_called_with({}, None, "/config")


def test_pyaarlo_siren_cli():
    from unittest.mock import AsyncMock, MagicMock
    runner = CliRunner()

    # 1. Help text
    res = runner.invoke(pyaarlo_cli, ["siren", "--help"])
    assert res.exit_code == 0
    assert "turn-on" in res.output
    assert "turn-off" in res.output
    assert "on" in res.output
    assert "off" in res.output

    # 2. Siren commands with mock
    mock_siren = MagicMock()
    mock_siren.name = "Front Siren"
    mock_siren.parent_name = "Front"
    mock_siren.device_id = "SIREN-01"
    mock_siren.turn_on = AsyncMock()
    mock_siren.turn_off = AsyncMock()

    mock_arlo = MagicMock()
    mock_arlo._core = MagicMock()
    mock_arlo.stop = AsyncMock()
    mock_arlo.sirens = [mock_siren]

    with patch("pyaarlo.cli.main_cmd.create_pyarlo", return_value=mock_arlo):
        # Turn on by parent name "Front"
        res_on = runner.invoke(pyaarlo_cli, ["siren", "on", "Front", "-d", "120", "-v", "5"])
        assert res_on.exit_code == 0
        assert "[Front Siren] Turned ON" in res_on.output
        mock_siren.turn_on.assert_called_once_with(duration=120, volume=5)

        # Turn off by siren name "Front Siren"
        res_off = runner.invoke(pyaarlo_cli, ["siren", "off", "Front Siren"])
        assert res_off.exit_code == 0
        assert "[Front Siren] Turned OFF" in res_off.output
        mock_siren.turn_off.assert_called_once()

        # Turn on all
        mock_siren.turn_on.reset_mock()
        res_all = runner.invoke(pyaarlo_cli, ["siren", "on", "all"])
        assert res_all.exit_code == 0
        assert "[Front Siren] Turned ON" in res_all.output
        mock_siren.turn_on.assert_called_once()


def test_pyaarlo_tfa_factors_command():
    from unittest.mock import AsyncMock, MagicMock

    arlo = MagicMock()
    arlo.tfa_factors = AsyncMock(return_value=[
        {"factorId": "fid-1", "factorType": "PUSH", "factorRole": "SECONDARY", "factorNickname": "Pixel 9"},
    ])
    arlo.stop = AsyncMock()
    runner = CliRunner()
    with patch("pyaarlo.cli.main_cmd.create_pyarlo", AsyncMock(return_value=arlo)):
        result = runner.invoke(pyaarlo_cli, ["-u", "user@example.com", "-p", "pw", "tfa-factors"])
    assert result.exit_code == 0, result.output
    assert "Pixel 9" in result.output
    assert "factor-id: fid-1" in result.output
    arlo.stop.assert_awaited_once_with(logout=False)


def test_pyaarlo_login_factor_id_option():
    runner = CliRunner()
    result = runner.invoke(pyaarlo_cli, ["login", "--help"])
    assert result.exit_code == 0
    assert "--factor-id" in result.output


def test_pyaarlo_light_cli():
    from unittest.mock import AsyncMock, MagicMock
    runner = CliRunner()

    # 1. Help text
    res = runner.invoke(pyaarlo_cli, ["light", "--help"])
    assert res.exit_code == 0
    assert "turn-on" in res.output
    assert "turn-off" in res.output
    assert "brightness" in res.output

    # 2. Mock Arlo & light
    mock_arlo = MagicMock()
    mock_light = MagicMock()
    mock_light.name = "Front Spotlight"
    mock_light.parent_name = "Front"
    mock_light.device_id = "LIGHT-01"
    mock_light.turn_on = AsyncMock()
    mock_light.turn_off = AsyncMock()
    mock_light.set_brightness = AsyncMock()

    mock_arlo.lights = [mock_light]
    mock_arlo.stop = AsyncMock()

    with patch("pyaarlo.cli.main_cmd.create_pyarlo", return_value=mock_arlo):
        # Turn on by parent name "Front" with brightness
        res_on = runner.invoke(pyaarlo_cli, ["light", "on", "Front", "-b", "200"])
        assert res_on.exit_code == 0
        assert "Turned ON" in res_on.output
        mock_light.turn_on.assert_called_once_with(brightness=200)

        # Set brightness
        res_bright = runner.invoke(pyaarlo_cli, ["light", "brightness", "150", "Front"])
        assert res_bright.exit_code == 0
        assert "Brightness set to 150" in res_bright.output
        mock_light.set_brightness.assert_called_once_with(150)

        # Turn off by light name "Front Spotlight"
        res_off = runner.invoke(pyaarlo_cli, ["light", "off", "Front Spotlight"])
        assert res_off.exit_code == 0
        assert "Turned OFF" in res_off.output
        mock_light.turn_off.assert_called_once()

        # Turn on all
        mock_light.turn_on.reset_mock()
        res_all = runner.invoke(pyaarlo_cli, ["light", "on", "all"])
        assert res_all.exit_code == 0
        mock_light.turn_on.assert_called_once()


def test_monitor_json_binary_attributes_and_raw_packets():
    import json
    from unittest.mock import AsyncMock, MagicMock

    camera = MagicMock(device_id="camera1")
    camera.name = "Door"
    arlo = MagicMock(cameras=[camera], stop=AsyncMock())

    async def send_events():
        callback = camera.add_attr_callback.call_args.args[1]
        callback(camera, "presignedLastImageData", b"jpeg")
        callback(camera, "motionDetected", True)
        raw = arlo._core.be.add_any_listener.call_args.args[0]
        raw("test", {"data": [bytearray(b"image"), 42]})

    with (
        patch("pyaarlo.cli.monitor_cmd.create_pyarlo", return_value=arlo),
        patch("asyncio.Event.wait", side_effect=send_events),
        patch("pyaarlo.cli.common.load_config", return_value={}),
    ):
        result = CliRunner().invoke(monitor_cli, ["--raw", "--json"])
    assert result.exit_code == 0, result.exception
    image, motion, packet = map(json.loads, result.stdout.splitlines())
    assert image["value"] == "<bytes len=4>"
    assert motion["value"] is True
    assert packet["event"]["data"] == ["<bytes len=5>", 42]


def test_monitor_and_utils_hass_option(tmp_path):
    import json
    from unittest.mock import AsyncMock, MagicMock
    from pyaarlo.cli.monitor_cmd import cli as monitor_cli
    from pyaarlo.cli.utils_cmd import cli as utils_cli

    storage_dir = tmp_path / ".storage"
    storage_dir.mkdir(parents=True)
    entries_file = storage_dir / "core.config.entries"

    sample_entries = {
        "version": 1,
        "key": "core.config.entries",
        "data": {
            "entries": [
                {
                    "domain": "aarlo",
                    "data": {
                        "username": "ha_user@example.com",
                        "password": "ha_password",
                        "tfa": "push",
                    },
                    "options": {},
                }
            ]
        },
    }
    with open(entries_file, "w") as f:
        json.dump(sample_entries, f)

    runner = CliRunner()
    mock_arlo = MagicMock()
    mock_arlo._core = MagicMock()
    mock_arlo.stop = AsyncMock()
    mock_arlo.is_connected = True
    mock_arlo.base_stations = []
    mock_arlo.cameras = []
    mock_arlo.lights = []
    mock_arlo.doorbells = []
    mock_arlo.sensors = []
    mock_arlo.locations = []

    with patch("pyaarlo.cli.monitor_cmd.create_pyarlo", return_value=mock_arlo):
        with patch("asyncio.Event.wait", new_callable=AsyncMock):
            res = runner.invoke(monitor_cli, ["--hass-dir", str(tmp_path), "--compact"])
            assert res.exit_code == 0
            with patch("pyaarlo.cli.common.load_config", return_value={}) as mock_load:
                res_flag = runner.invoke(monitor_cli, ["--hass", "--compact"])
                assert res_flag.exit_code == 0
                mock_load.assert_called_with({}, None, "/config")

    with patch("pyaarlo.cli.utils_cmd.create_pyarlo", return_value=mock_arlo):
        res = runner.invoke(utils_cli, ["dump", "--hass-dir", str(tmp_path)])
        assert res.exit_code == 0

    with patch("pyaarlo.cli.utils_cmd.load_cache", return_value={"devices": []}):
        res = runner.invoke(utils_cli, ["anonymize", "--hass-dir", str(tmp_path)], input="hello test")
        assert res.exit_code == 0


def test_pyaarlo_list_access_display():
    from unittest.mock import patch
    from click.testing import CliRunner
    from pyaarlo.cli.main_cmd import cli as pyaarlo_cli

    runner = CliRunner()
    mock_cache = {
        "timestamp": 1234567890.0,
        "devices": [
            {
                "name": "Owner Cam",
                "id": "DEV-1",
                "type": "camera",
                "model_id": "VMC4041P",
                "interface_version": "i003",
                "serial_number": "SN1",
                "is_shared": False,
                "has_access_rights": True,
                "user_role": "ADMIN",
            },
            {
                "name": "Shared Restricted Light",
                "id": "DEV-2",
                "type": "light",
                "model_id": "AL1101",
                "serial_number": "SN2",
                "is_shared": True,
                "has_access_rights": False,
                "user_role": "GUEST",
            },
        ],
        "locations": [],
    }

    with patch("pyaarlo.cli.main_cmd.load_cache", return_value=mock_cache):
        with patch("pyaarlo.cli.main_cmd.is_cache_stale", return_value=False):
            # 1. Standard list
            res = runner.invoke(pyaarlo_cli, ["list", "devices"])
            assert res.exit_code == 0
            assert "Access:        Owner" in res.output
            assert "Interface:     i003" in res.output
            assert "Interface:     —" in res.output  # Older cache entry
            assert "Access:        Shared (GUEST - Restricted: No Access Rights ⚠️)" in res.output

            # 2. Compact list
            res_compact = runner.invoke(pyaarlo_cli, ["list", "devices", "--compact"])
            assert res_compact.exit_code == 0
            assert "Access: GUEST ⚠️" in res_compact.output

            # 3. Status warning
            with patch("pyaarlo.cli.main_cmd.get_auth_status", return_value={"username": "test", "session_valid": True, "browser_trust_valid": True}):
                res_status = runner.invoke(pyaarlo_cli, ["login", "--status"])
                assert res_status.exit_code == 0
                assert "⚠️  Warning: 1 shared device(s) lack 'Allow Access Rights'" in res_status.output
                assert "Shared Restricted Light" in res_status.output


def test_pyaarlo_location_and_device_mode_cli():
    import json
    from unittest.mock import AsyncMock, MagicMock

    runner = CliRunner()

    mock_base = MagicMock()
    mock_base.name = "SmartHub"
    mock_base.device_id = "HUB-123"
    mock_base.model_id = "VMB4540"
    mock_base.device_type = "basestation"
    mock_base.mode = "Home"

    mock_cam = MagicMock()
    mock_cam.name = "Front Cam"
    mock_cam.device_id = "CAM-123"
    mock_cam.parent_id = "HUB-123"
    mock_cam.device_type = "camera"
    mock_cam.mode = "Home"

    mock_loc = MagicMock()
    mock_loc.name = "Home"
    mock_loc.device_id = "LOC-123"
    mock_loc.mode = "custom"
    mock_loc.is_custom_mode = True
    mock_loc.device_ids = ["HUB-123"]
    mock_loc.active_custom_modes = {"HUB-123": "Home"}
    mock_loc.custom_modes_for_device.return_value = {"Home": "uuid-home", "armed": "armed"}
    mock_loc.active_custom_mode.return_value = "Home"
    mock_loc.update_mode = AsyncMock()
    mock_loc.set_mode = AsyncMock(return_value=True)

    mock_arlo = MagicMock()
    mock_arlo.locations = [mock_loc]
    mock_arlo.base_stations = [mock_base]
    mock_arlo.cameras = [mock_cam]
    mock_arlo.doorbells = []
    mock_arlo.stop = AsyncMock()

    with patch("pyaarlo.cli.main_cmd.create_pyarlo", return_value=mock_arlo):
        # 1. location get-mode
        res = runner.invoke(pyaarlo_cli, ["location", "get-mode"])
        assert res.exit_code == 0
        assert "Active Mode: custom" in res.output
        assert "SmartHub (HUB-123): Home" in res.output

        # 2. location get-mode --json
        res_json = runner.invoke(pyaarlo_cli, ["location", "get-mode", "--json"])
        assert res_json.exit_code == 0
        parsed = json.loads(res_json.output)
        assert parsed["mode"] == "custom"
        assert parsed["devices"] == {"HUB-123": "Home"}

        # 3. device get-mode SmartHub
        res_dev = runner.invoke(pyaarlo_cli, ["device", "get-mode", "SmartHub"])
        assert res_dev.exit_code == 0
        assert "Device:        SmartHub (HUB-123)" in res_dev.output
        assert "Active Mode:   Home" in res_dev.output
        assert "Home (UUID: uuid-home)" in res_dev.output

        # 4. device get-mode Front Cam (child device showing parent hub)
        res_cam = runner.invoke(pyaarlo_cli, ["device", "get-mode", "Front Cam"])
        assert res_cam.exit_code == 0
        assert "Parent Hub:    SmartHub (HUB-123)" in res_cam.output

        # 5. device set-mode Front Cam without --allow-hub warns user
        res_warn = runner.invoke(pyaarlo_cli, ["device", "set-mode", "Front Cam", "armed"])
        assert res_warn.exit_code == 1
        assert "Notice: 'Front Cam' is attached to SmartHub 'SmartHub'" in res_warn.output
        assert "--allow-hub" in res_warn.output

        # 6. device set-mode Front Cam with --allow-hub sets SmartHub mode
        mock_loc.active_custom_mode.return_value = "armed"
        res_set = runner.invoke(pyaarlo_cli, ["device", "set-mode", "Front Cam", "armed", "--allow-hub"])
        assert res_set.exit_code == 0
        assert "Success: [SmartHub] Mode changed to 'armed'" in res_set.output
        mock_loc.set_mode.assert_called_with("armed", force=False, device_id="HUB-123")

        # 7. Refuses device set-mode when location is in standard mode
        mock_loc.is_custom_mode = False
        mock_loc.mode = "armHome"
        res_std = runner.invoke(pyaarlo_cli, ["device", "set-mode", "SmartHub", "armed"])
        assert res_std.exit_code == 1
        assert "currently in standard mode 'armHome'" in res_std.output

        # 8. Refuses device set-mode when mode is not a valid custom mode for that device
        mock_loc.is_custom_mode = True
        mock_loc.mode = "custom"
        res_inv = runner.invoke(pyaarlo_cli, ["device", "set-mode", "SmartHub", "night_mode"])
        assert res_inv.exit_code == 1
        assert "is not a valid custom mode" in res_inv.output
