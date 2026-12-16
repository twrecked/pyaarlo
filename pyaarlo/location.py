from __future__ import annotations

from typing import Any

from .constant import (
    AUTOMATION_EXCEPTION_SENSORS,
    MODE_ID_TO_NAME_KEY,
    MODE_KEY,
    MODE_NAME_TO_ID_KEY,
    LOCATION_MODES_PATH_FORMAT,
    LOCATION_AUTOMATION_PATH_FORMAT,
    LOCATION_ACTIVEMODE_PATH_FORMAT,
    MODE_REVISION_KEY,
    TIMEZONE_KEY,
)
from .core import ArloCore
from .object import ArloObject
from .objects import ArloObjects


AUTOMATION_ACTIVE_MODE = "automation/activeMode"
AUTOMATION_MODES = "automation/modes"
DEFAULT_MODES = {
    "standby": "Stand By",
    "armAway": "Armed Away",
    "armHome": "Armed Home"
}

# Key used to store the device_id -> custom_modes UUID map
CUSTOM_MODE_UUID_KEY = "customModeUuid"
# Sentinel stored as mode_id when the active mode is a V3 custom mode
CUSTOM_MODE_SENTINEL = "custom"


def location_name(name, user):
    if user:
        return f"user_location_{name}"
    return f"location_{name}"


class ArloLocation(ArloObject):
    """ Represents a Location object.

    Each Arlo account can have multiple owned locations and multiple shared locations.
    """
    def __init__(self, core: ArloCore, objs: ArloObjects, attrs, user=False):
        super().__init__(location_name(attrs.get("locationName", "unknown"), user),
                         core, objs, 
                         attrs=attrs,
                         id=attrs.get("locationId", "unknown"),
                         type="location")

        self._device_ids = attrs.get("gatewayDeviceIds", [])

    def _id_to_name(self, mode_id):
        return self._load([MODE_ID_TO_NAME_KEY, mode_id], None)

    def _name_to_id(self, mode_name):
        # Try exact match first
        result = self._load([MODE_NAME_TO_ID_KEY, mode_name], None)
        if result is not None:
            return result
        # Try case-insensitive match
        for key, value in self._load_matching([MODE_NAME_TO_ID_KEY, "*"]):
            if key.split("/")[-1].lower() == mode_name.lower():
                return value
        return None

    def _custom_uuid_for_device(self, device_id, mode_name_or_uuid):
        """Resolve a custom mode name or UUID to a UUID for a given device_id.

        Returns the UUID string, or None if not found.
        """
        mode_lower = mode_name_or_uuid.lower()

        # Check if the device has custom modes configured
        has_custom_modes = False
        for _ in self._load_matching([CUSTOM_MODE_UUID_KEY, device_id, "*"]):
            has_custom_modes = True
            break

        if not has_custom_modes:
            return None

        # Prioritize explicit default identifiers for devices with custom modes
        if mode_lower == "armed":
            return "armed"
        if mode_lower == "disarmed":
            return "disarmed"

        # Try exact lookup first
        uuid = self._load([CUSTOM_MODE_UUID_KEY, device_id, mode_name_or_uuid], None)
        if uuid is not None and uuid not in ("armed", "disarmed"):
            return uuid

        # Case-insensitive name match
        for key, stored_uuid in self._load_matching([CUSTOM_MODE_UUID_KEY, device_id, "*"]):
            mode_name = key.split("/")[-1]
            if mode_name.lower() == mode_lower:
                if stored_uuid in ("armed", "disarmed") and stored_uuid != mode_lower:
                    continue
                return stored_uuid

        # Direct UUID match in the stored map
        for key, stored_uuid in self._load_matching([CUSTOM_MODE_UUID_KEY, device_id, "*"]):
            if stored_uuid and str(stored_uuid).lower() == mode_lower:
                return str(stored_uuid)

        return None

    def _uuid_to_custom_name(self, device_id, uuid):
        """Resolve a UUID to the custom mode name for a given device_id."""
        if uuid == "armed":
            return "armed"
        if uuid == "disarmed":
            return "disarmed"

        candidates: list[str] = []
        for key, stored_uuid in self._load_matching([CUSTOM_MODE_UUID_KEY, device_id, "*"]):
            if stored_uuid and stored_uuid == uuid:
                candidates.append(key.split("/")[-1])

        # Prefer human-friendly names over __DEFAULT_* sentinels
        for c in candidates:
            if not c.startswith("__DEFAULT_"):
                return c

        if candidates:
            first = candidates[0]
            if first == "__DEFAULT_ARMED__":
                return "armed"
            if first == "__DEFAULT_DISARMED__":
                return "disarmed"
            return first
        return uuid

    def _parse_custom_modes(self, custom_modes_properties):
        """Parse the customModes.properties.<deviceId> structure and store name->UUID map."""
        for device_id, modes in custom_modes_properties.items():
            if not isinstance(modes, dict):
                continue
            # Clear legacy raw sentinel keys from storage if previously saved
            self._core.st.unset(self._to_storage_key([CUSTOM_MODE_UUID_KEY, device_id, "__DEFAULT_ARMED__"]))
            self._core.st.unset(self._to_storage_key([CUSTOM_MODE_UUID_KEY, device_id, "__DEFAULT_DISARMED__"]))

            # Clean conflicting or corrupted default mode mappings in persistent cache
            for key, stored_uuid in self._load_matching([CUSTOM_MODE_UUID_KEY, device_id, "*"]):
                mode_key_name = key.split("/")[-1]
                if (
                    (mode_key_name == "disarmed" and stored_uuid != "disarmed")
                    or (mode_key_name == "armed" and stored_uuid != "armed")
                    or (stored_uuid == "armed" and mode_key_name != "armed")
                    or (stored_uuid == "disarmed" and mode_key_name != "disarmed")
                ):
                    self._core.st.unset(key)

            for uuid, mode_data in modes.items():
                if not isinstance(mode_data, dict):
                    continue
                name = mode_data.get("name", "")
                # Prioritize explicit armed/disarmed identifiers over display names
                if uuid == "armed":
                    name = "armed"
                elif uuid == "disarmed":
                    name = "disarmed"
                elif name in ("__DEFAULT_ARMED__",) or name.lower() == "armed":
                    name = "armed"
                elif name in ("__DEFAULT_DISARMED__",) or name.lower() == "disarmed":
                    name = "disarmed"
                elif name.startswith("__DEFAULT_") or not name:
                    name = uuid
                if not name:
                    continue
                self.debug(f"custom mode: {device_id} {uuid}<=CM=>{name}")
                self._save([CUSTOM_MODE_UUID_KEY, device_id, name], uuid)

    def _resolve_active_mode(self, properties):
        """Resolve the active mode and custom device map from activeMode properties.

        Returns a tuple: (location_mode, custom_device_map)
        where custom_device_map maps device_id -> resolved_custom_mode_name.
        """
        mode = properties.get("mode", None)
        custom_raw = properties.get("custom", {})
        custom_resolved = {}
        if isinstance(custom_raw, dict):
            for device_id, uuid in custom_raw.items():
                name = self._uuid_to_custom_name(device_id, uuid)
                custom_resolved[device_id] = name
        return mode, custom_resolved


    def _extra_headers(self):
        return {
            "x-forwarded-user": self._core.be.user_id,
            "x-user-device-id": self._core.be.user_id,
        }

    def _parse_modes(self, modes):
        for mode in modes.items():
            mode_id = mode[0]
            mode_name = mode[1].get("name", "")
            if mode_id and mode_name != "":
                self.debug(mode_id + "<=M=>" + mode_name)
                self._save([MODE_ID_TO_NAME_KEY, mode_id], mode_name)
                self._save([MODE_NAME_TO_ID_KEY, mode_name], mode_id)

    def _event_handler(self, resource, event):
        self.debug(self.name + " LOCATION got " + resource)

        # A (user requested?) mode change.
        if resource == AUTOMATION_ACTIVE_MODE:
            props = event.get("properties", {})
            raw_props = props.get("properties", {})
            mode, custom_devs = self._resolve_active_mode(raw_props)
            if mode is not None:
                self._save_and_do_callbacks(MODE_KEY, mode)
                if mode == CUSTOM_MODE_SENTINEL:
                    self._update_bases_from_custom_map(custom_devs)
                else:
                    self._propagate_mode_to_bases(mode)
            mode_revision = props.get("revision", None)
            if mode_revision is not None:
                self._save(MODE_REVISION_KEY, mode_revision)

        # A mode list update
        if resource == AUTOMATION_MODES:
            self._parse_modes(event.get("properties", {}).get("properties", {}))

        # A (user requested?) mode change.
        if resource == "states":
            props = event.get("states", {})
            mode = props.get("activeMode", None)
            if mode is None:
                mode = event.get("activeMode", None)
            if mode is not None and mode != "unknown":
                self._save_and_do_callbacks(MODE_KEY, mode)
                self._propagate_mode_to_bases(mode)

        # Handle Keypad Sensor Hub (SH1001) sensor open/close events
        if resource == AUTOMATION_EXCEPTION_SENSORS:
            self._parse_exception_sensors(event)

    def _parse_exception_sensors(self, event):
        if not self._objs:
            return

        source_hub = event.get("properties", {}).get("source")
        for sensor in self._objs.sensors:
            if source_hub and sensor.parent_id and sensor.parent_id != source_hub:
                continue
            if not source_hub and self._device_ids and sensor.parent_id not in self._device_ids:
                continue

            sensor.handle_exception_sensors(event)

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
    def device_ids(self):
        return self._device_ids

    @property
    def timezone(self) -> str | None:
        """Return the last time zone reported by the V3 automation API."""
        zone = self._load(TIMEZONE_KEY)
        if isinstance(zone, str):
            return zone.strip() or None
        return None

    @property
    def mode(self) -> str:
        """Returns the current mode."""
        return self._load(MODE_KEY, "unknown")

    @mode.setter
    def mode(self, id_or_name: str) -> None:
        """Set the location mode (sync wrapper).
        """
        self._core.tasks.run_now(self.set_mode, id_or_name=id_or_name)

    @property
    def is_custom_mode(self) -> bool:
        """Return True if the location is currently in custom mode."""
        return self.mode == CUSTOM_MODE_SENTINEL

    def custom_modes_for_device(self, device_id: str) -> dict[str, str]:
        """Return normalized dict of {mode_name: uuid} for the given device."""
        modes: dict[str, str] = {}
        for key, uuid in self._load_matching([CUSTOM_MODE_UUID_KEY, device_id, "*"]):
            if uuid is None:
                continue
            raw_name = key.split("/")[-1]
            uuid_str = str(uuid)
            if uuid_str == "armed" or raw_name in ("__DEFAULT_ARMED__", "armed"):
                name = "armed"
                uuid_str = "armed"
            elif uuid_str == "disarmed" or raw_name in ("__DEFAULT_DISARMED__", "disarmed"):
                name = "disarmed"
                uuid_str = "disarmed"
            elif raw_name.startswith("__DEFAULT_"):
                name = uuid_str
            else:
                name = raw_name

            if name not in modes or raw_name.startswith("__DEFAULT_"):
                modes[name] = uuid_str
        if modes:
            modes.setdefault("armed", "armed")
            modes.setdefault("disarmed", "disarmed")
        return modes

    def active_custom_mode(self, device_id: str) -> str | None:
        """Return the active custom mode name for the given device."""
        for base in self._objs.base_stations:
            if base.device_id == device_id or base.device_id.endswith("_" + device_id):
                return base.mode
        return None

    @property
    def active_custom_modes(self) -> dict[str, str]:
        """Return dictionary mapping device_id -> active mode name for all devices in this location."""
        modes: dict[str, str] = {}
        for base in self._objs.base_stations:
            for gid in self._device_ids:
                if gid == base.device_id or gid.endswith("_" + base.device_id):
                    modes[base.device_id] = base.mode
                    break
        return modes

    def _update_bases_from_custom_map(
        self, custom_devs: dict[str, str], target_device_id: str | None = None
    ) -> None:
        """Update MODE_KEY on base stations from customMode device map."""
        if not custom_devs:
            return
        for base in self._objs.base_stations:
            if target_device_id is not None and base.device_id != target_device_id:
                continue
            matched_mode = None
            for dev_id, mode_name in custom_devs.items():
                if (
                    dev_id == base.device_id
                    or dev_id.endswith("_" + base.device_id)
                    or base.device_id.endswith("_" + dev_id)
                ):
                    matched_mode = mode_name
                    break
            if matched_mode is not None:
                base._save_and_do_callbacks(MODE_KEY, matched_mode)

    def _propagate_mode_to_bases(self, mode_id: str | None, device_id: str | None = None) -> None:
        """Update MODE_KEY on base stations associated with this location.

        :param mode_id: mode name to assign
        :param device_id: if given, only update this base station
        """
        if not mode_id:
            return
        for base in self._objs.base_stations:
            if device_id is not None and base.device_id != device_id:
                continue
            for gid in self._device_ids:
                if gid == base.device_id or gid.endswith("_" + base.device_id):
                    base._save_and_do_callbacks(MODE_KEY, mode_id)
                    break

    async def set_mode(
        self, id_or_name: str, force: bool = False, device_id: str | None = None
    ) -> bool:
        """Set the location mode or a specific device's custom mode.

        :param id_or_name: mode to use (e.g. 'custom', 'armHome', 'standby', 'Home', 'armed')
        :param force: if True, send mode change even if location.mode already matches
        :param device_id: optional target base station / gateway device ID
        :return: True on success, False on failure
        """
        mode_revision = self._load(MODE_REVISION_KEY, 1)
        self.vdebug(f"old-revision={mode_revision}")

        # Check if caller wants to switch location into Custom Mode
        if device_id is None and id_or_name.lower() in ("custom", CUSTOM_MODE_SENTINEL):
            params: dict[str, Any] = {"mode": CUSTOM_MODE_SENTINEL}
            data = await self._core.be.put(
                LOCATION_ACTIVEMODE_PATH_FORMAT.format(self._id) + f"&revision={mode_revision}",
                params=params,
                headers=self._extra_headers(),
            )
            if data is None:
                self._core.log.error("failed to set location to custom mode.")
                return False

            new_revision = data.get("revision", mode_revision)
            self._save_and_do_callbacks(MODE_KEY, CUSTOM_MODE_SENTINEL)
            self._save(MODE_REVISION_KEY, new_revision)
            await self.update_mode()
            return True

        # Per-device mode change
        if device_id is not None:
            uuid = self._custom_uuid_for_device(device_id, id_or_name)
            if uuid is not None:
                # Target device has this custom mode
                params = {
                    "mode": CUSTOM_MODE_SENTINEL,
                    "custom": {device_id: uuid},
                }
                data = await self._core.be.put(
                    LOCATION_ACTIVEMODE_PATH_FORMAT.format(self._id) + f"&revision={mode_revision}",
                    params=params,
                    headers=self._extra_headers(),
                )
                if data is None:
                    self._core.log.error(f"failed to set mode for device {device_id}.")
                    return False

                new_revision = data.get("revision", mode_revision)
                mode_name = self._uuid_to_custom_name(device_id, uuid)
                self._save_and_do_callbacks(MODE_KEY, CUSTOM_MODE_SENTINEL)
                self._save(MODE_REVISION_KEY, new_revision)
                self._update_bases_from_custom_map({device_id: mode_name}, target_device_id=device_id)
                return True

            # If not a custom mode on this device, check if caller requested a location-wide standard mode
            std_mode_id = self._name_to_id(id_or_name)
            if std_mode_id is None and id_or_name.lower() in [m.lower() for m in self.available_modes]:
                std_mode_id = id_or_name
            if std_mode_id is None and id_or_name in ("standby", "armHome", "armAway"):
                std_mode_id = id_or_name

            if std_mode_id is not None and std_mode_id.lower() in ("standby", "armhome", "armaway"):
                if not force and self.mode.lower() == std_mode_id.lower():
                    self.debug("no mode change needed")
                    return True

                params = {"mode": std_mode_id}
                data = await self._core.be.put(
                    LOCATION_ACTIVEMODE_PATH_FORMAT.format(self._id) + f"&revision={mode_revision}",
                    params=params,
                    headers=self._extra_headers(),
                )
                if data is None:
                    self._core.log.error(f"failed to set standard mode {std_mode_id}.")
                    return False

                new_revision = data.get("revision", mode_revision)
                self._save_and_do_callbacks(MODE_KEY, std_mode_id)
                self._save(MODE_REVISION_KEY, new_revision)
                self._propagate_mode_to_bases(std_mode_id)
                return True

            # If device has custom modes configured, refuse to borrow another device's mode or fall back
            device_custom_modes = list(self._load_matching([CUSTOM_MODE_UUID_KEY, device_id, "*"]))
            if device_custom_modes:
                self._core.log.error(
                    f"device {device_id} has no custom mode '{id_or_name}', not changing mode"
                )
                return False

            # Device has no custom modes configured (e.g. V1/V2 or non-custom V3 base station); fall back to location-wide mode
            mode_id = self._name_to_id(id_or_name) or id_or_name
            if not force and self.mode.lower() == mode_id.lower():
                self.debug("no mode change needed")
                return True

            params = {"mode": mode_id}
            data = await self._core.be.put(
                LOCATION_ACTIVEMODE_PATH_FORMAT.format(self._id) + f"&revision={mode_revision}",
                params=params,
                headers=self._extra_headers(),
            )
            if data is None:
                self._core.log.error(f"failed to set mode {mode_id} via device {device_id}.")
                return False

            new_revision = data.get("revision", mode_revision)
            self._save_and_do_callbacks(MODE_KEY, mode_id)
            self._save(MODE_REVISION_KEY, new_revision)
            self._propagate_mode_to_bases(mode_id)
            return True

        # Location-level mode change (device_id is None)
        mode_id = self._name_to_id(id_or_name)
        if mode_id is None:
            mode_id = id_or_name

        # Custom mode requested on location without device_id: check if uniquely resolvable
        matching_devices: list[tuple[str, str]] = []
        for gid in self._device_ids:
            dev_uuid = self._custom_uuid_for_device(gid, mode_id)
            if dev_uuid is not None:
                matching_devices.append((gid, dev_uuid))

        if len(matching_devices) == 1:
            target_id, dev_uuid = matching_devices[0]
            custom_params: dict[str, Any] = {"mode": CUSTOM_MODE_SENTINEL, "custom": {target_id: dev_uuid}}
            data = await self._core.be.put(
                LOCATION_ACTIVEMODE_PATH_FORMAT.format(self._id) + f"&revision={mode_revision}",
                params=custom_params,
                headers=self._extra_headers(),
            )
            if data is None:
                self._core.log.error(f"failed to set mode {mode_id} for device {target_id}.")
                return False

            new_revision = data.get("revision", mode_revision)
            resolved_name = self._uuid_to_custom_name(target_id, dev_uuid)
            self._save_and_do_callbacks(MODE_KEY, CUSTOM_MODE_SENTINEL)
            self._save(MODE_REVISION_KEY, new_revision)
            self._update_bases_from_custom_map({target_id: resolved_name}, target_device_id=target_id)
            return True
        elif len(matching_devices) > 1:
            self._core.log.error(
                f"mode '{id_or_name}' is ambiguous across multiple devices in location. "
                "Specify device_id to target a specific device."
            )
            return False

        # Otherwise, standard / location-wide mode
        if not force and self.mode.lower() == mode_id.lower():
            self.debug("no mode change needed")
            return True

        params = {"mode": mode_id}
        data = await self._core.be.put(
            LOCATION_ACTIVEMODE_PATH_FORMAT.format(self._id) + f"&revision={mode_revision}",
            params=params,
            headers=self._extra_headers(),
        )
        if data is None:
            self._core.log.error(f"failed to set location mode {mode_id}.")
            return False

        new_revision = data.get("revision", mode_revision)
        self._save_and_do_callbacks(MODE_KEY, mode_id)
        self._save(MODE_REVISION_KEY, new_revision)
        self._propagate_mode_to_bases(mode_id)
        return True

    async def update_mode(self):
        """Check and update the location and base stations' current mode."""
        data = await self._core.be.get(LOCATION_ACTIVEMODE_PATH_FORMAT.format(self._id),
                                      headers=self._extra_headers())
        if data is None:
            self._core.log.error("failed to read active mode.")
            return
        mode, custom_devs = self._resolve_active_mode(data.get("properties", {}))
        mode_revision = data.get("revision")
        if mode is not None:
            self._save_and_do_callbacks(MODE_KEY, mode)
            if mode == CUSTOM_MODE_SENTINEL:
                self._update_bases_from_custom_map(custom_devs)
            else:
                self._propagate_mode_to_bases(mode)
        if mode_revision is not None:
            self._save(MODE_REVISION_KEY, mode_revision)

    async def update_modes(self, _initial=False):
        """Get and update the available modes for the base."""
        data = await self._core.be.get(LOCATION_AUTOMATION_PATH_FORMAT.format(self._id),
                                       headers=self._extra_headers())
        if data is None:
            self._core.log.error("failed to read modes.")
            return

        info = data.get("info")
        properties = info.get("properties") if isinstance(info, dict) else None
        zone = properties.get(TIMEZONE_KEY) if isinstance(properties, dict) else None
        if isinstance(zone, str) and zone.strip():
            self._save(TIMEZONE_KEY, zone.strip())

        # Parse standard modes (standby, armHome, armAway)
        modes = data.get("modes", {}).get("properties", {})
        if modes:
            self._parse_modes(modes)

        # Parse custom modes (V3: customModes.properties.<deviceId>.<uuid> = {name:...})
        custom_modes = data.get("customModes", {}).get("properties", {})
        if custom_modes:
            self._parse_custom_modes(custom_modes)

    async def stand_by(self):
        await self.set_mode("standby")

    @property
    def is_stand_by(self):
        return self.mode == "standby"

    async def arm_home(self):
        await self.set_mode("armHome")

    @property
    def is_armed_home(self):
        return self.mode == "armHome"

    async def arm_away(self):
        await self.set_mode("armAway")

    @property
    def is_armed_away(self):
        return self.mode == "armAway"

