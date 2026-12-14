from __future__ import annotations

import asyncio
import base64
import datetime
import inspect
import pprint
import threading
import time
from typing import Any, List, Union

from .constant import (
    BLANK_IMAGE,
    FAST_REFRESH_INTERVAL,
    FEED_DEVICE_METADATA_PATH_FORMAT,
    FEED_ITEM_PATH_FORMAT,
    FEED_LABELS_PATH_FORMAT,
    FEED_METADATA_PATH_FORMAT,
    PING_CAPABILITY,
    SLOW_REFRESH_INTERVAL,
    TOTAL_BELLS_KEY,
    TOTAL_CAMERAS_KEY,
    TOTAL_LIGHTS_KEY,
    LOCATIONS_PATH_FORMAT,
    LOCATIONS_EMERGENCY_PATH,
    VALID_DEVICE_STATES,
)
from .base_station import ArloBaseStation
from .camera import ArloCamera
from .core import ArloCore
from .core.backend import ArloBackEnd, LoginStep
from .core.task_manager import ArloTaskManager
from .core.cfg import ArloCfg
from .core.logger import ArloLogger
from .core.storage import ArloStorage
from .device import ArloDevice
from .doorbell import ArloDoorBell
from .light import ArloLight
from .location import ArloLocation
from .login import ArloLogin
from .media import ArloMediaLibrary, MediaFileInfo, extract_base_dir_from_format, format_bytes, prune_media_files, scan_prunable_media
from .object import ArloObject
from .objects import ArloObjects
from .sensor import ArloSensor
from .siren import ArloSiren
from .capabilities import ArloTypes, is_resource, supports_spotlight, supports_floodlight
from .utils import time_to_arlotime


__version__ = "0.9.0-beta.10"


class FeedMetadataError(Exception):
    """Raised when an Arlo Feed metadata response cannot be used."""

    def __init__(
        self,
        message: str,
        http_status: int | None = None,
        response_type: str | None = None,
        response_keys: tuple[str, ...] | None = None,
        meta_code: int | None = None,
        meta_error: int | None = None,
    ) -> None:
        self.http_status = http_status
        self.response_type = response_type
        self.response_keys = response_keys
        self.meta_code = meta_code
        self.meta_error = meta_error

        details = []
        if http_status is not None:
            details.append("http_status={}".format(http_status))
        if response_type is not None:
            details.append("response_type={}".format(response_type))
        if response_keys is not None:
            details.append("response_keys={}".format(",".join(response_keys)))
        if meta_code is not None:
            details.append("meta_code={}".format(meta_code))
        if meta_error is not None:
            details.append("meta_error={}".format(meta_error))

        if details:
            message = "{} ({})".format(message, ", ".join(details))
        Exception.__init__(self, message)


def _feed_refusal(response: dict[str, Any]) -> str | None:
    """Return Arlo's reason if a Feed response says `success: false`, else `None`."""
    if response.get("success") is not False:
        return None
    data = response.get("data")
    return str(data.get("message")) if isinstance(data, dict) else "no reason given"


class PyArlo:
    """Entry point for all Arlo operations.

    This is used to login to Arlo, open and maintain an evenstream with Arlo, find and store devices and device
    state, provide keep-alive services and make sure media sources are kept up to date.

    Every device discovered and created is done in here, every device discovered and created uses this instance
    to log errors, info and debug, to access the state database and configuration settings.

    **Required `kwargs` parameters:**

    * **username** - Your Arlo username.
    * **password** - Your Arlo password.

    **Optional `kwargs` parameters:**

    * **wait_for_initial_setup** - Wait for initial devices states to load before returning from constructor.
      Default `True`. Setting to `False` and using saved state can increase startup time.
    * **last_format** - Date string format used when showing video file dates. Default ``%m-%d %H:%M``.
    * **library_days** - Number of days of recordings to load. Default is `30`. If you have a lot of recordings
      you can lower this value.
    * **save_state** - Store device state across restarts. Default `True`.
    * **state_file** - Where to store state. Default is `${storage_dir}/${name.}pickle`
    * **refresh_devices_every** - Time, in hours, to refresh the device list from Arlo. This can help keep the login
      from timing out.
    * **stream_timeout** - Time, in seconds, for the event stream to close after receiving no packets. 0 means
      no timeout. Default 0 seconds. Setting this to `120` can be useful for catching dead connections - ie, an
      ISP forced a new IP on you.
    * **inline_mode** - Wait for operations to complete inline before returning. (Formerly `synchronous_mode`).
    * **start_background** - Start background event stream and housekeeping tasks. Default `True`.
    * **refresh_devices** - Query Arlo for fresh device definitions on connect. Default `True`. Set to `False` to reuse local cache.
    * **save_media_to** - Save media to a local directory.
    * **media_retention_days** - Number of days to retain downloaded recordings (0 = keep indefinitely).

    **Debug `kwargs` parameters:**

    * **dump** - Save event stream packets to a file.
    * **dump_file** - Where to packets. Default is `${storage_dir}/packets.dump`
    * **name** - Name used for state and dump files.
    * **verbose_debug** - If `True`, provide extra debug in the logs. This includes packets in and out.

    **2FA authentication `kwargs` parameters:**

    * **tfa** - 2FA specification: `'push'` (mobile app push approval),
      `'email:imap'` (automated email check via IMAP), `'email:console'` (terminal prompt),
      or `'sms'` (terminal prompt for SMS code).
    * **tfa_host** - When using IMAP, host name of IMAP server.
    * **tfa_username** - When using IMAP, user name on server. If `None` will use
      Arlo username.
    * **tfa_password** - When using IMAP, password/app-password on server.
    * **tfa_source** - (Legacy / optional) Override token retrieval source (`'push'`, `'console'`, `'imap'`).
    * **tfa_type** - (Legacy / optional) Override token delivery type (`'push'`, `'email'`, `'sms'`).
    * **tfa_factor_id** - Use this exact 2FA factor, ignoring the type and nickname matching.
      `PyArlo.tfa_factors()` or `pyaarlo tfa-factors` list the ids. Needed when the account has more
      than one factor of the same type, two phones for example. A `PUSH` factor always gets the
      phone approval flow, whatever `tfa` says.
    * **tfa_nickname** - Match the factor with this nickname. Only used when `tfa_factor_id` is unset.
    * **tfa_push_timeout** - How long, in seconds, to wait for a push to be approved. Default 300,
      what the Arlo web app allows.
    * **tfa_push_poll** - How often, in seconds, to check whether a push was approved. Default 5.
    * **cipher_list** - Set if your IMAP server is using less secure ciphers.

    **Infrequently used `kwargs` parameters:**

    These parameters are very rarely changed.

    * **host** - Arlo host to use. Default `https://my.arlo.com`.
    * **storage_dir** - Where to store saved state.
    * **db_motion_time** - Time, in seconds, to show active for doorbell motion detected. Default 30 seconds.
    * **db_ding_time** - Time, in seconds, to show on for doorbell button press. Default 10 seconds.
    * **request_timeout** - Time, in seconds, for requests sent to Arlo to succeed. Default 15 seconds.
    * **recent_time** - Time, in seconds, for the camera to indicate it has seen motion. Default 120 seconds.
    * **no_media_upload** - Force a media upload after camera activity.
      Normally not needed but some systems fail to push media uploads. Default 'False'. Deprecated, use `media_retry`.
    * **media_retry** - Force a media upload after camera activity.
      Normally not needed but some systems fail to push media uploads. An
      integer array of timeout to use to get the update image. Default '[]'.
    * **no_media_upload** - Force a media upload after camera activity.
      Normally not needed but some systems fail to push media uploads. Default 'False'.
    * **user_agent** - Set what 'user-agent' string is passed in request headers. It affects what video stream type is
      returned. Default is `arlo`.
    * **mode_api** - Which api to use to set the base station modes. Default is `auto` which choose an API
      based on camera model. Can also be `v1`, `v2` or `v3`. Use `v3` for the new location API.
    * **snapshot_timeout** - Time, in seconds, to stop the snapshot attempt and return the camera to the idle state.
    * **mqtt_host** - specify the mqtt host to use, default mqtt-cluster.arloxcld.com
    * **mqtt_hostname_check** - disable MQTT host SSL certificate checking, default True
    * **mqtt_transport** - specify either `websockets` or `tcp`, default `websockets`
    * **ecdh_curve** - Sets initial ecdhCurve for Cloudscraper. Available options are `prime256v1`
      and `secp384r1`. Backend will try all options if login fails.
    * **send_source** - Add a `Source` item to the authentication header, default is False.
    * **sip_timeout** - Time, in seconds, to wait for a response to a single SIP transaction when using
      `get_sip_info`/`start_sip_stream`. Default 5 seconds.
    * **sip_keepalive** - Time, in seconds, between SIP keepAlive messages on an established SIP/WebRTC call.
      Default 30 seconds.
    * **sip_user_agent** - The `User-Agent` SIP header sent in SIP messages. Default `SIP.js/0.21.1`.
    * **sip_ws_port** - Port used for the `wss://` SIP signaling connection. Default 7443.

    **Attributes**

    Pyaarlo provides an asynchronous interface for receiving events from Arlo devices. To use it you register
    a callback for an attribute against a device. The following are a list of currently supported attributes:

    * **motionDetected** - called when motion start and stops
    * **audioDetected** - called when noise starts and stops
    * **activeMode** - called when a base changes mode
    * **more to come...** - I will flesh this out, but look in const.h for a good idea

    You can use the attribute `*` to register for all events.
    """

    _blank_image: bytes = base64.standard_b64decode(BLANK_IMAGE)

    @classmethod
    async def create(cls, **kwargs):
        """Async factory for the PyArlo object.
        """
        self = cls(**kwargs)
        await self._setup(**kwargs)
        return self

    def __init__(self, **kwargs):
        """Constructor for the PyArlo object.

        Note: Use PyArlo.create() instead for async initialization.
        """
        self._core: ArloCore = ArloCore()
        self._objs: ArloObjects = ArloObjects()

        ## Fill out the core object.
        # Get logger initialised and get version out.
        self._core.log = ArloLogger(kwargs.get("verbose_debug", False))
        self._core.log.info(f"pyarlo {__version__} starting...")

        # Now load the config.
        self._core.cfg = ArloCfg(self._core.log, **kwargs)

        # Create remaining core components.
        self._core.tasks = ArloTaskManager(self._core.log)
        self._core.st = ArloStorage(self._core.cfg, self._core.log)
        self._core.be = ArloBackEnd(self._core.cfg, self._core.log, self._core.tasks)

        # State
        self._devices: Union[List[Any], None] = None

        # Set up refreshes.
        self._today: datetime.date = datetime.date.today()
        self._refresh_devices_at: float = time.monotonic() + self._core.cfg.refresh_devices_every
        self._refresh_modes_at: float = time.monotonic() + self._core.cfg.refresh_modes_every

    async def _setup(self, **kwargs):
        """Async initialization logic.
        """
        # Load cached storage state non-blockingly
        await self._core.st.load()

        # Try to connect.
        await self._core.be.connect()
        if not self._core.be.is_connected:
            return

        ## Fill out the object store.
        # The lists are created empty but we need to add in the media library.
        self._objs.ml = ArloMediaLibrary(self._core, self._objs)

        # Slow piece.
        # Get locations for multi location sites.
        # Get devices, fill local db, and create device instance.
        self.info("pyaarlo starting")

        # Get locations if needed.
        if self._core.be.multi_location:
            await self._refresh_locations()

        # Build Arlo objects.
        await self._refresh_devices()
        await self._refresh_capabilities()
        self._build_objects()

        # Save out unchanging stats!
        self._core.st.set(["ARLO", TOTAL_CAMERAS_KEY], len(self._objs.cameras), prefix="aarlo")
        self._core.st.set(["ARLO", TOTAL_BELLS_KEY], len(self._objs.doorbells), prefix="aarlo")
        self._core.st.set(["ARLO", TOTAL_LIGHTS_KEY], len(self._objs.lights), prefix="aarlo")

        # Subscribe to events and start background loops if enabled.
        if self._core.cfg.start_background:
            await self._core.be.start()

            # Now ping the bases.
            await self._ping_bases()

            # Start initial refresh and, if needed, wait for it to finish.
            if self._core.cfg.inline_mode or self._core.cfg.wait_for_initial_setup:
                await self._initial_refresh(wait=self._core.cfg.inline_mode)
                self.debug("initial setup finished...")
            else:
                self._core.tasks.run_now(self._initial_refresh, wait=self._core.cfg.inline_mode)

            # Register house keeping cron jobs.
            self.debug("registering cron jobs")
            _ = self._core.tasks.run_every(self._fast_refresh, FAST_REFRESH_INTERVAL)
            _ = self._core.tasks.run_every(self._slow_refresh, SLOW_REFRESH_INTERVAL)

    def __repr__(self):
        # Representation string of object.
        return "<{0}: {1}>".format(self.__class__.__name__, self._core.cfg.name)

    # Using this to indicate that we're using location-based modes, vs basestation-based modes.
    # also called Arlo app v4. Open to new ideas for what to call this.
    @property
    def _v3_modes(self):
        return self.cfg.mode_api.lower() == "v3"

    def _build_objects(self):
        """Convert devices into Arlo objects.
        """
        for device in self._devices:

            # Do we need to bother with this device?
            device_name = device.get("deviceName")
            device_state = device.get("state", "unknown").lower()
            valid_device_states = VALID_DEVICE_STATES + self._core.cfg.extra_device_states
            if device_state not in valid_device_states:
                self.info(f"skipping {device_name}: state is {device_state}")
                continue

            # Grab some more basic information.
            device_type = device.get("deviceType")
            model_id = device.get("modelId")

            # Skip Arlo's legacy shadow siren sub-entries (e.g. VMB4000-siren)
            if device_type == "siren" and model_id and model_id.endswith("-siren"):
                self.vdebug(f"skipping legacy shadow siren sub-device: {device_name}")
                continue

            # Check the type and create the appropriate object. Some devices
            # will create more than one object.
            dev_id = device.get("deviceId", None)
            interface_version = device.get("interfaceVersion")

            # Check if device acts as a base station / gateway
            is_base = is_resource(self._core, model_id, interface_version, "basestation", device_type=device_type)
            if not is_base and is_resource(self._core, model_id, interface_version, "gateway", device_type=device_type):
                parent_id = device.get("parentId", None)
                if parent_id is None or parent_id == dev_id:
                    is_base = True

            if is_base and not any(b.device_id == dev_id for b in self._objs.base_stations):
                self._objs.base_stations.append(ArloBaseStation(device_name, self._core, self._objs, device))

            # Camera
            is_camera = is_resource(self._core, model_id, interface_version, "camera", device_type=device_type)
            if is_camera and not any(c.device_id == dev_id for c in self._objs.cameras):
                self._objs.cameras.append(ArloCamera(device_name, self._core, self._objs, device))

            # Doorbell
            if is_resource(self._core, model_id, interface_version, "doorbell", device_type=device_type):
                if not any(d.device_id == dev_id for d in self._objs.doorbells):
                    self._objs.doorbells.append(ArloDoorBell(device_name, self._core, self._objs, device))

            # Light
            has_light = is_resource(self._core, model_id, interface_version, "light", device_type=device_type)
            has_spotlight = is_camera and supports_spotlight(self._core, model_id, interface_version, device_type=device_type)
            has_floodlight = (is_camera or has_light) and supports_floodlight(self._core, model_id, interface_version, device_type=device_type)

            if (has_light or has_spotlight or has_floodlight) and not any(l.device_id == dev_id for l in self._objs.lights):
                if has_spotlight:
                    l_name = device_name if "spotlight" in device_name.lower() or "light" in device_name.lower() else f"{device_name} Spotlight"
                    self._objs.lights.append(ArloLight(l_name, self._core, self._objs, device, parent_name=device_name, light_type="spotlight"))
                elif has_floodlight:
                    l_name = device_name if "floodlight" in device_name.lower() or "light" in device_name.lower() else f"{device_name} Floodlight"
                    self._objs.lights.append(ArloLight(l_name, self._core, self._objs, device, parent_name=device_name, light_type="floodlight"))
                else:
                    self._objs.lights.append(ArloLight(device_name, self._core, self._objs, device, parent_name=device_name, light_type="light"))

            # Sensor
            if is_resource(self._core, model_id, interface_version, "sensor", device_type=device_type):
                if not any(s.device_id == dev_id for s in self._objs.sensors):
                    self._objs.sensors.append(ArloSensor(device_name, self._core, self._objs, device))

            # Siren
            if is_resource(self._core, model_id, interface_version, "siren", device_type=device_type):
                if not any(s.device_id == dev_id for s in self._objs.sirens):
                    s_name = device_name if "siren" in device_name.lower() else f"{device_name} Siren"
                    self._objs.sirens.append(ArloSiren(s_name, self._core, self._objs, device, parent_name=device_name))

    async def _refresh_devices(self, force: bool = False):
        """Read in the devices list.

        This returns all devices known to the Arlo system. The newer devices
        include state information - battery levels etc - while the old devices
        don't. We update what we can.
        """
        if not force and not self._core.cfg.refresh_devices and self._core.cfg.save_state:
            cached = self._core.st.get(["ARLO", "DEVICES"])
            if cached and isinstance(cached, list):
                self.debug(f"using {len(cached)} saved devices from storage")
                self._devices = cached
                return

        self._devices = await self._core.be.devices()
        if not self._devices:
            self.warning("No devices returned")
            self._devices = []
        elif self._core.cfg.save_state:
            self._core.st.set(["ARLO", "DEVICES"], self._devices, prefix="aarlo")
        self.vdebug(f"devices={pprint.pformat(self._devices)}")
        
        # Check for shared devices with restricted permissions
        for device in self._devices:
            owner = device.get("owner")
            owner_id = owner.get("ownerId") if isinstance(owner, dict) else None
            user_id = device.get("userId")
            user_role = str(device.get("userRole", "")).upper()
            if owner_id and user_id and user_id != owner_id and user_role != "ADMIN":
                dev_name = device.get("deviceName", device.get("deviceId", "Unknown"))
                dev_id = device.get("deviceId", "Unknown")
                self.warning(
                    f"Device '{dev_name}' ({dev_id}) is shared from another account without 'Allow Access Rights' "
                    f"(userRole={user_role}). Control features, capabilities, and streaming will be restricted. "
                    f"Please enable 'Allow Access Rights' for this account in the primary Arlo app under Grant Access."
                )

        # Newer devices include information in this response. Be sure to update it.
        for device in self._devices:
            device_id = device.get("deviceId", None)
            props = device.get("properties", None)
            self.vdebug(f"device-id={device_id}")
            if device_id is not None and props is not None:
                # A camera that is its own base station (Pro 4/5/6, Essential, wired
                # doorbell) is registered twice under one device id, as an ArloBase
                # and an ArloCamera. Update every object with the id, the same way
                # the event stream dispatches to every listener.
                targets = [d for d in self.all_devices if d.device_id == device_id]
                if targets:
                    self.vdebug(f"updating {device_id} from device refresh")
                    for target in targets:
                        target.update_resources(props)
                else:
                    self.vdebug(f"not updating {device_id} from device refresh")

    async def _refresh_locations(self, force: bool = False):
        """Retrieve location list from the backend
        """
        self.debug("_refresh_locations")
        self._objs.locations = []

        if not force and not self._core.cfg.refresh_devices and self._core.cfg.save_state:
            cached_loc = self._core.st.get(["ARLO", "LOCATION_DATA"])
            if cached_loc and isinstance(cached_loc, dict):
                self.debug("using saved location data from storage")
                for user_location in cached_loc.get("userLocations", []):
                    self._objs.locations.append(ArloLocation(self._core, self._objs, user_location, True))
                for shared_location in cached_loc.get("sharedLocations", []):
                    self._objs.locations.append(ArloLocation(self._core, self._objs, shared_location, False))
                return

        elocation_data = await self._core.be.get(LOCATIONS_EMERGENCY_PATH)
        if elocation_data:
            self.debug("got something")
        else:
            self.debug("got nothing")

        url = LOCATIONS_PATH_FORMAT.format(self.be.user_id)
        location_data = await self._core.be.get(url)
        if not location_data:
            self.warning("No locations returned from " + url)
        else:
            if self._core.cfg.save_state:
                self._core.st.set(["ARLO", "LOCATION_DATA"], location_data, prefix="aarlo")
            for user_location in location_data.get("userLocations", []):
                self._objs.locations.append(ArloLocation(self._core, self._objs, user_location, True))
            for shared_location in location_data.get("sharedLocations", []):
                self._objs.locations.append(ArloLocation(self._core, self._objs, shared_location, False))

        self.vdebug("locations={}".format(pprint.pformat(self._objs.locations)))

    async def _refresh_camera_thumbnails(self, wait=False):
        """Request latest camera thumbnails, called at start up."""
        for camera in self._objs.cameras:
            await camera.update_last_image(wait)

    async def _refresh_camera_media(self, wait=False):
        """Rebuild cameras media library, called at start up or when day changes."""
        for camera in self._objs.cameras:
            await camera.update_media(wait)

    async def _refresh_ambient_sensors(self):
        for camera in self._objs.cameras:
            await camera.update_ambient_sensors()

    async def _refresh_doorbells(self):
        for doorbell in self._objs.doorbells:
            await doorbell.update_silent_mode()

    async def _ping_bases(self):
        for base in self._objs.base_stations:
            if base.has_capability(PING_CAPABILITY):
                await base.ping()
            else:
                self.vdebug(f"NO ping to {base.device_id}")

    async def _refresh_bases(self, initial):
        for base in self._objs.base_stations:
            if not self._v3_modes or initial:
                await base.update_modes(initial)
            await base.keep_ratls_open()
            await base.update_states()
        if not self._v3_modes or initial:
            for location in self._objs.locations:
                await location.update_modes(initial)
        elif self._v3_modes:
            for location in self._objs.locations:
                await location.update_mode()

    async def _refresh_modes(self):
        self.vdebug("refresh modes")
        for base in self._objs.base_stations:
            await base.update_modes()
            await base.update_mode()
        for location in self._objs.locations:
            await location.update_modes()
            await location.update_mode()

    async def _fast_refresh(self):
        self.vdebug("fast refresh")
        self._core.tasks.run_now(self._core.st.save)
        await self._ping_bases()

        # do we need to reload the modes?
        if self._core.cfg.refresh_modes_every != 0:
            now = time.monotonic()
            self.vdebug(
                "mode reload check {} {}".format(str(now), str(self._refresh_modes_at))
            )
            if now > self._refresh_modes_at:
                self.debug("mode reload needed")
                self._refresh_modes_at = now + self._core.cfg.refresh_modes_every
                self._core.tasks.run_now(self._refresh_modes)
        else:
            self.vdebug("no mode reload")

        # do we need to reload the devices?
        if self._core.cfg.refresh_devices_every != 0:
            now = time.monotonic()
            self.vdebug(
                "device reload check {} {}".format(
                    str(now), str(self._refresh_devices_at)
                )
            )
            if now > self._refresh_devices_at:
                self.debug("device reload needed")
                self._refresh_devices_at = now + self._core.cfg.refresh_devices_every
                self._core.tasks.run_now(self._refresh_devices)
        else:
            self.vdebug("no device reload")

        # if day changes then reload recording library and camera counts
        today = datetime.date.today()
        self.vdebug("day testing with {}!".format(str(today)))
        if self._today != today:
            self.debug("day changed to {}!".format(str(today)))
            self._today = today
            self._core.tasks.run_now(self._objs.ml.load)
            self._core.tasks.run_now(self._refresh_camera_media, wait=False)

    async def _slow_refresh(self):
        self.vdebug("slow refresh")
        self._core.tasks.run_now(self._refresh_capabilities)
        self._core.tasks.run_now(self._refresh_bases, initial=False)
        self._core.tasks.run_now(self._refresh_ambient_sensors)

    async def _refresh_capabilities(self):
        """Pre-fetch capabilities for all unique model/interfaceVersion pairs."""
        seen: set[tuple[str, Any]] = set()
        for dev in getattr(self, "_devices", None) or []:
            mid = dev.get("modelId")
            iver = dev.get("interfaceVersion")
            if mid and iver is not None and (mid, iver) not in seen:
                seen.add((mid, iver))
                try:
                    from .capabilities import get_capabilities
                    await get_capabilities(self._core, mid, iver)
                except Exception as e:
                    self.vdebug(f"prefetch capabilities failed for {mid}/{iver}: {e}")

    async def _initial_refresh(self, wait: bool):
        self.debug(f"initial refresh, wait={wait}")
        await self._refresh_bases(initial=True)
        await self._refresh_modes()
        await self._refresh_ambient_sensors()
        await self._refresh_doorbells()
        if self._objs.ml is not None:
            await self._objs.ml.load()
        await self._refresh_camera_thumbnails(wait=wait)
        await self._refresh_camera_media(wait=wait)

    async def stop(self, logout=False):
        """Stop connection to Arlo and, optionally, logout."""
        await self._core.st.save()
        self._core.tasks.stop()
        if self._objs.ml is not None:
            self._objs.ml.stop()
        await self._core.be.stop(logout=logout)

    @property
    def entity_id(self):
        if self.cfg.serial_ids:
            return self.device_id
        else:
            return self.name.lower().replace(" ", "_")

    @property
    def name(self):
        return "ARLO CONTROLLER"

    @property
    def devices(self):
        return self._devices

    @property
    def device_id(self):
        return "ARLO"

    @property
    def model_id(self):
        return self.name

    @property
    def cfg(self):
        return self._core.cfg

    @property
    def tasks(self):
        return self._core.tasks

    @property
    def st(self):
        return self._core.st

    @property
    def be(self):
        return self._core.be

    @property
    def ml(self):
        return self._objs.ml

    @property
    def is_connected(self) -> bool:
        """Returns True if this Arlo instance is connected to the servers, False otherwise.
        """
        return self._core.be.is_connected

    async def tfa_factors(self) -> list[dict[str, Any]] | None:
        """List the 2FA factors configured on the Arlo account.

        Each entry carries at least `factorId`, `factorType` - `EMAIL`, `SMS`
        or `PUSH` - `factorRole` and `factorNickname`. Pass a `factorId` back
        in as the `tfa_factor_id` option to always use that exact factor.

        Returns `None` if the list couldn't be read.
        """
        return await self._core.be.tfa_factors()

    @property
    def cameras(self) -> List[ArloCamera]:
        """Returns the list of cameras known to Arlo.
        """
        return self._objs.cameras

    @property
    def doorbells(self) -> List[ArloDoorBell]:
        """Returns the list of doorbells known to Arlo.
        """
        return self._objs.doorbells

    @property
    def lights(self) -> List[ArloLight]:
        """Returns the list of base lights known to Arlo.
        """
        return self._objs.lights

    @property
    def base_stations(self) -> List[ArloBaseStation]:
        """Returns the list of base stations known to Arlo.
        """
        return self._objs.base_stations

    @property
    def locations(self) -> List[ArloLocation]:
        """Returns the list of locations known to Arlo.
        """
        return self._objs.locations

    @property
    def sensors(self) -> List[ArloSensor]:
        """Returns the list of sensors known to Arlo.
        """
        return self._objs.sensors

    @property
    def sirens(self) -> List[ArloSiren]:
        """Returns the list of sirens known to Arlo."""
        return self._objs.sirens

    @property
    def all_devices(self) -> List[ArloDevice]:
        """Return all known devices.

        Note:
            This does not include any locations.
        """
        devices: list[ArloDevice] = [
            *self.cameras,
            *self.doorbells,
            *self.lights,
            *self.base_stations,
            *self.sensors,
            *self.sirens,
        ]
        return devices

    @property
    def all_objects(self) -> List[ArloObject]:
        """Return all known objects.
        """
        objects: list[ArloObject] = [*self.all_devices, *self.locations]
        return objects

    @property
    def blank_image(self):
        """Returns the blank image associated with the Arlo cameras.
        """
        return self._blank_image

    def lookup_camera_by_id(self, device_id: str) -> Union[ArloCamera, None]:
        """Retrieves an ArloCamera object from the internal camera list based on its device ID.

        This method iterates through the `self._objs.cameras` list and returns the first
        ArloCamera object whose `device_id` attribute matches the provided `device_id`.

        Args:
            device_id: The device ID of the camera to find.

        Returns:
            The ArloCamera object if found, otherwise None.
        """
        return next((c for c in self._objs.cameras if c.device_id == device_id), None)

    def lookup_camera_by_name(self, name: str) -> Union[ArloCamera, None]:
        """Retrieves an ArloCamera object from the internal camera list based on its name.

        This method iterates through the `self._objs.cameras` list and returns the first
        ArloCamera object whose `name` attribute matches the provided `name`.

        Args:
            name: The name of the camera to find.

        Returns:
            The ArloCamera object if found, otherwise None.
        """
        return next((c for c in self._objs.cameras if c.name == name), None)

    def lookup_doorbell_by_id(self, device_id) -> Union[ArloDoorBell, None]:
        """Retrieves an ArloDoorBell object from the internal doorbell list based on its device ID.

        This method iterates through the `self._objs.doorbells` list and returns the first
        ArloDoorBell object whose `device_id` attribute matches the provided `device_id`.

        Args:
            device_id: The device ID of the doorbell to find.

        Returns:
            The ArloDoorBell object if found, otherwise None.
        """
        return next((d for d in self._objs.doorbells if d.device_id == device_id), None)

    def lookup_doorbell_by_name(self, name) -> Union[ArloDoorBell, None]:
        """Retrieves an ArloDoorBell object from the internal doorbell list based on its name.

        This method iterates through the `self._objs.doorbells` list and returns the first
        ArloDoorBell object whose `name` attribute matches the provided `name`.

        Args:
            name: The name of the doorbell to find.

        Returns:
            The ArloDoorBell object if found, otherwise None.
        """
        return next((d for d in self._objs.doorbells if d.name == name), None)

    def lookup_light_by_id(self, device_id) -> Union[ArloLight, None]:
        """Retrieves an ArloLight object from the internal light list based on its device ID.

        This method iterates through the `self._objs.lights` list and returns the first
        ArloLight object whose `device_id` attribute matches the provided `device_id`.

        Args:
            device_id: The device ID of the light to find.

        Returns:
            The ArloLight object if found, otherwise None.
        """
        return next((l for l in self._objs.lights if l.device_id == device_id), None)

    def lookup_light_by_name(self, name) -> Union[ArloLight, None]:
        """Retrieves an ArloLight object from the internal light list based on its name or parent name.

        This method iterates through the `self._objs.lights` list and returns the first
        ArloLight object whose `name` or `parent_name` attribute matches the provided `name`.

        Args:
            name: The name of the light to find.

        Returns:
            The ArloLight object if found, otherwise None.
        """
        name_lower = name.lower()
        return next(
            (l for l in self._objs.lights if l.name.lower() == name_lower or getattr(l, "parent_name", "").lower() == name_lower),
            None,
        )

    def lookup_base_station_by_id(self, device_id) -> Union[ArloBaseStation, None]:
        """Retrieves an ArloBaseStation object from the internal base station list based on its device ID.

        This method iterates through the `self._objs.base_stations` list and returns the first
        ArloBaseStation object whose `device_id` attribute matches the provided `device_id`.

        Args:
            device_id: The device ID of the base station to find.

        Returns:
            The ArloBaseStation object if found, otherwise None.
        """
        return next((b for b in self._objs.base_stations if b.device_id == device_id), None)

    def lookup_base_station_by_name(self, name) -> Union[ArloBaseStation, None]:
        """Retrieves an ArloBaseStation object from the internal base station list based on its name.

        This method iterates through the `self._objs.base_stations` list and returns the first
        ArloBaseStation object whose `name` attribute matches the provided `name`.

        Args:
            name: The name of the base station to find.

        Returns:
            The ArloBaseStation object if found, otherwise None.
        """
        return next((b for b in self._objs.base_stations if b.name == name), None)

    def lookup_sensor_by_id(self, device_id) -> Union[ArloSensor, None]:
        """Retrieves an ArloSensor object from the internal sensor list based on its device ID.

        This method iterates through the `self._objs.sensors` list and returns the first
        ArloSensor object whose `device_id` attribute matches the provided `device_id`.

        Args:
            device_id: The device ID of the sensor to find.

        Returns:
            The ArloSensor object if found, otherwise None.
        """
        return next((b for b in self._objs.sensors if b.device_id == device_id), None)

    def lookup_sensor_by_name(self, name) -> Union[ArloSensor, None]:
        """Retrieves an ArloSensor object from the internal sensor list based on its name.

        This method iterates through the `self._objs.sensors` list and returns the first
        ArloSensor object whose `name` attribute matches the provided `name`.

        Args:
            name: The name of the sensor to find.

        Returns:
            The ArloSensor object if found, otherwise None.
        """
        return next((b for b in self._objs.sensors if b.name == name), None)

    def lookup_location_by_id(self, device_id) -> Union[ArloLocation, None]:
        """Retrieves an ArloLocation object from the internal location list based on its device ID.

        This method iterates through the `self._objs.locations` list and returns the first
        ArloLocation object whose `device_id` attribute matches the provided `device_id`.

        Args:
            device_id: The device ID of the location to find.

        Returns:
            The ArloLocation object if found, otherwise None.
        """
        return next((b for b in self._objs.locations if b.device_id == device_id), None)

    def lookup_location_by_name(self, name) -> Union[ArloLocation, None]:
        """Retrieves an ArloLocation object from the internal location list based on its name.

        This method iterates through the `self._objs.locations` list and returns the first
        ArloLocation object whose `name` attribute matches the provided `name`.

        Args:
            name: The name of the location to find.

        Returns:
            The ArloLocation object if found, otherwise None.
        """
        return next((b for b in self._objs.locations if b.name == name), None)

    def lookup_siren_by_id(self, device_id: str) -> Union[ArloSiren, None]:
        """Retrieves an ArloSiren object based on its device ID."""
        return next((s for s in self._objs.sirens if s.device_id == device_id), None)

    def lookup_siren_by_name(self, name: str) -> Union[ArloSiren, None]:
        """Retrieves an ArloSiren object based on its name or parent name."""
        name_lower = name.lower()
        return next(
            (s for s in self._objs.sirens if s.name.lower() == name_lower or getattr(s, "parent_name", "").lower() == name_lower),
            None,
        )

    def lookup_device_by_id(self, device_id) -> Union[ArloDevice, None]:
        """Retrieves a device (base station, camera, doorbell, light, sensor or siren) by its ID."""
        return (
            self.lookup_base_station_by_id(device_id)
            or self.lookup_camera_by_id(device_id)
            or self.lookup_doorbell_by_id(device_id)
            or self.lookup_light_by_id(device_id)
            or self.lookup_sensor_by_id(device_id)
            or self.lookup_siren_by_id(device_id)
        )

    def lookup_device_by_name(self, name) -> Union[ArloDevice, None]:
        """Retrieves a device (base station, camera, doorbell, light, sensor or siren) by its name."""
        return (
            self.lookup_base_station_by_name(name)
            or self.lookup_camera_by_name(name)
            or self.lookup_doorbell_by_name(name)
            or self.lookup_light_by_name(name)
            or self.lookup_sensor_by_name(name)
            or self.lookup_siren_by_name(name)
        )

    def lookup_object_by_id(self, device_id) -> Union[ArloObject, None]:
        """Retrieves a device (base station, camera, doorbell, light, sensor or location) by its ID.
        """
        return self.lookup_device_by_id(device_id) or self.lookup_location_by_id(device_id)

    def lookup_object_by_name(self, name) -> Union[ArloObject, None]:
        """Retrieves a device (base station, camera, doorbell, light, sensor or location) by its name.
        """
        return self.lookup_device_by_name(name) or self.lookup_location_by_name(name)

    async def get_intelligence_events(
        self,
        from_date: Any,
        limit: int = 100,
        location_id: str | None = None,
        max_pages: int = 50,
    ) -> list[dict[str, Any]]:
        """Return flattened Arlo Intelligence events for the requested date."""
        return await self.be.get_intelligence_events(
            from_date=from_date,
            limit=limit,
            location_id=location_id,
            max_pages=max_pages,
        )

    async def feed_metadata(
        self,
        owner_id: str,
        location_id: str,
        from_date: str,
        limit: int = 200,
        group_by: str = "events",
        next_page: str | None = None,
        asc: bool = False,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        """Return one Arlo Feed metadata page for a location.

        :param owner_id: Owner/user id for the Arlo location.
        :type owner_id: str
        :param location_id: Arlo location id.
        :type location_id: str
        :param from_date: Starting date in YYYYMMDD format.
        :type from_date: str
        :param limit: Maximum number of Feed metadata groups to request.
        :type limit: int
        :param group_by: Feed grouping requested from Arlo.
        :type group_by: str
        :param next_page: Cursor from a previous response's `nextPage`.
        :type next_page: str
        :param asc: If `True`, request oldest-first ordering.
        :type asc: bool
        :param device_id: If given, only this device's Feed is requested.
        :type device_id: str
        :return: Unwrapped Feed metadata response for one page.
        :rtype: dict
        :raises FeedMetadataError: if Arlo returns a failed or unrecognized
          Feed metadata response.

        Event Caption data, when present, is preserved in the raw response under
        the Feed item's `harlem` field.
        """
        params: dict[str, Any] = {
            "asc": asc,
            "fromDate": from_date,
            "limit": limit,
            "groupBy": group_by,
        }
        if next_page is not None:
            params["nextPage"] = next_page

        if device_id is None:
            path = FEED_METADATA_PATH_FORMAT.format(owner_id, location_id)
        else:
            path = FEED_DEVICE_METADATA_PATH_FORMAT.format(owner_id, location_id, device_id)
        res = self.be.post_with_status(path, params, raw=True)
        http_status, response = await res if inspect.isawaitable(res) else res

        if http_status != 200:
            raise FeedMetadataError(
                "Arlo Feed metadata request failed",
                http_status=http_status,
            )

        if not isinstance(response, dict):
            raise FeedMetadataError(
                "Arlo Feed metadata request returned no usable response",
                http_status=http_status,
                response_type=type(response).__name__,
            )

        response_keys = tuple(sorted(str(key) for key in response.keys()))
        meta = response.get("meta")
        meta_error = meta.get("error") if isinstance(meta, dict) else None
        if not isinstance(meta_error, int):
            meta_error = None
        if isinstance(meta, dict) and "code" in meta and meta.get("code") != 200:
            raise FeedMetadataError(
                "Arlo Feed metadata request failed",
                http_status=http_status,
                response_type="dict",
                response_keys=response_keys,
                meta_code=meta.get("code"),
                meta_error=meta_error,
            )

        refusal = _feed_refusal(response)
        if refusal is not None:
            raise FeedMetadataError(
                "Arlo Feed metadata request refused: {}".format(refusal),
                http_status=http_status,
                response_type="dict",
                response_keys=response_keys,
            )

        data = response.get("data")
        if not isinstance(data, dict):
            meta_code = meta.get("code") if isinstance(meta, dict) else None
            raise FeedMetadataError(
                "Arlo Feed metadata response missing metadata data",
                http_status=http_status,
                response_type="dict",
                response_keys=response_keys,
                meta_code=meta_code,
                meta_error=meta_error,
            )

        return data

    def _feed_items_from_metadata(self, metadata: Any) -> list[dict[str, Any]]:
        """Return Feed item dictionaries from a Feed metadata response."""
        if not isinstance(metadata, dict):
            return []

        items: list[dict[str, Any]] = []
        group_by_events = metadata.get("groupByEvents", {})
        if not isinstance(group_by_events, dict):
            return items

        for event_groups in group_by_events.values():
            if not isinstance(event_groups, list):
                continue
            for event_group in event_groups:
                if not isinstance(event_group, dict):
                    continue
                for device_events in event_group.values():
                    if not isinstance(device_events, list):
                        continue
                    for item in device_events:
                        if isinstance(item, dict):
                            items.append(item)

        return items

    async def feed_items(
        self,
        owner_id: str,
        location_id: str,
        from_date: str,
        limit: int = 200,
        next_page: str | None = None,
        asc: bool = False,
        device_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return Feed item dictionaries for one Feed metadata page.

        This requests Feed metadata grouped by events, then flattens the
        `groupByEvents` response into the raw Feed item dictionaries.
        """
        metadata = await self.feed_metadata(
            owner_id,
            location_id,
            from_date,
            limit=limit,
            group_by="events",
            next_page=next_page,
            asc=asc,
            device_id=device_id,
        )
        return self._feed_items_from_metadata(metadata)

    async def _feed_get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return the `data` of a Feed GET, or raise `FeedMetadataError`."""
        res = self.be.get(path, params, raw=True)
        response = await res if inspect.isawaitable(res) else res
        if isinstance(response, dict):
            refusal = _feed_refusal(response)
            if refusal is not None:
                raise FeedMetadataError(
                    "Arlo Feed request refused: {}".format(refusal), response_type="dict"
                )
            if isinstance(response.get("data"), dict):
                return response["data"]
        raise FeedMetadataError("Arlo Feed request failed", response_type=type(response).__name__)

    async def feed_item(self, owner_id: str, location_id: str, feed_id: str) -> dict[str, Any] | None:
        """Return one Feed item by the `feedId` of a `feed_items()` entry.

        :return: The raw Feed item, or `None` if Arlo has no such item.
        :raises FeedMetadataError: if Arlo does not answer with Feed data.
        """
        data = await self._feed_get(
            FEED_ITEM_PATH_FORMAT.format(owner_id, location_id), {"feedId": feed_id}
        )
        events = data.get("deviceEvents")
        if isinstance(events, list) and events and isinstance(events[0], dict):
            return events[0]
        return None

    async def feed_labels(self, owner_id: str) -> dict[str, Any]:
        """Return the people and vehicles the account has named for recognition.

        A Feed item's `identifications` are `labelId` values of these labels.

        :return: Arlo's `labels` dictionary: `knownFaces`, `knownVehicles`,
          `unknownFaces` and `unknownVehicles`, each a list of label dictionaries.
        :raises FeedMetadataError: if Arlo does not answer with Feed data.
        """
        labels = (await self._feed_get(FEED_LABELS_PATH_FORMAT.format(owner_id))).get("labels")
        return labels if isinstance(labels, dict) else {}

    def inject_response(self, response):
        """Inject a raw JSON response (simulating a network packet) directly into the event stream.

        This method bypasses any validation or processing, allowing for direct injection of arbitrary
        data. It's primarily intended for testing and simulation purposes.

        Args:
            response (dict or list): The JSON-compatible data structure (dictionary or list)
                                     representing the response to inject.

        Example:
            inject_response({"type": "message", "content": "Hello, world!"})

        Note:
            - This method does not validate the structure or content of the `response`.
            - Use with caution, as injecting malformed data can lead to unexpected behavior.
            - The injected response is passed directly to the core event handling mechanism (`self._core.be.ev_inject`).
        """
        self.debug("injecting\n{}".format(pprint.pformat(response)))
        self._core.be.ev_inject(response)

    def attribute(self, attr):
        """Return the value of attribute attr.

        PyArlo stores its state in key/value pairs. This returns the value associated with the key.

        :param attr: Attribute to look up.
        :type attr: str
        :return: The value associated with attribute or `None` if not found.
        """
        return self._core.st.get(["ARLO", attr], None)

    def add_attr_callback(self, attr, cb):
        pass

    # TODO needs thinking about... track new cameras for example.
    async def update(self, update_cameras=False, update_base_station=False):
        await self._fast_refresh()

    def error(self, msg):
        self._core.log.error(msg)

    @property
    def last_error(self):
        """Return the last reported error."""
        return self._core.log.last_error

    def warning(self, msg):
        self._core.log.warning(msg)

    def info(self, msg: str) -> None:
        self._core.log.info(msg)

    def debug(self, msg: str) -> None:
        self._core.log.debug(msg)

    def vdebug(self, msg: str) -> None:
        if self._core.log is not None:
            self._core.log.vdebug(msg)







