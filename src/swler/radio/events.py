"""Generic named-event broadcaster for SSE subscribers.

Events are (name, JSON payload) pairs. Each subscriber owns a bounded queue;
when a subscriber is too slow the oldest queued event is dropped so a stalled
client can never grow memory or block the publisher. ``close()`` pushes a
``None`` sentinel that ends subscriber streams.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping

Item = tuple[str, str] | None


class EventBroadcaster:
    def __init__(self, *, queue_size: int = 100) -> None:
        self._queue_size = queue_size
        self._subscribers: set[asyncio.Queue[Item]] = set()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> asyncio.Queue[Item]:
        queue: asyncio.Queue[Item] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[Item]) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: str, data: Mapping[str, object]) -> None:
        payload = json.dumps(dict(data))
        for queue in self._subscribers:
            self._offer(queue, (event, payload))

    def close(self) -> None:
        for queue in list(self._subscribers):
            self._offer(queue, None)
        self._subscribers.clear()

    @staticmethod
    def _offer(queue: asyncio.Queue[Item], item: Item) -> None:
        while True:
            try:
                queue.put_nowait(item)
                return
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()  # drop the oldest queued event
                except asyncio.QueueEmpty:
                    return
