"""Model evaluation: error metrics and rolling-origin cross-validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd


def mae(actual: np.ndarray, predicted: np.ndarray) -> float:
    return float(np.mean(np.abs(actual - predicted)))


def rmse(actual: np.ndarray, predicted: np.ndarray) -> float:
    return float(np.sqrt(np.mean((actual - predicted) ** 2)))


def mape(actual: np.ndarray, predicted: np.ndarray) -> float:
    """Mean absolute percentage error, ignoring near-zero actuals."""
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    scale = np.maximum(np.abs(actual), 1e-6)
    mask = np.abs(actual) > (np.mean(np.abs(actual)) * 0.01)
    if mask.sum() == 0:
        mask = np.ones_like(actual, dtype=bool)
    return float(np.mean(np.abs((actual[mask] - predicted[mask]) / scale[mask])) * 100)


def smape(actual: np.ndarray, predicted: np.ndarray) -> float:
    denominator = (np.abs(actual) + np.abs(predicted)) / 2
    denominator = np.where(denominator == 0, 1e-6, denominator)
    return float(np.mean(np.abs(actual - predicted) / denominator) * 100)


def r_squared(actual: np.ndarray, predicted: np.ndarray) -> float:
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    ss_res = float(np.sum((actual - predicted) ** 2))
    ss_tot = float(np.sum((actual - np.mean(actual)) ** 2))
    if ss_tot == 0:
        return 0.0
    return 1.0 - ss_res / ss_tot


def directional_accuracy(actual: np.ndarray, predicted: np.ndarray) -> float:
    """Share of periods where the model got the direction of change right."""
    if len(actual) < 2:
        return 0.0
    actual_delta = np.diff(actual)
    predicted_delta = np.diff(predicted)
    agree = np.sign(actual_delta) == np.sign(predicted_delta)
    return float(np.mean(agree) * 100)


def coverage(actual: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> float:
    inside = (actual >= lower) & (actual <= upper)
    return float(np.mean(inside) * 100)


def regression_metrics(actual, predicted) -> dict[str, float]:
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    if len(actual) == 0:
        return {}
    return {
        "mae": round(mae(actual, predicted), 4),
        "rmse": round(rmse(actual, predicted), 4),
        "mape": round(mape(actual, predicted), 3),
        "smape": round(smape(actual, predicted), 3),
        "r2": round(r_squared(actual, predicted), 4),
        "directional_accuracy": round(directional_accuracy(actual, predicted), 2),
        "n": int(len(actual)),
    }


def accuracy_score_from_mape(value: float | None) -> float:
    """Convert MAPE into an intuitive 0-100 'forecast accuracy' figure."""
    if value is None:
        return 0.0
    return round(max(0.0, min(100.0, 100.0 - float(value))), 1)


@dataclass(slots=True)
class CrossValidationResult:
    folds: list[dict[str, Any]] = field(default_factory=list)

    @property
    def mean_metrics(self) -> dict[str, float]:
        if not self.folds:
            return {}
        keys = [k for k in self.folds[0] if isinstance(self.folds[0][k], (int, float)) and k != "fold"]
        return {
            key: round(float(np.mean([f[key] for f in self.folds if key in f])), 4) for key in keys
        }

    @property
    def std_metrics(self) -> dict[str, float]:
        if len(self.folds) < 2:
            return {}
        keys = [k for k in self.folds[0] if isinstance(self.folds[0][k], (int, float)) and k != "fold"]
        return {
            f"{key}_std": round(float(np.std([f[key] for f in self.folds if key in f])), 4)
            for key in keys
        }

    def to_list(self) -> list[dict[str, Any]]:
        return self.folds


def rolling_origin_cv(
    series: pd.Series,
    fit_predict: Callable[[pd.Series, int], np.ndarray],
    *,
    folds: int = 4,
    horizon: int = 28,
    min_train: int = 60,
) -> CrossValidationResult:
    """Time-series cross-validation with an expanding training window.

    `fit_predict(train_series, horizon)` must return `horizon` predictions.
    """
    result = CrossValidationResult()
    n = len(series)
    usable_folds = min(folds, max((n - min_train) // horizon, 0))
    if usable_folds < 1:
        return result

    for fold in range(usable_folds):
        cut = n - (usable_folds - fold) * horizon
        if cut < min_train:
            continue
        train = series.iloc[:cut]
        test = series.iloc[cut : cut + horizon]
        if len(test) < max(horizon // 2, 3):
            continue
        try:
            predicted = np.asarray(fit_predict(train, len(test)), dtype=float)
        except Exception:  # pragma: no cover - a failing fold must not abort CV
            continue
        if len(predicted) != len(test):
            predicted = np.resize(predicted, len(test))
        metrics = regression_metrics(test.to_numpy(), predicted)

        # Daily error is dominated by day-to-day noise that no model can
        # remove. SMEs order stock and plan cash weekly, so the weekly-bucket
        # error is the figure that actually matters for a planning decision;
        # both are recorded and the UI is explicit about which it is showing.
        weekly = weekly_bucket_metrics(test, predicted)
        metrics.update({f"weekly_{k}": v for k, v in weekly.items()})

        metrics["fold"] = fold + 1
        metrics["train_size"] = int(len(train))
        metrics["test_start"] = str(test.index[0].date()) if hasattr(test.index[0], "date") else str(test.index[0])
        result.folds.append(metrics)
    return result


def weekly_bucket_metrics(actual: pd.Series, predicted: np.ndarray) -> dict[str, float]:
    """Aggregate a daily fold into weekly totals and score those."""
    if len(actual) < 7:
        return {}
    frame = pd.DataFrame({"actual": actual.to_numpy(dtype=float), "predicted": predicted}, index=actual.index)
    try:
        grouped = frame.resample("W-MON").sum()
    except (TypeError, ValueError):  # non-datetime index
        return {}
    grouped = grouped[grouped["actual"] > 0]
    if len(grouped) < 2:
        return {}
    return regression_metrics(grouped["actual"].to_numpy(), grouped["predicted"].to_numpy())
