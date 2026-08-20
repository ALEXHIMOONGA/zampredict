"""API v1 endpoints."""

from __future__ import annotations

from flask import current_app, g, request
from flask_login import current_user

from app.api.v1 import api_v1_bp, fail, ok
from app.models import Alert, Forecast, ViabilityAssessment
from app.repositories import (
    AlertRepository,
    AssessmentRepository,
    ForecastRepository,
    ModelRunRepository,
    ProductCategoryRepository,
    ReferenceRepository,
    SalesRepository,
    ScenarioRepository,
)
from app.security import clamp_float, clamp_int, owned_business_or_404, scoped_or_404
from app.services.alerts import AlertEngine
from app.services.analytics import ComparativeAnalytics, KpiService
from app.services.charts import builder
from app.services.forecasting import ForecastEngine, SeasonalityCatalogue, kernel_availability
from app.services.ml import AnomalyDetector, DemandModel, ViabilityModel
from app.services.scoring import MetricsService, ViabilityService
from app.services.simulation import LEVERS, ScenarioSimulator
from app.utils.dates import today
from app.utils.errors import ZamPredictError
from app.utils.pagination import PageRequest


def _business():
    """Resolve the target business from ?business_id= or the active session one."""
    raw = request.args.get("business_id") or (request.get_json(silent=True) or {}).get("business_id")
    if raw:
        return owned_business_or_404(int(raw))
    business = getattr(g, "active_business", None)
    if business is None:
        raise ZamPredictError("No active business selected.", code="no_business")
    return business


# ---------------------------------------------------------------------------
# Meta
# ---------------------------------------------------------------------------


@api_v1_bp.route("/meta")
def meta():
    return ok(
        {
            "name": current_app.config["APP_NAME"],
            "version": current_app.config["APP_VERSION"],
            "currency": current_app.config["DEFAULT_CURRENCY"],
            "kernels": kernel_availability(),
            "endpoints": sorted(
                str(rule) for rule in current_app.url_map.iter_rules() if str(rule).startswith("/api/v1")
            ),
        }
    )


@api_v1_bp.route("/health")
def health():
    from sqlalchemy import text

    from app.extensions import db

    try:
        db.session.execute(text("select 1"))
        return ok({"status": "ok"})
    except Exception as exc:  # pragma: no cover
        return fail("database_unavailable", str(exc), 503)


@api_v1_bp.route("/reference")
def reference():
    return ok(ReferenceRepository().as_dicts())


# ---------------------------------------------------------------------------
# Businesses & KPIs
# ---------------------------------------------------------------------------


@api_v1_bp.route("/businesses")
def businesses():
    return ok([b.to_dict() for b in current_user.businesses])


@api_v1_bp.route("/kpis")
def kpis():
    business = _business()
    window = clamp_int(request.args.get("window", 90), 7, 730, 90)
    snapshot = KpiService().snapshot(business, window)
    return ok(
        {
            "business": business.to_dict(),
            "window_days": window,
            "cards": snapshot["cards"],
            "metrics": snapshot["metrics"].to_dict(),
            "alerts": {
                "counts": snapshot["alerts"]["counts"],
                "total": snapshot["alerts"]["total"],
            },
        }
    )


@api_v1_bp.route("/kpis/live")
def kpis_live():
    return ok(KpiService().live_counters(_business()))


@api_v1_bp.route("/metrics")
def metrics():
    business = _business()
    window = clamp_int(request.args.get("window", 180), 7, 730, 180)
    return ok(MetricsService().compute(business, window).to_dict())


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@api_v1_bp.route("/records")
def records():
    business = _business()
    repo = SalesRepository()
    page_request = PageRequest.from_request(
        default_sort="transaction_date",
        allowed_sorts=("transaction_date", "revenue", "quantity", "customer_count"),
        default_per_page=current_app.config["PAGE_SIZE_DEFAULT"],
        max_per_page=current_app.config["PAGE_SIZE_MAX"],
    )
    stmt = repo.search_select(
        business.id,
        search=page_request.search,
        sort=page_request.sort,
        direction=page_request.direction,
    )
    page = repo.paginate(stmt, page_request)
    return ok(
        [r.to_dict() for r in page.items],
        meta={
            "page": page.page,
            "per_page": page.per_page,
            "total": page.total,
            "pages": page.pages,
        },
    )


@api_v1_bp.route("/records/series")
def record_series():
    business = _business()
    frame = SalesRepository().daily_series(business.id)
    return ok(
        [
            {
                "date": row["date"].date().isoformat(),
                "revenue": round(float(row["revenue"]), 2),
                "quantity": round(float(row["quantity"]), 2),
                "cost_of_goods": round(float(row["cost_of_goods"]), 2),
                "customers": int(row["customers"]),
            }
            for row in frame.to_dict(orient="records")
        ]
    )


@api_v1_bp.route("/categories")
def categories():
    business = _business()
    return ok([c.to_dict() for c in ProductCategoryRepository().for_business(business.id)])


# ---------------------------------------------------------------------------
# Forecasting
# ---------------------------------------------------------------------------


@api_v1_bp.route("/forecasts")
def forecasts():
    business = _business()
    return ok([f.to_dict() for f in ForecastRepository().recent(business.id, 20)])


@api_v1_bp.route("/forecasts/latest")
def latest_forecast():
    business = _business()
    forecast = ForecastRepository().latest(business.id, request.args.get("target", "revenue"))
    if forecast is None:
        return fail("not_found", "No forecast has been generated yet.", 404)
    return ok(_serialise_forecast(forecast))


@api_v1_bp.route("/forecasts", methods=["POST"])
def create_forecast():
    business = _business()
    payload = request.get_json(silent=True) or {}
    try:
        forecast = ForecastEngine().generate(
            business,
            target=payload.get("target", "revenue"),
            horizon_days=clamp_int(payload.get("horizon_days", 90), 7, 365, 90),
            confidence=clamp_float(payload.get("confidence", 0.9), 0.5, 0.99, 0.9),
            requested_by=current_user,
        )
    except ZamPredictError as exc:
        return fail(exc.code, exc.message, exc.status_code, exc.details)
    return ok(_serialise_forecast(forecast), status=201)


@api_v1_bp.route("/forecasts/<int:forecast_id>")
def forecast_detail(forecast_id: int):
    forecast = scoped_or_404(Forecast, forecast_id)
    return ok(_serialise_forecast(forecast))


@api_v1_bp.route("/forecasts/<int:forecast_id>/chart")
def forecast_chart(forecast_id: int):
    forecast = scoped_or_404(Forecast, forecast_id)
    return ok(builder.forecast_chart(forecast.points, target=forecast.target))


def _serialise_forecast(forecast: Forecast) -> dict:
    return {
        **forecast.to_dict(),
        "narrative": forecast.narrative,
        "drivers": forecast.drivers,
        "seasonality": forecast.seasonality,
        "points": [p.to_dict() for p in forecast.points],
    }


@api_v1_bp.route("/seasonality")
def seasonality():
    business = _business()
    catalogue = SeasonalityCatalogue.for_business(business)
    horizon = clamp_int(request.args.get("horizon", 365), 30, 730, 365)
    from datetime import timedelta

    start = today()
    return ok(
        {
            "factors": catalogue.summary(start, start + timedelta(days=horizon), top=40),
            "windows": [w.to_dict() for w in catalogue.windows(start, start + timedelta(days=horizon))],
        }
    )


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


@api_v1_bp.route("/models")
def models():
    business = _business()
    return ok([r.to_dict() for r in ModelRunRepository().history(business.id, 40)])


@api_v1_bp.route("/models/train", methods=["POST"])
def train_model():
    business = _business()
    payload = request.get_json(silent=True) or {}
    which = payload.get("model", "demand")
    try:
        if which == "demand":
            run = DemandModel().train(business, triggered_by=current_user)
        elif which == "viability":
            run = ViabilityModel().train(business, triggered_by=current_user)
        elif which == "anomaly":
            events = AnomalyDetector().scan(business, triggered_by=current_user)
            return ok({"anomalies": len(events)}, status=201)
        else:
            return fail("bad_request", f"Unknown model '{which}'.", 400)
    except ZamPredictError as exc:
        return fail(exc.code, exc.message, exc.status_code, exc.details)
    return ok(run.to_dict(), status=201)


@api_v1_bp.route("/models/demand/predict")
def demand_prediction():
    business = _business()
    horizon = clamp_int(request.args.get("horizon", 30), 1, 365, 30)
    try:
        return ok(DemandModel().predict(business, horizon))
    except ZamPredictError as exc:
        return fail(exc.code, exc.message, exc.status_code)


@api_v1_bp.route("/anomalies")
def anomalies():
    business = _business()
    detector = AnomalyDetector()
    return ok(
        {
            "summary": detector.summary(business),
            "events": [e.to_dict() for e in detector.recent(business, 100)],
        }
    )


# ---------------------------------------------------------------------------
# Viability
# ---------------------------------------------------------------------------


@api_v1_bp.route("/viability")
def viability():
    business = _business()
    assessment = AssessmentRepository().latest(business.id)
    if assessment is None:
        return fail("not_found", "No assessment yet. Run one first.", 404)
    return ok(_serialise_assessment(assessment))


@api_v1_bp.route("/viability", methods=["POST"])
def create_assessment():
    business = _business()
    payload = request.get_json(silent=True) or {}
    try:
        assessment = ViabilityService().assess(
            business,
            window_days=clamp_int(payload.get("window_days", 180), 30, 730, 180),
            requested_by=current_user,
        )
    except ZamPredictError as exc:
        return fail(exc.code, exc.message, exc.status_code, exc.details)
    return ok(_serialise_assessment(assessment), status=201)


@api_v1_bp.route("/viability/trend")
def viability_trend():
    return ok(ViabilityService().trend(_business(), 24))


@api_v1_bp.route("/viability/<int:assessment_id>")
def assessment_detail(assessment_id: int):
    assessment = scoped_or_404(ViabilityAssessment, assessment_id)
    return ok(_serialise_assessment(assessment))


def _serialise_assessment(assessment: ViabilityAssessment) -> dict:
    return {
        **assessment.to_dict(),
        "recommendations": assessment.recommendations,
        "components": [c.to_dict() for c in assessment.components],
    }


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------


@api_v1_bp.route("/alerts")
def alerts():
    business = _business()
    repo = AlertRepository()
    page_request = PageRequest.from_request(default_per_page=25)
    stmt = repo.search_select(
        business.id,
        status=request.args.get("status"),
        severity=request.args.get("severity"),
        category=request.args.get("category"),
        search=page_request.search,
    )
    page = repo.paginate(stmt, page_request)
    return ok(
        [a.to_dict() for a in page.items],
        meta={"page": page.page, "total": page.total, "pages": page.pages,
              "summary": AlertEngine().summary(business)},
    )


@api_v1_bp.route("/alerts/evaluate", methods=["POST"])
def evaluate_alerts():
    business = _business()
    try:
        created = AlertEngine().evaluate(business, actor=current_user)
    except ZamPredictError as exc:
        return fail(exc.code, exc.message, exc.status_code)
    return ok({"created": len(created), "alerts": [a.to_dict() for a in created]}, status=201)


@api_v1_bp.route("/alerts/<int:alert_id>/<action>", methods=["POST"])
def update_alert(alert_id: int, action: str):
    alert = scoped_or_404(Alert, alert_id)
    engine = AlertEngine()
    handlers = {"acknowledge": engine.acknowledge, "resolve": engine.resolve, "dismiss": engine.dismiss}
    handler = handlers.get(action)
    if handler is None:
        return fail("bad_request", f"Unknown action '{action}'.", 400)
    return ok(handler(alert, current_user).to_dict())


# ---------------------------------------------------------------------------
# Scenarios & analytics
# ---------------------------------------------------------------------------


@api_v1_bp.route("/scenarios/levers")
def scenario_levers():
    return ok(LEVERS)


@api_v1_bp.route("/scenarios/simulate", methods=["POST"])
def simulate_scenario():
    business = _business()
    payload = request.get_json(silent=True) or {}
    try:
        result = ScenarioSimulator().run(
            business,
            payload.get("assumptions", {}),
            horizon_days=clamp_int(payload.get("horizon_days", 90), 30, 365, 90),
        )
    except ZamPredictError as exc:
        return fail(exc.code, exc.message, exc.status_code)
    return ok(result.to_dict())


@api_v1_bp.route("/scenarios")
def scenarios():
    business = _business()
    return ok([s.to_dict() for s in ScenarioRepository().recent(business.id, 25)])


@api_v1_bp.route("/analytics/comparison")
def comparison():
    business = _business()
    window = clamp_int(request.args.get("window", 90), 7, 730, 90)
    return ok(ComparativeAnalytics().period_over_period(business, window))


@api_v1_bp.route("/analytics/benchmark")
def benchmark():
    business = _business()
    window = clamp_int(request.args.get("window", 180), 30, 730, 180)
    comparative = ComparativeAnalytics()
    return ok(
        {
            "peers": comparative.peer_position(business, window),
            "radar": comparative.dimension_radar(business),
            "sectors": comparative.sector_performance(window),
            "regions": comparative.regional_performance(window),
        }
    )


@api_v1_bp.route("/charts/<name>")
def charts(name: str):
    """Return a ready-to-render Plotly figure dictionary."""
    business = _business()
    window = clamp_int(request.args.get("window", 180), 7, 730, 180)
    snapshot = KpiService().snapshot(business, window)
    registry = {
        "revenue_trend": lambda: builder.revenue_trend(snapshot["daily"]),
        "monthly": lambda: builder.monthly_performance(snapshot["monthly"]),
        "categories": lambda: builder.category_treemap(snapshot["categories"]),
        "category_bar": lambda: builder.category_bar(snapshot["categories"]),
        "expenses": lambda: builder.expense_donut(snapshot["expense_breakdown"]),
        "weekday": lambda: builder.weekday_profile(snapshot["weekday_profile"]),
        "heatmap": lambda: builder.seasonality_heatmap(snapshot["daily"]),
        "cash_flow": lambda: builder.cash_flow_waterfall(snapshot["monthly"]),
        "health_gauge": lambda: builder.health_gauge(
            snapshot["assessment"].health_score if snapshot["assessment"] else 0
        ),
        "radar": lambda: builder.dimension_radar(ComparativeAnalytics().dimension_radar(business)),
        "score_trend": lambda: builder.score_trend(ViabilityService().trend(business, 18)),
    }
    factory = registry.get(name)
    if factory is None:
        return fail("not_found", f"Unknown chart '{name}'.", 404,
                    details={"available": sorted(registry)})
    return ok(factory())
