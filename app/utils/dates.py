"""Calendar utilities used across ingestion, forecasting and reporting."""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

import pandas as pd

MONTH_ABBR = list(calendar.month_abbr)[1:]
MONTH_NAMES = list(calendar.month_name)[1:]


def today() -> date:
    return datetime.now(timezone.utc).date()


def as_date(value) -> date | None:
    """Best-effort coercion of arbitrary input into a `date`."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, pd.Timestamp):
        return value.date()
    text = str(value).strip()
    if not text or text.lower() in {"nan", "nat", "none", "null"}:
        return None
    for fmt in (
        "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d",
        "%d %b %Y", "%d %B %Y", "%b %d %Y", "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M", "%d.%m.%Y",
    ):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        parsed = pd.to_datetime(text, dayfirst=True, errors="coerce")
        return None if pd.isna(parsed) else parsed.date()
    except Exception:  # pragma: no cover - defensive
        return None


def date_range(start: date, end: date) -> list[date]:
    if end < start:
        return []
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def month_start(value: date) -> date:
    return value.replace(day=1)


def month_end(value: date) -> date:
    last = calendar.monthrange(value.year, value.month)[1]
    return value.replace(day=last)


def add_months(value: date, months: int) -> date:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def quarter_of(value: date) -> int:
    return (value.month - 1) // 3 + 1


def period_label(value: date, granularity: str) -> str:
    if granularity == "monthly":
        return value.strftime("%b %Y")
    if granularity == "weekly":
        return f"W{value.isocalendar().week} {value.year}"
    if granularity == "quarterly":
        return f"Q{quarter_of(value)} {value.year}"
    return value.strftime("%d %b %Y")


def split_window(end: date, days: int) -> tuple[date, date]:
    """Return an inclusive (start, end) window of `days` ending at `end`."""
    return end - timedelta(days=days - 1), end


def previous_window(start: date, end: date) -> tuple[date, date]:
    span = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    return prev_end - timedelta(days=span - 1), prev_end


def fiscal_periods(start: date, end: date, granularity: str = "monthly") -> Iterable[tuple[date, date]]:
    cursor = month_start(start) if granularity == "monthly" else start
    while cursor <= end:
        if granularity == "monthly":
            stop = min(month_end(cursor), end)
            yield cursor, stop
            cursor = add_months(cursor, 1).replace(day=1)
        elif granularity == "weekly":
            stop = min(cursor + timedelta(days=6), end)
            yield cursor, stop
            cursor = stop + timedelta(days=1)
        else:
            yield cursor, cursor
            cursor += timedelta(days=1)
