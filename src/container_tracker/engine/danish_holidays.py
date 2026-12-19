"""Pure-Python Danish public holiday calendar and DK-aware working-day clock.

Covers all 11 Danish national / terminal public holidays for any Gregorian year
using Butcher's Easter algorithm (Store Bededag omitted per 2024 abolition).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def easter_sunday(year: int) -> date:
    """Compute Gregorian Easter Sunday using the Meeus/Jones/Butcher algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month = (h + el - 7 * m + 114) // 31
    day = ((h + el - 7 * m + 114) % 31) + 1
    return date(year, month, day)


@lru_cache(maxsize=64)
def get_danish_holidays(year: int) -> dict[date, str]:
    """Return mapping of date -> Danish holiday name for the given Gregorian year."""
    easter = easter_sunday(year)
    entries: list[tuple[date, str]] = [
        (date(year, 1, 1), "Nytårsdag"),
        (easter - timedelta(days=3), "Skærtorsdag"),
        (easter - timedelta(days=2), "Langfredag"),
        (easter, "Påskedag"),
        (easter + timedelta(days=1), "2. Påskedag"),
        (easter + timedelta(days=39), "Kristi Himmelfartsdag"),
        (easter + timedelta(days=49), "Pinsedag"),
        (easter + timedelta(days=50), "2. Pinsedag"),
        (date(year, 6, 5), "Grundlovsdag"),
        (date(year, 12, 25), "1. Juledag"),
        (date(year, 12, 26), "2. Juledag"),
    ]
    holidays: dict[date, str] = {}
    for holiday_date, name in entries:
        holidays[holiday_date] = (
            f"{holidays[holiday_date]} / {name}" if holiday_date in holidays else name
        )
    return dict(sorted(holidays.items()))


def to_local_date(dt: datetime, tz_name: str | None = "UTC") -> date:
    """Convert a datetime to a local calendar date in `tz_name` (safe UTC fallback)."""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    label = (tz_name or "UTC").strip()
    if label and label.upper() != "UTC":
        try:
            return aware.astimezone(ZoneInfo(label)).date()
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return aware.date()


def _to_date(value: datetime | date) -> date:
    return value.date() if isinstance(value, datetime) else value


def is_danish_port(port_locode: str | None) -> bool:
    """Return True when the UN/LOCODE belongs to a Danish port (e.g. DKAAR, DKFRC, DKCPH)."""
    return bool(port_locode and port_locode.strip().upper().startswith("DK"))


def count_working_days_with_holidays(
    start_dt: datetime | date,
    end_dt: datetime | date,
    port_locode: str = "",
) -> tuple[float, list[str]]:
    """Count elapsed working days in `(start_dt, end_dt]`, excluding weekends & DK holidays.

    When `port_locode` starts with `"DK"` (case-insensitive), Danish public holidays
    falling on weekdays are excluded from the working-day clock and returned as
    sorted unique labels (`"<Holiday Name> (YYYY-MM-DD)"`).
    """
    start_day = _to_date(start_dt)
    end_day = _to_date(end_dt)
    if end_day <= start_day:
        return (0.0, [])

    apply_dk = is_danish_port(port_locode)
    dk_holidays: dict[date, str] = {}
    if apply_dk:
        for yr in range(start_day.year, end_day.year + 1):
            dk_holidays.update(get_danish_holidays(yr))

    working_days = 0
    excluded: set[str] = set()
    cursor = start_day + timedelta(days=1)
    while cursor <= end_day:
        if cursor.weekday() < 5:
            if apply_dk and cursor in dk_holidays:
                excluded.add(f"{dk_holidays[cursor]} ({cursor.isoformat()})")
            else:
                working_days += 1
        cursor += timedelta(days=1)

    return (float(working_days), sorted(excluded))


def add_working_days_with_holidays(
    start_day: date,
    working_days: int,
    port_locode: str = "",
) -> tuple[date, list[str]]:
    """Advance `start_day` by `working_days`, skipping weekends and (for DK*) Danish holidays."""
    if working_days <= 0:
        return (start_day, [])

    apply_dk = is_danish_port(port_locode)
    loaded_years: set[int] = set()
    dk_holidays: dict[date, str] = {}

    def _ensure_year(yr: int) -> None:
        if apply_dk and yr not in loaded_years:
            dk_holidays.update(get_danish_holidays(yr))
            loaded_years.add(yr)

    added = 0
    excluded: set[str] = set()
    cursor = start_day
    while added < working_days:
        cursor += timedelta(days=1)
        if cursor.weekday() < 5:
            _ensure_year(cursor.year)
            if apply_dk and cursor in dk_holidays:
                excluded.add(f"{dk_holidays[cursor]} ({cursor.isoformat()})")
            else:
                added += 1
    return (cursor, sorted(excluded))


__all__ = [
    "add_working_days_with_holidays",
    "count_working_days_with_holidays",
    "easter_sunday",
    "get_danish_holidays",
    "is_danish_port",
    "to_local_date",
]
