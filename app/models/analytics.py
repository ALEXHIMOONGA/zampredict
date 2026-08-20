"""Analytical artefacts: model runs, forecasts, scores, anomalies, alerts,
scenarios and generated reports."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import (
    AlertCategory,
    AlertSeverity,
    AlertStatus,
    BaseModel,
    ModelAlgorithm,
    ModelPurpose,
    PublicIdMixin,
    ReportFormat,
    ReportKind,
    ScoreBand,
    TrainingStatus,
)


class ModelRun(BaseModel, PublicIdMixin):
    """One training execution. Provides full model lineage and history."""

    __tablename__ = "model_runs"
    __serialize__ = (
        "id", "public_id", "business_id", "purpose", "algorithm", "version",
        "status", "training_rows", "metrics", "started_at", "finished_at",
        "duration_seconds", "is_active",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    triggered_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    purpose: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    algorithm: Mapped[str] = mapped_column(String(30), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=TrainingStatus.QUEUED.value, nullable=False, index=True
    )

    training_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    validation_rows: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    feature_names: Mapped[list[str] | None] = mapped_column(JSONB)
    hyperparameters: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    cv_folds: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    feature_importance: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    artifact_path: Mapped[str | None] = mapped_column(String(400))
    kernel_note: Mapped[str | None] = mapped_column(String(255))
    error_message: Mapped[str | None] = mapped_column(Text())

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    business = relationship("Business", back_populates="model_runs")
    forecasts = relationship("Forecast", back_populates="model_run")

    __table_args__ = (
        Index("ix_model_run_business_purpose_active", "business_id", "purpose", "is_active"),
        Index("ix_model_run_business_created", "business_id", "created_at"),
    )

    @property
    def headline_metric(self) -> tuple[str, float] | None:
        if not self.metrics:
            return None
        for key in ("mape", "r2", "accuracy", "rmse"):
            if key in self.metrics and self.metrics[key] is not None:
                return key, float(self.metrics[key])
        key = next(iter(self.metrics))
        return key, float(self.metrics[key])

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ModelRun {self.purpose}/{self.algorithm} v{self.version} {self.status}>"


class Forecast(BaseModel, PublicIdMixin):
    """A generated forecast header with its point series."""

    __tablename__ = "forecasts"
    __serialize__ = (
        "id", "public_id", "business_id", "target", "horizon_days",
        "granularity", "generated_at", "kernel", "confidence_level",
        "summary", "created_at",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    model_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_runs.id", ondelete="SET NULL"), index=True
    )
    category_id: Mapped[int | None] = mapped_column(
        ForeignKey("product_categories.id", ondelete="SET NULL")
    )
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    target: Mapped[str] = mapped_column(String(30), default="revenue", nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    granularity: Mapped[str] = mapped_column(String(16), default="daily", nullable=False)
    kernel: Mapped[str] = mapped_column(String(30), default=ModelAlgorithm.PROPHET.value, nullable=False)
    confidence_level: Mapped[float] = mapped_column(Float, default=0.90, nullable=False)
    history_start: Mapped[date | None] = mapped_column(Date)
    history_end: Mapped[date | None] = mapped_column(Date)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    seasonality: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    drivers: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    narrative: Mapped[str | None] = mapped_column(Text())

    business = relationship("Business", back_populates="forecasts")
    model_run = relationship("ModelRun", back_populates="forecasts")
    points = relationship(
        "ForecastPoint",
        back_populates="forecast",
        cascade="all, delete-orphan",
        order_by="ForecastPoint.period_date",
        lazy="selectin",
    )

    __table_args__ = (
        Index("ix_forecast_business_created", "business_id", "created_at"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Forecast {self.target} +{self.horizon_days}d>"


class ForecastPoint(BaseModel):
    __tablename__ = "forecast_points"
    __serialize__ = (
        "period_date", "predicted", "lower_bound", "upper_bound",
        "trend", "seasonal", "factor_uplift", "is_history", "actual",
    )

    forecast_id: Mapped[int] = mapped_column(
        ForeignKey("forecasts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    period_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    predicted: Mapped[float] = mapped_column(Float, nullable=False)
    lower_bound: Mapped[float | None] = mapped_column(Float)
    upper_bound: Mapped[float | None] = mapped_column(Float)
    trend: Mapped[float | None] = mapped_column(Float)
    seasonal: Mapped[float | None] = mapped_column(Float)
    factor_uplift: Mapped[float | None] = mapped_column(Float)
    factor_labels: Mapped[list[str] | None] = mapped_column(JSONB)
    is_history: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    actual: Mapped[float | None] = mapped_column(Float)

    forecast = relationship("Forecast", back_populates="points")

    __table_args__ = (
        Index("ix_forecast_point_forecast_date", "forecast_id", "period_date"),
    )


class ViabilityAssessment(BaseModel, PublicIdMixin):
    """A composite scoring run: health, viability, risk and sub-dimensions."""

    __tablename__ = "viability_assessments"
    __serialize__ = (
        "id", "public_id", "business_id", "assessed_at", "health_score",
        "viability_score", "risk_score", "growth_score", "financial_stability_score",
        "management_score", "operational_score", "market_score", "band",
        "confidence", "window_days", "summary",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    assessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    window_days: Mapped[int] = mapped_column(Integer, default=180, nullable=False)

    health_score: Mapped[float] = mapped_column(Float, nullable=False)
    viability_score: Mapped[float] = mapped_column(Float, nullable=False)
    risk_score: Mapped[float] = mapped_column(Float, nullable=False)
    growth_score: Mapped[float] = mapped_column(Float, nullable=False)
    financial_stability_score: Mapped[float] = mapped_column(Float, nullable=False)
    management_score: Mapped[float] = mapped_column(Float, nullable=False)
    operational_score: Mapped[float] = mapped_column(Float, nullable=False)
    market_score: Mapped[float] = mapped_column(Float, nullable=False)

    band: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.7, nullable=False)
    survival_probability_12m: Mapped[float | None] = mapped_column(Float)
    summary: Mapped[str | None] = mapped_column(Text())
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    recommendations: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)

    business = relationship("Business", back_populates="assessments")
    components = relationship(
        "ScoreComponent",
        back_populates="assessment",
        cascade="all, delete-orphan",
        order_by="ScoreComponent.sort_order",
        lazy="selectin",
    )

    __table_args__ = (
        CheckConstraint("health_score BETWEEN 0 AND 100", name="ck_assessment_health_range"),
        CheckConstraint("viability_score BETWEEN 0 AND 100", name="ck_assessment_viability_range"),
        Index("ix_assessment_business_assessed", "business_id", "assessed_at"),
    )

    @property
    def score_band(self) -> ScoreBand:
        return ScoreBand.from_score(self.health_score)


class ScoreComponent(BaseModel):
    """An explainable contribution to a composite score."""

    __tablename__ = "score_components"
    __serialize__ = (
        "dimension", "label", "score", "weight", "contribution",
        "value", "unit", "benchmark", "direction", "explanation", "sort_order",
    )

    assessment_id: Mapped[int] = mapped_column(
        ForeignKey("viability_assessments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dimension: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    weight: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    contribution: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(20))
    benchmark: Mapped[float | None] = mapped_column(Float)
    direction: Mapped[str] = mapped_column(String(10), default="up", nullable=False)
    explanation: Mapped[str] = mapped_column(Text(), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    assessment = relationship("ViabilityAssessment", back_populates="components")


class AnomalyEvent(BaseModel):
    """An observation flagged by the Isolation Forest / residual detector."""

    __tablename__ = "anomaly_events"
    __serialize__ = (
        "id", "business_id", "observed_on", "metric", "observed_value",
        "expected_value", "deviation_pct", "anomaly_score", "direction",
        "method", "explanation", "is_confirmed",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    model_run_id: Mapped[int | None] = mapped_column(ForeignKey("model_runs.id", ondelete="SET NULL"))
    observed_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    metric: Mapped[str] = mapped_column(String(40), default="revenue", nullable=False)
    observed_value: Mapped[float] = mapped_column(Float, nullable=False)
    expected_value: Mapped[float | None] = mapped_column(Float)
    deviation_pct: Mapped[float | None] = mapped_column(Float)
    anomaly_score: Mapped[float] = mapped_column(Float, nullable=False)
    direction: Mapped[str] = mapped_column(String(10), default="down", nullable=False)
    method: Mapped[str] = mapped_column(String(30), default=ModelAlgorithm.ISOLATION_FOREST.value, nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text())
    is_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    business = relationship("Business", back_populates="anomalies")

    __table_args__ = (
        Index("ix_anomaly_business_observed", "business_id", "observed_on"),
    )


class Alert(BaseModel, PublicIdMixin):
    """An actionable, explained notification produced by the alert engine."""

    __tablename__ = "alerts"
    __serialize__ = (
        "id", "public_id", "business_id", "category", "severity", "status",
        "priority", "title", "message", "recommendation", "metric_value",
        "threshold_value", "created_at", "acknowledged_at", "resolved_at",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(30), default=AlertCategory.RISK.value, nullable=False)
    severity: Mapped[str] = mapped_column(
        String(16), default=AlertSeverity.MEDIUM.value, nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(16), default=AlertStatus.OPEN.value, nullable=False, index=True
    )
    priority: Mapped[int] = mapped_column(Integer, default=50, nullable=False, index=True)

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text(), nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text())
    recommendation: Mapped[str | None] = mapped_column(Text())
    metric_value: Mapped[float | None] = mapped_column(Float)
    threshold_value: Mapped[float | None] = mapped_column(Float)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    business = relationship("Business", back_populates="alerts")

    __table_args__ = (
        Index("ix_alert_business_status_priority", "business_id", "status", "priority"),
        Index("ix_alert_business_fingerprint", "business_id", "fingerprint"),
    )

    @property
    def severity_enum(self) -> AlertSeverity:
        return AlertSeverity.coerce(self.severity, AlertSeverity.MEDIUM)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Alert {self.rule_code} {self.severity}>"


class Scenario(BaseModel, PublicIdMixin):
    """A saved what-if simulation with its inputs and computed outcome."""

    __tablename__ = "scenarios"
    __serialize__ = (
        "id", "public_id", "business_id", "name", "description",
        "assumptions", "baseline", "projection", "delta", "created_at",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text())
    horizon_days: Mapped[int] = mapped_column(Integer, default=90, nullable=False)
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    baseline: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    projection: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    delta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    series: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    business = relationship("Business", back_populates="scenarios")

    __table_args__ = (
        Index("ix_scenario_business_created", "business_id", "created_at"),
    )


class Report(BaseModel, PublicIdMixin):
    """A generated, downloadable report artefact."""

    __tablename__ = "reports"
    __serialize__ = (
        "id", "public_id", "business_id", "kind", "format", "title",
        "period_start", "period_end", "file_size", "created_at",
    )

    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    generated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(30), default=ReportKind.EXECUTIVE.value, nullable=False)
    format: Mapped[str] = mapped_column(String(10), default=ReportFormat.PDF.value, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    file_path: Mapped[str] = mapped_column(String(400), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    parameters: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    download_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    business = relationship("Business", back_populates="reports")

    __table_args__ = (
        Index("ix_report_business_created", "business_id", "created_at"),
    )
