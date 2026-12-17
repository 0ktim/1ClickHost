"""Bounded queue for thread-safe UI events."""
import queue
import threading
from collections import deque
from typing import Any
from oneclickhost.constants import MAX_UI_EVENTS

class BoundedEventQueue:
    """Non-blocking bounded queue that discards stale telemetry before state changes."""

    LOW_PRIORITY = {"progress", "metrics"}

    def __init__(self, maxsize: int = MAX_UI_EVENTS) -> None:
        self.maxsize = max(1, maxsize)
        self._items: deque[dict[str, Any]] = deque()
        self._lock = threading.Lock()
        self.dropped = 0

    def put(self, item: dict[str, Any], block: bool = True, timeout: float | None = None) -> None:
        del block, timeout  # UI producers must never block worker threads.
        with self._lock:
            if len(self._items) < self.maxsize:
                self._items.append(item)
                return
            kind = str(item.get("kind", ""))
            if kind in self.LOW_PRIORITY:
                self.dropped += 1
                return
            site_id = item.get("site_id")
            for index, old in enumerate(self._items):
                if old.get("kind") in self.LOW_PRIORITY:
                    del self._items[index]
                    self._items.append(item)
                    self.dropped += 1
                    return
                if site_id and old.get("site_id") == site_id and old.get("kind") == kind:
                    del self._items[index]
                    self._items.append(item)
                    self.dropped += 1
                    return
            self._items.popleft()
            self._items.append(item)
            self.dropped += 1

    def get_nowait(self) -> dict[str, Any]:
        with self._lock:
            if not self._items:
                raise queue.Empty
            return self._items.popleft()

    def empty(self) -> bool:
        with self._lock:
            return not self._items

    def qsize(self) -> int:
        with self._lock:
            return len(self._items)
