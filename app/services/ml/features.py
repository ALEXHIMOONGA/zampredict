"""Feature engineering shared by the demand, viability and anomaly models."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

CALENDAR_FEATURES = [
    "day_of_week", "day_of_month", "week_of_year", "month", "quarter",
    "is_weekend", "is_month_start", "is_month_end", "days_since_start",
    "month_sin", "month_cos", "dow_sin", "dow_cos", "doy_sin", "doy_cos",
]

LAG_FEATURES = ["lag_1", "lag_7", "lag_14", "lag_28", "lag_365"]

ROLLING_FEATURES = [
    "roll_mean_7", "roll_mean_28", "roll_mean_91", "roll_std_7", "roll_std_28",
    "roll_max_28", "roll_min_28", "roll_median_28", "momentum_7_28",
]


@dataclass(slots=True)
class FeatureMatrix:
    X: pd.DataFrame
    y: pd.Series
    index: pd.DatetimeIndex
    feature_names: list[str]

    def __len__(self) -> int:
        return len(self.X)


def densify(frame: pd.DataFrame, value_column: str, date_column: str = "date") -> pd.DataFrame:
    """Return a gap-free daily series (missing trading days become zero)."""
    if frame.empty:
        return pd.DataFrame(columns=[date_column, value_column])
    work = frame.copy()
    work[date_column] = pd.to_datetime(work[date_column])
    work = work.groupby(date_column, as_index=False)[value_column].sum()
    full_index = pd.date_range(work[date_column].min(), work[date_column].max(), freq="D")
    work = work.set_index(date_column).reindex(full_index).rename_axis(date_column).reset_index()
    work[value_column] = work[value_column].astype(float).fillna(0.0)
    return work


def add_calendar_features(frame: pd.DataFrame, date_column: str = "date") -> pd.DataFrame:
    out = frame.copy()
    dates = pd.to_datetime(out[date_column])
    out["day_of_week"] = dates.dt.dayofweek
    out["day_of_month"] = dates.dt.day
    out["week_of_year"] = dates.dt.isocalendar().week.astype(int)
    out["month"] = dates.dt.month
    out["quarter"] = dates.dt.quarter
    out["is_weekend"] = (dates.dt.dayofweek >= 5).astype(int)
    out["is_month_start"] = dates.dt.is_month_start.astype(int)
    out["is_month_end"] = dates.dt.is_month_end.astype(int)
    out["days_since_start"] = (dates - dates.min()).dt.days

    # Cyclical encodings prevent the tree ensemble from treating December and
    # January as maximally distant.
    out["month_sin"] = np.sin(2 * np.pi * out["month"] / 12)
    out["month_cos"] = np.cos(2 * np.pi * out["month"] / 12)
    out["dow_sin"] = np.sin(2 * np.pi * out["day_of_week"] / 7)
    out["dow_cos"] = np.cos(2 * np.pi * out["day_of_week"] / 7)
    doy = dates.dt.dayofyear
    out["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
    out["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
    return out


def add_lag_features(frame: pd.DataFrame, value_column: str) -> pd.DataFrame:
    out = frame.copy()
    series = out[value_column].astype(float)
    for lag in (1, 7, 14, 28, 365):
        column = f"lag_{lag}"
        out[column] = series.shift(lag) if len(series) > lag else np.nan
    return out


def add_rolling_features(frame: pd.DataFrame, value_column: str) -> pd.DataFrame:
    out = frame.copy()
    series = out[value_column].astype(float).shift(1)  # shift to avoid leakage
    out["roll_mean_7"] = series.rolling(7, min_periods=2).mean()
    out["roll_mean_28"] = series.rolling(28, min_periods=4).mean()
    out["roll_mean_91"] = series.rolling(91, min_periods=10).mean()
    out["roll_std_7"] = series.rolling(7, min_periods=2).std()
    out["roll_std_28"] = series.rolling(28, min_periods=4).std()
    out["roll_max_28"] = series.rolling(28, min_periods=4).max()
    out["roll_min_28"] = series.rolling(28, min_periods=4).min()
    out["roll_median_28"] = series.rolling(28, min_periods=4).median()
    out["momentum_7_28"] = out["roll_mean_7"] / out["roll_mean_28"].replace(0, np.nan)
    return out


def build_supervised_matrix(
    daily: pd.DataFrame,
    value_column: str,
    *,
    seasonality_frame: pd.DataFrame | None = None,
    date_column: str = "date",
    dropna: bool = True,
) -> FeatureMatrix:
    """Assemble the full design matrix for a tree-based regressor."""
    frame = densify(daily, value_column, date_column)
    frame = add_calendar_features(frame, date_column)
    frame = add_lag_features(frame, value_column)
    frame = add_rolling_features(frame, value_column)

    if seasonality_frame is not None and not seasonality_frame.empty:
        seasonality = seasonality_frame.copy()
        seasonality.index = pd.to_datetime(seasonality.index)
        frame = frame.merge(
            seasonality, how="left", left_on=date_column, right_index=True
        )
        frame[seasonality.columns] = frame[seasonality.columns].fillna(0.0)

    frame = frame.replace([np.inf, -np.inf], np.nan)
    if dropna:
        essential = [c for c in ("lag_1", "lag_7", "roll_mean_7") if c in frame.columns]
        frame = frame.dropna(subset=essential)
    frame = frame.fillna(0.0)

    exclude = {date_column, value_column}
    feature_names = [c for c in frame.columns if c not in exclude]
    index = pd.DatetimeIndex(frame[date_column])
    return FeatureMatrix(
        X=frame[feature_names].astype(float).reset_index(drop=True),
        y=frame[value_column].astype(float).reset_index(drop=True),
        index=index,
        feature_names=feature_names,
    )


def build_future_matrix(
    history: pd.DataFrame,
    value_column: str,
    future_index: pd.DatetimeIndex,
    feature_names: list[str],
    *,
    seasonality_frame: pd.DataFrame | None = None,
    date_column: str = "date",
) -> pd.DataFrame:
    """Recursive multi-step feature construction for the forecast horizon.

    Lag and rolling features for day *t+k* depend on predictions made for
    *t+1..t+k-1*, so the caller feeds each prediction back in via
    :func:`append_prediction`.
    """
    frame = densify(history, value_column, date_column)
    future = pd.DataFrame({date_column: future_index, value_column: np.nan})
    combined = pd.concat([frame, future], ignore_index=True)
    combined = add_calendar_features(combined, date_column)
    if seasonality_frame is not None and not seasonality_frame.empty:
        seasonality = seasonality_frame.copy()
        seasonality.index = pd.to_datetime(seasonality.index)
        combined = combined.merge(seasonality, how="left", left_on=date_column, right_index=True)
        for column in seasonality.columns:
            combined[column] = combined[column].fillna(0.0)
    for name in feature_names:
        if name not in combined.columns:
            combined[name] = 0.0
    return combined


def recursive_forecast(
    model,
    history: pd.DataFrame,
    value_column: str,
    future_index: pd.DatetimeIndex,
    feature_names: list[str],
    *,
    seasonality_frame: pd.DataFrame | None = None,
    date_column: str = "date",
) -> np.ndarray:
    """Roll a fitted regressor forward one day at a time."""
    combined = build_future_matrix(
        history, value_column, future_index, feature_names,
        seasonality_frame=seasonality_frame, date_column=date_column,
    )
    values = combined[value_column].astype(float).to_numpy()
    n_history = len(values) - len(future_index)
    predictions = np.zeros(len(future_index), dtype=float)

    for step in range(len(future_index)):
        position = n_history + step
        row = combined.iloc[position].copy()
        series = pd.Series(values[:position], dtype=float)
        for lag in (1, 7, 14, 28, 365):
            row[f"lag_{lag}"] = series.iloc[-lag] if len(series) >= lag else float(series.mean() or 0)
        for window, label in ((7, "roll_mean_7"), (28, "roll_mean_28"), (91, "roll_mean_91")):
            tail = series.iloc[-window:] if len(series) else pd.Series([0.0])
            row[label] = float(tail.mean()) if len(tail) else 0.0
        for window, label in ((7, "roll_std_7"), (28, "roll_std_28")):
            tail = series.iloc[-window:] if len(series) else pd.Series([0.0])
            row[label] = float(tail.std(ddof=0)) if len(tail) > 1 else 0.0
        tail28 = series.iloc[-28:] if len(series) else pd.Series([0.0])
        row["roll_max_28"] = float(tail28.max()) if len(tail28) else 0.0
        row["roll_min_28"] = float(tail28.min()) if len(tail28) else 0.0
        row["roll_median_28"] = float(tail28.median()) if len(tail28) else 0.0
        denominator = row["roll_mean_28"] or np.nan
        row["momentum_7_28"] = float(row["roll_mean_7"] / denominator) if denominator else 1.0

        features = pd.DataFrame([row[feature_names].astype(float).to_dict()])
        prediction = float(model.predict(features)[0])
        prediction = max(prediction, 0.0)
        predictions[step] = prediction
        values[position] = prediction

    return predictions
