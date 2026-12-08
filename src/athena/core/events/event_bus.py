from collections.abc import Callable, Collection
from dataclasses import dataclass
import queue
import threading
from uuid import uuid4

from athena.core.events.event_types import AthenaEvent, EventType

EventCallback = Callable[[AthenaEvent], None]


@dataclass(frozen=True)
class _CallbackSubscriber:
    sub_id: str
    callback: EventCallback
    event_types: frozenset[EventType] | None


@dataclass(frozen=True)
class _QueueSubscriber:
    sub_id: str
    event_queue: queue.Queue[AthenaEvent]
    event_types: frozenset[EventType] | None


class EventBus:
    """Thread-safe publish/subscribe bus decoupling harness events from UI layers."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._callbacks: dict[str, _CallbackSubscriber] = {}
        self._queues: dict[str, _QueueSubscriber] = {}

    def subscribe(
        self,
        callback: EventCallback,
        event_types: Collection[EventType] | None = None,
    ) -> str:
        """Register a callback subscriber and return its subscription ID."""
        sub_id = uuid4().hex
        allowed = frozenset(event_types) if event_types is not None else None
        with self._lock:
            self._callbacks[sub_id] = _CallbackSubscriber(
                sub_id=sub_id,
                callback=callback,
                event_types=allowed,
            )
        return sub_id

    def subscribe_queue(
        self,
        event_types: Collection[EventType] | None = None,
        maxsize: int = 0,
    ) -> tuple[str, queue.Queue[AthenaEvent]]:
        """Register a thread-safe Queue subscriber (e.g., for Qt worker threads)."""
        sub_id = uuid4().hex
        allowed = frozenset(event_types) if event_types is not None else None
        event_queue: queue.Queue[AthenaEvent] = queue.Queue(maxsize=maxsize)
        with self._lock:
            self._queues[sub_id] = _QueueSubscriber(
                sub_id=sub_id,
                event_queue=event_queue,
                event_types=allowed,
            )
        return sub_id, event_queue

    def unsubscribe(self, sub_id: str) -> bool:
        """Remove a callback or queue subscriber by ID."""
        with self._lock:
            removed_cb = self._callbacks.pop(sub_id, None) is not None
            removed_q = self._queues.pop(sub_id, None) is not None
            return removed_cb or removed_q

    def publish(self, event: AthenaEvent) -> None:
        """Publish an event to all matching callback and queue subscribers."""
        with self._lock:
            callbacks = list(self._callbacks.values())
            queues = list(self._queues.values())

        for q_sub in queues:
            if q_sub.event_types is None or event.event_type in q_sub.event_types:
                try:
                    q_sub.event_queue.put_nowait(event)
                except queue.Full:
                    # Bounded queues drop overflow events instead of blocking the harness.
                    pass

        for cb_sub in callbacks:
            if cb_sub.event_types is None or event.event_type in cb_sub.event_types:
                cb_sub.callback(event)

    def clear(self) -> None:
        """Remove all registered subscribers."""
        with self._lock:
            self._callbacks.clear()
            self._queues.clear()
