"""Domain tests: seasonality, ingestion, scoring, forecasting, simulation, security."""

from __future__ import annotations

import io
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from werkzeug.datastructures import FileStorage

# ---------------------------------------------------------------------------
# Seasonality catalogue
# ---------------------------------------------------------------------------


def test_seasonal_factor_window_and_intensity(app):
    from app.models import SeasonalFactor

    factor = SeasonalFactor(
        name="Test Ceremony", factor_type="ceremony", start_month=4, start_day=10,
        end_month=4, end_day=20, region_code="western", impact_multiplier=2.0,
        confidence=0.9, lead_days=5, lag_days=3,
    )
    start, end = factor.window_for_year(2026)
    assert start == date(2026, 4, 10) and end == date(2026, 4, 20)

    assert factor.intensity(date(2026, 4, 15)) == 1.0        # inside the window
    assert factor.intensity(date(2026, 4, 7)) == pytest.approx(0.5, abs=0.2)  # ramping up
    assert factor.intensity(date(2026, 1, 1)) == 0.0         # far outside
    assert factor.applies_to(date(2026, 4, 12)) is True


def test_leap_day_is_clamped(app):
    from app.models import SeasonalFactor

    factor = SeasonalFactor(
        name="Month end", factor_type="economic", start_month=2, start_day=30,
        end_month=2, end_day=31, region_code="national", impact_multiplier=1.2,
    )
    start, end = factor.window_for_year(2025)  # not a leap year
    assert start == date(2025, 2, 28) and end == date(2025, 2, 28)


def test_catalogue_builds_regressors_and_uplift(app, business):
    from app.services.forecasting import SeasonalityCatalogue

    catalogue = SeasonalityCatalogue.for_business(business)
    assert catalogue.factors, "Lusaka retail should match at least the national factors"

    index = pd.date_range("2026-01-01", periods=365, freq="D")
    frame = catalogue.regressor_frame(index)
    assert len(frame) == 365
    assert frame.to_numpy().max() <= 1.0 and frame.to_numpy().min() >= 0.0

    uplift = catalogue.uplift_series(index)
    december = uplift[uplift.index.month == 12].mean()
    february = uplift[uplift.index.month == 2].mean()
    assert december > february, "The festive season must lift demand above February"


def test_regional_factor_only_applies_to_its_region(app, db):
    from app.repositories import SeasonalFactorRepository

    repo = SeasonalFactorRepository()
    western = {f.name for f in repo.active_for("western", "retail")}
    eastern = {f.name for f in repo.active_for("eastern", "retail")}
    assert "Kuomboka Ceremony" in western
    assert "Kuomboka Ceremony" not in eastern
    assert "Ncwala Ceremony" in eastern


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------


def _csv(text: str, name: str = "upload.csv") -> FileStorage:
    return FileStorage(stream=io.BytesIO(text.encode()), filename=name, content_type="text/csv")


def test_header_inference_tolerates_naming_drift(app):
    from app.services.ingestion import infer_mapping

    result = infer_mapping(["Sale Date", "Item", "Qty", "Total Revenue (ZMW)", "COGS"], "sales")
    assert result.is_valid
    assert result.mapping["transaction_date"] == "Sale Date"
    assert result.mapping["revenue"] == "Total Revenue (ZMW)"
    assert result.mapping["cost_of_goods"] == "COGS"


def test_missing_required_column_is_rejected(app, db, business, owner):
    from app.services.ingestion import DataImporter
    from app.utils.errors import IngestionError

    with pytest.raises(IngestionError, match="Required column"):
        DataImporter().ingest_upload(
            business, _csv("product,revenue\nSugar,100\n"), uploaded_by=owner
        )


def test_import_derives_missing_fields_and_flags_bad_rows(app, db, business, owner):
    from app.services.ingestion import DataImporter

    csv = (
        "Date,Product,Qty,Unit Price,Revenue,Customers\n"
        "2026-03-01,Dry goods,10,50,,7\n"          # revenue derived
        "2026-03-02,Dry goods,,50,600,9\n"          # quantity derived
        "not-a-date,Dry goods,4,50,200,3\n"         # rejected
        "2026-03-04,Dry goods,-5,50,-250,2\n"       # rejected (negative)
        "2026-03-05,Dry goods,8,50,400,6\n"
    )
    result = DataImporter().ingest_upload(business, _csv(csv), uploaded_by=owner)
    assert result.dataset.accepted_rows == 3
    assert result.dataset.rejected_rows == 2
    assert result.dataset.repaired_rows >= 2
    assert any(i.code == "required_missing" for i in result.issues)


def test_duplicate_rows_are_detected(app, db, business, owner):
    """A row already held is skipped even when it arrives inside a new file."""
    from app.services.ingestion import DataImporter

    header = "Date,Product,Qty,Unit Price,Revenue\n"
    row = "2026-04-01,Beverages,5,100,500\n"
    importer = DataImporter()

    first = importer.ingest_upload(business, _csv(header + row, "a.csv"), uploaded_by=owner)
    assert first.dataset.accepted_rows == 1

    # Different file (so the content hash differs) carrying the same row plus a new one.
    second = importer.ingest_upload(
        business,
        _csv(header + row + "2026-04-02,Beverages,6,100,600\n", "b.csv"),
        uploaded_by=owner,
    )
    assert second.dataset.accepted_rows == 1
    assert second.dataset.duplicate_rows == 1


def test_duplicate_rows_within_one_file_are_collapsed(app, db, business, owner):
    from app.services.ingestion import DataImporter

    csv = (
        "Date,Product,Qty,Unit Price,Revenue\n"
        "2026-06-01,Beverages,4,100,400\n"
        "2026-06-01,Beverages,4,100,400\n"
        "2026-06-02,Beverages,7,100,700\n"
    )
    result = DataImporter().ingest_upload(business, _csv(csv, "dupes.csv"), uploaded_by=owner)
    assert result.dataset.accepted_rows == 2
    assert result.dataset.duplicate_rows == 1


def test_identical_file_cannot_be_imported_twice(app, db, business, owner):
    from app.services.ingestion import DataImporter
    from app.utils.errors import IngestionError

    csv = "Date,Product,Qty,Unit Price,Revenue\n2026-05-11,Beverages,3,80,240\n"
    importer = DataImporter()
    importer.ingest_upload(business, _csv(csv, "same.csv"), uploaded_by=owner)
    with pytest.raises(IngestionError, match="already imported"):
        importer.ingest_upload(business, _csv(csv, "same.csv"), uploaded_by=owner)


def test_csv_injection_is_neutralised(app):
    from app.security import csv_safe

    assert csv_safe("=cmd|'/c calc'!A1").startswith("'=")
    assert csv_safe("normal value") == "normal value"


# ---------------------------------------------------------------------------
# Metrics & scoring
# ---------------------------------------------------------------------------


def test_metrics_are_computed_from_records(app, business):
    from app.services.scoring import MetricsService

    metrics = MetricsService().compute(business, window_days=180)
    assert metrics.revenue > 0
    assert metrics.record_count > 0
    assert 0 < metrics.gross_margin < 1
    assert metrics.trading_consistency > 0.9        # the fixture trades daily
    assert metrics.history_days >= 390


def test_rubric_scale_is_monotonic(app):
    from app.services.scoring.rubric import DIMENSIONS

    for _, indicators, _ in DIMENSIONS.values():
        for indicator in indicators:
            points = sorted(indicator.scale, key=lambda p: p[0])
            scores = [p[1] for p in points]
            assert scores == sorted(scores) or scores == sorted(scores, reverse=True), (
                f"{indicator.key} scale must be monotonic"
            )
            assert all(0 <= s <= 100 for s in scores)


def test_dimension_weights_are_normalised(app):
    from app.services.scoring.rubric import DIMENSIONS

    assert sum(weight for _, _, weight in DIMENSIONS.values()) == pytest.approx(1.0, abs=1e-9)
    for _, indicators, _ in DIMENSIONS.values():
        assert sum(i.weight for i in indicators) == pytest.approx(1.0, abs=1e-6)


def test_assessment_is_explainable(app, db, business, owner):
    from app.services.scoring import ViabilityService

    assessment = ViabilityService().assess(business, window_days=180, requested_by=owner)
    assert 0 <= assessment.health_score <= 100
    assert 0 <= assessment.viability_score <= 100
    assert assessment.band in {"critical", "at_risk", "stable", "healthy", "thriving"}
    assert assessment.components, "Every assessment must carry its scored components"
    assert all(c.explanation for c in assessment.components), "Every component must explain itself"
    assert assessment.summary and len(assessment.summary) > 120
    assert assessment.recommendations


def test_cash_exhaustion_caps_the_health_score(app):
    from app.services.scoring.metrics import BusinessMetrics
    from app.services.scoring.viability_service import ViabilityService

    metrics = BusinessMetrics(
        window_days=180, period_start=date(2026, 1, 1), period_end=date(2026, 6, 29),
        cash_out=True, monthly_burn=50_000, net_margin=-0.30, data_recency_days=1,
    )
    perfect = {key: 100.0 for key in
               ("financial_stability", "growth", "operational", "market", "management", "risk")}
    score, caps = ViabilityService._composite(perfect, metrics)
    assert score <= 42.0, "An out-of-cash business must not score above the at-risk band"
    assert caps, "The cap must be explained"


def test_score_bands_map_correctly(app):
    from app.models import ScoreBand

    assert ScoreBand.from_score(12) is ScoreBand.CRITICAL
    assert ScoreBand.from_score(40) is ScoreBand.AT_RISK
    assert ScoreBand.from_score(60) is ScoreBand.STABLE
    assert ScoreBand.from_score(75) is ScoreBand.HEALTHY
    assert ScoreBand.from_score(92) is ScoreBand.THRIVING


# ---------------------------------------------------------------------------
# Evaluation metrics
# ---------------------------------------------------------------------------


def test_regression_metrics_on_a_perfect_fit(app):
    from app.services.ml.evaluation import regression_metrics

    actual = np.array([100.0, 120.0, 90.0, 140.0])
    metrics = regression_metrics(actual, actual.copy())
    assert metrics["mae"] == 0 and metrics["rmse"] == 0
    assert metrics["mape"] == pytest.approx(0, abs=1e-6)
    assert metrics["r2"] == pytest.approx(1.0)


def test_accuracy_conversion_is_bounded(app):
    from app.services.ml.evaluation import accuracy_score_from_mape

    assert accuracy_score_from_mape(0) == 100.0
    assert accuracy_score_from_mape(35) == 65.0
    assert accuracy_score_from_mape(180) == 0.0


def test_rolling_origin_cv_never_trains_on_the_future(app):
    from app.services.ml.evaluation import rolling_origin_cv

    index = pd.date_range("2025-01-01", periods=300, freq="D")
    series = pd.Series(np.linspace(100, 400, 300), index=index)
    seen: list[pd.Timestamp] = []

    def fit_predict(train, horizon):
        seen.append(train.index.max())
        return np.repeat(float(train.iloc[-1]), horizon)

    result = rolling_origin_cv(series, fit_predict, folds=3, horizon=28, min_train=90)
    assert result.folds, "Cross-validation should produce folds"
    for fold, cutoff in zip(result.folds, seen):
        assert pd.Timestamp(fold["test_start"]) > cutoff


# ---------------------------------------------------------------------------
# Forecasting
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_statistical_kernel_produces_a_valid_forecast(app, business):
    from app.services.forecasting import SeasonalityCatalogue, StatisticalKernel

    index = pd.date_range("2025-01-01", periods=400, freq="D")
    values = 1000 + np.arange(400) * 1.5 + 180 * np.sin(np.arange(400) * 2 * np.pi / 7)
    series = pd.Series(values, index=index)

    catalogue = SeasonalityCatalogue.for_business(business)
    result = StatisticalKernel().fit_predict(series, 60, catalogue, 0.9)

    assert len(result.frame) == 460
    future = result.frame.iloc[400:]
    assert (future["yhat"] >= 0).all()
    assert (future["yhat_upper"] >= future["yhat"]).all()
    assert (future["yhat_lower"] <= future["yhat"]).all()
    # Intervals must widen with the horizon.
    first_width = float(future["yhat_upper"].iloc[0] - future["yhat_lower"].iloc[0])
    last_width = float(future["yhat_upper"].iloc[-1] - future["yhat_lower"].iloc[-1])
    assert last_width > first_width
    # The upward trend must be picked up.
    assert future["yhat"].mean() > series.iloc[-60:].mean() * 0.9


@pytest.mark.slow
def test_forecast_engine_persists_a_complete_forecast(app, db, business, owner):
    from app.services.forecasting import ForecastEngine

    forecast = ForecastEngine().generate(
        business, horizon_days=45, requested_by=owner, run_cross_validation=False
    )
    assert forecast.id is not None
    assert forecast.horizon_days == 45
    future_points = [p for p in forecast.points if not p.is_history]
    assert len(future_points) == 45
    assert forecast.summary["predicted_total"] > 0
    assert forecast.narrative
    assert forecast.model_run.status == "succeeded"
    assert forecast.model_run.is_active is True


def test_forecast_requires_minimum_history(app, db, owner):
    from app.repositories import ReferenceRepository
    from app.services.business_service import BusinessService
    from app.services.forecasting import ForecastEngine
    from app.utils.errors import InsufficientDataError

    reference = ReferenceRepository()
    empty = BusinessService().create(
        owner, name="Empty Traders",
        sector_id=reference.sector_by_code("retail").id,
        region_id=reference.region_by_code("lusaka").id,
    )
    db.session.commit()
    with pytest.raises(InsufficientDataError):
        ForecastEngine().generate(empty, horizon_days=30)


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------


def test_simulator_clamps_out_of_range_levers(app):
    from app.services.simulation import LEVERS, ScenarioSimulator

    cleaned = ScenarioSimulator.sanitise(
        {"revenue_change_pct": 9999, "expense_change_pct": -9999, "price_elasticity": "nonsense"}
    )
    assert cleaned["revenue_change_pct"] == LEVERS["revenue_change_pct"]["max"]
    assert cleaned["expense_change_pct"] == LEVERS["expense_change_pct"]["min"]
    assert cleaned["price_elasticity"] == LEVERS["price_elasticity"]["default"]


def test_simulator_responds_directionally(app, business):
    from app.services.simulation import ScenarioSimulator

    simulator = ScenarioSimulator()
    baseline = simulator.run(business, simulator.default_assumptions(), horizon_days=60)

    growth = dict(simulator.default_assumptions(), revenue_change_pct=25)
    optimistic = simulator.run(business, growth, horizon_days=60)
    assert optimistic.projection["revenue"] > baseline.projection["revenue"]

    costs = dict(simulator.default_assumptions(), expense_change_pct=40)
    pessimistic = simulator.run(business, costs, horizon_days=60)
    assert pessimistic.projection["net_profit"] < baseline.projection["net_profit"]


def test_price_rise_reduces_volume_through_elasticity(app, business):
    from app.services.simulation import ScenarioSimulator

    simulator = ScenarioSimulator()
    elastic = simulator.run(
        business,
        dict(simulator.default_assumptions(), price_change_pct=20, price_elasticity=-1.5),
        horizon_days=60,
    )
    inelastic = simulator.run(
        business,
        dict(simulator.default_assumptions(), price_change_pct=20, price_elasticity=-0.1),
        horizon_days=60,
    )
    assert inelastic.projection["revenue"] > elastic.projection["revenue"]


def test_simulator_warns_when_cash_goes_negative(app, business):
    from app.services.simulation import ScenarioSimulator

    simulator = ScenarioSimulator()
    result = simulator.run(
        business,
        dict(simulator.default_assumptions(), expense_change_pct=100, revenue_change_pct=-50),
        horizon_days=120,
    )
    assert result.warnings, "A cash-negative scenario must warn"


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------


def test_alert_engine_produces_explained_alerts(app, db, business, owner):
    from app.services.alerts import AlertEngine

    engine = AlertEngine()
    engine.evaluate(business, actor=owner)
    alerts = engine.alerts.open_alerts(business.id)
    for alert in alerts:
        assert alert.title and alert.message
        assert alert.explanation, f"{alert.rule_code} must explain itself"
        assert alert.recommendation, f"{alert.rule_code} must recommend an action"
        assert 0 <= alert.priority <= 100


def test_alerts_are_not_duplicated_on_re_evaluation(app, db, business, owner):
    from app.services.alerts import AlertEngine

    engine = AlertEngine()
    engine.evaluate(business, actor=owner)
    first = len(engine.alerts.open_alerts(business.id))
    engine.evaluate(business, actor=owner)
    assert len(engine.alerts.open_alerts(business.id)) == first


# ---------------------------------------------------------------------------
# Security
# ---------------------------------------------------------------------------


def test_password_policy_is_enforced(app):
    from app.services.auth_service import AuthService
    from app.utils.errors import ValidationError

    for weak in ["short1A", "alllowercase123", "ALLUPPERCASE123", "NoDigitsHereAtAll"]:
        with pytest.raises(ValidationError):
            AuthService._validate_password(weak)
    AuthService._validate_password("PerfectlyFine123")


def test_passwords_are_hashed_not_stored(app, owner):
    assert "TestPassword123" not in owner.password_hash
    assert owner.password_hash.startswith("pbkdf2:sha256")
    assert owner.check_password("TestPassword123") is True
    assert owner.check_password("wrong") is False


def test_account_locks_after_repeated_failures(app, db):
    from app.models import User

    user = User(email="lockme@test.zm", full_name="Lock Me")
    user.set_password("StrongPassword123")
    for _ in range(6):
        user.register_failed_login(max_attempts=6, lockout_minutes=15)
    assert user.is_locked is True
    assert user.status == "locked"

    user.register_successful_login("127.0.0.1")
    assert user.is_locked is False
    assert user.failed_login_count == 0


def test_reset_token_expires(app, db, owner):
    token = owner.issue_reset_token(ttl_minutes=60)
    assert owner.reset_token_valid(token) is True
    assert owner.reset_token_valid("wrong-token") is False

    owner.reset_token_expires_at = owner.reset_token_expires_at - timedelta(hours=2)
    assert owner.reset_token_valid(token) is False


def test_input_sanitisation_strips_scripts(app):
    from app.security import clean_text

    assert "<script" not in clean_text("<script>alert(1)</script>Hello").lower()
    assert "onerror" not in clean_text('<img src=x onerror="alert(1)">').lower()
    assert clean_text("Legitimate note about Ncwala") == "Legitimate note about Ncwala"


def test_clamp_helpers(app):
    from app.security import clamp_float, clamp_int

    assert clamp_int("999", 1, 100, 10) == 100
    assert clamp_int("abc", 1, 100, 10) == 10
    assert clamp_float(float("nan"), 0, 1, 0.5) == 0.5


# ---------------------------------------------------------------------------
# Feature engineering
# ---------------------------------------------------------------------------


def test_feature_matrix_has_no_leakage(app):
    """Lag and rolling features must be built only from strictly earlier rows."""
    from app.services.ml.features import build_supervised_matrix

    values = np.arange(200, dtype=float) * 10 + 500
    dates = pd.date_range("2025-01-01", periods=200, freq="D")
    frame = pd.DataFrame({"date": dates, "revenue": values})

    matrix = build_supervised_matrix(frame, "revenue")
    assert "revenue" not in matrix.feature_names, "The target must never be a feature"

    lookup = dict(zip(dates, values))
    for position in (0, 25, len(matrix) - 1):
        stamp = matrix.index[position]
        row = matrix.X.iloc[position]
        origin = list(dates).index(stamp)

        # lag_1 and lag_7 must equal the actual values at t-1 and t-7.
        assert row["lag_1"] == pytest.approx(lookup[dates[origin - 1]])
        assert row["lag_7"] == pytest.approx(lookup[dates[origin - 7]])

        # roll_mean_7 must average t-7 … t-1 and must never include t itself.
        expected = values[origin - 7 : origin].mean()
        assert row["roll_mean_7"] == pytest.approx(expected, rel=1e-9)
        assert row["roll_mean_7"] < matrix.y.iloc[position], (
            "On a strictly increasing series the trailing mean must sit below the target"
        )


def test_densify_fills_missing_trading_days(app):
    from app.services.ml.features import densify

    frame = pd.DataFrame(
        {"date": [date(2026, 1, 1), date(2026, 1, 5)], "revenue": [100.0, 200.0]}
    )
    dense = densify(frame, "revenue")
    assert len(dense) == 5
    assert dense["revenue"].tolist() == [100.0, 0.0, 0.0, 0.0, 200.0]
