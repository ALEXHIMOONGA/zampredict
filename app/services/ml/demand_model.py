"""Random Forest demand model.

Complements the time-series kernels: where Prophet models the *shape* of
demand, the forest learns non-linear interactions between the calendar, the
local event catalogue and the business's own recent momentum. It also gives
per-feature importances, which the UI surfaces as prediction explanations.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np
import pandas as pd
from flask import current_app
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline

from app.extensions import db
from app.models import ModelAlgorithm, ModelPurpose, ModelRun, TrainingStatus, utcnow
from app.repositories import ModelRunRepository, SalesRepository
from app.services.forecasting.seasonality import SeasonalityCatalogue
from app.services.ml.evaluation import regression_metrics, rolling_origin_cv
from app.services.ml.features import build_supervised_matrix, recursive_forecast
from app.services.ml.registry import ModelRegistry
from app.utils.errors import InsufficientDataError, ModelTrainingError

DEFAULT_HYPERPARAMETERS = {
    "n_estimators": 300,
    "max_depth": 14,
    "min_samples_leaf": 3,
    "min_samples_split": 6,
    "max_features": 0.7,
    "bootstrap": True,
    "n_jobs": -1,
    "random_state": 42,
}


class DemandModel:
    """Trains and serves the supervised demand estimator."""

    purpose = ModelPurpose.DEMAND_FORECAST.value

    def __init__(self) -> None:
        self.sales = SalesRepository()
        self.runs = ModelRunRepository()
        self.registry = ModelRegistry()

    # -- training ----------------------------------------------------------
    def train(
        self,
        business,
        *,
        target: str = "revenue",
        hyperparameters: dict[str, Any] | None = None,
        triggered_by=None,
    ) -> ModelRun:
        frame = self.sales.daily_series(business.id)
        minimum = max(current_app.config["MIN_RECORDS_FOR_FORECAST"], 45)
        if len(frame) < minimum:
            raise InsufficientDataError(
                f"The demand model needs at least {minimum} days of history; "
                f"{len(frame)} are available.",
                required=minimum,
                available=len(frame),
            )

        catalogue = SeasonalityCatalogue.for_business(business)
        index = pd.DatetimeIndex(pd.to_datetime(frame["date"]))
        regressors = catalogue.regressor_frame(index)
        matrix = build_supervised_matrix(frame, target, seasonality_frame=regressors)
        if len(matrix) < 30:
            raise InsufficientDataError(
                "Not enough contiguous history remains after feature engineering.",
                required=30,
                available=len(matrix),
            )

        params = {**DEFAULT_HYPERPARAMETERS, **(hyperparameters or {})}
        started = time.perf_counter()
        run = ModelRun(
            business_id=business.id,
            triggered_by_id=getattr(triggered_by, "id", None),
            purpose=self.purpose,
            algorithm=ModelAlgorithm.RANDOM_FOREST.value,
            version=self.runs.next_version(business.id, self.purpose),
            status=TrainingStatus.RUNNING.value,
            training_rows=len(matrix),
            feature_names=matrix.feature_names,
            hyperparameters=params,
            started_at=utcnow(),
        )
        db.session.add(run)
        db.session.flush()

        try:
            split = int(len(matrix) * 0.8)
            X_train, X_test = matrix.X.iloc[:split], matrix.X.iloc[split:]
            y_train, y_test = matrix.y.iloc[:split], matrix.y.iloc[split:]

            pipeline = Pipeline(
                steps=[
                    ("impute", SimpleImputer(strategy="median")),
                    ("forest", RandomForestRegressor(**params)),
                ]
            )
            pipeline.fit(X_train, y_train)

            metrics: dict[str, Any] = {}
            if len(X_test) >= 5:
                metrics = regression_metrics(y_test.to_numpy(), pipeline.predict(X_test))
                metrics = {f"holdout_{k}": v for k, v in metrics.items()}
            in_sample = regression_metrics(y_train.to_numpy(), pipeline.predict(X_train))
            metrics.update({f"train_{k}": v for k, v in in_sample.items()})

            series = pd.Series(matrix.y.to_numpy(), index=matrix.index)
            cv = rolling_origin_cv(
                series,
                lambda train, h: self._cv_predict(train, h, params, catalogue, target),
                folds=current_app.config["CROSS_VALIDATION_FOLDS"],
                horizon=21,
                min_train=max(45, len(series) // 3),
            )
            if cv.mean_metrics:
                metrics["cv_mape"] = cv.mean_metrics.get("mape")
                metrics["cv_rmse"] = cv.mean_metrics.get("rmse")
                metrics["cv_r2"] = cv.mean_metrics.get("r2")
            metrics["r2"] = metrics.get("holdout_r2", in_sample.get("r2"))
            metrics["mape"] = metrics.get("holdout_mape", in_sample.get("mape"))
            metrics["oob_available"] = False

            # Refit on the full history for serving.
            pipeline.fit(matrix.X, matrix.y)
            importances = pipeline.named_steps["forest"].feature_importances_
            ranked = sorted(
                (
                    {"feature": name, "importance": round(float(score), 5)}
                    for name, score in zip(matrix.feature_names, importances)
                ),
                key=lambda item: item["importance"],
                reverse=True,
            )

            artifact = self.registry.save(
                pipeline,
                business_id=business.id,
                purpose=self.purpose,
                version=run.version,
                metadata={
                    "target": target,
                    "feature_names": matrix.feature_names,
                    "seasonal_factors": catalogue.factor_names,
                },
            )

            run.status = TrainingStatus.SUCCEEDED.value
            run.metrics = metrics
            run.cv_folds = cv.to_list()
            run.feature_importance = ranked[:25]
            run.artifact_path = artifact
            run.validation_rows = len(X_test)
            run.finished_at = utcnow()
            run.duration_seconds = round(time.perf_counter() - started, 3)
            run.kernel_note = (
                f"RandomForestRegressor with {params['n_estimators']} trees over "
                f"{len(matrix.feature_names)} engineered features."
            )
            self.runs.deactivate_all(business.id, self.purpose, exclude_id=run.id)
            run.is_active = True
            self.registry.prune(business.id, self.purpose, keep=5)
            db.session.commit()
            return run
        except Exception as exc:
            run.status = TrainingStatus.FAILED.value
            run.error_message = str(exc)[:2000]
            run.finished_at = utcnow()
            db.session.commit()
            raise ModelTrainingError(f"Demand model training failed: {exc}") from exc

    @staticmethod
    def _cv_predict(
        train: pd.Series, horizon: int, params: dict[str, Any], catalogue, target: str
    ) -> np.ndarray:
        frame = pd.DataFrame({"date": train.index, target: train.to_numpy()})
        regressors = catalogue.regressor_frame(pd.DatetimeIndex(train.index))
        matrix = build_supervised_matrix(frame, target, seasonality_frame=regressors)
        if len(matrix) < 20:
            return np.repeat(float(train.tail(14).mean()), horizon)
        pipeline = Pipeline(
            steps=[
                ("impute", SimpleImputer(strategy="median")),
                ("forest", RandomForestRegressor(**{**params, "n_estimators": 120})),
            ]
        )
        pipeline.fit(matrix.X, matrix.y)
        future_index = pd.date_range(train.index.max() + pd.Timedelta(days=1), periods=horizon, freq="D")
        future_regressors = catalogue.regressor_frame(
            pd.DatetimeIndex(train.index).append(future_index)
        )
        return recursive_forecast(
            pipeline, frame, target, future_index, matrix.feature_names,
            seasonality_frame=future_regressors,
        )

    # -- inference ---------------------------------------------------------
    def predict(self, business, horizon_days: int = 30, target: str = "revenue") -> dict[str, Any]:
        run = self.runs.active_for(business.id, self.purpose)
        if run is None:
            raise ModelTrainingError(
                "No trained demand model is available yet. Train one from the forecasting workbench."
            )
        loaded = self.registry.load(run)
        if loaded is None:
            raise ModelTrainingError("The stored model artefact could not be read. Retrain the model.")
        pipeline, metadata = loaded

        frame = self.sales.daily_series(business.id)
        catalogue = SeasonalityCatalogue.for_business(business)
        history_index = pd.DatetimeIndex(pd.to_datetime(frame["date"]))
        future_index = pd.date_range(
            history_index.max() + pd.Timedelta(days=1), periods=horizon_days, freq="D"
        )
        regressors = catalogue.regressor_frame(history_index.append(future_index))
        predictions = recursive_forecast(
            pipeline,
            frame,
            target,
            future_index,
            metadata.get("feature_names") or run.feature_names or [],
            seasonality_frame=regressors,
        )
        residual_sigma = float((run.metrics or {}).get("cv_rmse") or 0) or float(
            frame[target].std() * 0.2
        )
        return {
            "model_run_id": run.id,
            "version": run.version,
            "algorithm": run.algorithm,
            "metrics": run.metrics,
            "feature_importance": run.feature_importance,
            "points": [
                {
                    "date": stamp.date().isoformat(),
                    "predicted": round(float(value), 2),
                    "lower": round(max(float(value) - 1.96 * residual_sigma, 0.0), 2),
                    "upper": round(float(value) + 1.96 * residual_sigma, 2),
                }
                for stamp, value in zip(future_index, predictions)
            ],
            "total": round(float(np.sum(predictions)), 2),
        }

    def explain(self, business, top_n: int = 10) -> list[dict[str, Any]]:
        run = self.runs.active_for(business.id, self.purpose)
        if run is None or not run.feature_importance:
            return []
        return [
            {**item, "label": _humanise_feature(item["feature"])}
            for item in run.feature_importance[:top_n]
        ]


def _humanise_feature(name: str) -> str:
    if name.startswith("sf_"):
        return name[3:].replace("_", " ").title() + " (local event)"
    mapping = {
        "lag_1": "Yesterday's result",
        "lag_7": "Same day last week",
        "lag_14": "Same day two weeks ago",
        "lag_28": "Same day four weeks ago",
        "lag_365": "Same day last year",
        "roll_mean_7": "7-day average",
        "roll_mean_28": "28-day average",
        "roll_mean_91": "91-day average",
        "roll_std_7": "7-day volatility",
        "roll_std_28": "28-day volatility",
        "roll_max_28": "28-day peak",
        "roll_min_28": "28-day floor",
        "roll_median_28": "28-day median",
        "momentum_7_28": "Short vs medium momentum",
        "day_of_week": "Day of week",
        "day_of_month": "Day of month",
        "week_of_year": "Week of year",
        "month": "Month",
        "quarter": "Quarter",
        "is_weekend": "Weekend",
        "is_month_start": "Start of month",
        "is_month_end": "Month end (pay week)",
        "days_since_start": "Business maturity",
    }
    if name in mapping:
        return mapping[name]
    if name.endswith(("_sin", "_cos")):
        return name.replace("_sin", " cycle").replace("_cos", " cycle").replace("_", " ").title()
    return name.replace("_", " ").title()
