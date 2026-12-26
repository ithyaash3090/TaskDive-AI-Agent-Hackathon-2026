"""Thread-safe in-memory event bus connecting TaskDive local agents."""

from __future__ import annotations

import threading
from collections import defaultdict, deque
from collections.abc import Callable

from taskdive.schemas import EventTopic, ExecutionEvent

EventHandler = Callable[[ExecutionEvent], None]


class InMemoryEventBus:
    """In-process pub/sub bus with typed topics, wildcard listeners, and audit history."""

    def __init__(self, max_history: int = 1000) -> None:
        if max_history <= 0:
            raise ValueError("max_history must be positive")
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self._history: deque[ExecutionEvent] = deque(maxlen=max_history)

    def subscribe(
        self,
        topic: EventTopic | str,
        handler: EventHandler,
    ) -> Callable[[], None]:
        """Register handler for a specific EventTopic or '*' and return unsubscribe fn."""
        key = topic.value if isinstance(topic, EventTopic) else str(topic)
        with self._lock:
            self._subscribers[key].append(handler)

        def unsubscribe() -> None:
            with self._lock:
                handlers = self._subscribers.get(key)
                if handlers and handler in handlers:
                    handlers.remove(handler)

        return unsubscribe

    def publish(self, event: ExecutionEvent) -> int:
        """Record event in history and invoke matching subscribers synchronously."""
        with self._lock:
            self._history.append(event)
            topic_handlers = list(self._subscribers.get(event.topic.value, ()))
            wildcard_handlers = list(self._subscribers.get("*", ()))

        dispatched = 0
        for handler in (*topic_handlers, *wildcard_handlers):
            handler(event)
            dispatched += 1
        return dispatched

    def history(
        self,
        topic: EventTopic | str | None = None,
        run_id: str | None = None,
        limit: int | None = None,
    ) -> list[ExecutionEvent]:
        """Return recorded events optionally filtered by topic, run_id, and limit."""
        topic_key = topic.value if isinstance(topic, EventTopic) else topic
        with self._lock:
            items = list(self._history)

        if topic_key is not None:
            items = [item for item in items if item.topic.value == topic_key]
        if run_id is not None:
            items = [item for item in items if item.run_id == run_id]
        if limit is not None and limit >= 0:
            items = items[-limit:] if limit > 0 else []
        return items

    def clear(self) -> None:
        """Clear recorded history without removing active subscriptions."""
        with self._lock:
            self._history.clear()
