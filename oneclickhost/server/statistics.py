"""Thread-safe, bounded request counters for a single local site server."""
from __future__ import annotations

import threading


_COUNTER_NAMES = (
    "visitor_requests",
    "health_check_requests",
    "blocked_requests",
    "failed_requests",
    "bytes_served",
)


class RequestStatistics:
    """Keep the existing server counters behind one small synchronized API."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values = dict.fromkeys(_COUNTER_NAMES, 0)

    def increment(self, name: str, amount: int = 1) -> None:
        if name not in self._values:
            return
        try:
            safe_amount = max(0, int(amount))
        except (TypeError, ValueError, OverflowError):
            return
        with self._lock:
            self._values[name] += safe_amount

    def record_request(self, *, internal: bool) -> None:
        self.increment("health_check_requests" if internal else "visitor_requests")

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._values)

    @property
    def visitor_count(self) -> int:
        with self._lock:
            return self._values["visitor_requests"]
