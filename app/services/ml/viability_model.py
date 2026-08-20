"""Survival / viability classifier.

Labels are derived from the platform's own transactional record rather than
being invented: for every historical cut-off *t* with enough data either side,
the example is labelled **viable** when the following 90 days show

* non-negative cumulative gross profit against operating cost, and
* no revenue collapse greater than 45% versus the preceding 90 days, and
* at least 30% trading-day coverage,

and **non-viable** otherwise. Features are computed strictly from data
available at *t*, so there is no look-ahead leakage.

With a single business the model trains on that business's own rolling
windows; once the platform holds several businesses in a sector the cohort is
pooled, which is what makes the score comparative.
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Any

import numpy as np
import pandas as pd
from flask import current_app
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline

from app.extensions import db
from app.models import (
    Business,
    ModelAlgorithm,
    ModelPurpose,
    ModelRun,
    TrainingStatus,
    utcnow,
)
from app.repositories import BusinessRepository, ExpenseRepository, ModelRunRepository, SalesRepository
from app.services.ml.registry import ModelRegistry
from app.utils.errors import InsufficientDataError, ModelTrainingError

LOOKBACK_DAYS = 180
OUTCOME_DAYS = 90
STEP_DAYS = 14

FEATURE_ORDER = [
    "revenue",
    "gross_margin",
    "expense_ratio",
    "revenue_growth",
    "momentum",
    "volatility",
    "trading_consistency",
    "avg_daily_revenue",
    "category_count",
    "concentration",
    "loss_days_share",
    "employee_count",
    "business_age_months",
    "sector_margin_gap",
]


class ViabilityModel:
    purpose = ModelPurpose.VIABILITY.value

    def __init__(self) -> None:
        self.sales = SalesRepository()
        self.expenses = ExpenseRepository()
        self.businesses = BusinessRepository()
        self.runs = ModelRunRepository()
        self.registry = ModelRegistry()

    # -- dataset -----------------------------------------------------------
    def build_dataset(self, businesses: list[Business]) -> tuple[pd.DataFrame, pd.Series, list[str]]:
        rows: list[dict[str, Any]] = []
        labels: list[int] = []
        origins: list[str] = []

        for business in businesses:
            frame = self.sales.daily_series(business.id)
            if len(frame) < LOOKBACK_DAYS + OUTCOME_DAYS:
                continue
            frame = frame.copy()
            frame["date"] = pd.to_datetime(frame["date"])
            frame = frame.set_index("date")
            monthly_cost = business.monthly_operating_cost or 0.0
            daily_cost = monthly_cost / 30.44

            start_position = LOOKBACK_DAYS
            end_position = len(frame) - OUTCOME_DAYS
            for position in range(start_position, end_position, STEP_DAYS):
                window = frame.iloc[position - LOOKBACK_DAYS : position]
                outcome = frame.iloc[position : position + OUTCOME_DAYS]
                if window.empty or outcome.empty:
                    continue
                features = self._window_features(business, window, daily_cost)
                label = self._label(window, outcome, daily_cost)
                rows.append(features)
                labels.append(label)
                origins.append(f"{business.id}@{frame.index[position].date()}")

        if not rows:
            return pd.DataFrame(columns=FEATURE_ORDER), pd.Series(dtype=int), []
        return pd.DataFrame(rows)[FEATURE_ORDER], pd.Series(labels, dtype=int), origins

    @staticmethod
    def _window_features(business: Business, window: pd.DataFrame, daily_cost: float) -> dict[str, float]:
        revenue = float(window["revenue"].sum())
        cogs = float(window["cost_of_goods"].sum())
        gross = revenue - cogs
        days = len(window)
        expense = daily_cost * days
        trading_days = int((window["revenue"] > 0).sum())
        half = max(days // 2, 1)
        recent = float(window["revenue"].iloc[-half:].mean())
        earlier = float(window["revenue"].iloc[:half].mean())
        mean = float(window["revenue"].mean()) or 1.0
        first_half_total = float(window["revenue"].iloc[:half].sum()) or 1.0
        second_half_total = float(window["revenue"].iloc[-half:].sum())
        age_months = business.age_in_months or int(days / 30.44)
        sector_margin = business.sector.typical_gross_margin if business.sector else 0.3

        return {
            "revenue": revenue,
            "gross_margin": gross / revenue if revenue else 0.0,
            "expense_ratio": expense / revenue if revenue else 2.0,
            "revenue_growth": (second_half_total - first_half_total) / first_half_total,
            "momentum": (recent - earlier) / earlier if earlier else 0.0,
            "volatility": float(window["revenue"].std()) / mean,
            "trading_consistency": trading_days / days,
            "avg_daily_revenue": revenue / days,
            "category_count": float(len(business.product_categories or [])),
            "concentration": 1.0 / max(len(business.product_categories or []), 1),
            "loss_days_share": float((window["revenue"] < daily_cost).mean()),
            "employee_count": float(business.employee_count or 1),
            "business_age_months": float(age_months),
            "sector_margin_gap": (gross / revenue if revenue else 0.0) - sector_margin,
        }

    @staticmethod
    def _label(window: pd.DataFrame, outcome: pd.DataFrame, daily_cost: float) -> int:
        outcome_revenue = float(outcome["revenue"].sum())
        outcome_gross = outcome_revenue - float(outcome["cost_of_goods"].sum())
        outcome_expense = daily_cost * len(outcome)
        prior_revenue = float(window["revenue"].iloc[-len(outcome):].sum()) or 1.0
        collapse = (outcome_revenue - prior_revenue) / prior_revenue
        trading_share = float((outcome["revenue"] > 0).mean())

        profitable = (outcome_gross - outcome_expense) >= 0
        stable = collapse > -0.45
        active = trading_share >= 0.30
        return int(profitable and stable and active)

    # -- training ----------------------------------------------------------
    def train(self, business: Business, *, triggered_by=None, pool_cohort: bool = True) -> ModelRun:
        cohort = [business]
        if pool_cohort:
            cohort += self.businesses.peers(business, limit=60)

        X, y, origins = self.build_dataset(cohort)

        # A single-tenant sector often produces windows of one class only. Widen
        # to the whole platform before giving up: general viability patterns
        # (margin, runway, volatility, consistency) transfer across sectors, and
        # `sector_margin_gap` keeps the sector context in the feature space.
        if pool_cohort and (len(X) < 24 or y.nunique() < 2):
            wider = self.businesses.list_by(is_active=True)
            cohort = [business] + [b for b in wider if b.id != business.id]
            X, y, origins = self.build_dataset(cohort)

        if len(X) < 24 or y.nunique() < 2:
            raise InsufficientDataError(
                "The viability classifier needs at least 24 labelled windows containing both "
                "viable and non-viable outcomes. Add more trading history, then retrain. "
                "Until then the rubric-only score is used, which remains fully valid.",
                required=24,
                available=int(len(X)),
            )

        started = time.perf_counter()
        run = ModelRun(
            business_id=business.id,
            triggered_by_id=getattr(triggered_by, "id", None),
            purpose=self.purpose,
            algorithm=ModelAlgorithm.RANDOM_FOREST.value,
            version=self.runs.next_version(business.id, self.purpose),
            status=TrainingStatus.RUNNING.value,
            training_rows=len(X),
            feature_names=FEATURE_ORDER,
            hyperparameters={
                "n_estimators": 400,
                "max_depth": 8,
                "min_samples_leaf": 3,
                "class_weight": "balanced_subsample",
                "lookback_days": LOOKBACK_DAYS,
                "outcome_days": OUTCOME_DAYS,
                "cohort_size": len(cohort),
            },
            started_at=utcnow(),
        )
        db.session.add(run)
        db.session.flush()

        try:
            base = Pipeline(
                steps=[
                    ("impute", SimpleImputer(strategy="median")),
                    (
                        "forest",
                        RandomForestClassifier(
                            n_estimators=400,
                            max_depth=8,
                            min_samples_leaf=3,
                            class_weight="balanced_subsample",
                            random_state=42,
                            n_jobs=-1,
                        ),
                    ),
                ]
            )

            folds = min(current_app.config["CROSS_VALIDATION_FOLDS"], int(y.value_counts().min()), 5)
            fold_metrics: list[dict[str, Any]] = []
            if folds >= 2:
                splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=42)
                for index, (train_idx, test_idx) in enumerate(splitter.split(X, y), start=1):
                    model = Pipeline(base.steps)
                    model.fit(X.iloc[train_idx], y.iloc[train_idx])
                    probabilities = model.predict_proba(X.iloc[test_idx])[:, 1]
                    predictions = (probabilities >= 0.5).astype(int)
                    actual = y.iloc[test_idx]
                    fold_metrics.append(
                        {
                            "fold": index,
                            "accuracy": round(float(accuracy_score(actual, predictions)), 4),
                            "precision": round(float(precision_score(actual, predictions, zero_division=0)), 4),
                            "recall": round(float(recall_score(actual, predictions, zero_division=0)), 4),
                            "f1": round(float(f1_score(actual, predictions, zero_division=0)), 4),
                            "roc_auc": round(float(roc_auc_score(actual, probabilities)), 4)
                            if actual.nunique() > 1
                            else None,
                            "brier": round(float(brier_score_loss(actual, probabilities)), 4),
                            "n": int(len(test_idx)),
                        }
                    )

            calibrated = CalibratedClassifierCV(
                base, method="sigmoid", cv=max(min(folds, 3), 2)
            )
            calibrated.fit(X, y)

            base.fit(X, y)
            importances = base.named_steps["forest"].feature_importances_
            ranked = sorted(
                (
                    {"feature": name, "importance": round(float(score), 5)}
                    for name, score in zip(FEATURE_ORDER, importances)
                ),
                key=lambda item: item["importance"],
                reverse=True,
            )

            metrics: dict[str, Any] = {
                "positive_rate": round(float(y.mean()), 4),
                "samples": int(len(X)),
                "cohort_size": len(cohort),
            }
            if fold_metrics:
                for key in ("accuracy", "precision", "recall", "f1", "brier"):
                    values = [f[key] for f in fold_metrics if f.get(key) is not None]
                    if values:
                        metrics[key] = round(float(np.mean(values)), 4)
                aucs = [f["roc_auc"] for f in fold_metrics if f.get("roc_auc") is not None]
                if aucs:
                    metrics["roc_auc"] = round(float(np.mean(aucs)), 4)

            run.artifact_path = self.registry.save(
                calibrated,
                business_id=business.id,
                purpose=self.purpose,
                version=run.version,
                metadata={"feature_names": FEATURE_ORDER, "cohort": [b.id for b in cohort]},
            )
            run.status = TrainingStatus.SUCCEEDED.value
            run.metrics = metrics
            run.cv_folds = fold_metrics
            run.feature_importance = ranked
            run.finished_at = utcnow()
            run.duration_seconds = round(time.perf_counter() - started, 3)
            run.kernel_note = (
                f"Calibrated RandomForestClassifier over {len(X)} rolling windows from "
                f"{len(cohort)} business(es); {OUTCOME_DAYS}-day forward viability label."
            )
            self.runs.deactivate_all(business.id, self.purpose, exclude_id=run.id)
            run.is_active = True
            self.registry.prune(business.id, self.purpose, keep=3)
            db.session.commit()
            return run
        except InsufficientDataError:
            raise
        except Exception as exc:
            run.status = TrainingStatus.FAILED.value
            run.error_message = str(exc)[:2000]
            run.finished_at = utcnow()
            db.session.commit()
            raise ModelTrainingError(f"Viability model training failed: {exc}") from exc

    # -- inference ---------------------------------------------------------
    def predict_survival(self, business: Business) -> dict[str, Any] | None:
        run = self.runs.active_for(business.id, self.purpose)
        if run is None:
            return None
        loaded = self.registry.load(run)
        if loaded is None:
            return None
        model, _ = loaded

        frame = self.sales.daily_series(business.id)
        if len(frame) < 30:
            return None
        frame = frame.copy()
        frame["date"] = pd.to_datetime(frame["date"])
        window = frame.set_index("date").iloc[-LOOKBACK_DAYS:]
        daily_cost = (business.monthly_operating_cost or 0.0) / 30.44
        features = pd.DataFrame([self._window_features(business, window, daily_cost)])[FEATURE_ORDER]
        probability = float(model.predict_proba(features)[0, 1])

        return {
            "probability": round(probability, 4),
            "model_run_id": run.id,
            "version": run.version,
            "metrics": run.metrics,
            "drivers": [
                {**item, "label": _humanise(item["feature"])}
                for item in (run.feature_importance or [])[:6]
            ],
            "trained_at": run.finished_at.isoformat() if run.finished_at else None,
        }


def _humanise(feature: str) -> str:
    return {
        "revenue": "Revenue level",
        "gross_margin": "Gross margin",
        "expense_ratio": "Operating cost ratio",
        "revenue_growth": "Half-on-half revenue growth",
        "momentum": "Recent momentum",
        "volatility": "Revenue volatility",
        "trading_consistency": "Trading consistency",
        "avg_daily_revenue": "Average daily takings",
        "category_count": "Product line count",
        "concentration": "Revenue concentration",
        "loss_days_share": "Share of below-cost days",
        "employee_count": "Team size",
        "business_age_months": "Business maturity",
        "sector_margin_gap": "Margin gap vs sector norm",
    }.get(feature, feature.replace("_", " ").title())
