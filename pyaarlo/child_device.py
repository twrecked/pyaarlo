
from .constant import (
    CONNECTION_KEY,
)
from .core import ArloCore
from .device import ArloDevice
from .objects import ArloObjects


class ArloChildDevice(ArloDevice):
    """Base class for all Arlo devices that attach to a base station."""

    def __init__(self, name: str, core: ArloCore, objs: ArloObjects, attrs):
        super().__init__(name, core, objs, attrs)

        self.vdebug("parent is {}".format(self._parent_id))
        self.vdebug("resource is {}".format(self.resource_id))

    def _event_handler(self, resource, event):
        self.vdebug("{}: child got {} event **".format(self.name, resource))

        if resource.endswith("/states"):
            self._core.tasks.run_now(self.base_station.update_mode)
            return

        # Pass event to lower level.
        super()._event_handler(resource, event)

    @property
    def resource_type(self):
        """Return the resource type this child device describes.

        Currently limited to `camera`, `doorbell` and `light`.
        """
        return "child"

    @property
    def resource_id(self):
        """Returns the child device resource id.

        Some devices - certain cameras - can provide other types.
        """
        return self.resource_type + "/" + self.device_id

    @property
    def parent_id(self):
        """Returns the parent device id.

        **Note:** Some devices - ArloBaby for example - are their own parents.
        """
        if self._parent_id is not None:
            return self._parent_id
        return self.device_id

    @property
    def timezone(self) -> str | None:
        """Return the device, associated base station, or location time zone."""
        time_zone = super().timezone
        if isinstance(time_zone, str) and time_zone.strip():
            return time_zone.strip()

        device_ids = {self.parent_id, self.device_id}
        base = self.base_station
        # base_station can fall back to an unrelated base when no ID matches.
        if base is not None and base.device_id in device_ids:
            time_zone = base.timezone
            if isinstance(time_zone, str) and time_zone.strip():
                return time_zone.strip()

        location_id = self._attrs.get("locationId")
        if isinstance(location_id, str) and location_id:
            matches = [loc for loc in self._objs.locations if loc.device_id == location_id]
        else:
            # Arlo sometimes prefixes gateway IDs with the owning user ID.
            identifiers = {
                device_id for device_id in device_ids if isinstance(device_id, str) and device_id
            }
            matches = [
                loc for loc in self._objs.locations
                if isinstance(loc.device_ids, list) and any(
                    isinstance(gateway, str) and (
                        gateway in identifiers or gateway.rsplit("_", 1)[-1] in identifiers
                    )
                    for gateway in loc.device_ids
                )
            ]
        return matches[0].timezone if len(matches) == 1 else None

    @property
    def base_station(self):
        """Returns the base station controlling this device.

        Some devices - ArloBaby for example - are their own parents. If we
        can't find a basestation, this returns the first one (if any exist).
        """
        # look for real parents
        for base in self._objs.base_stations:
            if base.device_id == self.parent_id:
                return base

        # some cameras don't have base stations... it's its own base station...
        for base in self._objs.base_stations:
            if base.device_id == self.device_id:
                return base

        # no idea!
        if len(self._objs.base_stations) > 0:
            return self._objs.base_stations[0]

        self._core.log.error("Could not find any base stations for device " + self._name)
        return None

    @property
    def mode(self) -> str:
        """Returns the current mode of this device or its controlling base station."""
        base = self.base_station
        if base is not None:
            return base.mode
        return "unknown"

    async def set_mode(self, mode_name: str) -> bool:
        """Set the mode on this device (if standalone) or its controlling base station."""
        base = self.base_station
        if base is not None:
            return await base.set_mode(mode_name)
        return False

    @property
    def is_unavailable(self):
        if not self.base_station:
            return True

        return (
                self.base_station.is_unavailable
                or self._load(CONNECTION_KEY, "unknown") == "unavailable"
        )

    @property
    def too_cold(self):
        """Returns `True` if the device too cold to operate, `False` otherwise."""
        return self._load(CONNECTION_KEY, "unknown") == "thermalShutdownCold"

    @property
    def state(self):
        if self.is_unavailable:
            return "unavailable"
        if not self.is_on:
            return "off"
        if self.too_cold:
            return "offline, too cold"
        return "idle"
