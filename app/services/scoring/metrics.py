"""Financial and operational metric extraction.

Everything the scoring, alerting and simulation engines need is derived once,
here, from the transactional record. No score is ever computed from a figure
the user typed into a dashboard.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd

from app.repositories import (
    ExpenseRepository,
    InventoryRepository,
    SalesRepository,
)
from app.utils.dates import previous_window, split_window, today


@dataclass(slots=True)
class BusinessMetrics:
    """A complete, self-describing snapshot of trading performance."""

    window_days: int
    period_start: date
    period_end: date

    # Volume & value
    revenue: float = 0.0
    previous_revenue: float = 0.0
    cost_of_goods: float = 0.0
    gross_profit: float = 0.0
    operating_expenses: float = 0.0
    net_profit: float = 0.0
    units_sold: float = 0.0
    customers: int = 0
    transactions: int = 0
    trading_days: int = 0
    calendar_days: int = 0

    # Ratios
    gross_margin: float = 0.0
    net_margin: float = 0.0
    expense_ratio: float = 0.0
    revenue_growth_pct: float = 0.0
    momentum_pct: float = 0.0
    trading_consistency: float = 0.0
    revenue_volatility: float = 0.0
    average_daily_revenue: float = 0.0
    average_basket: float = 0.0
    revenue_per_employee: float = 0.0

    # Cash & inventory
    cash_balance: float = 0.0
    monthly_burn: float = 0.0
    cash_runway_months: float = 0.0
    cash_out: bool = False
    inventory_value: float = 0.0
    inventory_days_cover: float = 0.0
    stockout_risk_lines: int = 0
    inventory_lines: int = 0

    # Structure & quality
    category_count: int = 0
    concentration_hhi: float = 0.0
    top_category_share: float = 0.0
    loss_making_months: int = 0
    positive_months: int = 0
    data_recency_days: int = 999
    record_count: int = 0
    history_days: int = 0
    seasonality_dependence: float = 0.0

    series: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["period_start"] = self.period_start.isoformat()
        payload["period_end"] = self.period_end.isoformat()
        payload.pop("series", None)
        return payload


class MetricsService:
    def __init__(self) -> None:
        self.sales = SalesRepository()
        self.expenses = ExpenseRepository()
        self.inventory = InventoryRepository()

    def compute(self, business, window_days: int = 180, as_of: date | None = None) -> BusinessMetrics:
        as_of = as_of or today()
        first_date, last_date = self.sales.date_bounds(business.id)
        if last_date and last_date < as_of:
            as_of = max(as_of, last_date)
        start, end = split_window(as_of, window_days)
        if first_date:
            start = max(start, first_date)

        totals = self.sales.totals(business.id, start, end)
        prev_start, prev_end = previous_window(start, end)
        previous = self.sales.totals(business.id, prev_start, prev_end)

        daily = self.sales.daily_series(business.id, start, end)
        expense_total = self.expenses.totals(business.id, start, end)
        calendar_days = (end - start).days + 1

        metrics = BusinessMetrics(
            window_days=window_days,
            period_start=start,
            period_end=end,
            revenue=totals["revenue"],
            previous_revenue=previous["revenue"],
            cost_of_goods=totals["cost_of_goods"],
            gross_profit=totals["gross_profit"],
            units_sold=totals["quantity"],
            customers=totals["customers"],
            transactions=totals["records"],
            trading_days=totals["trading_days"],
            calendar_days=calendar_days,
            average_daily_revenue=totals["average_daily_revenue"],
            average_basket=totals["average_basket"],
        )

        # Operating expenses: explicit records, plus the declared monthly cost
        # for any month with no expense entries at all.
        declared = business.monthly_operating_cost * (calendar_days / 30.44)
        metrics.operating_expenses = max(expense_total, declared if expense_total == 0 else expense_total)
        metrics.net_profit = metrics.gross_profit - metrics.operating_expenses

        metrics.gross_margin = _safe_ratio(metrics.gross_profit, metrics.revenue)
        metrics.net_margin = _safe_ratio(metrics.net_profit, metrics.revenue)
        metrics.expense_ratio = _safe_ratio(metrics.operating_expenses, metrics.revenue)
        metrics.revenue_growth_pct = _growth(metrics.revenue, metrics.previous_revenue)
        metrics.trading_consistency = _safe_ratio(metrics.trading_days, calendar_days)
        metrics.revenue_per_employee = _safe_divide(
            metrics.revenue, max(business.employee_count, 1)
        )

        if not daily.empty:
            values = daily["revenue"].astype(float)
            mean = float(values.mean())
            metrics.revenue_volatility = float(values.std() / mean) if mean else 0.0
            half = max(len(values) // 2, 1)
            recent = float(values.iloc[-half:].mean())
            earlier = float(values.iloc[:half].mean())
            metrics.momentum_pct = _growth(recent, earlier)
            metrics.series["daily"] = [
                {"date": d.date().isoformat(), "revenue": round(float(v), 2)}
                for d, v in zip(pd.to_datetime(daily["date"]), values)
            ]

        # Cash position: opening balance carried forward through net profit.
        lifetime = self.sales.totals(business.id)
        lifetime_expenses = self.expenses.totals(business.id)
        metrics.cash_balance = (
            business.opening_cash_balance + lifetime["gross_profit"] - lifetime_expenses
        )
        monthly_expense = _safe_divide(metrics.operating_expenses, calendar_days / 30.44)
        monthly_gross = _safe_divide(metrics.gross_profit, calendar_days / 30.44)
        metrics.monthly_burn = max(monthly_expense - monthly_gross, 0.0)
        if metrics.monthly_burn <= 0:
            # Trading covers its own cost base: runway is not the binding
            # constraint, so it is reported as the 99-month sentinel.
            metrics.cash_runway_months = 99.0
        elif metrics.cash_balance <= 0:
            metrics.cash_out = True
            metrics.cash_runway_months = 0.0
        else:
            metrics.cash_runway_months = round(metrics.cash_balance / metrics.monthly_burn, 1)

        positions = self.inventory.latest_positions(business.id)
        metrics.inventory_lines = len(positions)
        metrics.inventory_value = sum(p["stock_value"] for p in positions)
        metrics.stockout_risk_lines = sum(1 for p in positions if p["below_reorder"])
        covers = [p["days_of_cover"] for p in positions if p["days_of_cover"] is not None]
        metrics.inventory_days_cover = round(float(np.mean(covers)), 1) if covers else 0.0

        categories = self.sales.category_breakdown(business.id, start, end)
        metrics.category_count = len(categories)
        if categories:
            shares = np.array([c["share"] / 100 for c in categories])
            metrics.concentration_hhi = round(float(np.sum(shares**2)), 4)
            metrics.top_category_share = categories[0]["share"]

        monthly = self.sales.monthly_series(business.id, months=24)
        monthly_expenses = {m["period"]: m["amount"] for m in self.expenses.monthly_series(business.id, 24)}
        for row in monthly:
            expense = monthly_expenses.get(row["period"], business.monthly_operating_cost)
            if row["gross_profit"] - expense < 0:
                metrics.loss_making_months += 1
            else:
                metrics.positive_months += 1
        metrics.series["monthly"] = [
            {
                "period": row["period"].isoformat(),
                "revenue": round(row["revenue"], 2),
                "gross_profit": round(row["gross_profit"], 2),
                "expenses": round(monthly_expenses.get(row["period"], business.monthly_operating_cost), 2),
                "net_profit": round(
                    row["gross_profit"] - monthly_expenses.get(row["period"], business.monthly_operating_cost), 2
                ),
            }
            for row in monthly
        ]

        if last_date:
            metrics.data_recency_days = (today() - last_date).days
        if first_date and last_date:
            metrics.history_days = (last_date - first_date).days + 1
        metrics.record_count = self.sales.count(business_id=business.id)

        if not daily.empty and len(daily) >= 28:
            values = daily["revenue"].astype(float)
            weekly_profile = values.groupby(pd.to_datetime(daily["date"]).dt.dayofweek).mean()
            overall = float(values.mean()) or 1.0
            metrics.seasonality_dependence = round(
                float(weekly_profile.std() / overall), 4
            )

        return metrics


def _safe_ratio(numerator: float, denominator: float) -> float:
    if not denominator:
        return 0.0
    return round(numerator / denominator, 4)


def _safe_divide(numerator: float, denominator: float) -> float:
    if not denominator:
        return 0.0
    return round(numerator / denominator, 2)


def _growth(current: float, previous: float) -> float:
    if not previous:
        return 0.0 if not current else 100.0
    return round((current - previous) / abs(previous) * 100, 2)
