"""Anomaly detection.

Two complementary signals are combined:

1. **Isolation Forest** over a multivariate feature space (level, momentum,
   volatility, calendar position, event intensity) - catches structurally odd
   trading days that a univariate rule would miss.
2. **Robust residual z-score** against a median-filtered baseline - gives an
   interpretable "expected vs actual" figure for the UI and for alerts.

A day is reported when both signals agree, or when the residual deviation is
extreme on its own.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Any

import numpy as np
import pandas as pd
from flask import current_app
from sklearn.ensemble import IsolationForest
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.extensions import db
from app.models import (
    AnomalyEvent,
    ModelAlgorithm,
    ModelPurpose,
    ModelRun,
    TrainingStatus,
    utcnow,
)
from app.repositories import AnomalyRepository, ModelRunRepository, SalesRepository
from app.services.forecasting.seasonality import SeasonalityCatalogue
from app.services.ml.registry import ModelRegistry
from app.utils.errors import InsufficientDataError


class AnomalyDetector:
    purpose = ModelPurpose.ANOMALY.value

    def __init__(self) -> None:
        self.sales = SalesRepository()
        self.runs = ModelRunRepository()
        self.anomalies = AnomalyRepository()
        self.registry = ModelRegistry()

    # -- main entry point --------------------------------------------------
    def scan(
        self, business, *, metric: str = "revenue", persist: bool = True, triggered_by=None
    ) -> list[AnomalyEvent]:
        frame = self.sales.daily_series(business.id)
        if len(frame) < 30:
            raise InsufficientDataError(
                "Anomaly detection needs at least 30 days of trading history.",
                required=30,
                available=len(frame),
            )

        catalogue = SeasonalityCatalogue.for_business(business)
        index = pd.DatetimeIndex(pd.to_datetime(frame["date"]))
        features, context = self._build_features(frame, metric, catalogue, index)

        contamination = float(current_app.config["ANOMALY_CONTAMINATION"])
        started = time.perf_counter()
        run = ModelRun(
            business_id=business.id,
            triggered_by_id=getattr(triggered_by, "id", None),
            purpose=self.purpose,
            algorithm=ModelAlgorithm.ISOLATION_FOREST.value,
            version=self.runs.next_version(business.id, self.purpose),
            status=TrainingStatus.RUNNING.value,
            training_rows=len(features),
            feature_names=list(features.columns),
            hyperparameters={
                "contamination": contamination,
                "n_estimators": 250,
                "max_samples": "auto",
                "metric": metric,
            },
            started_at=utcnow(),
        )
        if persist:
            db.session.add(run)
            db.session.flush()

        pipeline = Pipeline(
            steps=[
                ("scale", StandardScaler()),
                (
                    "forest",
                    IsolationForest(
                        n_estimators=250,
                        contamination=contamination,
                        max_samples="auto",
                        random_state=42,
                        n_jobs=-1,
                    ),
                ),
            ]
        )
        pipeline.fit(features)
        raw_scores = pipeline.named_steps["forest"].score_samples(
            pipeline.named_steps["scale"].transform(features)
        )
        flags = pipeline.predict(features) == -1

        # Normalise scores to 0..1 where 1 is maximally anomalous.
        span = raw_scores.max() - raw_scores.min() or 1.0
        normalised = (raw_scores.max() - raw_scores) / span

        events: list[AnomalyEvent] = []
        for position in range(len(features)):
            residual_z = context["residual_z"][position]
            is_forest_flag = bool(flags[position])
            is_extreme = abs(residual_z) >= 3.0
            if not (is_forest_flag and abs(residual_z) >= 1.6) and not is_extreme:
                continue
            observed = float(context["actual"][position])
            expected = float(context["expected"][position])
            deviation = ((observed - expected) / expected * 100) if expected else 0.0
            observed_on: date = index[position].date()
            direction = "up" if observed >= expected else "down"
            event = AnomalyEvent(
                business_id=business.id,
                model_run_id=run.id if persist else None,
                observed_on=observed_on,
                metric=metric,
                observed_value=round(observed, 2),
                expected_value=round(expected, 2),
                deviation_pct=round(deviation, 2),
                anomaly_score=round(float(normalised[position]), 4),
                direction=direction,
                method=ModelAlgorithm.ISOLATION_FOREST.value,
                explanation=self._explain(
                    observed_on, observed, expected, deviation, residual_z,
                    context["events"].get(index[position], []),
                ),
            )
            events.append(event)

        if persist:
            window_start, window_end = index.min().date(), index.max().date()
            self.anomalies.replace_for_window(business.id, window_start, window_end)
            db.session.add_all(events)
            run.status = TrainingStatus.SUCCEEDED.value
            run.finished_at = utcnow()
            run.duration_seconds = round(time.perf_counter() - started, 3)
            run.metrics = {
                "anomalies_found": len(events),
                "anomaly_rate_pct": round(100.0 * len(events) / len(features), 2),
                "mean_abs_residual_z": round(float(np.mean(np.abs(context["residual_z"]))), 3),
                "contamination": contamination,
            }
            run.artifact_path = self.registry.save(
                pipeline,
                business_id=business.id,
                purpose=self.purpose,
                version=run.version,
                metadata={"metric": metric, "feature_names": list(features.columns)},
            )
            run.kernel_note = (
                f"IsolationForest over {len(features.columns)} features combined with a "
                "robust residual z-score against a 28-day median baseline."
            )
            self.runs.deactivate_all(business.id, self.purpose, exclude_id=run.id)
            run.is_active = True
            db.session.commit()
        return events

    # -- features ----------------------------------------------------------
    @staticmethod
    def _build_features(
        frame: pd.DataFrame, metric: str, catalogue: SeasonalityCatalogue, index: pd.DatetimeIndex
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        values = frame[metric].astype(float).to_numpy()
        series = pd.Series(values, index=index)

        baseline = series.rolling(28, center=True, min_periods=5).median()
        baseline = baseline.bfill().ffill()
        residual = series - baseline
        mad = float(np.median(np.abs(residual - np.median(residual)))) or 1e-6
        residual_z = (residual - np.median(residual)) / (1.4826 * mad)

        uplift = catalogue.uplift_series(index)
        labels = catalogue.labels_by_date(index)

        features = pd.DataFrame(
            {
                "value": values,
                "residual": residual.to_numpy(),
                "residual_z": residual_z.to_numpy(),
                "roll7": series.rolling(7, min_periods=1).mean().to_numpy(),
                "roll28": series.rolling(28, min_periods=1).mean().to_numpy(),
                "volatility7": series.rolling(7, min_periods=2).std().fillna(0).to_numpy(),
                "momentum": (
                    series.rolling(7, min_periods=1).mean()
                    / series.rolling(28, min_periods=1).mean().replace(0, np.nan)
                ).fillna(1.0).to_numpy(),
                "day_of_week": index.dayofweek.to_numpy(),
                "day_of_month": index.day.to_numpy(),
                "month": index.month.to_numpy(),
                "event_intensity": uplift.to_numpy() - 1.0,
                "transactions": frame.get("transactions", pd.Series(np.zeros(len(frame)))).astype(float).to_numpy(),
            }
        ).replace([np.inf, -np.inf], 0.0).fillna(0.0)

        context = {
            "actual": values,
            "expected": baseline.to_numpy() * uplift.to_numpy(),
            "residual_z": residual_z.to_numpy(),
            "events": labels,
        }
        return features, context

    @staticmethod
    def _explain(
        observed_on: date,
        observed: float,
        expected: float,
        deviation: float,
        residual_z: float,
        events: list[str],
    ) -> str:
        direction = "above" if observed >= expected else "below"
        magnitude = (
            "far " if abs(residual_z) >= 3 else "well " if abs(residual_z) >= 2 else ""
        )
        base = (
            f"{observed_on:%d %b %Y} recorded {observed:,.0f} against an expected "
            f"{expected:,.0f} — {magnitude}{direction} the seasonally-adjusted baseline "
            f"({deviation:+.0f}%, robust z = {residual_z:+.1f})."
        )
        if events:
            base += f" This date falls inside: {', '.join(events)}."
        elif abs(deviation) > 40:
            base += (
                " No known local event explains the movement, so it is worth confirming "
                "whether the underlying records are correct."
            )
        return base

    # -- reads -------------------------------------------------------------
    def recent(self, business, limit: int = 30) -> list[AnomalyEvent]:
        return self.anomalies.recent(business.id, limit)

    def summary(self, business) -> dict[str, Any]:
        events = self.anomalies.recent(business.id, 200)
        if not events:
            return {"total": 0, "spikes": 0, "drops": 0, "worst": None}
        spikes = sum(1 for e in events if e.direction == "up")
        worst = max(events, key=lambda e: abs(e.deviation_pct or 0))
        return {
            "total": len(events),
            "spikes": spikes,
            "drops": len(events) - spikes,
            "worst": {
                "date": worst.observed_on.isoformat(),
                "deviation_pct": worst.deviation_pct,
                "direction": worst.direction,
            },
        }
