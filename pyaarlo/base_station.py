import asyncio
import pprint
import time
from datetime import datetime, timedelta
from typing import Any

from .constant import (
    AUTOMATION_PATH,
    CONNECTION_KEY,
    DEFAULT_MODES,
    DEFINITIONS_PATH,
    MODE_ID_TO_NAME_KEY,
    MODE_IS_SCHEDULE_KEY,
    MODE_KEY,
    MODE_NAME_TO_ID_KEY,
    MODE_UPDATE_INTERVAL,
    MODEL_BABY,
    MODEL_GO,
    RATLS_DOWNLOAD_PATH,
    RATLS_LIBRARY_PATH,
    RESTART_PATH,
    SCHEDULE_KEY,
    SIREN_STATE_KEY,
    TIMEZONE_KEY,
)
from .core import ArloCore
from .device import ArloDevice
from .media import ArloMediaLibrary, ArloVideo
from .objects import ArloObjects
from .ratls import ArloRatls
from .utils import time_to_arlotime
from .capabilities import ArloCapabilities


day_of_week = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su", "Mo"]


class ArloBaseStation(ArloDevice):
    def __init__(self, name: str, core: ArloCore, objs: ArloObjects, attrs):
        super().__init__(name, core, objs, attrs)
        self._ml = None
        self._refresh_rate = 15
        self._schedules = None
        self._last_update = 0
        self._ratls = None
        self._offline_warned: bool = False

    def _id_to_name(self, mode_id):
        return self._load([MODE_ID_TO_NAME_KEY, mode_id], None)

    def _id_is_schedule(self, mode_id):
        return self._load([MODE_IS_SCHEDULE_KEY, mode_id.lower()], False)

    def _name_to_id(self, mode_name):
        return self._load([MODE_NAME_TO_ID_KEY, mode_name.lower()], None)

    def _parse_modes(self, modes):
        for mode in modes:
            mode_id = mode.get("id", None)
            mode_name = mode.get("name", "")
            if mode_name == "":
                mode_name = mode.get("type", "")
                if mode_name == "":
                    mode_name = mode_id
            if mode_id and mode_name != "":
                self.debug(mode_id + "<=M=>" + mode_name)
                self._save([MODE_ID_TO_NAME_KEY, mode_id], mode_name)
                self._save([MODE_NAME_TO_ID_KEY, mode_name.lower()], mode_id)
                self._save([MODE_IS_SCHEDULE_KEY, mode_id.lower()], False)
                self._save([MODE_IS_SCHEDULE_KEY, mode_name.lower()], False)

    def schedule_to_modes(self):
        if self._schedules is None:
            return []

        now = time.localtime()
        day = day_of_week[now.tm_wday]
        minute = (now.tm_hour * 60) + now.tm_min
        for schedule in self._schedules:
            if not schedule.get("enabled", False):
                continue
            for action in schedule.get("schedule", []):
                if day in action.get("days", []):
                    start = action.get("startTime", 65535)
                    duration = action.get("duration", 65536)
                    if start <= minute < (start + duration):
                        modes = action.get("startActions", {}).get("enableModes", None)
                        if modes:
                            self.debug("schdule={}".format(modes[0]))
                            return modes

        # If nothing in schedule we are disarmed.
        return ['mode0']

    def _parse_schedules(self, schedules):
        self._schedules = schedules
        for schedule in schedules:
            schedule_id = schedule.get("id", None)
            schedule_name = schedule.get("name", "")
            if schedule_name == "":
                schedule_name = schedule_id
            if schedule_id and schedule_name != "":
                self.debug(schedule_id + "<=S=>" + schedule_name)
                self._save([MODE_ID_TO_NAME_KEY, schedule_id], schedule_name)
                self._save([MODE_NAME_TO_ID_KEY, schedule_name.lower()], schedule_id)
                self._save([MODE_IS_SCHEDULE_KEY, schedule_id.lower()], True)
                self._save([MODE_IS_SCHEDULE_KEY, schedule_name.lower()], True)

    def _set_mode_or_schedule(self, event):

        # schedule on or off?
        schedule_ids = event.get("activeSchedules", [])
        if schedule_ids:
            self.debug(self.name + " schedule change " + schedule_ids[0])
            schedule_name = self._id_to_name(schedule_ids[0])
            self._save_and_do_callbacks(SCHEDULE_KEY, schedule_name)
        else:
            self.debug(self.name + " schedule cleared ")
            self._save_and_do_callbacks(SCHEDULE_KEY, None)

        # mode present? we just set to that one... If no mode but schedule then
        # try to parse that out
        mode_ids = event.get("activeModes", [])
        if not mode_ids and schedule_ids:
            self.debug(self.name + " mode change (via schedule) ")
            self.vdebug(self.name + " schedules: " + pprint.pformat(self._schedules))
            mode_ids = self.schedule_to_modes()
        if mode_ids:
            self.debug(self.name + " mode change " + mode_ids[0])
            mode_name = self._id_to_name(mode_ids[0])
            self._save_and_do_callbacks(MODE_KEY, mode_name)

    async def _event_handler(self, resource, event):
        self.debug(self.name + " BASE got " + resource)

        # V3: feedNotification carries activeMode name - update MODE_KEY so
        # hass-aarlo can reflect the correct state in the alarm control panel.
        if resource == "feedNotification":
            active_mode = event.get("activeMode", None)
            if active_mode:
                self._save_and_do_callbacks(MODE_KEY, active_mode)

        # modes on base station
        elif resource == "modes":
            props = event.get("properties", {})

            # list of modes - recheck?
            self.debug("modes")

            # mode change?
            if "activeMode" in props:
                mode_name = self._id_to_name(props["activeMode"])
                self._save_and_do_callbacks(MODE_KEY, mode_name)
            elif "active" in props:
                mode_name = self._id_to_name(props["active"])
                self._save_and_do_callbacks(MODE_KEY, mode_name)

        # Base station mode change.
        # These come in per device and can arrive multiple times per state
        # change. We limit the updates to once per MODE_UPDATE_INTERVAL
        # seconds. Arlo doesn't send a "schedule changed" notification so we
        # re-fetch that information before testing the mode.
        elif resource == "states":
            now = time.monotonic()
            if now < self._last_update + MODE_UPDATE_INTERVAL:
                return
            self._last_update = now
            self.debug("state change")
            await self.update_modes()
            await self.update_mode()

        # mode change?
        elif resource == "activeAutomations":
            self._set_mode_or_schedule(event)

        # schedule has changed, so reload
        elif resource == "automationRevisionUpdate":
            await self.update_modes()

        # pass on to lower layer
        else:
            super()._event_handler(resource, event)

    @property
    def _modes_version(self):
        if self._core.cfg.mode_api.lower() == "v1":
            self.vdebug("forced v1 api")
            return 1
        if self._core.cfg.mode_api.lower() == "v2":
            self.vdebug("forced v2 api")
            return 2
        if self._core.cfg.mode_api.lower() == "v3":
            self.vdebug("forced v3 api")
            return 3
        if self._core.be.multi_location:
            self.vdebug("multilocation, deduced v3 api")
            return 3
        if (
            self.model_id == MODEL_BABY
            or self.model_id == MODEL_GO
            or self.device_type == "arloq"
            or self.device_type == "arloqs"
        ):
            self.vdebug("deduced v1 api")
            return True
        self.vdebug("deduced v2 api")
        return 2

    @property
    def _v1_modes(self):
        return self._modes_version == 1

    @property
    def _v2_modes(self):
        return self._modes_version == 2

    @property
    def _v3_modes(self):
        return self._modes_version == 3

    @property
    def available_modes(self):
        """Returns string list of available modes.

        For example:: ``['disarmed', 'armed', 'home']``
        """
        return list(self.available_modes_with_ids.keys())

    @property
    def available_modes_with_ids(self):
        """Returns dictionary of available modes mapped to Arlo ids.

        For example:: ``{'armed': 'mode1','disarmed': 'mode0','home': 'mode2'}``
        """
        modes = {}
        for key, mode_id in self._load_matching([MODE_NAME_TO_ID_KEY, "*"]):
            modes[key.split("/")[-1]] = mode_id
        if not modes:
            modes = DEFAULT_MODES
        return modes

    @property
    def mode(self) -> str:
        """Returns the current mode."""
        return self._load(MODE_KEY, "unknown")

    @mode.setter
    def mode(self, mode_name: str) -> None:
        """Set the base station mode (sync wrapper).
        """
        self._core.tasks.run_now(self.set_mode, mode_name=mode_name)

    async def set_mode(self, mode_name):
        """Set the base station mode.

        **Note:** Setting mode has been known to hang, method includes code to
        keep retrying.

        :param mode_name: mode to use, as returned by available_modes:
        """
        if self._v3_modes:
            # In V3, modes are managed at the location level - delegate to the
            # corresponding location. gatewayDeviceIds may include a userId prefix
            # (e.g. "userId_deviceId"), so we match by suffix.
            for location in self._objs.locations:
                for gid in location._device_ids:
                    if gid == self.device_id or gid.endswith("_" + self.device_id):
                        force = (self.mode != mode_name)
                        self.debug(f"V3: delegating mode={mode_name} to location {location.name} (force={force})")
                        return await location.set_mode(mode_name, force=force, device_id=self.device_id)
            self.debug(f"V3: no location found for base {self.device_id}, ignoring mode change")
            return

        # Actually passed a mode?
        mode_id = None
        real_mode_name = self._id_to_name(mode_name)
        if real_mode_name:
            self.debug(f"passed an ID({mode_name}), converting it")
            mode_id = mode_name
            mode_name = real_mode_name

        # Need to change?
        if self.mode == mode_name:
            self.debug("no mode change needed")
            return

        if mode_id is None:
            mode_id = self._name_to_id(mode_name)
        if mode_id:

            # Need to change?
            if self.mode == mode_id:
                self.debug("no mode change needed (id)")
                return

            if not self._v3_modes:
                # Schedule or mode? Manually set schedule key.
                if self._id_is_schedule(mode_id):
                    active = "activeSchedules"
                    inactive = "activeModes"
                    self._save_and_do_callbacks(SCHEDULE_KEY, mode_name)
                else:
                    active = "activeModes"
                    inactive = "activeSchedules"
                    self._save_and_do_callbacks(SCHEDULE_KEY, None)

            # Post change.
            self.debug(self.name + ":new-mode=" + mode_name + ",id=" + mode_id)
            if self._v1_modes:
                await self._core.be.notify(
                    device_id=self.device_id,
                    xcloud_id=self.xcloud_id,
                    body={
                        "action": "set",
                        "resource": "modes",
                        "publishResponse": True,
                        "properties": {"active": mode_id},
                    },
                )
            elif self._v2_modes:
                # This is complicated... Setting a mode can fail and setting a mode can be sync or async.
                # This code tried 3 times to set the mode with attempts to reload the devices between
                # attempts to try and kick Arlo. In async mode the first set works in the current thread,
                # subsequent ones run in the background. In sync mode it the same. Sorry.
                async def _set_mode_v2_cb(attempt):
                    self.debug("v2 arming")
                    params = {
                        "activeAutomations": [
                            {
                                "deviceId": self.device_id,
                                "timestamp": time_to_arlotime(),
                                active: [mode_id],
                                inactive: [],
                            }
                        ]
                    }
                    if attempt < 4:
                        tid = "(modes:{}|activeAutomations)".format(self.device_id)
                        body = await self._core.be.post(
                            AUTOMATION_PATH,
                            params=params,
                            raw=True,
                            tid=tid,
                            wait_for=None,
                        )
                        if body is not None:
                            if (
                                body.get("success", False) is True
                                or body.get("resource", "") == "modes"
                                or body.get("resource", "") == "activeAutomations"
                            ):
                                return
                        self._core.log.warning(
                            "attempt {0}: error in response when setting mode=\n{1}".format(
                                attempt, pprint.pformat(body)
                            )
                        )
                        self.debug(
                            "Fetching device list (hoping this will fix arming/disarming)"
                        )
                        await self._core.be.devices()
                        if self._core.cfg.inline_mode:
                            self.debug("trying again, but inline")
                            await _set_mode_v2_cb(attempt=attempt + 1)
                        else:
                            self._core.tasks.run_now(_set_mode_v2_cb, attempt=attempt + 1)
                        return

                    self._core.log.error("Failed to set mode.")
                    self.debug(
                        "Giving up on setting mode! Session headers=\n{}".format(
                            pprint.pformat(self._core.be.session.headers)
                        )
                    )
                    self.debug(
                        "Giving up on setting mode! Session cookies=\n{}".format(
                            pprint.pprint(self._core.be.session.cookies)
                        )
                    )

                await _set_mode_v2_cb(1)
            else:
                await self._core.be.notify(
                    device_id=self.device_id,
                    xcloud_id=self.xcloud_id,
                    body={
                        "action": "set",
                        "resource": "modes",
                        "publishResponse": True,
                        "properties": {"active": mode_id},
                    })

        else:
            self._core.log.warning(
                "{0}: mode {1} is unrecognised".format(self.name, mode_name)
            )

    async def update_mode(self):
        """Check and update the base's current mode."""
        now = time.monotonic()
        # use task manager's loop or handle locking if needed
        self._last_update = now

        if not self._v3_modes:
            data = await self._core.be.get(AUTOMATION_PATH)
            if data:
                for mode in data:
                    if mode.get("uniqueId", "") == self.unique_id:
                        self._set_mode_or_schedule(mode)

    async def update_modes(self, initial=False):
        """Get and update the available modes for the base."""
        if self._v1_modes:
            # Work around slow arlo connections.
            if initial and self._core.cfg.inline_mode:
                await asyncio.sleep(5)
            resp = await self._core.be.notify(
                device_id=self.device_id,
                xcloud_id=self.xcloud_id,
                body={"action": "get", "resource": "modes", "publishResponse": False},
                wait_for="event",
            )
            if resp is not None:
                props = resp.get("properties", {})
                self._parse_modes(props.get("modes", []))
            else:
                self._core.log.error("unable to read mode, try forcing v2")
        elif self._v2_modes:
            modes = await self._core.be.get(
                DEFINITIONS_PATH + "?uniqueIds={}".format(self.unique_id)
            )
            if modes is not None:
                modes = modes.get(self.unique_id, {})
                self._parse_modes(modes.get("modes", []))
                self._parse_schedules(modes.get("schedules", []))
                self._save(TIMEZONE_KEY, modes.get("olsonTimeZone", None))
            else:
                self._core.log.error("failed to read modes (v2)")
        else:
            self.debug("V3Modes - None on BaseStation")
            curr_location = None
            for location in self._objs.locations:
                for device_id in location.device_ids:
                    if device_id == self.unique_id:
                        curr_location = location
                        break
                if curr_location is not None:
                    break
            if curr_location:
                await curr_location.update_mode()

    async def update_states(self):
        """Get device state from 'old' style base stations.
        Most new devices return their state from the the devices URL but we
        need to query the original base stations for their child states.
        """
        # Only do work on 'old' style base stations
        if self.device_type == 'basestation' or self.device_type == 'arlobridge':
            self.debug("updating state")
            await self._core.be.notify(
                device_id=self.device_id,
                xcloud_id=self.xcloud_id,
                body={
                    "action": "get",
                    "resource": "devices",
                    "publishResponse": False,
                },
                wait_for="response",
            )

    @property
    def schedule(self):
        """Returns current schedule name or `None` if no schedule active."""
        return self._load(SCHEDULE_KEY, None)

    @property
    def on_schedule(self):
        """Returns `True` is base station is running a schedule."""
        return self.schedule is not None

    @property
    def refresh_rate(self):
        return self._refresh_rate

    @refresh_rate.setter
    def refresh_rate(self, value):
        if isinstance(value, (int, float)):
            self._refresh_rate = value

    @property
    def siren_state(self):
        """Returns the current siren state (`on` or `off`)."""
        return self._load(SIREN_STATE_KEY, "off")

    @siren_state.setter
    def siren_state(self, state: str | bool):
        self._core.tasks.run_now(self.set_siren_state, state=state)

    async def set_siren_state(self, state: str | bool, duration=300, volume=8):
        """Set base station siren state."""
        if state in ("on", True):
            await self.siren_on(duration=duration, volume=volume)
        else:
            await self.siren_off()

    async def siren_on(self, duration=300, volume=8):
        """Turn base siren on.

        Does nothing if base doesn't support sirens.

        :param duration: how long, in seconds, to sound for
        :param volume: how long, from 1 to 8, to sound
        """
        body = {
            "action": "set",
            "resource": "siren",
            "publishResponse": True,
            "properties": {
                "sirenState": "on",
                "duration": int(duration),
                "volume": int(volume),
                "pattern": "alarm",
            },
        }
        self.debug(str(body))
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def siren_off(self):
        """Turn base siren off.

        Does nothing if base doesn't support sirens.
        """
        body = {
            "action": "set",
            "resource": "siren",
            "publishResponse": True,
            "properties": {"sirenState": "off"},
        }
        self.debug(str(body))
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def restart(self):
        params = {"deviceId": self.device_id}
        tid = "diagnostics:{}".format(self.device_id)
        if (
            await self._core.be.post(RESTART_PATH, params=params, tid=tid, wait_for=None)
            is None
        ):
            self.debug("RESTART didnt send")

    def _handle_ping_error(self, body: dict[str, Any]) -> bool:
        """Handle ping error responses, suppressing repeated offline warnings."""
        raw_data = body.get("data")
        data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
        err_code = data.get("error")
        err_msg = str(data.get("message", "")).lower()

        raw_meta = body.get("meta")
        if err_code is None and isinstance(raw_meta, dict):
            err_code = raw_meta.get("error", raw_meta.get("code"))
            err_msg = str(raw_meta.get("message", "")).lower()

        is_offline = (
            str(err_code) == "2059"
            or "device is offline" in err_msg
            or "2059" in err_msg
        )
        if is_offline:
            if not self._offline_warned:
                self._offline_warned = True
                return False
            return True
        return False

    async def _ping_and_check_reply(self):
        body = {
            "action": "set",
            "resource": self._core.be.sub_id,
            "publishResponse": False,
            "properties": {"devices": [self.device_id]},
        }
        self.debug("pinging {}".format(self.name))
        if await self._core.be.notify(
                device_id=self.device_id,
                xcloud_id=self.xcloud_id,
                body=body,
                wait_for="response",
                on_error=self._handle_ping_error,
        ) is None:
            self._save_and_do_callbacks(CONNECTION_KEY, "unavailable")
        else:
            self._offline_warned = False
            self._save_and_do_callbacks(CONNECTION_KEY, "available")

    async def ping(self):
        await self._ping_and_check_reply()

    @property
    def state(self):
        if self.is_unavailable:
            return "unavailable"
        return "available"

    def has_capability(self, cap) -> bool:
        supports = ArloCapabilities.check_base_station_supports(self, cap)
        self.vdebug(f"supports {cap} is {supports}")
        return supports

    async def build_ratls(self, public=False, force=False):
        if not self._ratls:
            self._ratls = ArloRatls(self._core, self, public=public)
        await self._ratls.start(force=force)

    async def keep_ratls_open(self):
        if self._ratls:
            self.debug("refreshing ratls for {}".format(self.name))
            await self._ratls.open_port()

    async def build_media_library(self):
        self._ml = ArloBaseStationMediaLibrary(self._core, self._objs, self)
        await self._ml.load()

    @property
    def ml(self):
        return self._ml

    @property
    def ratls(self):
        return self._ratls


class ArloBaseStationVideo(ArloVideo):
    """A video directly from the base station.
    """

    _base: ArloBaseStation

    def __init__(self, attrs, camera, base: ArloBaseStation):
        super().__init__(attrs, camera)

        self._base = base

    async def download_video(self, filename=None):
        if not self._base.ratls:
            return False

        video_url = f"{RATLS_DOWNLOAD_PATH}/{self.video_url}"
        content = await self._base.ratls.get(video_url, raw=True)
        if content is None:
            return False

        if filename:
            with open(filename, "wb") as data:
                data.write(content)
        return True

    @property
    def created_at(self):
        """Returns date video was created, adjusted to ms"""
        timestamp = super().created_at
        if timestamp:
            return timestamp * 1000
        return None


class ArloBaseStationMediaLibrary(ArloMediaLibrary):
    """Arlo Media Library for Base Stations
    """

    _base: ArloBaseStation

    def __init__(self, core: ArloCore, objs: ArloObjects, base: ArloBaseStation):
        super().__init__(core, objs)

        self._base = base

    async def _fetch_library(self, date_from, date_to):
        """Fetch the library from the device.
        """
        if not self._base.ratls:
            return []

        results = []
        d_start = datetime.strptime(date_from, "%Y%m%d")
        d_end = datetime.strptime(date_to, "%Y%m%d")
        delta = (d_end - d_start).days

        # Query each date individually across the range
        for i in range(max(0, delta + 1)):
            date = (d_start + timedelta(days=i)).strftime("%Y%m%d")
            for camera in self._objs.cameras:
                if camera.parent_id == self._base.device_id or camera.device_id == self._base.device_id:
                    data = await self._base.ratls.get(f"{RATLS_LIBRARY_PATH}/{date}/{date}/{camera.device_id}")
                    if data and isinstance(data, dict) and "data" in data and isinstance(data["data"], list):
                        results += data["data"]

        return results

    def _create_video(self, video, camera):
        """Build the video object.

        Add base device to the video.
        """
        return ArloBaseStationVideo(video, camera, self._base)


