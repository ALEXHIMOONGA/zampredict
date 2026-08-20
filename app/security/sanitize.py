"""Input sanitisation.

Defence in depth: Jinja auto-escapes on output and SQLAlchemy parameterises
every statement, but user-supplied strings that end up in exports, PDFs or
log lines are scrubbed here as well.
"""

from __future__ import annotations

import html
import re
import unicodedata
from typing import Any

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SCRIPTISH = re.compile(r"(?i)<\s*/?\s*(script|iframe|object|embed|link|style|meta)\b")
_EVENT_ATTR = re.compile(r"(?i)\son[a-z]+\s*=")
_FORMULA_PREFIX = ("=", "+", "-", "@", "\t", "\r")
_SAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


def clean_text(value: Any, *, max_length: int = 1000, allow_newlines: bool = True) -> str:
    """Normalise and strip dangerous constructs from free text."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = _CONTROL_CHARS.sub("", text)
    if not allow_newlines:
        text = text.replace("\n", " ").replace("\r", " ")
    text = _SCRIPTISH.sub("", text)
    text = _EVENT_ATTR.sub(" ", text)
    text = text.strip()
    return text[:max_length]


def escape_html(value: Any) -> str:
    return html.escape(clean_text(value), quote=True)


def csv_safe(value: Any) -> str:
    """Neutralise CSV/Excel formula injection (CWE-1236)."""
    text = clean_text(value, allow_newlines=False)
    if text.startswith(_FORMULA_PREFIX):
        return "'" + text
    return text


def safe_filename(value: str, *, fallback: str = "file", max_length: int = 120) -> str:
    name = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    name = _SAFE_FILENAME.sub("_", name).strip("._")
    name = name or fallback
    return name[:max_length]


def clamp_float(value: Any, low: float, high: float, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return max(low, min(high, number))


def clamp_int(value: Any, low: int, high: int, default: int = 0) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def normalise_email(value: str | None) -> str:
    return clean_text(value, max_length=190, allow_newlines=False).strip().lower()
