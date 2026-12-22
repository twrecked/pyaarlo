import asyncio
import base64
import inspect
import pprint
import threading
import time
from typing import Any
import zlib

from .constant import (
    ACTIVITY_STATE_KEY,
    AUDIO_ANALYTICS_KEY,
    AUDIO_POSITION_KEY,
    AUDIO_SPEAKER_KEY,
    AUDIO_TRACK_KEY,
    BLANK_IMAGE,
    BRIGHTNESS_KEY,
    CAPTURED_TODAY_KEY,
    CRY_DETECTION_KEY,
    DEFAULT_REMOTE_SNAPSHOT_TIMEOUT,
    FLIP_KEY,
    FLOODLIGHT_BRIGHTNESS1_KEY,
    FLOODLIGHT_BRIGHTNESS2_KEY,
    FLOODLIGHT_KEY,
    IDLE_SNAPSHOT_PATH,
    LAMP_STATE_KEY,
    LAST_CAPTURE_KEY,
    LAST_IMAGE_DATA_KEY,
    LAST_IMAGE_KEY,
    LAST_IMAGE_SRC_KEY,
    LAST_VIDEO_CREATED_KEY,
    LAST_VIDEO_URL_KEY,
    LAST_VIDEO_THUMBNAIL_URL_KEY,
    LAST_VIDEO_OBJECT_TYPE,
    LAST_VIDEO_OBJECT_REGION,
    LAST_VIDEO_CAPTION_KEY,
    LAST_VIDEO_PEOPLE_KEY,
    LAST_VIDEO_VEHICLES_KEY,
    LIGHT_BRIGHTNESS_KEY,
    LIGHT_MODE_KEY,
    MEDIA_COUNT_KEY,
    MEDIA_PLAYER_RESOURCE_ID,
    MEDIA_UPLOAD_KEY,
    MEDIA_UPLOAD_KEYS,
    MIRROR_KEY,
    MODEL_BABY,
    MOTION_SENS_KEY,
    NIGHTLIGHT_KEY,
    POWER_SAVE_KEY,
    PRIVACY_KEY,
    RECENT_ACTIVITY_KEY,
    RECENT_ACTIVITY_KEYS,
    RECORD_START_PATH,
    RECORD_STOP_PATH,
    RECORDING_STOPPED_KEY,
    SIP_PUSH_TO_TALK_KEY,
    SIP_STREAMING_KEY,
    SIREN_STATE_KEY,
    SMART_FEATURES_KEY,
    SNAPSHOT_KEY,
    SPOTLIGHT_BRIGHTNESS_KEY,
    SPOTLIGHT_KEY,
    PAN_KEY,
    TILT_KEY,
    STREAM_SNAPSHOT_KEY,
    STREAM_SNAPSHOT_PATH,
    STREAM_START_PATH,
)
from .core import ArloCore
from .child_device import ArloChildDevice
from .objects import ArloObjects
from .utils import the_epoch, http_get_img_async, http_get_async
from .capabilities import ArloCapabilities
from .sip import ArloSip, ArloSipError


class ArloCamera(ArloChildDevice):
    def __init__(self, name: str, core: ArloCore, objs: ArloObjects, attrs):
        super().__init__(name, core, objs, attrs)
        self._stream_lock = asyncio.Lock()
        self._recording_start_lock = asyncio.Lock()
        self._recent = False
        self._recent_job = None
        self._cache_count = None
        self._cached_videos = None
        self._min_days_vdo_cache = self._core.cfg.library_days
        # Used to signal waiting tasks that stream/snapshot state changed
        self._stream_state_event = asyncio.Event()
        self._snapshot_time = the_epoch()
        self._stream_url = None
        self._sip: ArloSip | None = None
        # what user has requested locally
        self._user_requests: set[str] = set()
        # what is keeping the stream open for us
        self._local_users: set[str] = set()
        # what is triggered from elsewhere
        self._remote_users: set[str] = set()

        # default blank image when waiting for camera image to appear
        self._blank_image = base64.standard_b64decode(BLANK_IMAGE)

        self.vdebug(f"camera-count={len(objs.cameras)}")

    def _parse_statistic(self, data, scale):
        """Parse binary statistics returned from the history API"""
        i = 0
        for byte in bytearray(data):
            i = (i << 8) + byte

        if i == 32768:
            return None

        if scale == 0:
            return i

        return float(i) / (scale * 10)

    def _decode_sensor_data(self, properties):
        """Decode, decompress, and parse the data from the history API"""
        b64_input = ""
        for s in properties.get("payload", []):
            # pylint: disable=consider-using-join
            b64_input += s
        if b64_input == "":
            return None

        decoded = base64.b64decode(b64_input)
        data = zlib.decompress(decoded)
        points = []
        i = 0

        while i < len(data):
            points.append(
                {
                    "timestamp": int(1e3 * self._parse_statistic(data[i: (i + 4)], 0)),
                    "temperature": self._parse_statistic(data[(i + 8): (i + 10)], 1),
                    "humidity": self._parse_statistic(data[(i + 14): (i + 16)], 1),
                    "airQuality": self._parse_statistic(data[(i + 20): (i + 22)], 1),
                }
            )
            i += 22

        return points[-1]

    def _dump_activities(self, msg):
        self.debug(
            "{}::reqs='{}',local='{}',remote='{}'".format(
                msg,
                pprint.pformat(self._user_requests),
                pprint.pformat(self._local_users),
                pprint.pformat(self._remote_users),
            )
        )

    # Media library has updated, reload today's events.
    async def _update_from_media_library(self):
        self.debug("reloading cache for " + self._name)
        count, videos = self._objs.ml.videos_for(self)
        if videos:
            captured_today = len([video for video in videos if video.created_today])
            last_captured = videos[0].created_at_pretty(self._core.cfg.last_format)
            last_image = videos[0].thumbnail_url
        else:
            captured_today = 0
            last_captured = None
            last_image = None

        # update local copies
        self._cache_count = count
        self._cached_videos = videos

        # Update latest video details.
        if videos:
            if videos[0].created_at != self._load(LAST_VIDEO_CREATED_KEY):
                self._save_and_do_callbacks(LAST_VIDEO_CREATED_KEY, videos[0].created_at)
                self._save_and_do_callbacks(LAST_VIDEO_URL_KEY, videos[0].video_url)
                self._save_and_do_callbacks(LAST_VIDEO_THUMBNAIL_URL_KEY, videos[0].thumbnail_url)
                self._save_and_do_callbacks(LAST_VIDEO_OBJECT_TYPE, videos[0].object_type)
                self._save_and_do_callbacks(LAST_VIDEO_OBJECT_REGION, videos[0].object_region)
                self._save_and_do_callbacks(LAST_VIDEO_CAPTION_KEY, None)
                self._save_and_do_callbacks(LAST_VIDEO_PEOPLE_KEY, [])
                self._save_and_do_callbacks(LAST_VIDEO_VEHICLES_KEY, [])

        # Tell anyone listening about the new capture and how it affects things.
        self._save_and_do_callbacks(CAPTURED_TODAY_KEY, captured_today)
        if last_captured is not None:
            self._save_and_do_callbacks(LAST_CAPTURE_KEY, last_captured)
        self._do_callbacks(MEDIA_UPLOAD_KEY, True)

        # new snapshot?
        snapshot = self._objs.ml.snapshot_for(self)
        if snapshot is not None:
            if self._load(SNAPSHOT_KEY, None) != snapshot.image_url:
                self.debug("snapshot updated for media " + self.name)
                self._save(SNAPSHOT_KEY, snapshot.image_url)
                self._core.tasks.run_now(self._update_image_from_snapshot)
            else:
                self.debug("snapshot already done for " + self.name)

        # New image? Then fetch it an update image details.
        if last_image is not None:
            if self._load(LAST_IMAGE_KEY, None) != last_image:
                self.debug("image updated for media " + self.name)
                self._save(LAST_IMAGE_KEY, last_image)
                self._core.tasks.run_now(self._update_image_from_capture)
            else:
                self.debug("image already done for " + self.name)

    # Update last captured image.
    async def _update_image_from_capture(self):
        # Get image and date, if fails ignore
        img, date = await http_get_img_async(self._load(LAST_IMAGE_KEY, None))
        if img is None:
            self.debug("failed to load image for " + self.name)
            return

        # Always make this the latest thumbnail image.
        if self._snapshot_time < date:
            self._snapshot_time = date
            date_str = date.strftime(self._core.cfg.last_format)
            self.debug(f"updating image for {self.name} ({date_str})")
            self._save_and_do_callbacks(LAST_IMAGE_SRC_KEY, "capture/" + date_str)
            self._save_and_do_callbacks(LAST_IMAGE_DATA_KEY, img)
        else:
            date_str = date.strftime(self._core.cfg.last_format)
            self.vdebug(f"ignoring image for {self.name} ({date_str})")

    # Update the last snapshot
    async def _update_image_from_snapshot(self, ignore_date=False):
        # Get image and date, if fails ignore.
        img, date = await http_get_img_async(self._load(SNAPSHOT_KEY, None), ignore_date)
        if img is None:
            self.debug("failed to load snapshot for " + self.name)
            return

        # Always make this the latest snapshot image.
        if self._snapshot_time < date:
            self._snapshot_time = date
            date_str = date.strftime(self._core.cfg.last_format)
            self.debug(f"updating snapshot for {self.name} ({date_str})")
            self._save_and_do_callbacks(LAST_IMAGE_SRC_KEY, "snapshot/" + date_str)
            self._save_and_do_callbacks(LAST_IMAGE_DATA_KEY, img)
            await self._stop_snapshot()
        else:
            date_str = date.strftime(self._core.cfg.last_format)
            self.vdebug(f"ignoring snapshot for {self.name} ({date_str})")

    def _set_recent(self, timeo):
        was_recent = self._recent
        self._recent = True
        self._core.tasks.cancel(self._recent_job)
        self._recent_job = self._core.tasks.run_in(self._clear_recent, timeo)
        if not was_recent:
            self.debug("turning recent ON for " + self._name)
            self._do_callbacks(RECENT_ACTIVITY_KEY, True)

    def _clear_recent(self):
        was_recent = self._recent
        self._recent = False
        self._recent_job = None
        if was_recent:
            self.debug("turning recent OFF for " + self._name)
            self._do_callbacks(RECENT_ACTIVITY_KEY, False)

    async def _stop_snapshot(self) -> None:
        # Signal to anybody waiting.
        had_remote = "snapshot" in self._remote_users
        had_request = self.has_user_request("snapshot")
        self._remote_users.discard("snapshot")
        self._user_requests.discard("snapshot")

        if not had_remote and not had_request:
            return

        self._dump_activities("_stop_snapshot")
        self._stream_state_event.set()
        # Clear the event so the next wait will pause
        self._stream_state_event.clear()

        # Stop based on how we were started.
        if self.has_local_user("snapshot"):
            await self._stop_stream(stopping_for="snapshot")

        # Signal stop.
        self.debug("snapshot finished, re-signal real state")
        self._save_and_do_callbacks(
            ACTIVITY_STATE_KEY, self._load(ACTIVITY_STATE_KEY, "unknown")
        )

    def _queue_media_updates(self):
        for retry in self._core.cfg.media_retry:
            self.debug("queueing update in {}".format(retry))
            self._core.tasks.run_in(
                self._objs.ml.queue_update, retry, cb=self._update_from_media_library
            )

    def _mark_as_idle(self):
        """Camera has moved to idle.
        Either we did this or backend did this.
        """
        if self.has_any_local_users:
            self.debug("got a stream/recording stop")
            self._queue_media_updates()
            self._set_recent(self._core.cfg.recent_time)

        # Remove streaming from state
        self.debug("removing streaming activity state")
        self._local_users = set()
        self._remote_users = set()
        self._stream_url = None
        self._dump_activities("_event::idle")
        self._stream_state_event.set()
        self._stream_state_event.clear()

    async def _stop_activity(self):
        """Request the camera stop whatever it is doing and return to the idle state."""
        try:
            await self._core.be.notify(
                device_id=self.base_station.device_id,
                xcloud_id=self.base_station.xcloud_id,
                body={
                    "action": "set",
                    "properties": {"activityState": "idle"},
                    "publishResponse": True,
                    "resource": self.resource_id,
                },
                wait_for="response",
            )
        finally:
            self._mark_as_idle()

    async def _get_stream_url(self, starting_for, user_agent=None):
        """Getting the stream URL without starting local streaming."""
        async with self._stream_lock:
            return await self._get_stream_url_locked(starting_for, user_agent)

    async def _get_stream_url_locked(self, starting_for, user_agent=None):
        body = {
            "action": "get",
            "from": self.web_id,
            "properties": {
                "cameraId": self.device_id,
            },
            "publishResponse": True,
            "responseUrl": "",
            "resource": self.resource_id,
            "to": self.parent_id,
            "transId": self._core.be.gen_trans_id(),
        }

        headers = {"xcloudId": self.xcloud_id}
        if user_agent is not None:
            headers["User-Agent"] = self._core.cfg.user_agent_string(user_agent)

        response = await self._core.be.post(STREAM_START_PATH, body, headers=headers)
        stream_url = (
            response["url"].replace("rtsp://", "rtsps://")
            if response is not None else None
        )
        if stream_url is not None:
            if not self.has_any_local_users:
                self._local_users.add(starting_for)
                self._dump_activities("_get_stream_url")

            self.debug("url={}".format(stream_url))
        else:
            self.debug(f"No stream url for {self.name}")
        self._stream_url = stream_url
        return stream_url

    async def _wait_for_remote_snapshot(self, timeout: float = DEFAULT_REMOTE_SNAPSHOT_TIMEOUT) -> None:
        async def _wait_loop() -> None:
            while (
                self.is_taking_idle_snapshot
                and self.has_remote_user("snapshot")
                and not self.has_user_request("snapshot")
            ):
                self._stream_state_event.clear()
                await self._stream_state_event.wait()

        try:
            await asyncio.wait_for(_wait_loop(), timeout=timeout)
        except asyncio.TimeoutError:
            self.debug("timed out waiting for remote snapshot")

    async def _start_stream(self, starting_for, user_agent=None):
        async with self._stream_lock:
            return await self._start_stream_locked(starting_for, user_agent)

    def _joins_running_stream(self, starting_for):
        """Should this request join a stream we did not start?

        Arlo's own recording, or a live view on another client, counts as a "remote"
        local user, but we never had its URL. A live view asks Arlo for that running
        stream ("get"), which starts nothing. Starting a user stream instead would end
        Arlo's recording when it connects (#151). Snapshot and recording requests do not
        join: they wait for a user stream of their own, which joining never starts.
        """
        if starting_for != "streaming" or self._stream_url is not None:
            return False
        return self.has_remote_user("recording") or self.has_remote_user("streaming")

    async def _start_stream_locked(self, starting_for, user_agent=None):
        # Already streaming. Update sub-activity as needed.
        if self.has_any_local_users:
            if self._joins_running_stream(starting_for):
                if await self._get_stream_url_locked(starting_for, user_agent) is None:
                    return None
            self._local_users.add(starting_for)
            self._dump_activities("_start_stream")
            return self._stream_url

        # Allow short remote motion snapshots to finish.
        timeout = getattr(self._core.cfg, "remote_snapshot_timeout", DEFAULT_REMOTE_SNAPSHOT_TIMEOUT)
        try:
            timeout_val = float(timeout)
        except (TypeError, ValueError):
            timeout_val = DEFAULT_REMOTE_SNAPSHOT_TIMEOUT

        if (
            timeout_val > 0
            and self.is_taking_idle_snapshot
            and self.has_remote_user("snapshot")
            and not self.has_user_request("snapshot")
        ):
            self.debug("waiting for remote snapshot to complete")
            await self._wait_for_remote_snapshot(timeout_val)

        # We can't start a stream if we are doing a straight snapshot.
        if self.is_taking_idle_snapshot:
            return None
        self._local_users.add(starting_for)
        self._dump_activities("_start_stream2")

        body = {
            "action": "set",
            "from": self.web_id,
            "properties": {
                "activityState": "startUserStream",
                "cameraId": self.device_id,
            },
            "publishResponse": True,
            "responseUrl": "",
            "resource": self.resource_id,
            "to": self.parent_id,
            "transId": self._core.be.gen_trans_id(),
        }

        headers = {"xcloudId": self.xcloud_id}
        if user_agent is not None:
            headers["User-Agent"] = self._core.cfg.user_agent_string(user_agent)

        stream_url = None
        try:
            response = await self._core.be.post(STREAM_START_PATH, body, headers=headers)
            if response is not None:
                stream_url = response["url"].replace("rtsp://", "rtsps://")
                self.debug("url={}".format(stream_url))
        finally:
            self._stream_url = stream_url
            if stream_url is None:
                self._local_users.discard(starting_for)
        return stream_url

    async def _stop_stream(self, stopping_for="streaming"):
        if not self.has_local_user(stopping_for):
            return
        self._local_users.discard(stopping_for)
        self._dump_activities("_stop_stream")
        if self.has_any_local_users:
            return
        await self._stop_activity()

    def _event_handler(self, resource, event):
        self.debug(self.name + " CAMERA got one " + resource)

        # Stream has stopped or recording has stopped so new media is available.
        if resource == MEDIA_UPLOAD_KEY:

            # Look for easy keys.
            for key in MEDIA_UPLOAD_KEYS:
                value = event.get(key, None)
                if value is not None:
                    self._save_and_do_callbacks(key, value)

            # The last image thumbnail has changed. Queue an image or snapshot
            # update to download the image and process it.
            if LAST_IMAGE_KEY in event:
                if not self.is_taking_snapshot:
                    self.debug("{} -> thumbnail changed".format(self.name))
                    self._core.tasks.run_now(self._update_image_from_capture)
                else:
                    self.debug(
                        "{} -> snapshot(thumbnail) ready".format(self.name)
                    )
                    self._save(SNAPSHOT_KEY, event.get(LAST_IMAGE_KEY, ""))
                    self._core.tasks.run_now(self._update_image_from_snapshot, ignore_date=True)

            # Recording has stopped so a new video is available. Queue an
            # media update, this could later trigger a snapshot or image
            # update.
            if event.get(RECORDING_STOPPED_KEY, False):
                self.debug("{} -> recording stopped".format(self.name))
                self._objs.ml.queue_update(self._update_from_media_library)

            # Examine the URL passed; snapshots contain `/snapshots/` and
            # recordings contain `recordings`. For snapshot, save URL and queue
            # up an event to download and process it. We do nothing with the
            # recording for now, it will come in via a media update.
            value = event.get(STREAM_SNAPSHOT_KEY, "")
            if "/snapshots/" in value:
                self.debug("{} -> snapshot1 ready".format(self.name))
                self._save(SNAPSHOT_KEY, value)
                self._core.tasks.run_now(self._update_image_from_snapshot)
            if "/recordings/" in value:
                self.debug("{} -> new recording ready".format(self.name))

            # Something just happened.
            self._set_recent(self._core.cfg.recent_time)

            return

        if event.get("action") == "wakeup":
            self.debug(f"{self.name} woke up")
            self._set_recent(self._core.cfg.recent_time)

        # Camera Activity State
        activity = event.get("properties", {}).get("activityState", "unknown")

        # Camera has gone idle.
        if activity == "idle":
            self._mark_as_idle()

        # Camera is active. If we don't know about it then update our status.
        if activity == "fullFrameSnapshot":
            if not self.has_user_request("snapshot"):
                self._remote_users.add("snapshot")
                self.vdebug("handle dodgy remote cameras")
                self._core.tasks.run_in(self._stop_snapshot, self._core.cfg.snapshot_timeout)
            self._dump_activities("_event::snap")
        if activity == "alertStreamActive":
            if not self.has_user_request("recording"):
                self._remote_users.add("recording")
                if not self.has_any_local_users:
                    self._local_users.add("remote")
            self._stream_state_event.set()
            self._stream_state_event.clear()
            self._dump_activities("_event::record")
        if activity == "userStreamActive":
            if not self.has_user_request("streaming"):
                self._remote_users.add("streaming")
                if not self.has_any_local_users:
                    self._local_users.add("remote")
            self._stream_state_event.set()
            self._stream_state_event.clear()
            self._dump_activities("_event::stream")

        # Snapshot is updated. Queue retrieval.
        if event.get("action", "") == "fullFrameSnapshotAvailable":
            value = event.get("properties", {}).get(
                "presignedFullFrameSnapshotUrl", None
            )
            if value is not None:
                self.debug("{} -> snapshot2 ready".format(self.name))
                self._save(SNAPSHOT_KEY, value)
                self._core.tasks.run_now(self._update_image_from_snapshot)

        # Non subscription...
        if event.get("action", "") == "lastImageSnapshotAvailable":
            value = event.get("properties", {}).get("presignedLastImageUrl", None)
            if value is not None:
                self.debug("{} -> snapshot3 ready".format(self.name))
                self._save(SNAPSHOT_KEY, value)
                self._core.tasks.run_now(self._update_image_from_snapshot)

        # Ambient sensors update, decode and push changes.
        if resource.endswith("/ambientSensors/history"):
            data = self._decode_sensor_data(event.get("properties", {}))
            if data is not None:
                self._save_and_do_callbacks("temperature", data.get("temperature"))
                self._save_and_do_callbacks("humidity", data.get("humidity"))
                self._save_and_do_callbacks("airQuality", data.get("airQuality"))

        # Properties settings.
        properties = event.get("properties", {})

        # Anything to trip recent activity?
        for key in properties:
            if key in RECENT_ACTIVITY_KEYS and properties[key] in (True, "true", "True", 1):
                self.debug("recent activity key")
                self._set_recent(self._core.cfg.recent_time)

        # Local record stopped, try and trip and update.
        if properties.get("localRecordingActive", True) is False:
            self.debug("local recording stopped, updating media")
            self._queue_media_updates()

        # Night light status.
        nightlight = properties.get(NIGHTLIGHT_KEY, None)
        if nightlight is not None:
            self.debug(
                "got a night light {}".format(nightlight.get("enabled", False))
            )
            if nightlight.get("enabled", False) is True:
                self._save_and_do_callbacks(LAMP_STATE_KEY, "on")
            else:
                self._save_and_do_callbacks(LAMP_STATE_KEY, "off")

            brightness = nightlight.get("brightness")
            if brightness is not None:
                self._save_and_do_callbacks(LIGHT_BRIGHTNESS_KEY, brightness)

            mode = nightlight.get("mode")
            if mode is not None:
                rgb = nightlight.get("rgb")
                temperature = nightlight.get("temperature")

                light_mode = {"mode": mode}

                if rgb is not None:
                    light_mode["rgb"] = rgb
                if temperature is not None:
                    light_mode["temperature"] = temperature

                self._save_and_do_callbacks(LIGHT_MODE_KEY, light_mode)

        # Spotlight status.
        spotlight = properties.get(SPOTLIGHT_KEY, None)
        if spotlight is not None:
            self.debug(
                "got a spotlight {}".format(spotlight.get("enabled", False))
            )
            if spotlight.get("enabled", False) is True:
                self._save_and_do_callbacks(SPOTLIGHT_KEY, "on")
            else:
                self._save_and_do_callbacks(SPOTLIGHT_KEY, "off")

            brightness = spotlight.get("intensity")
            if brightness is not None:
                self._save_and_do_callbacks(SPOTLIGHT_BRIGHTNESS_KEY, brightness)

        # Floodlight status.
        floodlight = properties.get(FLOODLIGHT_KEY, None)
        if floodlight is not None:
            self.debug("got a flood light {}".format(floodlight.get("on", False)))
            self._save_and_do_callbacks(FLOODLIGHT_KEY, floodlight)

        # Audio analytics.
        audioanalytics = properties.get(AUDIO_ANALYTICS_KEY, None)
        if audioanalytics is not None:
            triggered = audioanalytics.get(CRY_DETECTION_KEY, {}).get(
                "triggered", False
            )
            self._save_and_do_callbacks(CRY_DETECTION_KEY, triggered)

        # Pass event to lower level.
        super()._event_handler(resource, event)

    @property
    def resource_type(self):
        return "cameras"

    @property
    def last_thumbnail(self):
        """Returns the URL of the last image as reported by Arlo."""
        return self._load(LAST_IMAGE_KEY, None)

    @property
    def last_snapshot(self):
        """Returns the URL of the last snapshot as reported by Arlo."""
        return self._load(SNAPSHOT_KEY, None)

    @property
    def last_image(self):
        """Returns the URL of the last snapshot or image taken.

        Will pick snapshot or image based on most recently updated.
        """
        image = None
        if self.last_image_source.startswith("snapshot/"):
            image = self.last_snapshot
        if image is None:
            image = self.last_thumbnail
        return image

    @property
    def last_image_from_cache(self):
        """Returns the last image or snapshot in binary format.

        :return: Binary reprsensation of the last image.
        :rtype: bytearray
        """
        return self._load(LAST_IMAGE_DATA_KEY, self._blank_image)

    @property
    def last_image_source(self):
        """Returns a string describing what triggered the last image capture.

        Currently either `capture/${date}` or `snapshot/${date}`.
        """
        return self._load(LAST_IMAGE_SRC_KEY, "")

    @property
    def last_video(self):
        """Returns a video object describing the last captured video.

        :return: Video object or `None` if no videos present.
        :rtype: ArloVideo
        """
        if self._cached_videos:
            return self._cached_videos[0]
        return None

    @property
    def last_video_url(self):
        return self._load(LAST_VIDEO_URL_KEY, None)

    @property
    def last_video_thumbnail_url(self):
        return self._load(LAST_VIDEO_THUMBNAIL_URL_KEY, None)

    @property
    def last_video_object_type(self):
        return self._load(LAST_VIDEO_OBJECT_TYPE, None)

    @property
    def last_video_object_region(self):
        return self._load(LAST_VIDEO_OBJECT_REGION, None)

    @property
    def last_video_caption(self) -> str | None:
        return self._load(LAST_VIDEO_CAPTION_KEY, None)

    @property
    def last_video_people(self) -> list[str]:
        return self._load(LAST_VIDEO_PEOPLE_KEY, [])

    @property
    def last_video_vehicles(self) -> list[str]:
        return self._load(LAST_VIDEO_VEHICLES_KEY, [])

    @property
    def smart_features(self) -> dict[str, Any] | None:
        """Return videoFeatures dictionary for this camera from subscription features, or None if not loaded."""
        all_features = self._core.st.get(["ARLO", SMART_FEATURES_KEY], default=None)
        if all_features is None:
            return None
        if isinstance(all_features, dict):
            for key, val in all_features.items():
                if (key == self.device_id or key.endswith(f"_{self.device_id}")) and isinstance(val, dict):
                    smart = val.get("smartFeatures", {})
                    if isinstance(smart, dict):
                        vf = smart.get("videoFeatures", {})
                        if isinstance(vf, dict):
                            return vf
        return {}

    @property
    def has_ai_captions(self) -> bool:
        """Returns True if camera supports and has AI event captions enabled."""
        vf = self.smart_features
        if vf is None:
            return True
        return bool(vf.get("aiCaptions", False))

    @property
    def has_vehicle_recognition(self) -> bool:
        """Returns True if camera supports and has vehicle recognition enabled."""
        vf = self.smart_features
        if vf is None:
            return True
        return bool(vf.get("vehicleRecognition", False))

    @property
    def has_face_recognition(self) -> bool:
        """Returns True if camera supports and has face recognition enabled."""
        vf = self.smart_features
        if vf is None:
            return True
        return bool(vf.get("faceRecognition", False))

    @property
    def has_recognition(self) -> bool:
        """Returns True if camera supports vehicle or face recognition."""
        return self.has_vehicle_recognition or self.has_face_recognition

    def last_n_videos(self, count):
        """Returns the last count video objects describing the last captured videos.

        :return: `count` video objects or `None` if no videos present.
        :rtype: list(ArloVideo)
        """
        if self._cached_videos:
            return self._cached_videos[:count]
        return []

    @property
    def last_capture(self):
        """Returns a date string showing when the last video was captured.

        It uses the format returned by `last_capture_date_format`.
        """
        return self._load(LAST_CAPTURE_KEY, None)

    @property
    def last_capture_date_format(self):
        """Returns a date format string used by the last_capture function.

        You can set this value in the parameters passed to PyArlo.
        """
        return self._core.cfg.last_format

    @property
    def brightness(self):
        """Returns the camera brightness setting."""
        return self._load(BRIGHTNESS_KEY, None)

    @brightness.setter
    def brightness(self, brightness):
        """Set camera brightness (sync wrapper)."""
        self._core.tasks.run_now(self.set_brightness, brightness=brightness)

    async def set_brightness(self, brightness):
        """Set camera brightness (-2 to 2) asynchronously.

        NOTE: Brightness is between -2 and 2 in increments of 1 (-2, -1, 0, 1, 2).
        Setting it to an invalid value has no effect.
        """
        body = {
            "action": "set",
            "resource": self.resource_id,
            "publishResponse": True,
            "properties": {"brightness": brightness},
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    @property
    def flip_state(self):
        """Returns `True` if the camera is flipped, `False` otherwise."""
        return self._load(FLIP_KEY, None)

    @property
    def mirror_state(self):
        """Returns `True` if the camera is mirrored, `False` otherwise."""
        return self._load(MIRROR_KEY, None)

    @property
    def motion_detection_sensitivity(self):
        """Returns the camera motion sensitivity setting."""
        return self._load(MOTION_SENS_KEY, None)

    @property
    def powersave_mode(self):
        """Returns `True` if the camera is on power save mode, `False` otherwise."""
        return self._load(POWER_SAVE_KEY, None)

    @property
    def unseen_videos(self):
        """Returns the camera unseen video count."""
        return self._load(MEDIA_COUNT_KEY, 0)

    @property
    def captured_today(self):
        """Returns the number of videos captured today."""
        return self._load(CAPTURED_TODAY_KEY, 0)

    @property
    def min_days_vdo_cache(self):
        return self._min_days_vdo_cache

    @min_days_vdo_cache.setter
    def min_days_vdo_cache(self, value):
        self._min_days_vdo_cache = value

    async def update_media(self, wait=None):
        """Requests latest list of recordings from the backend server.

        :param wait if True then wait for completion, if False then don't wait,
        if None then use inline_mode setting.

        Reloads the videos library from Arlo.
        """
        if wait is None:
            wait = self._core.cfg.inline_mode
        if wait:
            self.debug("doing media update")
            await self._update_from_media_library()
        else:
            self.debug("queueing media update")
            self._core.tasks.run_now(self._update_from_media_library)

    async def update_last_image(self, wait=None):
        """Requests last thumbnail from the backend server.

        :param wait if True then wait for completion, if False then don't wait,
        if None then use inline_mode setting.

        Updates the last image.
        """
        if wait is None:
            wait = self._core.cfg.inline_mode
        if wait:
            self.debug("doing image update")
            await self._update_image_from_capture()
        else:
            self.debug("queueing image update")
            self._core.tasks.run_now(self._update_image_from_capture)

    async def update_ambient_sensors(self):
        """Requests the latest temperature, humidity and air quality settings.
        """
        if self.model_id == MODEL_BABY:
            await self._core.be.notify(
                device_id=self.base_station.device_id,
                xcloud_id=self.base_station.xcloud_id,
                body={
                    "action": "get",
                    "resource": "cameras/{}/ambientSensors/history".format(
                        self.device_id
                    ),
                    "publishResponse": False,
                },
            )

    async def _take_streaming_snapshot(self):
        body = {
            "xcloudId": self.xcloud_id,
            "parentId": self.parent_id,
            "deviceId": self.device_id,
            "olsonTimeZone": self.timezone,
        }
        await self._core.be.post(
            path=STREAM_SNAPSHOT_PATH,
            params=body,
            headers={"xcloudId": self.xcloud_id},
        )

    async def _take_idle_snapshot(self):
        body = {
            "action": "set",
            "from": self.web_id,
            "properties": {"activityState": "fullFrameSnapshot"},
            "publishResponse": True,
            "resource": self.resource_id,
            "to": self.parent_id,
            "transId": self._core.be.gen_trans_id(),
        }
        await self._core.be.post(
            path=IDLE_SNAPSHOT_PATH,
            params=body,
            headers={"xcloudId": self.xcloud_id},
        )

    async def _request_snapshot(self):
        if self.has_user_request("snapshot"):
            return
        stream_snapshot = self.has_any_local_users
        self._user_requests.add("snapshot")
        self._dump_activities("request_snapshot")
        snapshot_running = self.has_remote_user("snapshot")

        self._save_and_do_callbacks(ACTIVITY_STATE_KEY, "fullFrameSnapshot")
        if not snapshot_running:
            if stream_snapshot:
                self.debug("streaming/recording snapshot")
                await self._take_streaming_snapshot()
                if self._core.cfg.stream_snapshot_stop > 0:
                    self.debug(
                        "queing stream stop in {}".format(
                            self._core.cfg.stream_snapshot_stop
                        )
                    )
                    self._core.tasks.run_in(
                        self._stop_stream,
                        self._core.cfg.stream_snapshot_stop,
                        stopping_for="snapshot",
                    )
            else:
                self.debug("idle snapshot")
                await self._take_idle_snapshot()

        for check in self._core.cfg.snapshot_checks:
            self.debug("queueing snapshot check in {}".format(check))
            self._core.tasks.run_in(
                self._objs.ml.queue_update, check, cb=self._update_from_media_library
            )

    async def request_snapshot(self):
        """Requests a snapshot from the camera asynchronously without waiting.

        This method triggers the camera to take a snapshot and returns immediately (None).
        The resulting snapshot will update `last_thumbnail` and fire attribute callbacks
        for `lastImageSource` and `presignedLastImageData`.

        To wait for the image and receive binary bytes directly, use `get_snapshot()`.
        """
        await self._request_snapshot()

        self.vdebug("handle dodgy cameras")
        self._core.tasks.run_in(self._stop_snapshot, self._core.cfg.snapshot_timeout)

    async def get_snapshot(self, timeout=60):
        """Gets a snapshot from the camera and returns it.

        :param timeout: how long to wait, in seconds, before stopping the snapshot attempt
        :return: a binary represention of the image, or the last image if snapshot timed out
        :rtype: bytearray
        """
        await self._request_snapshot()

        mnow = time.monotonic()
        mend = mnow + timeout
        while mnow < mend and self.has_user_request("snapshot"):
            await asyncio.sleep(0.5)
            mnow = time.monotonic()
        self.debug("finished snapshot")
        return self.last_image_from_cache

    @property
    def is_taking_snapshot(self):
        """Returns `True` if camera is taking a snapshot, `False` otherwise.

        Snapshot can be started from anywhere.
        """
        return self.has_user_request("snapshot") or self.has_remote_user("snapshot")

    @property
    def is_taking_idle_snapshot(self):
        """Returns `True` if camera is taking a non-streaming snapshot, `False`
        otherwise.
        """
        return self.is_taking_snapshot and not self.has_any_local_users

    @property
    def is_recording(self):
        """Returns `True` if camera is recording a video, `False` otherwise.

        Recording can be started from anywhere.
        """
        return self.has_user_request("recording") or self.has_remote_user("recording")

    @property
    def is_streaming(self):
        """Returns `True` if camera is streaming a video, `False` otherwise.

        Stream has to be started locally.
        Covers both RTSPS and SIP/WebRTC paths.
        """
        return (
            self.has_user_request("streaming")
            or self.has_remote_user("streaming")
            or self.has_user_request("sip")
            or self.has_remote_user("sip")
        )

    @property
    def supports_sip_streaming(self) -> bool:
        """Returns `True` if this camera supports live SIP/WebRTC streaming."""
        return self.has_capability(SIP_STREAMING_KEY)

    @property
    def supports_sip_push_to_talk(self) -> bool:
        """Returns `True` if this camera signals push-to-talk over SIP."""
        return self.has_capability(SIP_PUSH_TO_TALK_KEY)

    @property
    def has_full_duplex_push_to_talk(self) -> bool:
        """Returns `True` if this camera supports simultaneous talk/listen push-to-talk."""
        from .capabilities import has_full_duplex_push_to_talk
        return has_full_duplex_push_to_talk(self._core, self.model_id, self.interface_version)

    @property
    def stream_protocols(self) -> set[str]:
        """Returns the set of streaming protocols this camera is known to support."""
        protocols = {"rtsps"}
        if self.supports_sip_streaming:
            protocols.add("sip")
        return protocols

    def has_user_request(self, activity):
        return activity in self._user_requests

    @property
    def has_any_user_requests(self):
        return len(self._user_requests) != 0

    def has_local_user(self, activity):
        return activity in self._local_users

    @property
    def has_any_local_users(self):
        return len(self._local_users) != 0

    def has_remote_user(self, activity):
        return activity in self._remote_users

    @property
    def has_any_remote_users(self):
        return len(self._remote_users) != 0

    def has_activity(self, activity):
        """Returns `True` is camera is performing a particular activity,
        `False` otherwise.
        """
        return (
            self.has_user_request(activity)
            or self.has_local_user(activity)
            or self.has_remote_user(activity)
        )

    @property
    def was_recently_active(self):
        """Returns `True` if camera was recently active, `False` otherwise."""
        return self._recent

    @property
    def state(self):
        """Returns the camera's current state."""
        if not self.is_on:
            return "off"
        if self.has_local_user("snapshot"):
            if self.has_local_user("recording"):
                return "recording + snapshot"
            if self.has_local_user("streaming"):
                return "streaming + snapshot"
            return "taking snapshot"
        if self.has_activity("recording"):
            return "recording"
        if self.has_activity("streaming"):
            return "streaming"
        if self.was_recently_active:
            return "recently active"
        return super().state
    
    async def get_stream_url(self, user_agent=None):
        """Getting the stream URL without starting local streaming."""
        return await self._get_stream_url("remote", user_agent)

    async def get_stream(self, user_agent=None):
        """Start a stream and return the URL for it.

        Code does nothing with the url, it's up to you to pass the url to something.

        The stream will stop if nothing connects to it within 30 seconds.
        """
        return await self._start_stream("streaming", user_agent)

    async def start_stream(self, user_agent=None):
        """Start a stream and return the URL for it.

        Code does nothing with the url, it's up to you to pass the url to something.

        The stream will stop if nothing connects to it within 30 seconds.
        """
        return await self._start_stream("streaming", user_agent)

    async def start_snapshot_stream(self, user_agent=None):
        return await self._start_stream("snapshot", user_agent)

    async def start_recording_stream(self, user_agent=None):
        return await self._start_stream("recording", user_agent)

    async def stop_stream(self):
        await self._stop_stream("streaming")

    async def stop_snapshot_stream(self):
        await self._stop_stream("snapshot")

    async def stop_recording_stream(self):
        await self._stop_stream("recording")

    async def async_update_capabilities(self) -> dict[str, Any]:
        """Fetch and refresh the cloud capability document for this camera."""
        from .capabilities import get_capabilities
        return await get_capabilities(self._core, self.model_id, self.interface_version)

    async def _async_ptz_notify(self, action: str, properties: dict[str, Any]) -> bool:
        """Return whether the cloud accepted the command, not motor completion."""
        gateway = self if self.parent_id == self.device_id else self.base_station
        if gateway is None or gateway.device_id != self.parent_id:
            return False
        transaction = await self._core.be.notify(
            device_id=gateway.device_id,
            xcloud_id=gateway.xcloud_id,
            body={
                "action": action,
                "resource": f"{self.resource_id}/ptz",
                "publishResponse": True,
                "properties": properties,
            },
            wait_for="response",
        )
        return bool(transaction)

    async def async_ptz_relative_move(self, pan: float, tilt: float) -> bool:
        """Move by normalized offsets; positive values move right and up."""
        for value, axis in ((pan, PAN_KEY), (tilt, TILT_KEY)):
            if type(value) not in (float, int) or not -1 <= value <= 1:
                raise ValueError("PTZ offsets must be between -1 and 1")
            if value and not self.has_capability(axis):
                raise ValueError(f"Camera does not support {axis}")
        if not pan and not tilt:
            raise ValueError("Specify a nonzero pan or tilt offset")
        return await self._async_ptz_notify(
            "relativeMove",
            {"panTiltSpaces": {"translationGenericSpace": {"x": pan, "y": tilt}}},
        )

    async def async_ptz_home(self) -> bool:
        """Return a motorized camera to its saved home position."""
        if not (self.has_capability(PAN_KEY) or self.has_capability(TILT_KEY)):
            raise ValueError("Camera does not support pan or tilt")
        return await self._async_ptz_notify("gotoHomePosition", {})

    async def get_sip_info(self) -> dict[str, Any]:
        """Opens SIP/WebRTC signaling for this camera and returns its ICE servers.

        This call is REST-only - it deliberately does not open the signaling
        websocket yet.
        :return: `{"ice_servers": [...]}`, shaped for an RTCConfiguration.
        """
        # Pre-fetch capabilities to ensure cloud document is cached
        try:
            from .capabilities import get_capabilities
            await get_capabilities(self._core, self.model_id, self.interface_version)
        except Exception as e:
            self.debug(f"could not pre-fetch capabilities: {e}")

        if self._sip is None:
            self._sip = ArloSip(
                self._core,
                self,
                timeout=self._core.cfg.sip_timeout,
                keepalive_interval=self._core.cfg.sip_keepalive,
                sip_user_agent=self._core.cfg.sip_user_agent,
                ws_port=self._core.cfg.sip_ws_port,
            )
        await self._sip.fetch_info()
        return {"ice_servers": self._sip.ice_servers}

    async def start_sip_stream(self, offer_sdp: str) -> str:
        """Negotiates a SIP/WebRTC call and returns Arlo's answer SDP.

        :param offer_sdp: A complete WebRTC offer SDP from your own peer connection.
        :return: Arlo's answer SDP, repaired and ready for peer connection.
        """
        if self._sip is None:
            raise ArloSipError("call get_sip_info() first")

        await self._sip.ensure_connected()
        answer_sdp = await self._sip.start(offer_sdp)

        async with self._stream_lock:
            self._local_users.add("sip")
            self._user_requests.add("sip")
            self._dump_activities("_start_sip_stream")
            self._stream_state_event.set()

        return answer_sdp

    async def stop_sip_stream(self) -> None:
        """Ends the SIP/WebRTC call opened by `start_sip_stream()`, if any."""
        if self._sip is not None:
            await self._sip.close()
            self._sip = None

        async with self._stream_lock:
            self._local_users.discard("sip")
            self._user_requests.discard("sip")
            self._dump_activities("_stop_sip_stream")
            self._stream_state_event.set()

    async def wait_for_user_stream(self, timeout=15):
        self.debug("waiting for stream")
        try:
            async with asyncio.timeout(timeout):
                while not self.has_remote_user("streaming"):
                    self._stream_state_event.clear()
                    await self._stream_state_event.wait()
        except asyncio.TimeoutError:
            self.debug("timed out waiting for stream")

        active = self.has_remote_user("streaming")

        # Is active, give a small delay to get going.
        if active:
            self.debug("delaying stream start")
            await asyncio.sleep(self._core.cfg.user_stream_delay)
        return active

    async def get_video(self):
        """Download and return the last recorded video.

        **Note:** Prefer getting the url and downloading it yourself.
        """
        video = self.last_video
        if video is not None:
            return await http_get_async(video.video_url)
        return None

    async def stop_activity(self):
        """Request the camera stop whatever it is doing and return to the idle state."""
        # has_any_activity
        await self._stop_activity()
        return True

    async def start_recording(
        self, duration: int | None = None, *, fallback_timezone: str | None = None
    ) -> str | None:
        """Start a cloud recording and return the stream URL on acceptance.

        :param duration: recording length in seconds, or None for no scheduled stop.
        :param fallback_timezone: IANA time zone to use if Arlo provides none.

        Arlo stops the recording after 30 seconds if no client connects to
        the stream, and limits recordings to 30 minutes.
        """
        async with self._recording_start_lock:
            source = self._stream_url
            if not self.has_any_local_users or not source:
                return None
            if self.has_user_request("recording"):
                return source

            time_zone = self.timezone or (fallback_timezone or "").strip()
            if not time_zone:
                self._core.log.warning(
                    f"Cannot start Arlo recording for {self.name}: no time zone is available"
                )
                return None

            body = {
                "parentId": self.parent_id,
                "deviceId": self.device_id,
                "olsonTimeZone": time_zone,
            }
            self.debug("starting recording")
            status, _ = await self._core.be.post_with_status(
                path=RECORD_START_PATH,
                params=body,
                headers={"xcloudId": self.xcloud_id},
            )
            if status != 200:
                self._core.log.warning(
                    f"Arlo rejected startRecord for {self.name} (status {status})"
                )
                return None

            self._user_requests.add("recording")
            self._dump_activities("start_recording")
            self._save_and_do_callbacks(ACTIVITY_STATE_KEY, "alertStreamActive")
            if duration is not None:
                self.debug("queueing stop")
                self._core.tasks.run_in(self.stop_recording, duration)
            return source

    async def stop_recording(self, *, release_stream: bool = True) -> bool:
        """Stop a cloud recording and report whether Arlo accepted the request.

        Set release_stream=False when the caller owns the stream's cleanup.
        """
        if not self.has_user_request("recording") and not self.has_remote_user("recording"):
            return False
        self._user_requests.discard("recording")
        self._dump_activities("stop_recording")

        body = {"parentId": self.parent_id, "deviceId": self.device_id}
        self.debug("stopping recording")
        try:
            status, _ = await self._core.be.post_with_status(
                path=RECORD_STOP_PATH,
                params=body,
                headers={"xcloudId": self.xcloud_id},
            )
            if status != 200:
                self._core.log.warning(
                    f"Arlo rejected stopRecord for {self.name} (status {status})"
                )
            return status == 200
        finally:
            if release_stream:
                self._core.tasks.run_in(self.stop_recording_stream, 1)

    @property
    def _siren_resource_id(self):
        return "siren/{}".format(self.device_id)

    @property
    def siren_state(self):
        return self._load(SIREN_STATE_KEY, "off")

    @siren_state.setter
    def siren_state(self, state: str | bool):
        self._core.tasks.run_now(self.set_siren_state, state=state)

    async def set_siren_state(self, state: str | bool, duration=300, volume=8):
        """Set camera siren state."""
        if state in ("on", True):
            await self.siren_on(duration=duration, volume=volume)
        else:
            await self.siren_off()

    async def siren_on(self, duration=300, volume=8):
        """Turn camera siren on.

        Does nothing if camera doesn't support sirens.

        :param duration: how long, in seconds, to sound for
        :param volume: how long, from 1 to 8, to sound
        """
        body = {
            "action": "set",
            "resource": self._siren_resource_id,
            "publishResponse": True,
            "properties": {
                "sirenState": "on",
                "duration": int(duration),
                "volume": int(volume),
                "pattern": "alarm",
            },
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def siren_off(self):
        """Turn camera siren off.

        Does nothing if camera doesn't support sirens.
        """
        body = {
            "action": "set",
            "resource": self._siren_resource_id,
            "publishResponse": True,
            "properties": {"sirenState": "off"},
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    @property
    def is_on(self):
        """Returns `True` if the camera turned on."""
        return not self._load(PRIVACY_KEY, False)

    @is_on.setter
    def is_on(self, value: bool):
        self._core.tasks.run_now(self.set_is_on, value=value)

    async def set_is_on(self, value: bool):
        """Set camera power/privacy state."""
        if value:
            await self.turn_on()
        else:
            await self.turn_off()

    async def turn_on(self):
        """Turn the camera on."""
        body = {
            "action": "set",
            "resource": self.resource_id,
            "publishResponse": True,
            "properties": {"privacyActive": False},
        }
        await self._core.be.notify(
            device_id=self.base_station.device_id,
            xcloud_id=self.base_station.xcloud_id,
            body=body
        )

    async def turn_off(self):
        """Turn the camera off."""
        body = {
            "action": "set",
            "resource": self.resource_id,
            "publishResponse": True,
            "properties": {"privacyActive": True},
        }
        await self._core.be.notify(
            device_id=self.base_station.device_id,
            xcloud_id=self.base_station.xcloud_id,
            body=body
        )

    async def get_audio_playback_status(self):
        """Gets the current playback status and available track list"""
        body = {"action": "get", "publishResponse": True, "resource": "audioPlayback"}
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def play_track(self, track_id=None, position=0):
        """Play the track. A track ID of None will resume playing the current
        track.

        :param track_id: track id
        :param position: position in the track
        """
        body = {
            "publishResponse": True,
            "resource": MEDIA_PLAYER_RESOURCE_ID,
        }

        if track_id is not None:
            body.update(
                {
                    "action": "playTrack",
                    "properties": {
                        AUDIO_TRACK_KEY: track_id,
                        AUDIO_POSITION_KEY: position,
                    },
                }
            )
        else:
            body.update(
                {
                    "action": "play",
                }
            )
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def pause_track(self):
        """Pause the playing track."""
        body = {
            "action": "pause",
            "publishResponse": True,
            "resource": MEDIA_PLAYER_RESOURCE_ID,
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def previous_track(self):
        """Skips to the previous track in the playlist."""
        body = {
            "action": "prevTrack",
            "publishResponse": True,
            "resource": MEDIA_PLAYER_RESOURCE_ID,
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def next_track(self):
        """Skips to the next track in the playlist."""
        body = {
            "action": "nextTrack",
            "publishResponse": True,
            "resource": MEDIA_PLAYER_RESOURCE_ID,
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def set_music_loop_mode_continuous(self):
        """Sets the music loop mode to repeat the entire playlist."""
        body = {
            "action": "set",
            "publishResponse": True,
            "resource": "audioPlayback/config",
            "properties": {"config": {"loopbackMode": "continuous"}},
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def set_music_loop_mode_single(self):
        """Sets the music loop mode to repeat the current track."""
        body = {
            "action": "set",
            "publishResponse": True,
            "resource": "audioPlayback/config",
            "properties": {"config": {"loopbackMode": "singleTrack"}},
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def set_shuffle(self, shuffle=True):
        """Sets playback to shuffle.

        :param shuffle: `True` to turn on shuffle.
        """
        body = {
            "action": "set",
            "publishResponse": True,
            "resource": "audioPlayback/config",
            "properties": {"config": {"shuffleActive": shuffle}},
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    @property
    def volume(self) -> int:
        """Returns speaker volume (0-100)."""
        speaker = self._load(AUDIO_SPEAKER_KEY, {})
        if isinstance(speaker, dict):
            return speaker.get("volume", 50)
        return 50

    @volume.setter
    def volume(self, volume: int):
        """Set the speaker volume (sync wrapper)."""
        self._core.tasks.run_now(self.set_volume, volume=volume)

    async def set_volume(self, mute=False, volume=50):
        """Sets the music volume.

        :param mute: `True` to mute the volume.
        :param volume: set volume (0-100)
        """
        body = {
            "action": "set",
            "publishResponse": True,
            "resource": self.resource_id,
            "properties": {"speaker": {"mute": mute, "volume": volume}},
        }
        await self._core.be.notify(
            device_id=self.device_id,
            xcloud_id=self.xcloud_id,
            body=body
        )

    async def _set_nightlight_properties(self, properties):
        self.debug(
            "{}: setting nightlight properties: {}".format(self._name, properties)
        )
        await self._core.be.notify(
            device_id=self.base_station.device_id,
            xcloud_id=self.base_station.xcloud_id,
            body={
                "action": "set",
                "properties": {"nightLight": properties},
                "publishResponse": True,
                "resource": self.resource_id,
            },
        )
        return True

    @property
    def nightlight_is_on(self) -> bool:
        """Returns True if nightlight is on."""
        return self._load(LAMP_STATE_KEY, "off") == "on"

    @nightlight_is_on.setter
    def nightlight_is_on(self, value: bool):
        self._core.tasks.run_now(self.set_nightlight, enabled=value)

    @property
    def nightlight_brightness(self) -> int | None:
        """Returns nightlight brightness (0-255)."""
        return self._load(LIGHT_BRIGHTNESS_KEY, None)

    @nightlight_brightness.setter
    def nightlight_brightness(self, brightness: int):
        self._core.tasks.run_now(self.set_nightlight_brightness, brightness=brightness)

    async def set_nightlight(self, enabled=None, brightness=None, rgb=None, temperature=None, mode=None):
        """Batch set nightlight properties in a single network request."""
        properties = {}
        if enabled is not None:
            properties["enabled"] = bool(enabled)
        if brightness is not None:
            properties["brightness"] = brightness
        if rgb is not None:
            properties["mode"] = "rgb"
            properties["rgb"] = {"red": rgb[0], "green": rgb[1], "blue": rgb[2]}
        elif temperature is not None:
            properties["mode"] = "temperature"
            properties["temperature"] = str(temperature)
        elif mode is not None:
            properties["mode"] = mode
        return await self._set_nightlight_properties(properties)

    async def nightlight_on(self):
        """Turns the nightlight on."""
        return await self._set_nightlight_properties({"enabled": True})

    async def nightlight_off(self):
        """Turns the nightlight off."""
        return await self._set_nightlight_properties({"enabled": False})

    async def set_nightlight_brightness(self, brightness):
        """Sets the nightlight brightness.

        :param brightness: brightness (0-255)
        """
        return await self._set_nightlight_properties({"brightness": brightness})

    async def set_nightlight_rgb(self, red=255, green=255, blue=255):
        """Turns the nightlight color to the specified RGB value.

        :param red: red value
        :param green: green value
        :param blue: blue value
        """
        return await self._set_nightlight_properties({
            "mode": "rgb", "rgb": {"red": red, "green": green, "blue": blue}
        })

    async def set_nightlight_color_temperature(self, temperature):
        """Turns the nightlight to the specified Kelvin color temperature.

        :param temperature: temperature, in Kelvin
        """
        return await self._set_nightlight_properties({
            "mode": "temperature", "temperature": str(temperature)
        })

    async def set_nightlight_mode(self, mode):
        """Turns the nightlight to a particular mode.

        :param mode: either `rgb`, `temperature` or `rainbow`
        :return:
        """
        return await self._set_nightlight_properties({"mode": mode})

    async def _set_spotlight_properties(self, properties):
        self.debug(
            "{}: setting spotlight properties: {}".format(self._name, properties)
        )
        await self._core.be.notify(
            device_id=self.base_station.device_id,
            xcloud_id=self.base_station.xcloud_id,
            body={
                "action": "set",
                "properties": {"spotlight": properties},
                "publishResponse": True,
                "resource": self.resource_id,
            },
        )
        return True

    @property
    def spotlight_state(self) -> str:
        """Returns current spotlight state ('on' or 'off')."""
        return self._load(SPOTLIGHT_KEY, "off")

    @property
    def spotlight_is_on(self) -> bool:
        """Returns True if spotlight is on."""
        return self._load(SPOTLIGHT_KEY, "off") == "on"

    @spotlight_is_on.setter
    def spotlight_is_on(self, value: bool):
        self._core.tasks.run_now(self.set_spotlight, on=value)

    @property
    def spotlight_brightness(self) -> int | None:
        """Returns spotlight brightness (0-255)."""
        intensity = self._load(SPOTLIGHT_BRIGHTNESS_KEY, None)
        if intensity is not None:
            return int(intensity / 100 * 255)
        return None

    @spotlight_brightness.setter
    def spotlight_brightness(self, brightness: int):
        self._core.tasks.run_now(self.set_spotlight_brightness, brightness=brightness)

    def _get_light(self):
        return next((l for l in self._objs.lights if l.device_id == self.device_id), None)

    async def spotlight_on(self):
        """Turns the spotlight on."""
        lt = self._get_light()
        if lt is not None:
            return await lt.turn_on()
        return await self._set_spotlight_properties({"enabled": True})

    async def spotlight_off(self):
        """Turns the spotlight off."""
        lt = self._get_light()
        if lt is not None:
            return await lt.turn_off()
        return await self._set_spotlight_properties({"enabled": False})

    async def set_spotlight(self, on: bool):
        """Set spotlight state."""
        if on:
            return await self.spotlight_on()
        else:
            return await self.spotlight_off()

    async def set_spotlight_brightness(self, brightness):
        """Sets the spotlight brightness.

        :param brightness: brightness (0-255)
        """
        lt = self._get_light()
        if lt is not None:
            return await lt.set_brightness(brightness)
        # Note: Intensity is 0-100 scale, which we map from 0-255 to
        #       provide an API consistent with nightlight brightness
        return await self._set_spotlight_properties({"intensity": (brightness / 255 * 100)})

    async def _set_floodlight_properties(self, properties):
        self.debug(
            "{}: setting floodlight properties: {}".format(self._name, properties)
        )
        await self._core.be.notify(
            device_id=self.base_station.device_id,
            xcloud_id=self.base_station.xcloud_id,
            body={
                "action": "set",
                "properties": {"floodlight": properties},
                "publishResponse": True,
                "resource": self.resource_id,
            },
        )
        return True

    @property
    def floodlight_is_on(self) -> bool:
        """Returns True if floodlight is on."""
        fl = self._load(FLOODLIGHT_KEY, {})
        if isinstance(fl, dict):
            return bool(fl.get("on", False))
        return False

    @floodlight_is_on.setter
    def floodlight_is_on(self, value: bool):
        self._core.tasks.run_now(self.set_floodlight, on=value)

    @property
    def floodlight_brightness(self) -> int | None:
        """Returns floodlight brightness (0-255)."""
        fl = self._load(FLOODLIGHT_KEY, {})
        if isinstance(fl, dict):
            b = fl.get(FLOODLIGHT_BRIGHTNESS1_KEY)
            if b is not None:
                return int(b / 100 * 255)
        return None

    @floodlight_brightness.setter
    def floodlight_brightness(self, brightness: int):
        self._core.tasks.run_now(self.set_floodlight_brightness, brightness=brightness)

    async def floodlight_on(self):
        """Turns the floodlight on."""
        lt = self._get_light()
        if lt is not None:
            return await lt.turn_on()
        return await self._set_floodlight_properties({"on": True})

    async def floodlight_off(self):
        """Turns the floodlight off."""
        lt = self._get_light()
        if lt is not None:
            return await lt.turn_off()
        return await self._set_floodlight_properties({"on": False})

    async def set_floodlight(self, on: bool):
        """Set floodlight on/off state."""
        if on:
            return await self.floodlight_on()
        else:
            return await self.floodlight_off()

    async def set_floodlight_brightness(self, brightness):
        """Sets the floodlight brightness value (0-255)."""
        lt = self._get_light()
        if lt is not None:
            return await lt.set_brightness(brightness)
        percentage = int(brightness / 255 * 100)
        return await self._set_floodlight_properties({
            FLOODLIGHT_BRIGHTNESS1_KEY: percentage,
            FLOODLIGHT_BRIGHTNESS2_KEY: percentage,
        })

    def has_capability(self, cap) -> bool:
        supports = ArloCapabilities.check_camera_supports(self, cap)
        self.vdebug(f"supports {cap} is {supports}")
        return supports
