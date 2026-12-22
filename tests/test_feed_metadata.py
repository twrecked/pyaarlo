from inspect import signature
from unittest.mock import MagicMock
import pytest

from pyaarlo import FeedMetadataError, PyArlo


class FakeBackend(object):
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


def _create_pyarlo(backend):
    arlo = PyArlo.__new__(PyArlo)
    core = MagicMock()
    core.be = backend
    arlo._core = core
    return arlo


@pytest.mark.asyncio
async def test_feed_metadata_posts_request_and_returns_data():
    data = {
        "groupByEvents": {
            "event-key": [
                {
                    "device-key": [
                        {
                            "feedId": "feed-id",
                            "name": "video-id",
                            "deviceId": "device-id",
                            "harlem": [
                                {
                                    "shortCaption": "Animal crosses yard",
                                    "aiDigest": [
                                        {
                                            "sectionName": "Generic Description",
                                            "content": "Animal crosses yard.",
                                        }
                                    ],
                                    "highlight": False,
                                    "modelName": "gemini",
                                }
                            ],
                        }
                    ]
                }
            ]
        },
        "nextPage": "next-page",
    }
    backend = FakeBackend({"meta": {"code": 200}, "data": data})
    arlo = _create_pyarlo(backend)

    metadata = await arlo.feed_metadata(
        "owner-id",
        "location-id",
        "20260524",
        limit=25,
        group_by="type",
        next_page="previous-page",
        asc=True,
    )

    assert metadata is data
    assert backend.posts == [
        (
            "/hmsfeeds/users/owner-id/location-id/metadata",
            {
                "asc": True,
                "fromDate": "20260524",
                "limit": 25,
                "groupBy": "type",
                "nextPage": "previous-page",
            },
            True,
        )
    ]


@pytest.mark.asyncio
async def test_feed_metadata_uses_feed_defaults():
    backend = FakeBackend({"meta": {"code": 200}, "data": {}})
    arlo = _create_pyarlo(backend)

    metadata = await arlo.feed_metadata("owner-id", "location-id", "20260524")

    assert metadata == {}
    assert backend.posts[0] == (
        "/hmsfeeds/users/owner-id/location-id/metadata",
        {
            "asc": False,
            "fromDate": "20260524",
            "limit": 200,
            "groupBy": "events",
        },
        True,
    )


@pytest.mark.asyncio
async def test_feed_metadata_returns_data_when_meta_has_no_code():
    data = {"groupByEvents": {}}
    backend = FakeBackend({"meta": {}, "data": data})
    arlo = _create_pyarlo(backend)

    metadata = await arlo.feed_metadata("owner-id", "location-id", "20260524")

    assert metadata is data


@pytest.mark.asyncio
async def test_feed_metadata_raises_for_http_failure():
    backend = FakeBackend(None, http_status=429)
    arlo = _create_pyarlo(backend)

    with pytest.raises(FeedMetadataError) as ctx:
        await arlo.feed_metadata("owner-id", "location-id", "20260524")

    assert ctx.value.http_status == 429
    assert ctx.value.meta_code is None
    assert ctx.value.response_type is None
    assert "http_status=429" in str(ctx.value)


@pytest.mark.asyncio
async def test_feed_metadata_raises_for_meta_error():
    backend = FakeBackend(
        {
            "meta": {
                "code": 400,
                "error": 9261,
                "message": "temporarily unavailable",
            }
        }
    )
    arlo = _create_pyarlo(backend)

    with pytest.raises(FeedMetadataError) as ctx:
        await arlo.feed_metadata("owner-id", "location-id", "20260524")

    assert ctx.value.http_status == 200
    assert ctx.value.response_type == "dict"
    assert ctx.value.response_keys == ("meta",)
    assert ctx.value.meta_code == 400
    assert ctx.value.meta_error == 9261
    assert "response_keys=meta" in str(ctx.value)


@pytest.mark.asyncio
async def test_feed_metadata_raises_for_no_usable_response():
    backend = FakeBackend("not-json")
    arlo = _create_pyarlo(backend)

    with pytest.raises(FeedMetadataError) as ctx:
        await arlo.feed_metadata("owner-id", "location-id", "20260524")

    assert ctx.value.http_status == 200
    assert ctx.value.response_type == "str"
    assert ctx.value.meta_code is None


@pytest.mark.asyncio
async def test_feed_metadata_raises_for_missing_data():
    backend = FakeBackend({"meta": {"code": 200}})
    arlo = _create_pyarlo(backend)

    with pytest.raises(FeedMetadataError) as ctx:
        await arlo.feed_metadata("owner-id", "location-id", "20260524")

    assert ctx.value.http_status == 200
    assert ctx.value.response_type == "dict"
    assert ctx.value.response_keys == ("meta",)
    assert ctx.value.meta_code == 200


@pytest.mark.asyncio
async def test_feed_metadata_raises_for_non_dict_data():
    backend = FakeBackend({"meta": {"code": 200}, "data": []})
    arlo = _create_pyarlo(backend)

    with pytest.raises(FeedMetadataError) as ctx:
        await arlo.feed_metadata("owner-id", "location-id", "20260524")

    assert ctx.value.http_status == 200
    assert ctx.value.response_type == "dict"
    assert ctx.value.response_keys == ("data", "meta")
    assert ctx.value.meta_code == 200


@pytest.mark.asyncio
async def test_feed_items_flattens_group_by_events():
    harlem = [
        {
            "shortCaption": "Animal crosses yard",
            "modelName": "gemini",
        }
    ]
    first_item = {
        "feedId": "feed-id-1",
        "name": "video-id-1",
        "deviceId": "device-id-1",
        "harlem": harlem,
    }
    second_item = {
        "feedId": "feed-id-2",
        "name": "video-id-2",
        "deviceId": "device-id-2",
    }
    third_item = {
        "feedId": "feed-id-3",
        "name": "video-id-3",
        "deviceId": "device-id-3",
    }
    data = {
        "groupByEvents": {
            "event-key-1": [
                {
                    "device-key-1": [
                        first_item,
                        second_item,
                    ],
                    "device-key-2": [
                        third_item,
                    ],
                }
            ],
        },
        "nextPage": "next-page",
    }
    backend = FakeBackend({"meta": {"code": 200}, "data": data})
    arlo = _create_pyarlo(backend)

    items = await arlo.feed_items(
        "owner-id",
        "location-id",
        "20260524",
        limit=25,
        next_page="previous-page",
    )

    assert items == [first_item, second_item, third_item]
    assert items[0] is first_item
    assert items[1] is second_item
    assert items[2] is third_item
    assert items[0]["harlem"] is harlem
    assert backend.posts == [
        (
            "/hmsfeeds/users/owner-id/location-id/metadata",
            {
                "asc": False,
                "fromDate": "20260524",
                "limit": 25,
                "groupBy": "events",
                "nextPage": "previous-page",
            },
            True,
        )
    ]


@pytest.mark.asyncio
async def test_feed_items_always_requests_event_grouping():
    assert "group_by" not in signature(PyArlo.feed_items).parameters

    backend = FakeBackend({"meta": {"code": 200}, "data": {}})
    arlo = _create_pyarlo(backend)

    await arlo.feed_items("owner-id", "location-id", "20260524")

    assert backend.posts[0][1]["groupBy"] == "events"


@pytest.mark.asyncio
async def test_feed_items_propagates_metadata_errors():
    backend = FakeBackend(None, http_status=500)
    arlo = _create_pyarlo(backend)

    with pytest.raises(FeedMetadataError) as ctx:
        await arlo.feed_items("owner-id", "location-id", "20260524")

    assert ctx.value.http_status == 500


def test_feed_items_returns_empty_list_for_unexpected_metadata():
    arlo = PyArlo.__new__(PyArlo)

    assert arlo._feed_items_from_metadata(None) == []
    assert arlo._feed_items_from_metadata({}) == []
    assert arlo._feed_items_from_metadata({"groupByEvents": []}) == []


@pytest.mark.asyncio
async def test_feed_metadata_and_items_scope_to_a_device():
    item = {"feedId": "feed-id", "name": "video-id"}
    data = {"groupByEvents": {"event-key": [{"device-id": [item]}]}}
    backend = FakeBackend({"success": True, "data": data})
    arlo = _create_pyarlo(backend)

    assert await arlo.feed_metadata("owner-id", "location-id", "20260524", device_id="device-id") is data
    assert await arlo.feed_items("owner-id", "location-id", "20260524", device_id="device-id") == [item]

    assert [post[0] for post in backend.posts] == [
        "/hmsfeeds/users/owner-id/location-id/device-id/metadata"
    ] * 2
    assert "deviceId" not in backend.posts[0][1]


@pytest.mark.asyncio
async def test_feed_item_gets_one_item_by_feed_id():
    item = {"feedId": "feed-id", "identifications": ["6"]}
    backend = FakeBackend({"success": True, "data": {"deviceEvents": [item]}})
    arlo = _create_pyarlo(backend)

    assert await arlo.feed_item("owner-id", "location-id", "feed-id") is item
    assert backend.gets == [
        ("/hmsfeeds/users/owner-id/location-id/data", {"feedId": "feed-id"}, True)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("data", [{}, {"deviceEvents": []}, {"deviceEvents": ["not-an-item"]}])
async def test_feed_item_returns_none_when_arlo_has_no_item(data):
    arlo = _create_pyarlo(FakeBackend({"success": True, "data": data}))

    assert await arlo.feed_item("owner-id", "location-id", "feed-id") is None


@pytest.mark.asyncio
async def test_feed_labels_gets_the_labels():
    labels = {
        "knownFaces": [{"labelId": "6", "labelName": "Resident"}],
        "unknownFaces": [{"labelId": "22", "labelName": ""}],
        "knownVehicles": [{"labelId": "131073", "labelName": "Car"}],
        "unknownVehicles": [],
    }
    backend = FakeBackend({"success": True, "data": {"labels": labels}})
    arlo = _create_pyarlo(backend)

    assert await arlo.feed_labels("owner-id") is labels
    assert backend.gets == [("/hmsfeeds/users/owner-id/labels", None, True)]


@pytest.mark.asyncio
async def test_feed_labels_returns_empty_dict_without_labels():
    arlo = _create_pyarlo(FakeBackend({"success": True, "data": {}}))

    assert await arlo.feed_labels("owner-id") == {}


FEED_REFUSAL = {"success": False, "data": {"code": 500, "message": "feederror:refused"}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response, reason",
    [(FEED_REFUSAL, "feederror:refused"), ({"success": False}, "no reason given")],
)
async def test_feed_metadata_raises_when_arlo_refuses(response, reason):
    arlo = _create_pyarlo(FakeBackend(response))

    with pytest.raises(FeedMetadataError) as ctx:
        await arlo.feed_metadata("owner-id", "location-id", "20260524")

    assert ctx.value.http_status == 200
    assert ctx.value.response_type == "dict"
    assert "refused: {}".format(reason) in str(ctx.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response, response_type, reason",
    [
        (None, "NoneType", None),  # be.get() returns None for any HTTP failure
        ("<html>", "str", None),
        ({"success": True}, "dict", None),
        ({"success": True, "data": []}, "dict", None),
        (FEED_REFUSAL, "dict", "feederror:refused"),
    ],
)
async def test_feed_gets_raise_when_arlo_gives_no_data(response, response_type, reason):
    arlo = _create_pyarlo(FakeBackend(response))

    for request in (arlo.feed_labels("owner-id"), arlo.feed_item("owner-id", "location-id", "feed-id")):
        with pytest.raises(FeedMetadataError) as ctx:
            await request

        assert ctx.value.response_type == response_type
        assert ctx.value.http_status == 200
        expected = "refused: {}".format(reason) if reason else "Arlo Feed request failed"
        assert expected in str(ctx.value)
