"""Import schema definition, header inference and value coercion."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

import numpy as np
import pandas as pd

from app.utils.dates import as_date


@dataclass(slots=True)
class ColumnSpec:
    key: str
    label: str
    required: bool
    aliases: tuple[str, ...]
    coerce: Callable[[Any], Any]
    description: str
    example: str

    def matches(self, header: str) -> bool:
        normalised = _normalise(header)
        return normalised in {_normalise(a) for a in (self.key, self.label, *self.aliases)}


def _normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _to_float(value: Any) -> float | None:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null", "-", "n/a"}:
        return None
    text = re.sub(r"[^\d.,\-()]", "", text)
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    if "," in text and "." in text:
        text = text.replace(",", "")
    elif text.count(",") == 1 and len(text.split(",")[-1]) in (1, 2):
        text = text.replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        number = float(text)
    except ValueError:
        return None
    return -number if negative else number


def _to_int(value: Any) -> int | None:
    number = _to_float(value)
    return int(round(number)) if number is not None else None


def _to_text(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    text = str(value).strip()
    return text or None


SALES_COLUMNS: list[ColumnSpec] = [
    ColumnSpec(
        key="transaction_date",
        label="Date",
        required=True,
        aliases=("date", "day", "sale date", "transaction date", "trans date", "period", "datetime"),
        coerce=as_date,
        description="Trading date for the row.",
        example="2025-06-14",
    ),
    ColumnSpec(
        key="category",
        label="Product / service",
        required=False,
        aliases=("product", "item", "category", "product category", "service", "line", "sku", "description"),
        coerce=_to_text,
        description="Product or service line. Created automatically if new.",
        example="Dry goods",
    ),
    ColumnSpec(
        key="quantity",
        label="Quantity",
        required=False,
        aliases=("qty", "units", "quantity sold", "volume", "units sold", "count"),
        coerce=_to_float,
        description="Units sold on that date.",
        example="42",
    ),
    ColumnSpec(
        key="unit_price",
        label="Unit price",
        required=False,
        aliases=("price", "unit price", "selling price", "rate", "price per unit"),
        coerce=_to_float,
        description="Selling price per unit. Derived from revenue ÷ quantity when omitted.",
        example="245.00",
    ),
    ColumnSpec(
        key="revenue",
        label="Revenue",
        required=False,
        aliases=("sales", "amount", "turnover", "total", "revenue", "gross sales", "value", "income"),
        coerce=_to_float,
        description="Money taken. Derived from quantity × unit price when omitted.",
        example="10290.00",
    ),
    ColumnSpec(
        key="cost_of_goods",
        label="Cost of goods",
        required=False,
        aliases=("cogs", "cost", "cost of sales", "purchase cost", "buying price", "cost of goods sold"),
        coerce=_to_float,
        description="Direct cost of the units sold.",
        example="7560.00",
    ),
    ColumnSpec(
        key="discount",
        label="Discount",
        required=False,
        aliases=("discount", "rebate", "markdown"),
        coerce=_to_float,
        description="Discount given on the row.",
        example="0.00",
    ),
    ColumnSpec(
        key="customer_count",
        label="Customers",
        required=False,
        aliases=("customers", "customer count", "footfall", "transactions", "buyers", "no of customers"),
        coerce=_to_int,
        description="Number of customers served.",
        example="18",
    ),
    ColumnSpec(
        key="channel",
        label="Channel",
        required=False,
        aliases=("channel", "outlet", "sales channel", "location", "branch"),
        coerce=_to_text,
        description="Where the sale happened (in-store, market, online, wholesale).",
        example="in_store",
    ),
    ColumnSpec(
        key="notes",
        label="Notes",
        required=False,
        aliases=("notes", "comment", "remark", "memo"),
        coerce=_to_text,
        description="Free-text note kept against the record.",
        example="Ncwala weekend",
    ),
]

EXPENSE_COLUMNS: list[ColumnSpec] = [
    ColumnSpec("expense_date", "Date", True, ("date", "expense date", "day", "period"), as_date,
               "Date the cost was incurred.", "2025-06-30"),
    ColumnSpec("category", "Expense category", False,
               ("category", "type", "expense type", "cost centre", "account"), _to_text,
               "Rent, wages, transport, utilities, marketing, other.", "rent"),
    ColumnSpec("amount", "Amount", True, ("amount", "cost", "value", "total", "expense"), _to_float,
               "Amount spent.", "4500.00"),
    ColumnSpec("description", "Description", False, ("description", "notes", "detail", "memo"), _to_text,
               "What the cost was for.", "Shop rent - June"),
    ColumnSpec("is_recurring", "Recurring", False, ("recurring", "is recurring", "fixed"),
               lambda v: str(v).strip().lower() in {"1", "true", "yes", "y"} if v is not None else False,
               "Whether the cost repeats every month.", "yes"),
]

SCHEMAS: dict[str, list[ColumnSpec]] = {
    "sales": SALES_COLUMNS,
    "expenses": EXPENSE_COLUMNS,
}


@dataclass(slots=True)
class MappingResult:
    mapping: dict[str, str]              # spec key -> source header
    unmapped_headers: list[str] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.missing_required


def infer_mapping(headers: list[str], schema: str = "sales") -> MappingResult:
    """Match spreadsheet headers to schema columns, tolerating naming drift."""
    specs = SCHEMAS[schema]
    mapping: dict[str, str] = {}
    used: set[str] = set()

    for spec in specs:
        for header in headers:
            if header in used:
                continue
            if spec.matches(header):
                mapping[spec.key] = header
                used.add(header)
                break

    # Second pass: fuzzy containment for headers such as "Total Revenue (ZMW)".
    for spec in specs:
        if spec.key in mapping:
            continue
        for header in headers:
            if header in used:
                continue
            normalised = _normalise(header)
            for alias in (spec.key, spec.label, *spec.aliases):
                token = _normalise(alias)
                if token and (token in normalised or normalised in token) and len(token) >= 4:
                    mapping[spec.key] = header
                    used.add(header)
                    break
            if spec.key in mapping:
                break

    missing = [s.key for s in specs if s.required and s.key not in mapping]
    return MappingResult(
        mapping=mapping,
        unmapped_headers=[h for h in headers if h not in used],
        missing_required=missing,
    )


def schema_documentation(schema: str = "sales") -> list[dict[str, Any]]:
    return [
        {
            "column": spec.label,
            "key": spec.key,
            "required": spec.required,
            "accepted_names": list(dict.fromkeys((spec.label, *spec.aliases))),
            "description": spec.description,
            "example": spec.example,
        }
        for spec in SCHEMAS[schema]
    ]


def template_frame(schema: str = "sales") -> pd.DataFrame:
    specs = SCHEMAS[schema]
    return pd.DataFrame({spec.label: [spec.example] for spec in specs})
