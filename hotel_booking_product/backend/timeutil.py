"""Timezone helpers for the hotel operations clock.

New timestamps should be obtained as aware UTC values with ``now_utc`` and
converted to the hotel's timezone only when presented or used for a hotel
calendar date. ``hotel_now_naive`` exists solely as a compatibility bridge for
legacy SQLite TEXT columns that currently store naive Almaty wall-clock time;
new code should not use it for persisted timestamps.
"""
from datetime import datetime, timedelta, timezone

try:  # zoneinfo is in the standard library from Python 3.9 onward
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # Python 3.8 compatibility; modern Almaty offset is UTC+5
    ZoneInfo = None
    ZoneInfoNotFoundError = Exception

UTC = timezone.utc
if ZoneInfo is not None:
    try:
        HOTEL_TIMEZONE = ZoneInfo("Asia/Almaty")
    except ZoneInfoNotFoundError:
        HOTEL_TIMEZONE = timezone(timedelta(hours=5), "Asia/Almaty")
else:
    HOTEL_TIMEZONE = timezone(timedelta(hours=5), "Asia/Almaty")


def now_utc():
    """Return the current instant as an aware UTC datetime."""
    return datetime.now(UTC)


def to_hotel(value=None):
    """Convert a datetime to Asia/Almaty.

    Naive legacy values are interpreted as hotel-local wall-clock values. This
    avoids silently shifting historical data while making new UTC values safe
    to display.
    """
    value = value or now_utc()
    if value.tzinfo is None:
        value = value.replace(tzinfo=HOTEL_TIMEZONE)
    return value.astimezone(HOTEL_TIMEZONE)


def hotel_today():
    """The current calendar date at the hotel's location."""
    return to_hotel(now_utc()).date()


def hotel_now_naive():
    """Compatibility wall-clock for legacy code/columns (not for new storage)."""
    return to_hotel(now_utc()).replace(tzinfo=None)


def utc_iso(value=None):
    """Serialize a timestamp in ISO-8601 UTC form."""
    value = value or now_utc()
    if value.tzinfo is None:
        value = value.replace(tzinfo=HOTEL_TIMEZONE)
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
