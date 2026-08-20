"""The scoring rubric.

Each dimension is a weighted set of indicators. An indicator maps a raw metric
onto 0-100 through an explicit, documented scale so that every score the
platform shows can be traced back to a number the owner recognises.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

from app.services.scoring.metrics import BusinessMetrics


@dataclass(slots=True)
class Indicator:
    key: str
    label: str
    weight: float
    unit: str
    direction: str                       # "up" = higher is better
    extract: Callable[[BusinessMetrics], float]
    scale: Sequence[tuple[float, float]]  # [(raw_value, score), ...] ascending
    benchmark: float | None = None
    narrative: Callable[[float, float], str] | None = None

    def score(self, metrics: BusinessMetrics) -> tuple[float, float]:
        raw = float(self.extract(metrics))
        return raw, _interpolate(raw, self.scale)

    def explain(self, raw: float, score: float) -> str:
        if self.narrative:
            return self.narrative(raw, score)
        verdict = (
            "well above expectation" if score >= 80
            else "healthy" if score >= 65
            else "acceptable" if score >= 50
            else "below expectation" if score >= 32
            else "critical"
        )
        return f"{self.label} is {_format(raw, self.unit)}, which is {verdict}."


def _interpolate(value: float, scale: Sequence[tuple[float, float]]) -> float:
    """Piecewise-linear mapping from a raw metric to a 0-100 score."""
    points = sorted(scale, key=lambda p: p[0])
    if value <= points[0][0]:
        return float(points[0][1])
    if value >= points[-1][0]:
        return float(points[-1][1])
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= value <= x1:
            if x1 == x0:
                return float(y1)
            ratio = (value - x0) / (x1 - x0)
            return float(y0 + ratio * (y1 - y0))
    return float(points[-1][1])


def _format(value: float, unit: str) -> str:
    if unit == "%":
        return f"{value:.1f}%"
    if unit == "ratio":
        return f"{value:.2f}"
    if unit == "months":
        return "over 24 months" if value >= 24 else f"{value:.1f} months"
    if unit == "days":
        return f"{value:.0f} days"
    if unit == "K":
        return f"K{value:,.0f}"
    if unit == "count":
        return f"{value:.0f}"
    return f"{value:,.2f}"


# ---------------------------------------------------------------------------
# Dimensions
# ---------------------------------------------------------------------------

FINANCIAL_STABILITY: list[Indicator] = [
    Indicator(
        key="gross_margin",
        label="Gross margin",
        weight=0.28,
        unit="%",
        direction="up",
        extract=lambda m: m.gross_margin * 100,
        scale=[(0, 0), (8, 25), (18, 50), (28, 70), (40, 88), (55, 100)],
        benchmark=30.0,
        narrative=lambda raw, s: (
            f"Every K100 of sales leaves K{raw:.0f} after the cost of goods. "
            + (
                "That is a comfortable cushion for operating costs."
                if raw >= 28
                else "That is thin once rent, wages and transport are paid — review pricing or supplier terms."
            )
        ),
    ),
    Indicator(
        key="net_margin",
        label="Net margin",
        weight=0.22,
        unit="%",
        direction="up",
        extract=lambda m: m.net_margin * 100,
        scale=[(-25, 0), (-8, 20), (0, 42), (6, 62), (14, 82), (25, 100)],
        benchmark=8.0,
        narrative=lambda raw, s: (
            f"After all operating costs the business keeps {raw:.1f}% of turnover. "
            + ("The business is trading profitably." if raw > 0 else "The business is currently loss-making.")
        ),
    ),
    Indicator(
        key="cash_runway_months",
        label="Cash runway",
        weight=0.26,
        unit="months",
        direction="up",
        extract=lambda m: min(m.cash_runway_months, 24),
        scale=[(0, 0), (1, 22), (3, 48), (6, 72), (12, 92), (24, 100)],
        benchmark=6.0,
        narrative=lambda raw, s: (
            "Cash flow is self-sustaining at the current burn rate."
            if raw >= 24
            else f"At the current burn rate the business has about {raw:.1f} months of cash cover."
        ),
    ),
    Indicator(
        key="expense_ratio",
        label="Operating expense ratio",
        weight=0.14,
        unit="%",
        direction="down",
        extract=lambda m: m.expense_ratio * 100,
        scale=[(15, 100), (30, 84), (45, 66), (60, 46), (80, 22), (110, 0)],
        benchmark=45.0,
        narrative=lambda raw, s: (
            f"Operating costs absorb {raw:.0f}% of revenue"
            + (", which is within a sustainable band." if raw <= 55 else " — high enough to erode profitability.")
        ),
    ),
    Indicator(
        key="profitable_months",
        label="Profitable months",
        weight=0.10,
        unit="%",
        direction="up",
        extract=lambda m: (
            100 * m.positive_months / (m.positive_months + m.loss_making_months)
            if (m.positive_months + m.loss_making_months)
            else 50.0
        ),
        scale=[(0, 0), (40, 30), (60, 55), (80, 80), (100, 100)],
        benchmark=75.0,
    ),
]

GROWTH: list[Indicator] = [
    Indicator(
        key="revenue_growth_pct",
        label="Revenue growth vs prior period",
        weight=0.40,
        unit="%",
        direction="up",
        extract=lambda m: max(min(m.revenue_growth_pct, 120), -80),
        scale=[(-60, 0), (-20, 22), (0, 45), (10, 66), (30, 86), (80, 100)],
        benchmark=8.0,
        narrative=lambda raw, s: (
            f"Turnover moved {raw:+.1f}% against the previous comparable period."
        ),
    ),
    Indicator(
        key="momentum_pct",
        label="Recent momentum",
        weight=0.28,
        unit="%",
        direction="up",
        extract=lambda m: max(min(m.momentum_pct, 100), -80),
        scale=[(-50, 0), (-15, 28), (0, 50), (12, 72), (35, 92), (70, 100)],
        benchmark=5.0,
        narrative=lambda raw, s: (
            "The second half of the window out-performed the first half."
            if raw > 0
            else "Trading in the most recent half of the window was softer than the first half."
        ),
    ),
    Indicator(
        key="customers",
        label="Customer volume",
        weight=0.16,
        unit="count",
        direction="up",
        extract=lambda m: float(m.customers),
        scale=[(0, 10), (200, 35), (900, 60), (3000, 82), (9000, 100)],
    ),
    Indicator(
        key="category_count",
        label="Active product lines",
        weight=0.16,
        unit="count",
        direction="up",
        extract=lambda m: float(m.category_count),
        scale=[(0, 0), (1, 30), (3, 62), (5, 82), (9, 100)],
        benchmark=4.0,
    ),
]

OPERATIONAL: list[Indicator] = [
    Indicator(
        key="trading_consistency",
        label="Trading consistency",
        weight=0.30,
        unit="%",
        direction="up",
        extract=lambda m: m.trading_consistency * 100,
        scale=[(0, 0), (30, 25), (55, 52), (75, 74), (90, 92), (100, 100)],
        benchmark=80.0,
        narrative=lambda raw, s: (
            f"The business recorded sales on {raw:.0f}% of days in the window."
        ),
    ),
    Indicator(
        key="inventory_health",
        label="Inventory health",
        weight=0.26,
        unit="%",
        direction="up",
        extract=lambda m: (
            100.0
            if m.inventory_lines == 0
            else 100 * (1 - m.stockout_risk_lines / m.inventory_lines)
        ),
        scale=[(0, 0), (40, 30), (70, 60), (85, 82), (100, 100)],
        benchmark=85.0,
        narrative=lambda raw, s: (
            "No stock lines are below their reorder point."
            if raw >= 99.5
            else f"{100 - raw:.0f}% of tracked stock lines are at or below their reorder point."
        ),
    ),
    Indicator(
        key="revenue_per_employee",
        label="Revenue per employee",
        weight=0.22,
        unit="K",
        direction="up",
        extract=lambda m: m.revenue_per_employee,
        scale=[(0, 0), (15000, 30), (45000, 58), (90000, 78), (200000, 95), (400000, 100)],
    ),
    Indicator(
        key="average_basket",
        label="Average transaction value",
        weight=0.22,
        unit="K",
        direction="up",
        extract=lambda m: m.average_basket,
        scale=[(0, 5), (30, 30), (90, 58), (250, 80), (700, 100)],
    ),
]

MARKET: list[Indicator] = [
    Indicator(
        key="diversification",
        label="Revenue diversification",
        weight=0.34,
        unit="ratio",
        direction="down",
        extract=lambda m: m.concentration_hhi,
        scale=[(0.12, 100), (0.22, 82), (0.35, 62), (0.55, 38), (0.8, 16), (1.0, 0)],
        benchmark=0.30,
        narrative=lambda raw, s: (
            f"Revenue concentration index is {raw:.2f}"
            + (
                " — income is spread across several lines."
                if raw < 0.35
                else " — the business is heavily dependent on one or two lines."
            )
        ),
    ),
    Indicator(
        key="top_category_share",
        label="Largest line share",
        weight=0.22,
        unit="%",
        direction="down",
        extract=lambda m: m.top_category_share,
        scale=[(20, 100), (35, 82), (50, 60), (70, 34), (90, 10), (100, 0)],
        benchmark=40.0,
    ),
    Indicator(
        key="seasonality_dependence",
        label="Seasonal dependence",
        weight=0.20,
        unit="ratio",
        direction="down",
        extract=lambda m: m.seasonality_dependence,
        scale=[(0.05, 100), (0.15, 82), (0.3, 60), (0.5, 34), (0.8, 10)],
        benchmark=0.20,
        narrative=lambda raw, s: (
            f"Day-to-day demand varies by a factor of {raw:.2f} around the mean, "
            + ("which is manageable." if raw < 0.3 else "which makes cash planning harder.")
        ),
    ),
    Indicator(
        key="scale",
        label="Trading scale",
        weight=0.24,
        unit="K",
        direction="up",
        extract=lambda m: m.revenue,
        scale=[(0, 0), (30000, 28), (150000, 55), (600000, 78), (2000000, 95), (6000000, 100)],
    ),
]

MANAGEMENT: list[Indicator] = [
    Indicator(
        key="data_recency_days",
        label="Data freshness",
        weight=0.34,
        unit="days",
        direction="down",
        extract=lambda m: float(min(m.data_recency_days, 180)),
        scale=[(0, 100), (3, 92), (7, 78), (21, 52), (60, 22), (180, 0)],
        benchmark=7.0,
        narrative=lambda raw, s: (
            f"The most recent transaction is {raw:.0f} day(s) old."
            + ("" if raw <= 7 else " Forecast quality degrades as records fall behind.")
        ),
    ),
    Indicator(
        key="history_days",
        label="Length of trading history",
        weight=0.26,
        unit="days",
        direction="up",
        extract=lambda m: float(m.history_days),
        scale=[(0, 0), (60, 28), (180, 55), (365, 78), (730, 94), (1460, 100)],
        benchmark=365.0,
    ),
    Indicator(
        key="record_density",
        label="Record density",
        weight=0.22,
        unit="ratio",
        direction="up",
        extract=lambda m: (m.record_count / m.history_days) if m.history_days else 0.0,
        scale=[(0, 0), (0.4, 30), (1.0, 58), (2.5, 80), (6.0, 100)],
    ),
    Indicator(
        key="expense_tracking",
        label="Expense tracking",
        weight=0.18,
        unit="%",
        direction="up",
        extract=lambda m: 100.0 if m.operating_expenses > 0 else 0.0,
        scale=[(0, 15), (100, 100)],
        narrative=lambda raw, s: (
            "Operating expenses are being captured, so profitability figures are reliable."
            if raw > 0
            else "No expense records have been entered, so profit figures rely on the declared monthly cost only."
        ),
    ),
]

RISK: list[Indicator] = [
    Indicator(
        key="revenue_volatility",
        label="Revenue volatility",
        weight=0.30,
        unit="ratio",
        direction="down",
        extract=lambda m: m.revenue_volatility,
        scale=[(0.15, 100), (0.35, 82), (0.6, 58), (1.0, 32), (1.8, 8), (3.0, 0)],
        benchmark=0.5,
        narrative=lambda raw, s: (
            f"Daily takings vary with a coefficient of variation of {raw:.2f}"
            + (" — predictable." if raw < 0.5 else " — volatile, which raises working-capital risk.")
        ),
    ),
    Indicator(
        key="loss_making_months",
        label="Loss-making months",
        weight=0.26,
        unit="count",
        direction="down",
        extract=lambda m: float(m.loss_making_months),
        scale=[(0, 100), (1, 84), (3, 58), (6, 30), (12, 6), (24, 0)],
        benchmark=1.0,
    ),
    Indicator(
        key="cash_cover",
        label="Cash cover against burn",
        weight=0.26,
        unit="months",
        direction="up",
        extract=lambda m: min(m.cash_runway_months, 24),
        scale=[(0, 0), (1, 18), (3, 45), (6, 70), (12, 90), (24, 100)],
        benchmark=6.0,
    ),
    Indicator(
        key="concentration",
        label="Customer / line concentration",
        weight=0.18,
        unit="ratio",
        direction="down",
        extract=lambda m: m.concentration_hhi,
        scale=[(0.12, 100), (0.25, 80), (0.4, 58), (0.65, 30), (1.0, 0)],
    ),
]

DIMENSIONS: dict[str, tuple[str, list[Indicator], float]] = {
    "financial_stability": ("Financial stability", FINANCIAL_STABILITY, 0.26),
    "growth": ("Growth", GROWTH, 0.20),
    "operational": ("Operational execution", OPERATIONAL, 0.18),
    "market": ("Market position", MARKET, 0.14),
    "management": ("Management discipline", MANAGEMENT, 0.10),
    "risk": ("Risk resilience", RISK, 0.12),
}
