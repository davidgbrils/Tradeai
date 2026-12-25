"""Durable async EventBus with monotonic sequencing, deduplication, and backpressure."""

from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from nexus.schemas.events import EventEnvelope

PersistCallback = Callable[[EventEnvelope], Awaitable[None] | None]


@dataclass
class Subscriber:
    subscriber_id: str
    queue: asyncio.Queue[EventEnvelope]
    event_types: set[str] | None = None
    dropped_count: int = 0
    _meta: dict[str, Any] = field(default_factory=dict)


class EventBus:
    """In-process async event bus backing WebSocket telemetry and durable replay."""

    def __init__(
        self,
        *,
        ring_buffer_size: int = 2000,
        dedup_cache_size: int = 10000,
        default_queue_size: int = 512,
        initial_sequence: int = 0,
        persist_fn: PersistCallback | None = None,
    ) -> None:
        self._sequence = max(0, int(initial_sequence))
        self._ring_buffer: deque[EventEnvelope] = deque(maxlen=ring_buffer_size)
        self._seen_ids: OrderedDict[str, None] = OrderedDict()
        self._dedup_cache_size = max(100, dedup_cache_size)
        self._default_queue_size = max(16, default_queue_size)
        self._subscribers: dict[str, Subscriber] = {}
        self._persist_fn = persist_fn
        self._lock = asyncio.Lock()
        self._published_total = 0
        self._duplicate_total = 0
        self._dropped_total = 0
        self._persist_errors = 0

    def set_persist_callback(self, callback: PersistCallback | None) -> None:
        self._persist_fn = callback

    def set_initial_sequence(self, seq: int) -> None:
        self._sequence = max(self._sequence, int(seq))

    @property
    def last_sequence(self) -> int:
        return self._sequence

    def subscribe(
        self,
        subscriber_id: str,
        *,
        event_types: set[str] | None = None,
        maxsize: int | None = None,
    ) -> Subscriber:
        queue: asyncio.Queue[EventEnvelope] = asyncio.Queue(
            maxsize=maxsize if maxsize is not None else self._default_queue_size
        )
        sub = Subscriber(subscriber_id=subscriber_id, queue=queue, event_types=event_types)
        self._subscribers[subscriber_id] = sub
        return sub

    def unsubscribe(self, subscriber_id: str) -> None:
        self._subscribers.pop(subscriber_id, None)

    def _record_seen(self, event_id: str) -> bool:
        if event_id in self._seen_ids:
            self._seen_ids.move_to_end(event_id)
            return False
        self._seen_ids[event_id] = None
        while len(self._seen_ids) > self._dedup_cache_size:
            self._seen_ids.popitem(last=False)
        return True

    async def publish(self, event: EventEnvelope) -> EventEnvelope:
        """Assign monotonic sequence, deduplicate, persist, buffer, and fan out."""
        async with self._lock:
            if not self._record_seen(event.event_id):
                self._duplicate_total += 1
                return event

            self._sequence += 1
            stamped = event.model_copy(update={"sequence_number": self._sequence})
            self._ring_buffer.append(stamped)
            self._published_total += 1
            subscribers = list(self._subscribers.values())
            persist_fn = self._persist_fn

        if persist_fn is not None:
            try:
                result = persist_fn(stamped)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                self._persist_errors += 1

        event_type_val = (
            stamped.event_type.value
            if hasattr(stamped.event_type, "value")
            else str(stamped.event_type)
        )
        for sub in subscribers:
            if sub.event_types is not None and event_type_val not in sub.event_types:
                continue
            try:
                sub.queue.put_nowait(stamped)
            except asyncio.QueueFull:
                # Backpressure policy: evict oldest buffered item so telemetry stays fresh.
                try:
                    sub.queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    sub.queue.put_nowait(stamped)
                except asyncio.QueueFull:
                    pass
                sub.dropped_count += 1
                self._dropped_total += 1

        return stamped

    def get_recent(self, limit: int = 100) -> list[EventEnvelope]:
        items = list(self._ring_buffer)
        if limit <= 0:
            return []
        return items[-limit:]

    def replay_since(
        self,
        since_sequence: int = 0,
        *,
        limit: int = 500,
        event_type: str | None = None,
    ) -> list[EventEnvelope]:
        results: list[EventEnvelope] = []
        for ev in self._ring_buffer:
            if ev.sequence_number <= since_sequence:
                continue
            ev_type = ev.event_type.value if hasattr(ev.event_type, "value") else str(ev.event_type)
            if event_type and ev_type != event_type:
                continue
            results.append(ev)
            if len(results) >= limit:
                break
        return results

    def stats(self) -> dict[str, Any]:
        return {
            "last_sequence": self._sequence,
            "ring_buffer_len": len(self._ring_buffer),
            "subscriber_count": len(self._subscribers),
            "published_total": self._published_total,
            "duplicate_total": self._duplicate_total,
            "dropped_total": self._dropped_total,
            "persist_errors": self._persist_errors,
        }


_default_event_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    global _default_event_bus
    if _default_event_bus is None:
        _default_event_bus = EventBus()
    return _default_event_bus
