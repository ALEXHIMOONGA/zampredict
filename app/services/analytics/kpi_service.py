"""Dashboard KPI assembly.

One service call produces everything the dashboard needs, so the page renders
from a single coherent snapshot rather than a dozen independent queries that
could disagree with one another.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.models import ScoreBand
from app.repositories import (
    ActivityRepository,
    AlertRepository,
    AssessmentRepository,
    ExpenseRepository,
    ForecastRepository,
    InventoryRepository,
    ModelRunRepository,
    SalesRepository,
)
from app.services.scoring.metrics import MetricsService
from app.utils.dates import today


class KpiService:
    def __init__(self) -> None:
        self.sales = SalesRepository()
        self.expenses = ExpenseRepository()
        self.inventory = InventoryRepository()
        self.alerts = AlertRepository()
        self.assessments = AssessmentRepository()
        self.forecasts = ForecastRepository()
        self.runs = ModelRunRepository()
        self.activity = ActivityRepository()
        self.metrics_service = MetricsService()

    def snapshot(self, business, window_days: int = 90) -> dict[str, Any]:
        metrics = self.metrics_service.compute(business, window_days)
        assessment = self.assessments.latest(business.id)
        forecast = self.forecasts.latest(business.id)
        alert_counts = self.alerts.counts_by_severity(business.id)
        inventory = self.inventory.latest_positions(business.id)

        forecast_run = self.runs.active_for(business.id, "revenue_forecast")
        accuracy = None
        if forecast_run and forecast_run.metrics:
            accuracy = forecast_run.metrics.get("forecast_accuracy")

        inventory_health = (
            100.0
            if not inventory
            else round(100 * (1 - sum(1 for i in inventory if i["below_reorder"]) / len(inventory)), 1)
        )

        cards = [
            {
                "key": "revenue",
                "label": "Revenue",
                "value": metrics.revenue,
                "format": "money",
                "change": metrics.revenue_growth_pct,
                "sublabel": f"Last {window_days} days",
                "icon": "banknote",
                "tone": "primary",
                "hint": "Total money taken across all product and service lines in the window.",
            },
            {
                "key": "gross_profit",
                "label": "Gross profit",
                "value": metrics.gross_profit,
                "format": "money",
                "change": round(metrics.gross_margin * 100, 1),
                "change_is_absolute": True,
                "change_suffix": "% margin",
                "sublabel": "Revenue less cost of goods",
                "icon": "coins",
                "tone": "success",
                "hint": "What is left after paying for the stock you sold.",
            },
            {
                "key": "expenses",
                "label": "Operating expenses",
                "value": metrics.operating_expenses,
                "format": "money",
                "change": round(metrics.expense_ratio * 100, 1),
                "change_is_absolute": True,
                "change_suffix": "% of revenue",
                "invert": True,
                "sublabel": "Rent, wages, transport, utilities",
                "icon": "receipt",
                "tone": "warning",
                "hint": "Running costs recorded or estimated from your declared monthly cost.",
            },
            {
                "key": "net_profit",
                "label": "Net profit",
                "value": metrics.net_profit,
                "format": "money",
                "change": round(metrics.net_margin * 100, 1),
                "change_is_absolute": True,
                "change_suffix": "% margin",
                "sublabel": "After all operating costs",
                "icon": "trending-up",
                "tone": "success" if metrics.net_profit >= 0 else "danger",
                "hint": "Gross profit less operating expenses.",
            },
            {
                "key": "health",
                "label": "Business health",
                "value": assessment.health_score if assessment else None,
                "format": "score",
                "sublabel": (
                    ScoreBand.from_score(assessment.health_score).label if assessment else "Not yet scored"
                ),
                "icon": "gauge",
                "tone": "primary",
                "hint": "Weighted composite of six scored dimensions.",
            },
            {
                "key": "viability",
                "label": "Viability score",
                "value": assessment.viability_score if assessment else None,
                "format": "score",
                "sublabel": (
                    f"{assessment.survival_probability_12m * 100:.0f}% modelled survival"
                    if assessment and assessment.survival_probability_12m
                    else "Forward-looking outlook"
                ),
                "icon": "shield-check",
                "tone": "primary",
                "hint": "Health blended with the trained survival classifier.",
            },
            {
                "key": "accuracy",
                "label": "Forecast accuracy",
                "value": accuracy,
                "format": "percent",
                "sublabel": (
                    f"{forecast_run.algorithm.replace('_', ' ').title()} kernel"
                    if forecast_run
                    else "No model trained yet"
                ),
                "icon": "target",
                "tone": "info",
                "hint": "100 − cross-validated MAPE on held-out periods.",
            },
            {
                "key": "confidence",
                "label": "Forecast confidence",
                "value": (
                    round(forecast.confidence_level * 100, 0) if forecast else None
                ),
                "format": "percent",
                "sublabel": (
                    f"±K{(forecast.summary or {}).get('upper_total', 0) - (forecast.summary or {}).get('predicted_total', 0):,.0f} band"
                    if forecast and forecast.summary
                    else "Run a forecast to see the interval"
                ),
                "icon": "activity",
                "tone": "info",
                "hint": "Width of the prediction interval on the latest forecast.",
            },
            {
                "key": "inventory",
                "label": "Inventory health",
                "value": inventory_health,
                "format": "percent",
                "sublabel": (
                    f"K{metrics.inventory_value:,.0f} on hand across {len(inventory)} lines"
                    if inventory
                    else "No stock tracked"
                ),
                "icon": "package",
                "tone": "success" if inventory_health >= 85 else "warning",
                "hint": "Share of tracked lines above their reorder point.",
            },
            {
                "key": "cash",
                "label": "Cash runway",
                "value": min(metrics.cash_runway_months, 24),
                "format": "months",
                "sublabel": (
                    "Reserves exhausted"
                    if metrics.cash_out
                    else f"K{metrics.cash_balance:,.0f} estimated balance"
                    if metrics.monthly_burn > 0
                    else "Cash-generative"
                ),
                "icon": "wallet",
                "tone": (
                    "danger" if metrics.cash_runway_months < 2
                    else "warning" if metrics.cash_runway_months < 6
                    else "success"
                ),
                "hint": "Estimated cash balance divided by the monthly shortfall.",
            },
            {
                "key": "demand_trend",
                "label": "Demand trend",
                "value": metrics.momentum_pct,
                "format": "signed_percent",
                "sublabel": "Recent half vs earlier half",
                "icon": "line-chart",
                "tone": "success" if metrics.momentum_pct >= 0 else "danger",
                "hint": "Momentum indicator — reacts faster than period-on-period growth.",
            },
            {
                "key": "customers",
                "label": "Customers served",
                "value": metrics.customers,
                "format": "number",
                "sublabel": f"K{metrics.average_basket:,.0f} average basket",
                "icon": "users",
                "tone": "info",
                "hint": "Total customer count recorded in the window.",
            },
        ]

        return {
            "metrics": metrics,
            "cards": cards,
            "assessment": assessment,
            "forecast": forecast,
            "alerts": {
                "counts": alert_counts,
                "total": sum(alert_counts.values()),
                "top": self.alerts.open_alerts(business.id, limit=5),
            },
            "inventory": inventory,
            "activity": self.activity.feed(business.id, 8),
            "monthly": metrics.series.get("monthly", []),
            "daily": metrics.series.get("daily", []),
            "categories": self.sales.category_breakdown(
                business.id, metrics.period_start, metrics.period_end
            ),
            "expense_breakdown": self.expenses.by_category(
                business.id, metrics.period_start, metrics.period_end
            ),
            "weekday_profile": self.sales.weekday_profile(business.id),
            "window_days": window_days,
        }

    def live_counters(self, business) -> dict[str, Any]:
        """Lightweight payload polled by the dashboard for near-real-time tiles."""
        end = today()
        start = end - timedelta(days=6)
        week = self.sales.totals(business.id, start, end)
        prior = self.sales.totals(business.id, start - timedelta(days=7), start - timedelta(days=1))
        alert_counts = self.alerts.counts_by_severity(business.id)
        return {
            "week_revenue": round(week["revenue"], 2),
            "week_change_pct": (
                round((week["revenue"] - prior["revenue"]) / prior["revenue"] * 100, 2)
                if prior["revenue"]
                else 0.0
            ),
            "week_transactions": week["records"],
            "week_customers": week["customers"],
            "open_alerts": sum(alert_counts.values()),
            "critical_alerts": alert_counts.get("critical", 0),
            "as_of": end.isoformat(),
        }
