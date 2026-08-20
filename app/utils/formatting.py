"""Presentation helpers shared by Jinja templates, reports and the API."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

CURRENCY_SYMBOL = "K"


def money(value: Any, decimals: int = 2, symbol: str = CURRENCY_SYMBOL) -> str:
    """Format a monetary amount in Zambian kwacha style."""
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    return f"{symbol}{amount:,.{decimals}f}"


def compact_money(value: Any, symbol: str = CURRENCY_SYMBOL) -> str:
    """Abbreviate large amounts: K1.2M, K840.5K."""
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    if amount >= 1_000_000_000:
        return f"{sign}{symbol}{amount / 1_000_000_000:.2f}B"
    if amount >= 1_000_000:
        return f"{sign}{symbol}{amount / 1_000_000:.2f}M"
    if amount >= 10_000:
        return f"{sign}{symbol}{amount / 1_000:.1f}K"
    return f"{sign}{symbol}{amount:,.0f}"


def compact_number(value: Any) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    if abs(amount) >= 1_000_000:
        return f"{amount / 1_000_000:.2f}M"
    if abs(amount) >= 10_000:
        return f"{amount / 1_000:.1f}K"
    if amount == int(amount):
        return f"{int(amount):,}"
    return f"{amount:,.1f}"


def percent(value: Any, decimals: int = 1, signed: bool = False) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    prefix = "+" if signed and amount > 0 else ""
    return f"{prefix}{amount:.{decimals}f}%"


def ratio_to_percent(value: Any, decimals: int = 1, signed: bool = False) -> str:
    try:
        amount = float(value or 0) * 100
    except (TypeError, ValueError):
        amount = 0.0
    return percent(amount, decimals, signed)


def humanise_date(value: date | datetime | None, fmt: str = "%d %b %Y") -> str:
    if value is None:
        return "—"
    return value.strftime(fmt)


def humanise_datetime(value: datetime | None, fmt: str = "%d %b %Y, %H:%M") -> str:
    if value is None:
        return "—"
    return value.strftime(fmt)


def time_ago(value: datetime | None) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - value
    seconds = int(delta.total_seconds())
    if seconds < 45:
        return "just now"
    if seconds < 3600:
        minutes = seconds // 60
        return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
    if seconds < 86400:
        hours = seconds // 3600
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = seconds // 86400
    if days < 30:
        return f"{days} day{'s' if days != 1 else ''} ago"
    months = days // 30
    if months < 12:
        return f"{months} month{'s' if months != 1 else ''} ago"
    years = months // 12
    return f"{years} year{'s' if years != 1 else ''} ago"


def duration(seconds: float | None) -> str:
    if not seconds:
        return "—"
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, rem = divmod(int(seconds), 60)
    return f"{minutes}m {rem}s"


def file_size(num_bytes: Any) -> str:
    try:
        size = float(num_bytes or 0)
    except (TypeError, ValueError):
        size = 0.0
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def initials(name: str | None) -> str:
    parts = [p for p in (name or "").replace(".", " ").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def band_tone(band: str | None) -> str:
    """Map a score band onto a design-system tone token."""
    return {
        "critical": "danger",
        "at_risk": "warning",
        "stable": "info",
        "healthy": "success",
        "thriving": "success",
    }.get((band or "").lower(), "neutral")


def severity_tone(severity: str | None) -> str:
    return {
        "info": "info",
        "low": "info",
        "medium": "warning",
        "high": "danger",
        "critical": "danger",
    }.get((severity or "").lower(), "neutral")


def msisdn(value: Any) -> str:
    """Mask a stored MSISDN for display: ``260966123456`` -> ``0966 ••• 456``."""
    from app.services.payments.pawapay import mask_msisdn

    return mask_msisdn(str(value) if value is not None else "")


def trend_direction(value: Any) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        return "flat"
    if amount > 0.5:
        return "up"
    if amount < -0.5:
        return "down"
    return "flat"


JINJA_FILTERS = {
    "money": money,
    "compact_money": compact_money,
    "compact_number": compact_number,
    "percent": percent,
    "ratio_percent": ratio_to_percent,
    "date_h": humanise_date,
    "datetime_h": humanise_datetime,
    "time_ago": time_ago,
    "duration": duration,
    "file_size": file_size,
    "initials": initials,
    "msisdn": msisdn,
    "band_tone": band_tone,
    "severity_tone": severity_tone,
    "trend_direction": trend_direction,
}
