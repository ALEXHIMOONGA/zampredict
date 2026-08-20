"""Alert rule definitions.

Every rule is a pure function of the metric snapshot plus optional forecast,
anomaly and assessment context. Rules return `None` when they do not fire, so
adding a rule never requires touching the engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.models import AlertCategory, AlertSeverity
from app.services.scoring.metrics import BusinessMetrics


@dataclass(slots=True)
class RuleContext:
    business: Any
    metrics: BusinessMetrics
    assessment: Any | None = None
    forecast: Any | None = None
    anomalies: list[Any] | None = None
    inventory: list[dict[str, Any]] | None = None
    benchmark: dict[str, Any] | None = None
    seasonal: list[dict[str, Any]] | None = None


@dataclass(slots=True)
class AlertDraft:
    code: str
    category: AlertCategory
    severity: AlertSeverity
    title: str
    message: str
    explanation: str
    recommendation: str
    metric_value: float | None = None
    threshold_value: float | None = None
    context: dict[str, Any] | None = None
    priority_boost: int = 0

    @property
    def priority(self) -> int:
        base = {"info": 20, "low": 35, "medium": 55, "high": 78, "critical": 95}[self.severity.value]
        return min(100, base + self.priority_boost)


Rule = Callable[[RuleContext], AlertDraft | None]
RULES: list[Rule] = []


def rule(func: Rule) -> Rule:
    RULES.append(func)
    return func


# ---------------------------------------------------------------------------
# Cash flow
# ---------------------------------------------------------------------------


@rule
def cash_runway(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.monthly_burn <= 0:
        return None
    if m.cash_runway_months >= 3:
        return None
    severity = (
        AlertSeverity.CRITICAL if m.cash_runway_months < 1
        else AlertSeverity.HIGH if m.cash_runway_months < 2
        else AlertSeverity.MEDIUM
    )
    if m.cash_out:
        title = "Cash reserves are exhausted"
        message = (
            f"Operating costs are running K{m.monthly_burn:,.0f} per month ahead of gross profit "
            f"and the estimated cash position has reached K{m.cash_balance:,.0f}. The business is "
            "funding trading from somewhere other than its own margin."
        )
    else:
        title = f"Cash cover is down to {m.cash_runway_months:.1f} months"
        message = (
            f"Operating costs are running K{m.monthly_burn:,.0f} per month ahead of gross profit. "
            f"At that rate the estimated cash position of K{m.cash_balance:,.0f} lasts about "
            f"{m.cash_runway_months:.1f} months."
        )
    return AlertDraft(
        code="cash_runway_short",
        category=AlertCategory.CASH_FLOW,
        severity=severity,
        title=title,
        message=message,
        explanation=(
            "Cash cover is calculated as the estimated cash balance divided by the monthly shortfall "
            "between gross profit and operating expenses over the assessment window."
        ),
        recommendation=(
            "Build a 13-week cash plan, defer non-essential purchases, and agree staged payment on "
            "the single largest recurring bill. Chase any outstanding customer balances this week."
        ),
        metric_value=m.cash_runway_months,
        threshold_value=3.0,
        priority_boost=8,
    )


@rule
def negative_net_margin(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.net_margin >= 0 or m.revenue <= 0:
        return None
    severity = AlertSeverity.CRITICAL if m.net_margin < -0.15 else AlertSeverity.HIGH
    return AlertDraft(
        code="negative_net_margin",
        category=AlertCategory.CASH_FLOW,
        severity=severity,
        title=f"The business is trading at a {abs(m.net_margin) * 100:.1f}% net loss",
        message=(
            f"Over the last {m.window_days} days revenue of K{m.revenue:,.0f} produced gross profit of "
            f"K{m.gross_profit:,.0f} against operating costs of K{m.operating_expenses:,.0f}."
        ),
        explanation=(
            "Net margin is gross profit less operating expenses, divided by revenue. A negative figure "
            "means every additional day of trading at the current cost base reduces cash."
        ),
        recommendation=(
            f"Closing the gap needs either K{abs(m.net_profit):,.0f} more gross profit or the same "
            "amount removed from the cost base over the same period. Start with the two largest "
            "expense lines that do not directly drive sales."
        ),
        metric_value=round(m.net_margin * 100, 2),
        threshold_value=0.0,
        priority_boost=6,
    )


# ---------------------------------------------------------------------------
# Sales & revenue
# ---------------------------------------------------------------------------


@rule
def revenue_decline(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.revenue_growth_pct >= -8 or m.previous_revenue <= 0:
        return None
    severity = (
        AlertSeverity.HIGH if m.revenue_growth_pct < -25
        else AlertSeverity.MEDIUM
    )
    return AlertDraft(
        code="revenue_decline",
        category=AlertCategory.SALES,
        severity=severity,
        title=f"Revenue fell {abs(m.revenue_growth_pct):.1f}% against the previous period",
        message=(
            f"Turnover of K{m.revenue:,.0f} compares with K{m.previous_revenue:,.0f} in the preceding "
            f"{m.window_days} days — a shortfall of K{m.previous_revenue - m.revenue:,.0f}."
        ),
        explanation=(
            "The comparison uses two equal, consecutive windows so seasonal position is broadly "
            "matched; a decline of this size is outside normal period-to-period variation."
        ),
        recommendation=(
            "Break the decline down by product line on the analytics page. If it is concentrated in "
            "one line, the cause is usually supply or price. If it is broad, it is usually footfall."
        ),
        metric_value=m.revenue_growth_pct,
        threshold_value=-8.0,
    )


@rule
def momentum_loss(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.momentum_pct >= -12 or m.revenue <= 0:
        return None
    return AlertDraft(
        code="momentum_loss",
        category=AlertCategory.SALES,
        severity=AlertSeverity.MEDIUM,
        title="Trading has slowed in the most recent weeks",
        message=(
            f"The second half of the assessment window ran {abs(m.momentum_pct):.1f}% behind the first "
            "half, which usually precedes a period-on-period decline."
        ),
        explanation=(
            "Momentum splits the window in two and compares average daily takings. It reacts faster "
            "than the period-on-period comparison, so it acts as an early warning."
        ),
        recommendation=(
            "Act before the decline shows up in the headline figure: check stock availability on the "
            "top three lines and confirm nothing has changed in opening hours or pricing."
        ),
        metric_value=m.momentum_pct,
        threshold_value=-12.0,
    )


@rule
def trading_gaps(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.trading_consistency >= 0.6 or m.calendar_days < 30:
        return None
    missing = m.calendar_days - m.trading_days
    return AlertDraft(
        code="trading_gaps",
        category=AlertCategory.DATA_QUALITY,
        severity=AlertSeverity.MEDIUM if m.trading_consistency < 0.4 else AlertSeverity.LOW,
        title=f"No sales recorded on {missing} of the last {m.calendar_days} days",
        message=(
            f"Sales appear on only {m.trading_consistency * 100:.0f}% of days in the window. Gaps "
            "either mean the business was closed or that records were not captured."
        ),
        explanation=(
            "Forecast models treat a missing day as a zero-sales day. If the business was actually "
            "trading, the projections will be biased downwards."
        ),
        recommendation=(
            "If the business traded on those days, import the missing records. If it was genuinely "
            "closed, no action is needed — the models will learn the pattern."
        ),
        metric_value=round(m.trading_consistency * 100, 1),
        threshold_value=60.0,
    )


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------


@rule
def stockout_risk(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.inventory_lines == 0 or m.stockout_risk_lines == 0:
        return None
    share = m.stockout_risk_lines / m.inventory_lines
    lines = ", ".join(
        p["category"] for p in (ctx.inventory or []) if p.get("below_reorder")
    )[:220]
    return AlertDraft(
        code="stockout_risk",
        category=AlertCategory.INVENTORY,
        severity=AlertSeverity.HIGH if share >= 0.4 else AlertSeverity.MEDIUM,
        title=f"{m.stockout_risk_lines} stock line(s) at or below the reorder point",
        message=(
            f"{m.stockout_risk_lines} of {m.inventory_lines} tracked lines have fallen to their "
            f"reorder trigger{': ' + lines if lines else '.'}"
        ),
        explanation=(
            "A stockout on a fast-moving line costs the full gross margin on every unit that could "
            "have been sold, which is almost always more than the cost of holding the stock."
        ),
        recommendation=(
            "Raise purchase orders for the affected lines now. For any line that has hit the trigger "
            "more than once this quarter, increase the reorder level rather than reordering the same amount."
        ),
        metric_value=float(m.stockout_risk_lines),
        threshold_value=0.0,
        context={"lines": [p["category"] for p in (ctx.inventory or []) if p.get("below_reorder")]},
    )


@rule
def excess_inventory(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.inventory_days_cover < 90 or m.inventory_value <= 0:
        return None
    return AlertDraft(
        code="excess_inventory",
        category=AlertCategory.INVENTORY,
        severity=AlertSeverity.LOW,
        title=f"Stock cover has reached {m.inventory_days_cover:.0f} days",
        message=(
            f"K{m.inventory_value:,.0f} of stock is on hand — roughly {m.inventory_days_cover:.0f} "
            "days of demand at current rates."
        ),
        explanation=(
            "Cash locked in slow stock cannot be used for anything else, and perishable or fashion-"
            "sensitive lines lose value while they sit."
        ),
        recommendation=(
            "Run a clearance on the slowest lines to release working capital, and reduce the next "
            "order quantity on anything above 120 days of cover."
        ),
        metric_value=m.inventory_days_cover,
        threshold_value=90.0,
    )


# ---------------------------------------------------------------------------
# Viability & risk
# ---------------------------------------------------------------------------


@rule
def low_viability(ctx: RuleContext) -> AlertDraft | None:
    if ctx.assessment is None or ctx.assessment.viability_score >= 50:
        return None
    score = ctx.assessment.viability_score
    return AlertDraft(
        code="low_viability",
        category=AlertCategory.VIABILITY,
        severity=AlertSeverity.CRITICAL if score < 32 else AlertSeverity.HIGH,
        title=f"Viability score has dropped to {score:.0f}/100",
        message=(
            f"The forward-looking viability score is {score:.0f}, placing the business in the "
            f"{ctx.assessment.band.replace('_', ' ')} band."
        ),
        explanation=(
            "Viability blends the health rubric with the trained survival classifier and applies hard "
            "limits for short cash runway, heavy losses and stale data."
        ),
        recommendation=(
            "Open the viability report and work through the ranked recommendations from the top. The "
            "first two actions carry the largest score impact for the least effort."
        ),
        metric_value=score,
        threshold_value=50.0,
        priority_boost=5,
    )


@rule
def high_volatility(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.revenue_volatility < 0.9:
        return None
    return AlertDraft(
        code="high_volatility",
        category=AlertCategory.RISK,
        severity=AlertSeverity.MEDIUM,
        title="Daily takings are highly unpredictable",
        message=(
            f"The coefficient of variation on daily revenue is {m.revenue_volatility:.2f}, meaning "
            "day-to-day takings swing by roughly the size of the average day itself."
        ),
        explanation=(
            "High volatility makes stock and staffing decisions harder and increases the chance of "
            "running short of cash even in a profitable month."
        ),
        recommendation=(
            "Convert some walk-in demand into predictable income: standing orders, pre-orders ahead "
            "of local events, or a small subscription for regular customers."
        ),
        metric_value=round(m.revenue_volatility, 2),
        threshold_value=0.9,
    )


@rule
def revenue_concentration(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.top_category_share < 65 or m.category_count <= 1:
        return None
    return AlertDraft(
        code="revenue_concentration",
        category=AlertCategory.MARKET,
        severity=AlertSeverity.MEDIUM,
        title=f"One line carries {m.top_category_share:.0f}% of revenue",
        message=(
            "A single product or service line accounts for most of the turnover, so a supply "
            "interruption or price shock on that line hits the whole business."
        ),
        explanation=(
            f"The concentration index across {m.category_count} active lines is "
            f"{m.concentration_hhi:.2f} (1.00 would be complete dependence on one line)."
        ),
        recommendation=(
            "Grow the second and third lines rather than pushing more volume through the first. "
            "Test one adjacent product with a small order before committing stock."
        ),
        metric_value=m.top_category_share,
        threshold_value=65.0,
    )


# ---------------------------------------------------------------------------
# Data quality
# ---------------------------------------------------------------------------


@rule
def stale_data(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.data_recency_days <= 14:
        return None
    severity = (
        AlertSeverity.HIGH if m.data_recency_days > 60
        else AlertSeverity.MEDIUM if m.data_recency_days > 30
        else AlertSeverity.LOW
    )
    return AlertDraft(
        code="stale_data",
        category=AlertCategory.DATA_QUALITY,
        severity=severity,
        title=f"Your records are {m.data_recency_days} days behind",
        message=(
            "The most recent transaction on file is "
            f"{m.data_recency_days} days old, so forecasts and scores are describing a period that "
            "has already passed."
        ),
        explanation=(
            "Forecast accuracy decays quickly once records fall behind because the models lose sight "
            "of the current level and of any recent turning point."
        ),
        recommendation=(
            "Import the missing period, then regenerate the forecast. A fixed ten-minute slot at the "
            "end of each trading day is usually enough to stay current."
        ),
        metric_value=float(m.data_recency_days),
        threshold_value=14.0,
        priority_boost=4,
    )


@rule
def missing_expenses(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.operating_expenses > 0 and ctx.business.monthly_operating_cost > 0:
        return None
    if m.revenue <= 0:
        return None
    return AlertDraft(
        code="missing_expenses",
        category=AlertCategory.EXPENSE,
        severity=AlertSeverity.LOW,
        title="Operating expenses are not being captured",
        message=(
            "Profit, margin and cash-runway figures are currently estimated from the declared monthly "
            "operating cost rather than real expense records."
        ),
        explanation=(
            "Without expense records the platform cannot distinguish a genuinely profitable month "
            "from one carried by a one-off cost saving."
        ),
        recommendation=(
            "Import or enter your recurring costs — rent, wages, transport, utilities. Even a single "
            "month of accurate expenses materially improves the assessment."
        ),
        metric_value=m.operating_expenses,
        threshold_value=1.0,
    )


# ---------------------------------------------------------------------------
# Forecast-driven
# ---------------------------------------------------------------------------


@rule
def forecast_downturn(ctx: RuleContext) -> AlertDraft | None:
    if ctx.forecast is None or not ctx.forecast.summary:
        return None
    change = ctx.forecast.summary.get("change_pct", 0)
    if change >= -10:
        return None
    return AlertDraft(
        code="forecast_downturn",
        category=AlertCategory.SEASONALITY,
        severity=AlertSeverity.HIGH if change < -25 else AlertSeverity.MEDIUM,
        title=f"Forecast points to a {abs(change):.0f}% dip over the next {ctx.forecast.horizon_days} days",
        message=(
            f"Projected revenue of K{ctx.forecast.summary.get('predicted_total', 0):,.0f} is "
            f"{abs(change):.1f}% below the preceding comparable window."
        ),
        explanation=(
            f"Produced by the {ctx.forecast.kernel} kernel at "
            f"{ctx.forecast.summary.get('accuracy', 0):.0f}% validated accuracy, including the local "
            "seasonal factor calendar for your region."
        ),
        recommendation=(
            "Plan working capital around the lower figure and bring forward any promotion that was "
            "scheduled for after the dip."
        ),
        metric_value=change,
        threshold_value=-10.0,
    )


@rule
def upcoming_peak(ctx: RuleContext) -> AlertDraft | None:
    if not ctx.seasonal:
        return None
    peaks = [f for f in ctx.seasonal if f.get("uplift_pct", 0) >= 25]
    if not peaks:
        return None
    top = max(peaks, key=lambda f: f["uplift_pct"])
    return AlertDraft(
        code="upcoming_peak",
        category=AlertCategory.MARKET,
        severity=AlertSeverity.INFO,
        title=f"{top['name']} is coming up ({top['uplift_pct']:+.0f}% expected demand)",
        message=(
            f"{top['name']} runs from {top['start']} to {top['end']} in {top['region'].title()} and "
            f"historically lifts demand by {top['uplift_pct']:+.0f}%."
        ),
        explanation=(
            f"Confidence in this uplift is {top['confidence'] * 100:.0f}%, drawn from the platform's "
            "Zambian seasonal factor catalogue for your region and sector."
        ),
        recommendation=(
            "Order stock two to three weeks ahead so it lands before the ramp-up, and plan staffing "
            "for the peak days rather than the average."
        ),
        metric_value=top["uplift_pct"],
        threshold_value=25.0,
        context=top,
    )


@rule
def anomaly_cluster(ctx: RuleContext) -> AlertDraft | None:
    anomalies = ctx.anomalies or []
    recent = [a for a in anomalies if (ctx.metrics.period_end - a.observed_on).days <= 30]
    if len(recent) < 3:
        return None
    drops = [a for a in recent if a.direction == "down"]
    return AlertDraft(
        code="anomaly_cluster",
        category=AlertCategory.REVENUE,
        severity=AlertSeverity.MEDIUM if len(drops) >= 2 else AlertSeverity.LOW,
        title=f"{len(recent)} unusual trading days detected in the last month",
        message=(
            f"{len(drops)} day(s) came in well below the seasonally-adjusted baseline and "
            f"{len(recent) - len(drops)} came in well above it."
        ),
        explanation=(
            "Detected by an Isolation Forest over trading level, momentum, volatility and local event "
            "intensity, confirmed against a robust residual z-score."
        ),
        recommendation=(
            "Open the anomaly list and confirm each one. Genuine outliers point to an operational "
            "cause worth fixing; data-entry errors should be corrected so they stop distorting forecasts."
        ),
        metric_value=float(len(recent)),
        threshold_value=3.0,
        context={"dates": [a.observed_on.isoformat() for a in recent[:10]]},
    )


@rule
def benchmark_gap(ctx: RuleContext) -> AlertDraft | None:
    if not ctx.benchmark:
        return None
    percentile = ctx.benchmark.get("health_percentile")
    if percentile is None or percentile >= 30:
        return None
    return AlertDraft(
        code="benchmark_gap",
        category=AlertCategory.MARKET,
        severity=AlertSeverity.MEDIUM,
        title=f"Performance sits in the bottom {percentile:.0f}% of your sector",
        message=(
            f"Against {ctx.benchmark.get('cohort_size', 0)} comparable businesses in "
            f"{ctx.benchmark.get('sector', 'your sector')}, this business ranks at the "
            f"{percentile:.0f}th percentile on overall health."
        ),
        explanation=(
            "Benchmarks are computed across businesses on the platform in the same sector, using the "
            "same rubric, so the comparison is like for like."
        ),
        recommendation=(
            "Open comparative analytics to see which specific dimension drives the gap — it is "
            "usually margin or trading consistency rather than scale."
        ),
        metric_value=percentile,
        threshold_value=30.0,
    )


@rule
def strong_growth(ctx: RuleContext) -> AlertDraft | None:
    m = ctx.metrics
    if m.revenue_growth_pct < 25 or m.net_margin <= 0:
        return None
    return AlertDraft(
        code="growth_opportunity",
        category=AlertCategory.MARKET,
        severity=AlertSeverity.INFO,
        title=f"Revenue is up {m.revenue_growth_pct:.0f}% and the business is profitable",
        message=(
            f"Turnover grew from K{m.previous_revenue:,.0f} to K{m.revenue:,.0f} while holding a "
            f"{m.net_margin * 100:.1f}% net margin."
        ),
        explanation=(
            "Growth with a positive net margin is the point at which reinvestment is lowest risk, "
            "because the expansion is being funded by trading rather than by borrowing."
        ),
        recommendation=(
            "Use the what-if simulator to size the effect of adding stock, staff or opening hours "
            "before committing the cash."
        ),
        metric_value=m.revenue_growth_pct,
        threshold_value=25.0,
    )
