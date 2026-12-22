from __future__ import annotations

import asyncio
import itertools
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, TYPE_CHECKING

from .constant import (
    CAPTION_UPDATE_KEY,
    FEED_DEVICE_METADATA_PATH_FORMAT,
    FEED_ITEM_PATH_FORMAT,
    FEED_LABELS_PATH_FORMAT,
    FEED_METADATA_PATH_FORMAT,
    FEED_PREFERENCE_PATH_FORMAT,
    LAST_VIDEO_CAPTION_KEY,
    LAST_VIDEO_CREATED_KEY,
    LAST_VIDEO_PEOPLE_KEY,
    LAST_VIDEO_VEHICLES_KEY,
)

if TYPE_CHECKING:
    from .camera import ArloCamera
    from .core import ArloCore
    from .media import ArloVideo
    from .objects import ArloObjects


PUSH_GRACE_SECONDS = 15
RECHECK_DELAYS = (20, 40, 90)
PageKey = tuple[str, str, str, str]
Page = dict[str, dict[str, Any]]
LABELS_MAX_AGE = timedelta(hours=1)
LABELS_RETRY_AGE = timedelta(minutes=5)
FEED_NAMED_CATEGORIES = ("Person", "Vehicle")
LABELS_PEOPLE = "knownFaces"
LABELS_VEHICLES = "knownVehicles"


class FeedMetadataError(Exception):
    """Raised when an Arlo Feed metadata response cannot be used."""

    def __init__(
        self,
        message: str,
        http_status: int | None = None,
        response_type: str | None = None,
        response_keys: list[str] | tuple[str, ...] | None = None,
        meta_code: int | None = None,
        meta_error: int | str | None = None,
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
        super().__init__(message)


def _feed_refusal(response: dict[str, Any]) -> str | None:
    """Return Arlo's reason if a Feed response says `success: false`, else `None`."""
    if response.get("success") is not False:
        return None
    data = response.get("data")
    return str(data.get("message")) if isinstance(data, dict) else "no reason given"


def _recording_start(created: Any) -> datetime | None:
    """Return when a recording started in UTC, None if invalid timestamp."""
    try:
        return datetime.fromtimestamp(int(created) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def captured_at(created: Any) -> str | None:
    """Return a recording's start as ISO 8601 UTC string."""
    start = _recording_start(created)
    return start.isoformat(timespec="milliseconds") if start is not None else None


def _feed_days(start: datetime) -> list[str]:
    """Return Feed day strings (YYYYMMDD), checking UTC and local date."""
    days = {start.date()}
    try:
        days.add(start.astimezone().date())
    except Exception:
        pass
    return [day.strftime("%Y%m%d") for day in sorted(days, reverse=True)]


def _parse_labels(labels: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Return label id -> (group, name) for Arlo's `labels`."""
    parsed: dict[str, tuple[str, str]] = {}
    for group, members in labels.items():
        if isinstance(members, list):
            for member in members:
                if isinstance(member, dict) and member.get("labelId") is not None:
                    parsed[str(member["labelId"])] = (group, str(member.get("labelName") or ""))
    return parsed


def _parse_preferences(pref_data: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """Return label_id -> (group, name) from a Feed preference response."""
    parsed: dict[str, tuple[str, str]] = {}
    for group, key in ((LABELS_PEOPLE, "knownFaces"), (LABELS_VEHICLES, "knownVehicles")):
        items = pref_data.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    name = str(item.get("labelName") or "")
                    ids: list[str] = []
                    if "labelIds" in item and isinstance(item["labelIds"], list):
                        ids = [str(lid) for lid in item["labelIds"]]
                    elif "labelId" in item and item["labelId"] is not None:
                        ids = [str(item["labelId"])]
                    for lid in ids:
                        parsed[lid] = (group, name)
    return parsed


def _parse_label_ids(item: dict[str, Any] | None) -> list[str]:
    if not item:
        return []
    ids = item.get("identifications")
    return [str(lid) for lid in ids] if isinstance(ids, list) else []


def _parse_caption(item: dict[str, Any] | None) -> str | None:
    if not item:
        return None
    harlem = item.get("harlem")
    if isinstance(harlem, list) and harlem and isinstance(harlem[0], dict):
        return str(harlem[0].get("shortCaption") or "") or None
    return None


def _parse_categories(item: dict[str, Any] | None) -> list[str]:
    if not item:
        return []
    cats = item.get("objCategories") or item.get("objCategory")
    if isinstance(cats, list):
        return [str(c) for c in cats]
    if isinstance(cats, str) and cats:
        return [c.strip() for c in cats.split(",") if c.strip()]
    return []


def _can_be_named(categories: list[str]) -> bool:
    """Arlo names people and vehicles only, never an animal or a package."""
    if not categories:
        return True
    return any(named in categories for named in FEED_NAMED_CATEGORIES)


@dataclass(frozen=True)
class ArloFeedLabel:
    """An Arlo recognition label."""

    label_id: str
    name: str
    group: str


@dataclass
class ArloFeedItem:
    """Structured Feed item details."""

    feed_id: str | None
    created_at: Any
    device_id: str | None
    caption: str | None
    categories: list[str]
    identifications: list[str]
    people: list[str]
    vehicles: list[str]
    raw: dict[str, Any]

    @property
    def captured_at(self) -> str | None:
        return captured_at(self.created_at)

    @property
    def start_datetime(self) -> datetime | None:
        return _recording_start(self.created_at)

    @property
    def can_be_named(self) -> bool:
        return _can_be_named(self.categories)

    @property
    def is_complete(self) -> bool:
        """A caption is final even when the subject is unknown."""
        return bool(self.caption)


class ArloFeed:
    """Arlo Feed subsystem: Feed API, label caching, caption retrieval and callbacks."""

    def __init__(
        self, core: ArloCore, objs: ArloObjects,
        refresh_features: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._core = core
        self._objs = objs
        self._refresh_features = refresh_features
        self._pages: dict[PageKey, tuple[float, Page]] = {}
        self._pending: dict[PageKey, asyncio.Task[Page]] = {}
        self._enabled = False
        self._started = datetime.now(timezone.utc)
        self._camera_locations: dict[str, str] = {}
        self._labels_cache: dict[str, tuple[dict[str, tuple[str, str]], datetime]] = {}
        self._preferences_cache: dict[tuple[str, str], tuple[dict[str, tuple[str, str]], datetime]] = {}
        self._labels_lock = asyncio.Lock()
        self._preferences_lock = asyncio.Lock()
        self._latest_recording: dict[str, datetime] = {}
        self._captions: dict[str, ArloFeedItem] = {}
        self._recent: dict[tuple[str, str], ArloFeedItem] = {}
        self._listening = False
        self._watched_cameras: set[str] = set()
        self._unauthorized_labels: set[str] = set()
        self._active_jobs: dict[tuple[str, str], str] = {}
        self._failing: bool = False

    @property
    def is_captions_enabled(self) -> bool:
        return self._enabled

    def enable_captions(self, enabled: bool = True) -> None:
        """Enable or disable automatic caption and recognition lookups."""
        turned_on = enabled and not self._enabled
        turned_off = not enabled and self._enabled
        self._enabled = enabled
        if turned_on:
            if not self._listening:
                self._core.be.add_any_listener(self._on_feed_notification)
                self._listening = True
            self.watch_cameras()
            self._core.tasks.run_now(self._initial_captions_setup)
        elif turned_off:
            for job_id in list(self._active_jobs.values()):
                self._core.tasks.cancel(job_id)
            self._active_jobs.clear()
            self._recent.clear()

    async def _initial_captions_setup(self) -> None:
        if self._refresh_features:
            await self._refresh_features()
        if not self._enabled:
            return

        # Perform initial single lookup for current last recording of each camera
        for camera in self._objs.cameras:
            has_feed_features = (
                getattr(camera, "has_ai_captions", True)
                or getattr(camera, "has_recognition", True)
            )
            if not has_feed_features:
                continue
            created = camera.attribute(LAST_VIDEO_CREATED_KEY)
            start = _recording_start(created)
            if start is not None:
                self._start_lookup(camera, created, start, new=False)

    def watch_cameras(self) -> None:
        """Register attribute callbacks on all cameras."""
        for camera in self._objs.cameras:
            if camera.device_id not in self._watched_cameras:
                camera.add_attr_callback(LAST_VIDEO_CREATED_KEY, self._on_camera_new_recording)
                self._watched_cameras.add(camera.device_id)

    async def metadata(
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
        """Return one Arlo Feed metadata page for a location/device."""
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

        http_status, response = await self._core.be.post_with_status(path, params, raw=True)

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
            meta_error = meta.get("error") if isinstance(meta, dict) else None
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
        """Flatten Feed items from metadata groupByEvents."""
        if not isinstance(metadata, dict):
            return []

        group_by = metadata.get("groupByEvents")
        if not isinstance(group_by, dict):
            return []

        items: list[dict[str, Any]] = []
        for event_groups in group_by.values():
            if not isinstance(event_groups, list):
                continue
            for device_map in event_groups:
                if not isinstance(device_map, dict):
                    continue
                for item_list in device_map.values():
                    if not isinstance(item_list, list):
                        continue
                    for item in item_list:
                        if isinstance(item, dict):
                            items.append(item)
        return items

    async def items(
        self,
        owner_id: str,
        location_id: str,
        from_date: str,
        limit: int = 200,
        next_page: str | None = None,
        asc: bool = False,
        device_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return Feed item dictionaries for one Feed metadata page."""
        metadata = await self.metadata(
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
        """Return data dict of a Feed GET or raise FeedMetadataError."""
        status, response = await self._core.be.get_with_status(path, params, raw=True)
        if status != 200:
            raise FeedMetadataError("Arlo Feed GET failed", http_status=status)
        if isinstance(response, dict):
            refusal = _feed_refusal(response)
            if refusal is not None:
                raise FeedMetadataError(
                    f"Arlo Feed request refused: {refusal}", http_status=status, response_type="dict"
                )
            data = response.get("data")
            if isinstance(data, dict):
                return data
        raise FeedMetadataError(
            "Arlo Feed request failed", http_status=status, response_type=type(response).__name__
        )

    async def item(self, owner_id: str, location_id: str, feed_id: str) -> dict[str, Any] | None:
        """Return one Feed item by feedId, or None if Arlo has no such item."""
        data = await self._feed_get(
            FEED_ITEM_PATH_FORMAT.format(owner_id, location_id), {"feedId": feed_id}
        )
        events = data.get("deviceEvents")
        if isinstance(events, list) and events and isinstance(events[0], dict):
            return events[0]
        return None

    async def labels(self, owner_id: str) -> dict[str, Any]:
        """Return raw recognition labels dictionary from Arlo."""
        data = await self._feed_get(FEED_LABELS_PATH_FORMAT.format(owner_id))
        labels_dict = data.get("labels")
        return labels_dict if isinstance(labels_dict, dict) else {}

    async def feed_preference(self, owner_id: str, location_id: str) -> dict[str, Any]:
        """Return Arlo Feed preferences for an owner and location."""
        return await self._feed_get(FEED_PREFERENCE_PATH_FORMAT.format(owner_id, location_id))

    async def get_preferences_map(
        self, owner_id: str, location_id: str, force: bool = False
    ) -> dict[str, tuple[str, str]]:
        """Return cached or refreshed label_id -> (group, name) mapping from Feed preferences."""
        cache_key = (owner_id, location_id)
        async with self._preferences_lock:
            cached = self._preferences_cache.get(cache_key)
            if not force and cached and datetime.now(timezone.utc) < cached[1]:
                return cached[0]

            try:
                names = _parse_preferences(await self.feed_preference(owner_id, location_id))
                ttl = LABELS_MAX_AGE
            except FeedMetadataError as err:
                self._core.log.debug(f"feed: unable to fetch preferences: {err}")
                names = cached[0] if cached else {}
                ttl = LABELS_RETRY_AGE
            self._preferences_cache[cache_key] = (names, datetime.now(timezone.utc) + ttl)
            return names

    async def get_labels_map(
        self, owner_id: str, unknown_ids: list[str] | None = None, force: bool = False
    ) -> dict[str, tuple[str, str]]:
        """Return cached or refreshed label_id -> (group, name) mapping."""
        if owner_id in self._unauthorized_labels and not force:
            return {}

        async with self._labels_lock:
            cached = self._labels_cache.get(owner_id)
            now = datetime.now(timezone.utc)
            if not force and cached is not None:
                names, read_at = cached
                age = now - read_at
                has_unknown = bool(unknown_ids and any(lid not in names for lid in unknown_ids))
                if age <= LABELS_MAX_AGE and not (has_unknown and age > LABELS_RETRY_AGE):
                    return names

            try:
                raw = await self.labels(owner_id)
                names = _parse_labels(raw)
                self._labels_cache[owner_id] = (names, now)
                return names
            except FeedMetadataError as err:
                if "not authorized" in str(err).lower() or err.http_status in (401, 403):
                    self._unauthorized_labels.add(owner_id)
                    self._core.log.warning(
                        f"feed: account not authorized to read recognition labels for owner {owner_id}"
                    )
                else:
                    self._core.log.debug(f"feed: failed to fetch labels for {owner_id}: {err}")
                self._labels_cache[owner_id] = ({}, now)
                return {}

    async def resolve_names(
        self, owner_id: str, label_ids: list[str], location_id: str | None = None
    ) -> tuple[list[str], list[str]]:
        """Resolve a list of label IDs to (people, vehicles) names."""
        if not label_ids:
            return [], []

        names: dict[str, tuple[str, str]] = {}

        # 1. Query location feed preferences (works on both primary and shared accounts)
        locations_to_check: list[str] = [location_id] if location_id else []
        if not locations_to_check:
            locations_to_check = [loc.device_id for loc in self._objs.locations]

        for loc_id in locations_to_check:
            pref_map = await self.get_preferences_map(owner_id, loc_id)
            names.update(pref_map)

        # 2. If any label IDs remain unresolved, query account labels if authorized
        unresolved = [lid for lid in label_ids if lid not in names]
        if unresolved and owner_id not in self._unauthorized_labels:
            labels_map = await self.get_labels_map(owner_id, unknown_ids=unresolved)
            names.update(labels_map)

        people: list[str] = []
        vehicles: list[str] = []
        for lid in label_ids:
            group, name = names.get(lid, ("", ""))
            if name:
                if group == LABELS_PEOPLE and name not in people:
                    people.append(name)
                elif group == LABELS_VEHICLES and name not in vehicles:
                    vehicles.append(name)
        return people, vehicles

    async def build_feed_item(
        self, owner_id: str, item_dict: dict[str, Any] | None, location_id: str | None = None
    ) -> ArloFeedItem | None:
        """Convert a raw Feed item dict into a structured ArloFeedItem."""
        if not item_dict:
            return None
        label_ids = _parse_label_ids(item_dict)
        people, vehicles = await self.resolve_names(owner_id, label_ids, location_id=location_id)
        return ArloFeedItem(
            feed_id=item_dict.get("feedId"),
            created_at=item_dict.get("utcCreatedDate"),
            device_id=item_dict.get("deviceId"),
            caption=_parse_caption(item_dict),
            categories=_parse_categories(item_dict),
            identifications=label_ids,
            people=people,
            vehicles=vehicles,
            raw=item_dict,
        )

    async def _load_page(self, key: PageKey) -> Page:
        owner, location, device, day = key
        items = await self.items(owner, location, day, device_id=device)
        page = {str(it["utcCreatedDate"]): it for it in items if "utcCreatedDate" in it}
        # Misses expire with the page; never mark a video permanently empty.
        ttl = 15 if day in _feed_days(datetime.now(timezone.utc)) else 900
        if len(self._pages) >= 128 and key not in self._pages:
            del self._pages[next(iter(self._pages))]
        self._pages[key] = time.monotonic() + ttl, page
        return page

    def _page_done(self, key: PageKey, task: asyncio.Task[Page]) -> None:
        self._pending.pop(key, None)
        if not task.cancelled():
            task.exception()  # The last waiting WebSocket may have disconnected.

    async def _page(self, key: PageKey, *, fresh: bool = False) -> Page:
        pending = self._pending.get(key)
        if pending is None:
            cached = self._pages.get(key)
            if not fresh and cached and cached[0] > time.monotonic():
                return cached[1]
            pending = asyncio.create_task(self._load_page(key))
            self._pending[key] = pending
            pending.add_done_callback(lambda task: self._page_done(key, task))
        return await asyncio.shield(pending)

    async def enrich_videos(self, videos: list[ArloVideo]) -> None:
        """Enrich a list of ArloVideo objects with captions and recognition labels."""
        if not videos:
            return

        # Group videos by (camera, day)
        grouped: dict[tuple[str, str], list[ArloVideo]] = {}
        for v in videos:
            cam = getattr(v, "camera", None)
            if not cam or not v.created_at:
                continue
            key = (cam.device_id, str(v.created_at))
            recent = self._recent.get(key)
            if recent:
                self._apply_video(v, recent)
            if key in self._active_jobs or (recent and self._complete(cam, recent)):
                continue
            has_feed_features = (
                getattr(cam, "has_ai_captions", True)
                or getattr(cam, "has_recognition", True)
            )
            if not has_feed_features:
                continue
            dt = v.datetime or _recording_start(v.created_at)
            if not dt:
                continue
            for day in _feed_days(dt):
                grouped.setdefault((cam.device_id, day), []).append(v)

        matched: set[int] = set()
        for (device_id, day), vids in grouped.items():
            cam = vids[0].camera
            owner_id: str = str(
                getattr(cam, "owner_id", None)
                or getattr(cam, "user_id", None)
                or getattr(self._core.be, "user_id", "")
                or ""
            )
            known_loc = self._camera_locations.get(device_id)
            candidate_locations = [loc.device_id for loc in self._objs.locations]
            if known_loc:
                candidate_locations = [known_loc] + [loc for loc in candidate_locations if loc != known_loc]
            if not candidate_locations:
                loc_id = getattr(cam, "location_id", "")
                if loc_id:
                    candidate_locations = [str(loc_id)]

            for loc_id in candidate_locations:
                if not self._core.be.feed_available:
                    return
                if all(v.caption is not None or id(v) in matched for v in vids):
                    break
                try:
                    item_map = await self._page((owner_id, loc_id, device_id, day))
                except FeedMetadataError as err:
                    if err.http_status in (429, 503):
                        return
                    continue
                for v in vids:
                    if v.caption is not None or id(v) in matched:
                        continue
                    raw_item = item_map.get(str(v.created_at))
                    if raw_item:
                        feed_item = await self.build_feed_item(owner_id, raw_item, location_id=loc_id)
                        if feed_item and v.caption is None:
                            matched.add(id(v))
                            self._camera_locations[device_id] = loc_id
                            self._apply_video(v, feed_item)

    def attributes(self, camera: ArloCamera, created: Any) -> dict[str, Any]:
        """Return caption attributes dict for a camera's recording."""
        if not self._enabled:
            return {}
        item = self._captions.get(camera.device_id)
        if item is not None and str(item.created_at) != str(created):
            item = None
        return {
            "caption": item.caption if item else None,
            "recognized_people": item.people if item else None,
            "recognized_vehicles": item.vehicles if item else None,
        }

    async def _on_feed_notification(self, resource: str, event: dict[str, Any]) -> None:
        """Consume both the initial recognition and subsequent caption packets."""
        if not self._enabled or resource != "feedNotification":
            return
        device = event.get("deviceId")
        created = event.get("utcCreatedDate")
        start = _recording_start(created)
        if start is None or start < self._started:
            return
        camera = next((c for c in self._objs.cameras if c.device_id == device), None)
        if camera is None or not (camera.has_ai_captions or camera.has_recognition):
            return
        location = event.get("locationId")
        if isinstance(location, str) and location:
            self._camera_locations[camera.device_id] = location
        owner = camera.owner_id or event.get("ownerId") or camera.user_id
        item = await self.build_feed_item(owner, event, self._camera_locations.get(camera.device_id))
        if not self._enabled or item is None:
            return
        item = self._accept(camera, item, new=True)
        if self._complete(camera, item):
            job = self._active_jobs.pop((camera.device_id, str(created)), None)
            if job is not None:
                self._core.tasks.cancel(job)
        else:
            self._start_lookup(camera, created, start, new=True)

    @staticmethod
    def _complete(camera: ArloCamera, item: ArloFeedItem) -> bool:
        if item.is_complete:
            return True
        if camera.has_ai_captions:
            return False
        if item.identifications or item.people or item.vehicles:
            return True
        if not item.categories:
            return not camera.has_recognition
        return not (
            ("Vehicle" in item.categories and camera.has_vehicle_recognition)
            or ("Person" in item.categories and camera.has_face_recognition)
        )

    def _accept(self, camera: ArloCamera, item: ArloFeedItem, new: bool) -> ArloFeedItem:
        """Merge partial updates and emit only newly available information."""
        key = (camera.device_id, str(item.created_at))
        previous = self._recent.get(key)
        if previous:
            if previous.feed_id and item.feed_id and previous.feed_id != item.feed_id:
                return previous
            item.feed_id = item.feed_id or previous.feed_id
            item.caption = item.caption or previous.caption
            item.people = item.people or previous.people
            item.vehicles = item.vehicles or previous.vehicles
            item.identifications = item.identifications or previous.identifications
            item.categories = item.categories or previous.categories
        elif len(self._recent) >= 128:
            del self._recent[next(iter(self._recent))]
        self._recent[key] = item
        before = (previous.caption, previous.people, previous.vehicles) if previous else (None, [], [])
        if before != (item.caption, item.people, item.vehicles):
            self._publish(camera, item, fire=new, update=any(before))
        return item

    def _on_camera_new_recording(self, camera: ArloCamera, _attr: str, created: Any) -> None:
        """Callback from ArloCamera when LAST_VIDEO_CREATED_KEY changes."""
        start = _recording_start(created)
        if start is None:
            return

        previous = self._latest_recording.get(camera.device_id)
        self._latest_recording[camera.device_id] = max(start, previous or start)
        if not self._enabled:
            return

        has_feed_features = (
            getattr(camera, "has_ai_captions", True)
            or getattr(camera, "has_recognition", True)
        )
        if not has_feed_features:
            return

        # New means recorded after pyaarlo started and strictly newer than previous
        new = start >= self._started and (previous is None or start > previous)
        # A push can precede the Library update. Restore it after the camera
        # has cleared the old recording's attributes, without firing twice.
        if (camera.device_id, str(created)) in self._recent:
            self._core.tasks.run_now(self._restore_recording, camera=camera, created=created)
            return
        self._start_lookup(camera, created, start, new=new)

    async def _restore_recording(self, camera: ArloCamera, created: Any) -> None:
        item = self._recent.get((camera.device_id, str(created)))
        if self._enabled and item:
            self._publish(camera, item, fire=False, update=False)

    def _start_lookup(
        self, camera: ArloCamera, created: Any, start: datetime, new: bool
    ) -> None:
        """Schedule lookup task for a recording if not already active."""
        key = (camera.device_id, str(created))
        if key not in self._active_jobs:
            self._active_jobs[key] = self._core.tasks.run_now(
                self._run_lookup, camera=camera, created=created, start=start, new=new
            )

    async def _run_lookup(
        self, camera: ArloCamera, created: Any, start: datetime, new: bool
    ) -> None:
        key = (camera.device_id, str(created))
        job = self._active_jobs.get(key)
        try:
            await self._follow_recording(camera, created, start, new)
        except FeedMetadataError as err:
            if self._enabled:
                self._set_failing(True, err)
        except Exception as err:
            self._core.log.error(f"feed: error following recording for {camera.name}: {err}")
        else:
            self._set_failing(False)
        finally:
            if self._active_jobs.get(key) == job:
                self._active_jobs.pop(key, None)

    async def _follow_recording(
        self, camera: ArloCamera, created: Any, start: datetime, new: bool
    ) -> None:
        """Follow a recording's Feed item across retry delays."""
        owner = getattr(camera, "owner_id", None) or getattr(camera, "user_id", None) or ""
        item_dict: dict[str, Any] | None = None
        key = (camera.device_id, str(created))
        delays = (PUSH_GRACE_SECONDS, *RECHECK_DELAYS) if new else (0,)
        for delay in delays:
            if delay > 0:
                await asyncio.sleep(delay)
            if not self._enabled or not self._core.be.feed_available:
                return
            recent = self._recent.get(key)
            if recent:
                if self._complete(camera, recent):
                    return
                item_dict = recent.raw

            item_dict = await self._find_recording_item(camera, created, start, owner, item_dict)
            loc_id = self._camera_locations.get(camera.device_id)
            feed_item = await self.build_feed_item(owner, item_dict, location_id=loc_id)
            if not self._enabled:
                return

            if feed_item:
                merged = self._accept(camera, feed_item, new)
                # A recognition-only camera may never identify an unfamiliar subject.
                if not camera.has_ai_captions or self._complete(camera, merged):
                    return

        if item_dict is None:
            self._core.log.debug(f"feed: {camera.name} recording {created} not found in Arlo Feed")

    async def _find_recording_item(
        self,
        camera: ArloCamera,
        created: Any,
        start: datetime,
        owner: str,
        current: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Find or re-read Feed item dict for a recording."""
        device_id = camera.device_id
        if current is not None and current.get("feedId"):
            location = self._camera_locations.get(device_id)
            if location:
                updated = await self.item(owner, location, current["feedId"])
                if updated:
                    return updated
                return current

        known_loc = self._camera_locations.get(device_id)
        locations = (
            [known_loc]
            if known_loc
            else [loc.device_id for loc in self._objs.locations]
        )
        if not locations:
            loc_id = getattr(camera, "location_id", None)
            if loc_id:
                locations = [loc_id]

        error: FeedMetadataError | None = None
        answered = False
        for location, day in itertools.product(locations, _feed_days(start)):
            try:
                page = await self._page((owner, location, device_id, day), fresh=True)
            except FeedMetadataError as err:
                if err.http_status in (429, 503):
                    raise
                error = err
                continue
            answered = True
            candidate = page.get(str(created))
            if candidate:
                self._camera_locations[device_id] = location
                return candidate

        if error is not None and not answered:
            raise error
        return None

    @staticmethod
    def _apply_video(video: ArloVideo, item: ArloFeedItem) -> None:
        video.caption = item.caption
        video.recognized_people = item.people
        video.recognized_vehicles = item.vehicles
        video.feed_id = item.feed_id

    def _publish(
        self, camera: ArloCamera, feed_item: ArloFeedItem, fire: bool, update: bool
    ) -> None:
        """Update camera attributes, media video, and trigger callbacks."""
        is_last = str(camera.attribute(LAST_VIDEO_CREATED_KEY)) == str(feed_item.created_at)
        if is_last:
            self._captions[camera.device_id] = feed_item
            camera._save_and_do_callbacks(LAST_VIDEO_CAPTION_KEY, feed_item.caption)
            camera._save_and_do_callbacks(LAST_VIDEO_PEOPLE_KEY, feed_item.people)
            camera._save_and_do_callbacks(LAST_VIDEO_VEHICLES_KEY, feed_item.vehicles)

        # Enrich corresponding video in media library if present
        ml = getattr(self._objs, "ml", None)
        video = None
        if ml is not None and hasattr(ml, "videos"):
            _, video_list = ml.videos
            for v in video_list:
                if (
                    str(v.created_at) == str(feed_item.created_at)
                    and getattr(v.camera, "device_id", None) == camera.device_id
                ):
                    self._apply_video(v, feed_item)
                    video = v
                    break

        if fire:
            event_data = {
                "device_id": camera.device_id,
                "camera_name": camera.name,
                "created": feed_item.created_at,
                "caption": feed_item.caption,
                "people": feed_item.people,
                "vehicles": feed_item.vehicles,
                "captured_at": feed_item.captured_at,
                "update": update,
                "video": video.id if video else None,
            }
            camera._do_callbacks(CAPTION_UPDATE_KEY, event_data)

    def _set_failing(self, failing: bool, err: Exception | None = None) -> None:
        if failing and not self._failing:
            self._core.log.warning(f"Arlo Feed is not answering, no event captions: {err}")
        elif self._failing and not failing:
            self._core.log.info("Arlo Feed is answering again")
        self._failing = failing
