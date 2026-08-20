"""Analytics: performance, composition, seasonality and benchmarking."""

from __future__ import annotations

from flask import Blueprint, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.repositories import ExpenseRepository, SalesRepository
from app.security import clamp_int
from app.services.analytics import ComparativeAnalytics, KpiService
from app.services.billing import require_feature
from app.services.charts import builder
from app.services.forecasting import SeasonalityCatalogue
from app.services.scoring import MetricsService
from app.utils.dates import today

analytics_bp = Blueprint("analytics", __name__)

WINDOW_CHOICES = [30, 90, 180, 365]


@analytics_bp.before_request
@login_required
def _require_business():
    if not current_user.businesses:
        return redirect(url_for("auth.onboarding"))
    return None


@analytics_bp.route("/")
def index():
    business = g.active_business
    window = clamp_int(request.args.get("window", 180), 7, 730, 180)
    metrics = MetricsService().compute(business, window)
    sales = SalesRepository()
    expenses = ExpenseRepository()

    categories = sales.category_breakdown(business.id, metrics.period_start, metrics.period_end, 20)
    charts = {
        "trend": builder.revenue_trend(metrics.series.get("daily", [])),
        "monthly": builder.monthly_performance(metrics.series.get("monthly", [])),
        "categories": builder.category_bar(categories),
        "treemap": builder.category_treemap(categories),
        "expenses": builder.expense_donut(
            expenses.by_category(business.id, metrics.period_start, metrics.period_end)
        ),
        "weekday": builder.weekday_profile(sales.weekday_profile(business.id)),
        "heatmap": builder.seasonality_heatmap(metrics.series.get("daily", [])),
        "cash_flow": builder.cash_flow_waterfall(metrics.series.get("monthly", [])),
    }

    return render_template(
        "analytics/index.html",
        metrics=metrics,
        charts=charts,
        categories=categories,
        comparison=ComparativeAnalytics().period_over_period(business, min(window, 90)),
        window=window,
        window_choices=WINDOW_CHOICES,
    )


@analytics_bp.route("/benchmark")
@require_feature("benchmarking")
def benchmark():
    business = g.active_business
    window = clamp_int(request.args.get("window", 180), 30, 730, 180)
    comparative = ComparativeAnalytics()
    position = comparative.peer_position(business, window)
    return render_template(
        "analytics/benchmark.html",
        position=position,
        window=window,
        window_choices=WINDOW_CHOICES,
        charts={
            "peers": builder.peer_comparison(position),
            "radar": builder.dimension_radar(comparative.dimension_radar(business)),
            "sectors": builder.distribution_bar(
                comparative.sector_performance(window), "sector", "revenue"
            ),
            "regions": builder.distribution_bar(
                comparative.regional_performance(window), "region", "revenue"
            ),
        },
        sectors=comparative.sector_performance(window),
        regions=comparative.regional_performance(window),
    )


@analytics_bp.route("/seasonality")
@require_feature("seasonality")
def seasonality():
    business = g.active_business
    catalogue = SeasonalityCatalogue.for_business(business)
    horizon_days = clamp_int(request.args.get("horizon", 365), 30, 730, 365)
    start = today()
    end = start.replace(year=start.year + 1) if horizon_days >= 365 else start

    windows = catalogue.windows(start, end)
    summary = catalogue.summary(start, end, top=30)
    metrics = MetricsService().compute(business, 365)

    return render_template(
        "analytics/seasonality.html",
        factors=catalogue.factors,
        windows=windows,
        summary=summary,
        charts={
            "impact": builder.seasonal_factor_impact(summary),
            "heatmap": builder.seasonality_heatmap(metrics.series.get("daily", [])),
            "weekday": builder.weekday_profile(SalesRepository().weekday_profile(business.id)),
        },
        horizon_days=horizon_days,
    )
