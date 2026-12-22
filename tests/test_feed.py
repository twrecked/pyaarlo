"""Unit and integration tests for ArloFeed subsystem."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pyaarlo import FeedMetadataError, PyArlo
from pyaarlo.camera import ArloCamera
from pyaarlo.constant import (
    CAPTION_UPDATE_KEY,
    LAST_VIDEO_CAPTION_KEY,
    LAST_VIDEO_CREATED_KEY,
    LAST_VIDEO_PEOPLE_KEY,
    LAST_VIDEO_VEHICLES_KEY,
)
from pyaarlo.feed import (
    LABELS_MAX_AGE,
    LABELS_RETRY_AGE,
    ArloFeed,
    ArloFeedItem,
    ArloFeedLabel,
    captured_at,
)
from pyaarlo.media import ArloVideo
from pyaarlo.objects import ArloObjects


OWNER = "OWNER-123"
LOCATION = "LOC-456"
CAMERA_ID = "CAM-789"
TIMESTAMP_MS = 1716573880000  # 2024-05-24T18:04:40.000Z

SAMPLE_LABELS = {
    "knownFaces": [
        {"labelId": "101", "labelName": "Alice"},
        {"labelId": "102", "labelName": "Bob"},
    ],
    "unknownFaces": [
        {"labelId": "201", "labelName": ""},
    ],
    "knownVehicles": [
        {"labelId": "301", "labelName": "Family Van"},
    ],
    "unknownVehicles": [],
}

SAMPLE_FEED_ITEM = {
    "feedId": "feed-item-1",
    "utcCreatedDate": TIMESTAMP_MS,
    "deviceId": CAMERA_ID,
    "objCategories": ["Person", "Vehicle"],
    "identifications": ["101", "301"],
    "harlem": [
        {
            "shortCaption": "Alice gets out of Family Van",
            "aiDigest": [],
        }
    ],
}


class FakeBackend:
    feed_available = True

    def add_any_listener(self, callback):
        self.listener = callback

    def __init__(self, response=None, http_status=200):
        self.response = response
        self.http_status = http_status
        self.posts = []
        self.gets = []

    async def post_with_status(self, path, params, raw=False):
        self.posts.append((path, params, raw))
        return self.http_status, self.response

    async def get_with_status(self, path, params=None, raw=False):
        self.gets.append((path, params, raw))
        return self.http_status, self.response


def create_fake_feed(backend=None):
    core = MagicMock()
    core.be = backend or FakeBackend({"meta": {"code": 200}, "data": {}})
    core.cfg.name = "test"
    core.cfg.event_captions = True
    core.tasks = MagicMock()
    # Execute run_now immediately in tests if needed
    core.tasks.run_now.side_effect = lambda cb, **kwargs: asyncio.create_task(cb(**kwargs))
    core.tasks.cancel.side_effect = lambda task: task.cancel()
    objs = ArloObjects()
    feed = ArloFeed(core, objs)
    objs.feed = feed
    return feed, core, objs


def test_captured_at_formatting():
    assert captured_at(TIMESTAMP_MS) == "2024-05-24T18:04:40.000+00:00"
    assert captured_at(None) is None
    assert captured_at("invalid") is None


def test_feed_item_dataclass():
    item = ArloFeedItem(
        feed_id="f1",
        created_at=TIMESTAMP_MS,
        device_id=CAMERA_ID,
        caption="A person is walking",
        categories=["Person"],
        identifications=["101"],
        people=["Alice"],
        vehicles=[],
        raw=SAMPLE_FEED_ITEM,
    )
    assert item.captured_at == "2024-05-24T18:04:40.000+00:00"
    assert item.can_be_named is True
    assert item.is_complete is True


def test_feed_item_animal_is_complete_without_names():
    item = ArloFeedItem(
        feed_id="f2",
        created_at=TIMESTAMP_MS,
        device_id=CAMERA_ID,
        caption="A dog runs across the yard",
        categories=["Animal"],
        identifications=[],
        people=[],
        vehicles=[],
        raw={},
    )
    assert item.can_be_named is False
    assert item.is_complete is True


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 429, 503])
async def test_feed_get_preserves_status_and_only_denials_disable_labels(status):
    backend = FakeBackend(http_status=status)
    feed, _, _ = create_fake_feed(backend)
    with pytest.raises(FeedMetadataError) as error:
        await feed.item(OWNER, LOCATION, "feed-1")
    assert error.value.http_status == status
    assert await feed.get_labels_map(OWNER) == {}
    assert (OWNER in feed._unauthorized_labels) == (status in (401, 403))


@pytest.mark.asyncio
async def test_preferences_keep_last_names_and_retry_after_five_minutes():
    backend = FakeBackend({"data": SAMPLE_LABELS})
    feed, _, _ = create_fake_feed(backend)
    names = await feed.get_preferences_map(OWNER, LOCATION)
    assert names["301"] == ("knownVehicles", "Family Van")
    backend.http_status = 503
    assert await feed.get_preferences_map(OWNER, LOCATION, force=True) == names
    assert await feed.resolve_names(OWNER, ["301"], LOCATION) == ([], ["Family Van"])
    assert len(backend.gets) == 2

    backend.http_status = 200
    backend.response = {"data": {"knownVehicles": [{"labelId": "301", "labelName": "Van"}]}}
    with patch("pyaarlo.feed.datetime") as clock:
        clock.now.return_value = datetime.now(timezone.utc) + timedelta(minutes=6)
        assert await feed.resolve_names(OWNER, ["301"], LOCATION) == ([], ["Van"])
    assert len(backend.gets) == 3


@pytest.mark.asyncio
async def test_resolve_names_unauthorized_does_not_raise():
    feed, _, _ = create_fake_feed()
    error = FeedMetadataError("feederror: User is not authorized to perform `get labels`", http_status=200)

    with patch.object(feed, "labels", AsyncMock(side_effect=error)):
        people, vehicles = await feed.resolve_names(OWNER, ["101"])
        assert people == []
        assert vehicles == []
        assert OWNER in feed._unauthorized_labels

        # Subsequent call should immediately return without retrying labels
        people2, vehicles2 = await feed.resolve_names(OWNER, ["102"])
        assert people2 == []
        assert vehicles2 == []


@pytest.mark.asyncio
async def test_resolve_names_with_caching():
    backend = FakeBackend({"success": True, "data": {"labels": SAMPLE_LABELS}})
    feed, _, _ = create_fake_feed(backend)

    people, vehicles = await feed.resolve_names(OWNER, ["101", "301", "999"])
    assert people == ["Alice"]
    assert vehicles == ["Family Van"]
    assert len(backend.gets) == 1

    # Second call should use cache
    people2, vehicles2 = await feed.resolve_names(OWNER, ["102"])
    assert people2 == ["Bob"]
    assert len(backend.gets) == 1


@pytest.mark.asyncio
async def test_labels_refresh_when_unknown_id_past_retry_age():
    backend = FakeBackend({"success": True, "data": {"labels": SAMPLE_LABELS}})
    feed, _, _ = create_fake_feed(backend)

    # Initial fetch
    await feed.resolve_names(OWNER, ["101"])
    assert len(backend.gets) == 1

    # Simulate 6 minutes later with an unknown ID
    cached_names, read_at = feed._labels_cache[OWNER]
    feed._labels_cache[OWNER] = (cached_names, read_at - (LABELS_RETRY_AGE + timedelta(minutes=1)))

    await feed.resolve_names(OWNER, ["999"])
    assert len(backend.gets) == 2


@pytest.mark.asyncio
async def test_build_feed_item_resolves_identifications():
    backend = FakeBackend({"success": True, "data": {"labels": SAMPLE_LABELS}})
    feed, _, _ = create_fake_feed(backend)

    item = await feed.build_feed_item(OWNER, SAMPLE_FEED_ITEM)
    assert item is not None
    assert item.caption == "Alice gets out of Family Van"
    assert item.people == ["Alice"]
    assert item.vehicles == ["Family Van"]
    assert item.identifications == ["101", "301"]


@pytest.mark.asyncio
async def test_push_recognition_before_library_then_caption():
    feed, core, objs = create_fake_feed()
    feed._started = datetime.fromtimestamp(TIMESTAMP_MS / 1000, tz=timezone.utc)
    camera = MagicMock(device_id=CAMERA_ID, owner_id=OWNER)
    camera.attribute.return_value = None
    objs.cameras.append(camera)
    feed.enable_captions()
    await asyncio.sleep(0)
    packet = dict(SAMPLE_FEED_ITEM, locationId=LOCATION, harlem=[])
    with patch.object(feed, "get_preferences_map", AsyncMock(return_value={
        "101": ("knownFaces", "Alice"), "301": ("knownVehicles", "Family Van")
    })):
        await core.be.listener("feedNotification", packet)
        camera._save_and_do_callbacks.assert_not_called()
        first = camera._do_callbacks.call_args.args[1]
        assert first["vehicles"] == ["Family Van"] and first["caption"] is None
        assert first["update"] is False

        video = ArloVideo({"utcCreatedDate": TIMESTAMP_MS}, camera)
        objs.ml = SimpleNamespace(videos=(1, [video]))
        camera.attribute.return_value = TIMESTAMP_MS
        feed._on_camera_new_recording(camera, LAST_VIDEO_CREATED_KEY, TIMESTAMP_MS)
        await asyncio.sleep(0)
        await feed.enrich_videos([video])
        assert video.recognized_vehicles == ["Family Van"]
        camera._save_and_do_callbacks.assert_any_call(LAST_VIDEO_PEOPLE_KEY, ["Alice"])

        caption = dict(SAMPLE_FEED_ITEM, identifications=[])
        await core.be.listener("feedNotification", caption)
        await core.be.listener("feedNotification", caption)
        await core.be.listener("feedNotification", packet)
        assert camera._do_callbacks.call_count == 2
        update = camera._do_callbacks.call_args.args[1]
        assert update["update"] is True
        assert update["vehicles"] == ["Family Van"]
        assert video.caption == update["caption"] == "Alice gets out of Family Van"
        assert not core.be.posts and not core.be.gets
        feed.enable_captions(False)
        await core.be.listener("feedNotification", packet)
        assert camera._do_callbacks.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("category", ["Animal", "Vehicle", "Person"])
async def test_push_during_grace_period_suppresses_rest(category):
    feed, core, objs = create_fake_feed()
    camera = MagicMock(device_id=CAMERA_ID, owner_id=OWNER)
    camera.attribute.return_value = None
    objs.cameras.append(camera)
    feed.enable_captions()
    await asyncio.sleep(0)
    created = int(datetime.now(timezone.utc).timestamp() * 1000) + 1
    camera.attribute.return_value = created
    feed._on_camera_new_recording(camera, LAST_VIDEO_CREATED_KEY, created)
    job = feed._active_jobs[CAMERA_ID, str(created)]
    await asyncio.sleep(0)
    await core.be.listener("feedNotification", dict(
        SAMPLE_FEED_ITEM, utcCreatedDate=created, identifications=[], objCategories=[category]
    ))
    with pytest.raises(asyncio.CancelledError):
        await job
    assert not core.be.posts and not core.be.gets
    camera._do_callbacks.assert_called_once()
    if category == "Vehicle":
        core.be.response = {"data": SAMPLE_LABELS}
        await core.be.listener("feedNotification", dict(
            SAMPLE_FEED_ITEM, utcCreatedDate=created, locationId=LOCATION,
            identifications=["301"], objCategories=[category], harlem=[],
        ))
        update = camera._do_callbacks.call_args.args[1]
        assert update["update"] and update["vehicles"] == ["Family Van"]
        assert update["caption"] == SAMPLE_FEED_ITEM["harlem"][0]["shortCaption"]
        assert len(core.be.gets) == 1 and not core.be.posts


@pytest.mark.asyncio
async def test_unknown_vehicle_recognition_only_stops_after_one_check():
    feed, _, _ = create_fake_feed()
    feed._enabled = True
    camera = MagicMock(device_id=CAMERA_ID, owner_id=OWNER, has_ai_captions=False)
    packet = dict(SAMPLE_FEED_ITEM, identifications=[], objCategories=["Vehicle"], harlem=[])
    with (
        patch("pyaarlo.feed.asyncio.sleep", AsyncMock()) as sleep,
        patch.object(feed, "_find_recording_item", AsyncMock(return_value=packet)) as lookup,
    ):
        await feed._follow_recording(camera, TIMESTAMP_MS, feed._started, new=True)
    sleep.assert_awaited_once_with(15)
    lookup.assert_awaited_once()
    camera._do_callbacks.assert_not_called()


@pytest.mark.asyncio
async def test_follow_recording_updates_camera_and_fires_callback():
    # Setup fake camera
    feed, core, objs = create_fake_feed()
    camera = MagicMock()
    camera.device_id = CAMERA_ID
    camera.name = "Front Door"
    camera.owner_id = OWNER
    camera.attribute.return_value = TIMESTAMP_MS
    objs.cameras.append(camera)

    feed._enabled = True

    # Without a notification the first REST lookup waits for the grace period.
    with (
        patch("pyaarlo.feed.asyncio.sleep", AsyncMock()) as sleep,
        patch.object(feed, "_find_recording_item", AsyncMock(return_value=SAMPLE_FEED_ITEM)),
        patch.object(feed, "labels", AsyncMock(return_value=SAMPLE_LABELS)),
    ):
        start = datetime.fromtimestamp(TIMESTAMP_MS / 1000, tz=timezone.utc)
        await feed._follow_recording(camera, TIMESTAMP_MS, start, new=True)
        sleep.assert_awaited_once_with(15)

    # Verify camera attributes saved and callbacks called
    camera._save_and_do_callbacks.assert_any_call(
        LAST_VIDEO_CAPTION_KEY, "Alice gets out of Family Van"
    )
    camera._save_and_do_callbacks.assert_any_call(LAST_VIDEO_PEOPLE_KEY, ["Alice"])
    camera._save_and_do_callbacks.assert_any_call(LAST_VIDEO_VEHICLES_KEY, ["Family Van"])

    # Verify CAPTION_UPDATE_KEY was fired
    fired_event = None
    for call in camera._do_callbacks.call_args_list:
        if call[0][0] == CAPTION_UPDATE_KEY:
            fired_event = call[0][1]
            break

    assert fired_event is not None
    assert fired_event["device_id"] == CAMERA_ID
    assert fired_event["caption"] == "Alice gets out of Family Van"
    assert fired_event["people"] == ["Alice"]
    assert fired_event["vehicles"] == ["Family Van"]
    assert fired_event["captured_at"] == "2024-05-24T18:04:40.000+00:00"
    assert fired_event["update"] is False


@pytest.mark.asyncio
async def test_follow_recording_enriches_media_library_video():
    feed, core, objs = create_fake_feed()
    camera = MagicMock()
    camera.device_id = CAMERA_ID
    camera.name = "Front Door"
    camera.owner_id = OWNER
    camera.attribute.return_value = TIMESTAMP_MS
    objs.cameras.append(camera)

    video = ArloVideo({"utcCreatedDate": TIMESTAMP_MS, "contentType": "video/mp4"}, camera)
    ml = MagicMock()
    ml.videos = (1, [video])
    objs.ml = ml

    feed.enable_captions(True)

    with (
        patch.object(feed, "_find_recording_item", AsyncMock(return_value=SAMPLE_FEED_ITEM)),
        patch.object(feed, "labels", AsyncMock(return_value=SAMPLE_LABELS)),
    ):
        start = datetime.fromtimestamp(TIMESTAMP_MS / 1000, tz=timezone.utc)
        await feed._follow_recording(camera, TIMESTAMP_MS, start, new=False)

    assert video.caption == "Alice gets out of Family Van"
    assert video.recognized_people == ["Alice"]
    assert video.recognized_vehicles == ["Family Van"]
    assert video.feed_id == "feed-item-1"


@pytest.mark.asyncio
async def test_shared_lookup_checks_second_location_and_deduplicates():
    feed, _, objs = create_fake_feed()
    objs.locations.extend([SimpleNamespace(device_id="other"), SimpleNamespace(device_id=LOCATION)])
    camera = MagicMock(device_id=CAMERA_ID, owner_id=OWNER)
    videos = [ArloVideo({"utcCreatedDate": TIMESTAMP_MS}, camera) for _ in range(3)]
    item = {"utcCreatedDate": TIMESTAMP_MS, "harlem": [{"shortCaption": "Person"}]}
    with patch.object(feed, "items", AsyncMock(side_effect=[[], [item]])) as items:
        await asyncio.gather(*(feed.enrich_videos([video]) for video in videos[:2]))
        await feed.enrich_videos(videos[2:])
        assert items.await_count == 2
    assert [v.caption for v in videos] == ["Person"] * 3


@pytest.mark.asyncio
async def test_failed_feed_page_is_retryable_and_misses_expire():
    feed, _, objs = create_fake_feed()
    objs.locations.append(SimpleNamespace(device_id=LOCATION))
    camera = MagicMock(device_id=CAMERA_ID, owner_id=OWNER)
    video = ArloVideo({"utcCreatedDate": TIMESTAMP_MS}, camera)
    error = FeedMetadataError("Unavailable", http_status=503)
    item = {"utcCreatedDate": TIMESTAMP_MS, "harlem": [{"shortCaption": "Later"}]}
    with patch.object(feed, "items", AsyncMock(side_effect=[error, [], [item]])) as items:
        await feed.enrich_videos([video])
        await feed.enrich_videos([video])
        await feed.enrich_videos([video])
        assert video.caption is None
        assert items.await_count == 2
        for key, (_, page) in feed._pages.items():
            feed._pages[key] = (0, page)
        await feed.enrich_videos([video])
    assert video.caption == "Later"


@pytest.mark.asyncio
async def test_enrich_videos_bulk():
    feed, core, objs = create_fake_feed()
    camera = MagicMock()
    camera.device_id = CAMERA_ID
    camera.owner_id = OWNER
    objs.cameras.append(camera)

    video1 = ArloVideo({"utcCreatedDate": TIMESTAMP_MS, "contentType": "video/mp4"}, camera)
    video2 = ArloVideo({"utcCreatedDate": TIMESTAMP_MS + 1000, "contentType": "video/mp4"}, camera)

    item1 = {
        "feedId": "f-1",
        "utcCreatedDate": TIMESTAMP_MS,
        "harlem": [{"shortCaption": "Person enters"}],
    }
    item2 = {
        "feedId": "f-2",
        "utcCreatedDate": TIMESTAMP_MS + 1000,
        "harlem": [{"shortCaption": "Person leaves"}],
    }

    with (
        patch.object(feed, "items", AsyncMock(return_value=[item1, item2])) as mock_items,
        patch.object(feed, "labels", AsyncMock(return_value={})),
    ):
        await feed.enrich_videos([video1, video2])

    assert video1.caption == "Person enters"
    assert video2.caption == "Person leaves"
    # Bulk fetch should only query feed items once per (device, day)
    assert mock_items.call_count == 1


@pytest.mark.asyncio
async def test_pyarlo_feed_property_and_delegation():
    backend = FakeBackend({"meta": {"code": 200}, "data": {"groupByEvents": {}}})
    arlo = PyArlo.__new__(PyArlo)
    core = MagicMock()
    core.be = backend
    arlo._core = core

    assert isinstance(arlo.feed, ArloFeed)
    assert await arlo.feed_items("owner-1", "loc-1", "20260524") == []


@pytest.mark.asyncio
async def test_camera_smart_features_and_feed_skips_unsupported():
    feed, core, objs = create_fake_feed()
    camera = MagicMock()
    camera.device_id = "cam-nocap-1"
    camera.has_ai_captions = False
    camera.has_recognition = False
    objs.cameras.append(camera)

    feed.enable_captions(True)

    with patch.object(feed, "_start_lookup") as mock_start:
        feed._on_camera_new_recording(camera, LAST_VIDEO_CREATED_KEY, TIMESTAMP_MS)
        mock_start.assert_not_called()
