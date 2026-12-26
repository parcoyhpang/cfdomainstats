"""Display helpers for counts, bytes, percents, and timings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = UTC

TIMEZONE_CHOICES: list[tuple[str, str]] = [
    ("local", "Local"),
    ("UTC", "UTC"),
    ("Asia/Hong_Kong", "Hong Kong"),
    ("Asia/Tokyo", "Tokyo"),
    ("Asia/Singapore", "Singapore"),
    ("Australia/Sydney", "Sydney"),
    ("Europe/London", "London"),
    ("Europe/Paris", "Paris"),
    ("America/New_York", "New York"),
    ("America/Los_Angeles", "Los Angeles"),
]

_display_timezone_key = "local"


def set_display_timezone(key: str) -> None:
    global _display_timezone_key
    text = str(key or "local")
    known = {item[0] for item in TIMEZONE_CHOICES}
    _display_timezone_key = text if text in known else "local"


def display_timezone_key() -> str:
    return _display_timezone_key


def display_tzinfo():
    key = _display_timezone_key
    if key == "local":
        return datetime.now().astimezone().tzinfo or UTC
    if key == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(key)
    except ZoneInfoNotFoundError:
        return UTC


def timezone_label(key: str | None = None) -> str:
    wanted = key or _display_timezone_key
    for item_key, label in TIMEZONE_CHOICES:
        if item_key == wanted:
            return label
    return wanted


def timezone_short() -> str:
    stamp = datetime.now(timezone.utc).astimezone(display_tzinfo())
    name = stamp.tzname() or timezone_label()
    return str(name)


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    text = (value or "").replace("Z", "+00:00")
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def to_display(value: str | datetime | None) -> datetime | None:
    if not value:
        return None
    stamp = parse_iso(value) if isinstance(value, str) else value
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(display_tzinfo())


def local_display(value: str | datetime | None) -> str:
    local = to_display(value)
    if local is None:
        return "—"
    return local.strftime("%Y-%m-%d %H:%M")


def format_int(value: Any) -> str:
    try:
        number = int(round(float(value or 0)))
    except (TypeError, ValueError):
        return "—"
    return f"{number:,}"


def format_bytes(value: Any) -> str:
    try:
        size = float(value or 0)
    except (TypeError, ValueError):
        return "—"
    units = ["B", "KB", "MB", "GB", "TB"]
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024
        index += 1
    if index == 0:
        return f"{int(size)} {units[index]}"
    return f"{size:.1f} {units[index]}"


def format_percent(value: Any, digits: int = 1) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if number <= 1:
        number *= 100
    return f"{number:.{digits}f}%"


def format_delta(current: Any, previous: Any) -> str:
    try:
        now = float(current or 0)
        before = float(previous or 0)
    except (TypeError, ValueError):
        return "—"
    if before == 0:
        if now == 0:
            return "0%"
        return "new"
    change = ((now - before) / abs(before)) * 100
    sign = "+" if change > 0 else ""
    return f"{sign}{change:.1f}%"


def format_ms_from_us(value: Any) -> str:
    try:
        micros = float(value)
    except (TypeError, ValueError):
        return "—"
    if micros < 0:
        return "—"
    millis = micros / 1000.0
    if millis >= 1000:
        return f"{millis / 1000.0:.2f} s"
    return f"{millis:.0f} ms"


def format_cls(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if number < 0:
        return "—"
    return f"{number:.3f}"


def cwv_rating(metric: str, value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "unknown"
    if number < 0:
        return "unknown"
    metric = metric.lower()
    if metric == "lcp":
        ms = number / 1000.0
        if ms <= 2500:
            return "good"
        if ms <= 4000:
            return "needs-improvement"
        return "poor"
    if metric == "inp":
        ms = number / 1000.0
        if ms <= 200:
            return "good"
        if ms <= 500:
            return "needs-improvement"
        return "poor"
    if metric == "cls":
        if number <= 0.1:
            return "good"
        if number <= 0.25:
            return "needs-improvement"
        return "poor"
    if metric == "ttfb":
        ms = number / 1000.0
        if ms <= 800:
            return "good"
        if ms <= 1800:
            return "needs-improvement"
        return "poor"
    return "unknown"


def range_bounds(range_key: str, custom_start: str = "", custom_end: str = "") -> tuple[datetime, datetime]:
    end = utc_now()
    key = (range_key or "7d").lower()
    if key == "24h":
        start = end - timedelta(hours=24)
    elif key == "30d":
        start = end - timedelta(days=30)
    elif key == "custom" and custom_start and custom_end:
        start = parse_iso(custom_start if "T" in custom_start else custom_start + "T00:00:00Z")
        end = parse_iso(custom_end if "T" in custom_end else custom_end + "T23:59:59Z")
    else:
        start = end - timedelta(days=7)
    return start, end
