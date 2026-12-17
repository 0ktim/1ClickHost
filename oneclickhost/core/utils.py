"""Shared, UI-independent utility functions."""
import email.utils
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import urllib.parse

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """Parse Retry-After as delay-seconds or an HTTP date without shortening it."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.isdigit():
        # Values above the app's wait policy are recorded as an unbounded
        # cooldown instead of being converted to a shorter retry interval.
        if len(raw) > 18:
            return math.inf
        try:
            return float(int(raw))
        except (ValueError, OverflowError):
            return math.inf
    try:
        retry_at = email.utils.parsedate_to_datetime(raw)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return max(0.0, (retry_at.astimezone(timezone.utc) - current.astimezone(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None

def retry_cooldown_timestamp(delay: float) -> str:
    """Return a persisted UTC deadline; use a far-future sentinel on overflow."""
    if not math.isfinite(delay):
        return "9999-12-31T23:59:59+00:00"
    try:
        return (datetime.now(timezone.utc) + timedelta(seconds=max(0.0, delay))).isoformat(timespec="seconds")
    except (OverflowError, ValueError):
        return "9999-12-31T23:59:59+00:00"

def format_retry_duration(delay: float) -> str:
    if not math.isfinite(delay):
        return "longer"
    seconds = max(0, int(math.ceil(delay)))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours:02}:{minutes:02}:{seconds:02}"
    return f"{minutes:02}:{seconds:02}"

def inside_path(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def display_time(value: str | None, language: str = "bg") -> str:
    del language
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return value
