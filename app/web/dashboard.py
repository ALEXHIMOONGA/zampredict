"""Dashboard: the operational overview surface."""

from __future__ import annotations

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.security import clamp_int
from app.services.analytics import ComparativeAnalytics, KpiService
from app.services.business_service import BusinessService
from app.services.billing import current_entitlements
from app.services.charts import builder
from app.services.scoring import ViabilityService
from app.utils.errors import NotFoundError

dashboard_bp = Blueprint("dashboard", __name__)

WINDOW_CHOICES = [30, 90, 180, 365]


@dashboard_bp.before_request
@login_required
def _require_business():
    if not current_user.businesses and request.endpoint != "dashboard.switch_business":
        return redirect(url_for("auth.onboarding"))
    return None


@dashboard_bp.route("/")
def overview():
    business = g.active_business
    if business is None:
        return redirect(url_for("auth.onboarding"))

    entitlements = current_entitlements()

    # Free accounts analyse a recent window. Their records are all still
    # stored — this caps what is looked at, not what is kept.
    window = entitlements.clamp_window(
        clamp_int(request.args.get("window", 90), 7, 730, 90)
    )
    snapshot = KpiService().snapshot(business, window)
    scorer = ViabilityService()
    comparative = ComparativeAnalytics()

    all_cards = snapshot["cards"]
    hidden_cards = entitlements.hidden_card_count(all_cards)
    snapshot["cards"] = entitlements.clamp_cards(all_cards)

    # The two charts every account gets: what sales are doing, and how the
    # months compare. Everything else is a paid capability.
    charts = {
        "revenue_trend": builder.revenue_trend(snapshot["daily"]),
        "monthly": builder.monthly_performance(snapshot["monthly"]),
    }
    if entitlements.can("advanced_charts"):
        charts.update(
            {
                "categories": builder.category_treemap(snapshot["categories"]),
                "expenses": builder.expense_donut(snapshot["expense_breakdown"]),
                "weekday": builder.weekday_profile(snapshot["weekday_profile"]),
                "radar": builder.dimension_radar(comparative.dimension_radar(business)),
            }
        )
    if entitlements.can("viability_scoring"):
        charts["health_gauge"] = builder.health_gauge(
            snapshot["assessment"].health_score if snapshot["assessment"] else 0
        )
        charts["score_trend"] = builder.score_trend(scorer.trend(business))

    if snapshot["forecast"]:
        charts["forecast"] = builder.forecast_chart(
            snapshot["forecast"].points,
            history_days=180,
            # A free account sees the next 30 days of a forecast that may
            # have been computed further out while they were on trial.
            future_days=entitlements.max_forecast_horizon,
            show_interval=entitlements.can("confidence_band"),
        )

    return render_template(
        "dashboard/overview.html",
        snapshot=snapshot,
        charts=charts,
        window=window,
        # Never offer a window the plan cannot actually analyse.
        window_choices=[
            choice
            for choice in WINDOW_CHOICES
            if not entitlements.window_is_capped
            or choice <= entitlements.analytics_window_days
        ]
        or [30],
        hidden_cards=hidden_cards,
        percentile=scorer.percentile_in_sector(business)
        if entitlements.can("benchmarking")
        else None,
        timeline=snapshot["activity"],
    )


@dashboard_bp.route("/live")
def live():
    """Polled by the dashboard for the live counter strip."""
    business = g.active_business
    if business is None:
        return jsonify({"error": {"code": "no_business", "message": "No active business."}}), 404
    return jsonify(KpiService().live_counters(business))


@dashboard_bp.route("/switch/<int:business_id>", methods=["POST", "GET"])
def switch_business(business_id: int):
    try:
        business = BusinessService.set_active(current_user, business_id)
        flash(f"Now viewing {business.display_name}.", "info")
    except NotFoundError as exc:
        flash(exc.message, "danger")
    return redirect(request.referrer or url_for("dashboard.overview"))
