import asyncio
import json

import pytest

from swler.config import Settings
from swler.radio.events import EventBroadcaster
from swler.radio.service import RadioService
from swler.api.radio import sse_stream
from swler.scan.service import ScanService

pytestmark = pytest.mark.anyio


async def test_named_events_and_cleanup():
    broadcaster = EventBroadcaster()
    queue = broadcaster.subscribe()
    broadcaster.publish("status", {"connected": True})
    broadcaster.publish("tuning", {"status": "tuned"})
    broadcaster.publish("catalog", {"future": "card"})  # any name carries
    events = [queue.get_nowait() for _ in range(3)]
    assert [e[0] for e in events] == ["status", "tuning", "catalog"]
    assert json.loads(events[0][1]) == {"connected": True}
    broadcaster.unsubscribe(queue)
    assert broadcaster.subscriber_count == 0


async def test_drop_oldest_backpressure():
    broadcaster = EventBroadcaster(queue_size=3)
    queue = broadcaster.subscribe()
    for i in range(6):
        broadcaster.publish("status", {"seq": i})
    kept = [json.loads(queue.get_nowait()[1])["seq"] for _ in range(3)]
    assert kept == [3, 4, 5]  # oldest were dropped


async def test_close_sends_sentinel():
    broadcaster = EventBroadcaster()
    queue = broadcaster.subscribe()
    broadcaster.close()
    assert queue.get_nowait() is None
    assert broadcaster.subscriber_count == 0


async def test_sse_stream_initial_heartbeat_and_unsubscribe():
    service = RadioService(Settings(), heartbeat_interval=0.05)
    stream = sse_stream(service)
    first = await anext(stream)
    assert first.startswith("event: status\n")
    assert json.loads(first.split("data: ", 1)[1].strip())["connected"] is False
    assert service.events.subscriber_count == 1
    # No events published: the next frame is a heartbeat comment.
    second = await anext(stream)
    assert second == ": keepalive\n\n"
    # A published named event comes through formatted.
    service.events.publish("tuning", {"status": "superseded"})
    third = await anext(stream)
    assert third.startswith("event: tuning\n")
    await stream.aclose()
    assert service.events.subscriber_count == 0  # finally-unsubscribe ran


async def test_sse_stream_ends_on_broadcaster_close():
    service = RadioService(Settings(), heartbeat_interval=5.0)
    stream = sse_stream(service)
    await anext(stream)  # initial status
    service.events.close()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(anext(stream), timeout=1.0)
    assert service.events.subscriber_count == 0


async def test_sse_reconnect_snapshot_includes_scan_state():
    radio = RadioService(Settings(), heartbeat_interval=5.0)
    scan = ScanService(radio, radio.events)
    stream = sse_stream(radio, scan)
    assert (await anext(stream)).startswith("event: status\n")
    frame = await anext(stream)
    assert frame.startswith("event: scan\n")
    assert json.loads(frame.split("data: ", 1)[1])["state"] == "idle"
    await stream.aclose()
