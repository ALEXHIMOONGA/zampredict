"""Forecasting workbench."""

from __future__ import annotations

from datetime import timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import Forecast
from app.repositories import (
    ForecastRepository,
    ModelRunRepository,
    ProductCategoryRepository,
    SalesRepository,
)
from app.security import clamp_float, clamp_int, scoped_or_404
from app.services.charts import builder
from app.services.forecasting import ForecastEngine, SeasonalityCatalogue, kernel_availability
from app.services.ml import AnomalyDetector, DemandModel
from app.utils.dates import today
from app.services.billing import current_entitlements, require_feature
from app.utils.errors import ZamPredictError

forecasting_bp = Blueprint("forecasting", __name__)

HORIZON_CHOICES = [30, 60, 90, 120, 180, 365]
CONFIDENCE_CHOICES = [0.80, 0.90, 0.95]


@forecasting_bp.before_request
@login_required
def _require_business():
    if not current_user.businesses:
        return redirect(url_for("auth.onboarding"))
    return None


@forecasting_bp.route("/")
def index():
    business = g.active_business
    forecasts = ForecastRepository()
    runs = ModelRunRepository()
    latest = forecasts.latest(business.id, request.args.get("target", "revenue"))

    catalogue = SeasonalityCatalogue.for_business(business)
    # Free accounts see 30 days. Clamping rather than refusing keeps a shorter
    # forecast useful instead of turning the page into a paywall.
    entitlements = current_entitlements()
    horizon = entitlements.clamp_horizon(
        clamp_int(request.args.get("horizon", 90), 7, 365, 90)
    )
    upcoming = catalogue.summary(today(), today() + timedelta(days=horizon), top=10)

    charts = {}
    if latest:
        charts["forecast"] = builder.forecast_chart(
            latest.points,
            target=latest.target,
            history_days=270,
            future_days=entitlements.max_forecast_horizon,
            show_interval=entitlements.can("confidence_band"),
        )
        charts["factors"] = builder.seasonal_factor_impact(
            (latest.seasonality or {}).get("factors", [])
        )
    else:
        charts["factors"] = builder.seasonal_factor_impact(upcoming)

    demand_run = runs.active_for(business.id, "demand_forecast")
    if demand_run and demand_run.feature_importance:
        charts["importance"] = builder.feature_importance(
            [{**i, "label": _label(i["feature"])} for i in demand_run.feature_importance]
        )

    monthly_rollup = ForecastEngine().aggregate(latest, "monthly") if latest else []

    return render_template(
        "forecasting/index.html",
        forecast=latest,
        charts=charts,
        history=forecasts.recent(business.id, 10),
        runs=runs.history(business.id, 12),
        demand_run=demand_run,
        upcoming=upcoming,
        monthly_rollup=monthly_rollup,
        horizon=horizon,
        horizon_choices=[h for h in HORIZON_CHOICES
                         if h <= entitlements.max_forecast_horizon] or [30],
        confidence_choices=CONFIDENCE_CHOICES,
        categories=ProductCategoryRepository().for_business(business.id),
        kernels=kernel_availability(),
        record_count=SalesRepository().count(business_id=business.id),
        needs_retraining=runs.needs_retraining(business.id, "demand_forecast", 7),
    )


@forecasting_bp.route("/run", methods=["POST"])
def run():
    business = g.active_business
    horizon = clamp_int(request.form.get("horizon", 90), 7, 365, 90)
    confidence = clamp_float(request.form.get("confidence", 0.90), 0.5, 0.99, 0.90)
    target = request.form.get("target", "revenue")
    category_id = request.form.get("category_id")
    category_id = int(category_id) if category_id and category_id.isdigit() and category_id != "0" else None

    try:
        forecast = ForecastEngine().generate(
            business,
            target=target,
            horizon_days=horizon,
            confidence=confidence,
            category_id=category_id,
            requested_by=current_user,
        )
        accuracy = (forecast.summary or {}).get("accuracy", 0)
        flash(
            f"Forecast generated with the {forecast.kernel} kernel at {accuracy:.0f}% validated accuracy.",
            "success",
        )
        return redirect(url_for("forecasting.detail", forecast_id=forecast.id))
    except ZamPredictError as exc:
        flash(exc.message, "warning")
    return redirect(url_for("forecasting.index"))


@forecasting_bp.route("/train", methods=["POST"])
@require_feature("ml_models")
def train():
    business = g.active_business
    which = request.form.get("model", "demand")
    try:
        if which == "anomaly":
            events = AnomalyDetector().scan(business, triggered_by=current_user)
            flash(f"Anomaly scan complete — {len(events)} unusual trading day(s) identified.", "success")
        else:
            run = DemandModel().train(business, triggered_by=current_user)
            metric = run.headline_metric
            detail = f" ({metric[0].upper()} {metric[1]:.3f})" if metric else ""
            flash(f"Demand model v{run.version} trained{detail}.", "success")
    except ZamPredictError as exc:
        flash(exc.message, "warning")
    return redirect(url_for("forecasting.index"))


@forecasting_bp.route("/<int:forecast_id>")
def detail(forecast_id: int):
    forecast = scoped_or_404(Forecast, forecast_id)
    engine = ForecastEngine()
    entitlements = current_entitlements()
    charts = {
        "forecast": builder.forecast_chart(
            forecast.points,
            target=forecast.target,
            future_days=entitlements.max_forecast_horizon,
            show_interval=entitlements.can("confidence_band"),
        ),
        "factors": builder.seasonal_factor_impact((forecast.seasonality or {}).get("factors", [])),
    }
    return render_template(
        "forecasting/detail.html",
        forecast=forecast,
        charts=charts,
        monthly=engine.aggregate(forecast, "monthly"),
        weekly=engine.aggregate(forecast, "weekly"),
        run=forecast.model_run,
    )


@forecasting_bp.route("/anomalies")
@require_feature("ml_models")
def anomalies():
    business = g.active_business
    detector = AnomalyDetector()
    events = detector.recent(business, 60)
    daily = SalesRepository().daily_series(business.id)
    series = [
        {"date": row["date"].date().isoformat(), "revenue": float(row["revenue"])}
        for row in daily.to_dict(orient="records")
    ]
    return render_template(
        "forecasting/anomalies.html",
        events=events,
        summary=detector.summary(business),
        chart=builder.anomaly_scatter(series, events),
    )


@forecasting_bp.route("/models")
@require_feature("ml_models")
def models():
    business = g.active_business
    runs = ModelRunRepository()
    return render_template(
        "forecasting/models.html",
        runs=runs.history(business.id, 40),
        active={
            purpose: runs.active_for(business.id, purpose)
            for purpose in ("demand_forecast", "revenue_forecast", "viability", "anomaly")
        },
        kernels=kernel_availability(),
    )


def _label(feature: str) -> str:
    from app.services.ml.demand_model import _humanise_feature

    return _humanise_feature(feature)
