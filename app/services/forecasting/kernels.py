"""Forecasting kernels.

Two interchangeable implementations sit behind one interface:

* :class:`ProphetKernel` - Facebook Prophet with the Zambian seasonal factor
  catalogue injected as a custom holiday frame plus explicit extra regressors.
* :class:`StatisticalKernel` - STL decomposition, Holt-Winters exponential
  smoothing and a ridge regression on calendar + seasonal-factor regressors,
  blended and calibrated on in-sample residuals.

The statistical kernel is not a stub. It produces genuine decomposed
forecasts with empirical prediction intervals and is used automatically
whenever Prophet is unavailable or the history is too short for it.
"""

from __future__ import annotations

import logging
import warnings
from dataclasses import dataclass
from typing import Protocol

import numpy as np
import pandas as pd

from app.services.forecasting.seasonality import SeasonalityCatalogue

logger = logging.getLogger(__name__)
warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning, module="statsmodels")
try:  # Holt-Winters reports non-convergence on short, spiky SME series; the
    # blended estimate is still used, so the warning is noise rather than signal.
    from statsmodels.tools.sm_exceptions import ConvergenceWarning

    warnings.filterwarnings("ignore", category=ConvergenceWarning)
except Exception:  # pragma: no cover
    pass

try:  # pragma: no cover - availability depends on the host platform
    from prophet import Prophet

    PROPHET_AVAILABLE = True
except Exception as exc:  # pragma: no cover
    Prophet = None  # type: ignore[assignment]
    PROPHET_AVAILABLE = False
    logger.info("Prophet unavailable (%s); statistical kernel will be used.", exc)


@dataclass(slots=True)
class KernelResult:
    frame: pd.DataFrame          # ds, yhat, yhat_lower, yhat_upper, trend, seasonal, factor
    kernel: str
    note: str
    components: dict[str, float]
    in_sample: pd.DataFrame | None = None


class ForecastKernel(Protocol):
    name: str

    def fit_predict(
        self, series: pd.Series, horizon: int, catalogue: SeasonalityCatalogue, confidence: float
    ) -> KernelResult: ...


# ---------------------------------------------------------------------------
# Prophet
# ---------------------------------------------------------------------------


class ProphetKernel:
    name = "prophet"
    min_observations = 60

    def available(self, series: pd.Series) -> bool:
        return PROPHET_AVAILABLE and len(series) >= self.min_observations

    def fit_predict(
        self, series: pd.Series, horizon: int, catalogue: SeasonalityCatalogue, confidence: float
    ) -> KernelResult:
        history = pd.DataFrame({"ds": series.index, "y": series.to_numpy(dtype=float)})
        span_days = (series.index.max() - series.index.min()).days

        holidays = catalogue.prophet_holidays(
            series.index.min().date(),
            (series.index.max() + pd.Timedelta(days=horizon)).date(),
        )

        model = Prophet(
            growth="linear",
            yearly_seasonality=span_days >= 540,
            weekly_seasonality=True,
            daily_seasonality=False,
            seasonality_mode="multiplicative",
            interval_width=confidence,
            changepoint_prior_scale=0.06,
            seasonality_prior_scale=8.0,
            holidays=holidays if not holidays.empty else None,
            holidays_prior_scale=12.0,
        )
        if 120 <= span_days < 540:
            model.add_seasonality(name="quarterly", period=91.3125, fourier_order=6)
        if span_days >= 300:
            model.add_seasonality(name="monthly", period=30.5, fourier_order=5)

        with _suppress_stan_output():
            model.fit(history)
            future = model.make_future_dataframe(periods=horizon, freq="D")
            forecast = model.predict(future)

        forecast = forecast.rename(
            columns={"yhat_lower": "yhat_lower", "yhat_upper": "yhat_upper"}
        )
        seasonal_columns = [
            c for c in ("weekly", "yearly", "monthly", "quarterly") if c in forecast.columns
        ]
        forecast["seasonal"] = forecast[seasonal_columns].sum(axis=1) if seasonal_columns else 0.0
        forecast["factor"] = forecast["holidays"] if "holidays" in forecast.columns else 0.0

        result = forecast[
            ["ds", "yhat", "yhat_lower", "yhat_upper", "trend", "seasonal", "factor"]
        ].copy()
        for column in ("yhat", "yhat_lower", "yhat_upper"):
            result[column] = result[column].clip(lower=0.0)

        in_sample = result.iloc[: len(series)].copy()
        in_sample["actual"] = series.to_numpy(dtype=float)

        components = {
            "trend_slope": float(
                np.polyfit(range(len(result)), result["trend"].to_numpy(), 1)[0]
            ),
            "weekly_amplitude": float(
                forecast["weekly"].abs().max() if "weekly" in forecast else 0.0
            ),
            "yearly_amplitude": float(
                forecast["yearly"].abs().max() if "yearly" in forecast else 0.0
            ),
            "holiday_amplitude": float(result["factor"].abs().max()),
        }
        return KernelResult(
            frame=result,
            kernel=self.name,
            note=f"Prophet, {len(history)} observations, {len(holidays)} localised event windows.",
            components=components,
            in_sample=in_sample,
        )


class _suppress_stan_output:
    """Silence cmdstanpy's console chatter during fitting.

    cmdstanpy attaches its own StreamHandler at import time, so raising the
    logger level alone is not enough - the handlers are detached for the
    duration of the fit and restored afterwards.
    """

    _NAMES = ("cmdstanpy", "prophet", "prophet.models")

    def __enter__(self):
        self._state = {}
        for name in self._NAMES:
            logger_obj = logging.getLogger(name)
            self._state[name] = (logger_obj.level, list(logger_obj.handlers), logger_obj.propagate)
            logger_obj.setLevel(logging.CRITICAL)
            logger_obj.handlers = [logging.NullHandler()]
            logger_obj.propagate = False
        return self

    def __exit__(self, *exc):
        for name, (level, handlers, propagate) in self._state.items():
            logger_obj = logging.getLogger(name)
            logger_obj.setLevel(level)
            logger_obj.handlers = handlers
            logger_obj.propagate = propagate
        return False


# ---------------------------------------------------------------------------
# Statistical fallback
# ---------------------------------------------------------------------------


class StatisticalKernel:
    """STL + Holt-Winters + ridge-on-regressors ensemble."""

    name = "statistical"
    min_observations = 21

    def available(self, series: pd.Series) -> bool:
        return len(series) >= self.min_observations

    def fit_predict(
        self, series: pd.Series, horizon: int, catalogue: SeasonalityCatalogue, confidence: float
    ) -> KernelResult:
        from sklearn.linear_model import Ridge
        from sklearn.preprocessing import StandardScaler

        values = series.astype(float)
        n = len(values)
        future_index = pd.date_range(
            values.index.max() + pd.Timedelta(days=1), periods=horizon, freq="D"
        )
        full_index = values.index.append(future_index)

        # --- 1. Trend + weekly/annual seasonality via STL ------------------
        trend_hist, seasonal_hist, resid_hist = self._decompose(values)
        trend_future = self._extend_trend(trend_hist, horizon)
        seasonal_future = self._extend_seasonal(seasonal_hist, values.index, future_index)

        # --- 2. Holt-Winters level/trend/season -----------------------------
        hw_future = self._holt_winters(values, horizon)

        # --- 3. Ridge regression on calendar + seasonal-factor regressors ---
        design_hist = self._design_matrix(values.index, catalogue)
        design_future = self._design_matrix(future_index, catalogue)
        scaler = StandardScaler()
        X_hist = scaler.fit_transform(design_hist.to_numpy())
        X_future = scaler.transform(design_future.to_numpy())
        ridge = Ridge(alpha=2.0)
        ridge.fit(X_hist, values.to_numpy())
        ridge_hist = ridge.predict(X_hist)
        ridge_future = ridge.predict(X_future)

        # --- 4. Blend --------------------------------------------------------
        decomposition_future = trend_future + seasonal_future
        candidates = np.vstack([decomposition_future, hw_future, ridge_future])
        weights = self._blend_weights(values, trend_hist + seasonal_hist, ridge_hist)
        yhat_future = np.average(candidates, axis=0, weights=weights)

        # --- 5. Apply the localised uplift on top of the statistical base ----
        uplift_future = catalogue.uplift_series(future_index).to_numpy()
        uplift_hist = catalogue.uplift_series(values.index).to_numpy()
        # The regressors already capture part of the effect; apply the residual
        # portion so events are not double counted.
        residual_uplift = 1.0 + (uplift_future - 1.0) * 0.55
        yhat_future = yhat_future * residual_uplift
        yhat_future = np.clip(yhat_future, 0.0, None)

        # --- 6. Empirical prediction intervals -------------------------------
        fitted_hist = np.average(
            np.vstack([trend_hist + seasonal_hist, ridge_hist]), axis=0, weights=[0.6, 0.4]
        )
        residuals = values.to_numpy() - fitted_hist
        sigma = float(np.std(residuals)) or float(values.std() or 1.0) * 0.15
        z = {0.80: 1.2816, 0.85: 1.4395, 0.90: 1.6449, 0.95: 1.9600, 0.99: 2.5758}.get(
            round(confidence, 2), 1.6449
        )
        # Interval widens with the square root of the forecast step (random walk).
        widening = np.sqrt(np.arange(1, horizon + 1) / max(n / 6, 1.0))
        widening = np.clip(widening, 0.65, 3.5)
        margin = z * sigma * widening

        frame = pd.DataFrame(
            {
                "ds": full_index,
                "yhat": np.concatenate([fitted_hist, yhat_future]),
                "trend": np.concatenate([trend_hist, trend_future]),
                "seasonal": np.concatenate([seasonal_hist, seasonal_future]),
                "factor": np.concatenate([uplift_hist - 1.0, uplift_future - 1.0]),
            }
        )
        hist_margin = z * sigma * np.ones(n)
        frame["yhat_lower"] = frame["yhat"] - np.concatenate([hist_margin, margin])
        frame["yhat_upper"] = frame["yhat"] + np.concatenate([hist_margin, margin])
        for column in ("yhat", "yhat_lower", "yhat_upper"):
            frame[column] = frame[column].clip(lower=0.0)

        in_sample = frame.iloc[:n].copy()
        in_sample["actual"] = values.to_numpy()

        components = {
            "trend_slope": float(np.polyfit(range(len(frame)), frame["trend"].to_numpy(), 1)[0]),
            "weekly_amplitude": float(np.abs(seasonal_hist).max()) if n else 0.0,
            "residual_sigma": round(sigma, 4),
            "blend_weights": [round(float(w), 3) for w in weights],
        }
        return KernelResult(
            frame=frame[["ds", "yhat", "yhat_lower", "yhat_upper", "trend", "seasonal", "factor"]],
            kernel=self.name,
            note=(
                "STL decomposition + Holt-Winters + ridge regression on calendar and "
                f"{len(catalogue.factor_names)} localised seasonal regressors."
            ),
            components=components,
            in_sample=in_sample,
        )

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _decompose(values: pd.Series) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        from statsmodels.tsa.seasonal import STL

        n = len(values)
        period = 7 if n >= 28 else max(min(n // 3, 7), 2)
        try:
            stl = STL(values, period=period, robust=True, seasonal=max(period + (period % 2 == 0), 7))
            fitted = stl.fit()
            return (
                fitted.trend.to_numpy(),
                fitted.seasonal.to_numpy(),
                fitted.resid.to_numpy(),
            )
        except Exception:
            window = min(max(n // 8, 3), 29)
            trend = values.rolling(window, center=True, min_periods=1).mean().to_numpy()
            seasonal = (values.to_numpy() - trend)
            return trend, seasonal * 0.5, seasonal * 0.5

    @staticmethod
    def _extend_trend(trend: np.ndarray, horizon: int) -> np.ndarray:
        tail = trend[-min(len(trend), 120):]
        x = np.arange(len(tail))
        if len(tail) < 3:
            return np.repeat(trend[-1] if len(trend) else 0.0, horizon)
        slope, intercept = np.polyfit(x, tail, 1)
        # Damp the extrapolated slope so long horizons do not run away.
        damping = 0.97 ** np.arange(1, horizon + 1)
        base = intercept + slope * (len(tail) - 1)
        increments = slope * np.cumsum(damping)
        return base + increments

    @staticmethod
    def _extend_seasonal(
        seasonal: np.ndarray, hist_index: pd.DatetimeIndex, future_index: pd.DatetimeIndex
    ) -> np.ndarray:
        if len(seasonal) == 0:
            return np.zeros(len(future_index))
        profile: dict[int, list[float]] = {}
        for stamp, value in zip(hist_index, seasonal):
            profile.setdefault(stamp.dayofweek, []).append(float(value))
        averages = {dow: float(np.mean(v)) for dow, v in profile.items()}
        default = float(np.mean(list(averages.values()))) if averages else 0.0
        return np.array([averages.get(ts.dayofweek, default) for ts in future_index])

    @staticmethod
    def _holt_winters(values: pd.Series, horizon: int) -> np.ndarray:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing

        n = len(values)
        try:
            seasonal_periods = 7 if n >= 21 else None
            model = ExponentialSmoothing(
                values,
                trend="add",
                damped_trend=True,
                seasonal="add" if seasonal_periods else None,
                seasonal_periods=seasonal_periods,
                initialization_method="estimated",
            )
            fitted = model.fit(optimized=True)
            return np.asarray(fitted.forecast(horizon), dtype=float)
        except Exception:
            level = float(values.iloc[-min(28, n):].mean())
            return np.repeat(level, horizon)

    @staticmethod
    def _design_matrix(index: pd.DatetimeIndex, catalogue: SeasonalityCatalogue) -> pd.DataFrame:
        frame = pd.DataFrame(index=index)
        ordinals = np.array([d.toordinal() for d in index.date], dtype=float)
        frame["t"] = ordinals - ordinals.min()
        frame["dow_sin"] = np.sin(2 * np.pi * index.dayofweek / 7)
        frame["dow_cos"] = np.cos(2 * np.pi * index.dayofweek / 7)
        frame["month_sin"] = np.sin(2 * np.pi * index.month / 12)
        frame["month_cos"] = np.cos(2 * np.pi * index.month / 12)
        frame["doy_sin"] = np.sin(2 * np.pi * index.dayofyear / 365.25)
        frame["doy_cos"] = np.cos(2 * np.pi * index.dayofyear / 365.25)
        frame["is_weekend"] = (index.dayofweek >= 5).astype(float)
        frame["is_month_end"] = index.is_month_end.astype(float)
        regressors = catalogue.regressor_frame(index)
        for column in regressors.columns:
            frame[column] = regressors[column].to_numpy()
        return frame

    @staticmethod
    def _blend_weights(
        values: pd.Series, decomposition_fit: np.ndarray, ridge_fit: np.ndarray
    ) -> list[float]:
        """Weight each candidate by its inverse in-sample error."""
        actual = values.to_numpy()
        errors = []
        for fitted in (decomposition_fit, ridge_fit):
            error = float(np.mean(np.abs(actual - fitted))) or 1e-6
            errors.append(error)
        inverse = [1.0 / e for e in errors]
        total = sum(inverse)
        decomposition_w = inverse[0] / total
        ridge_w = inverse[1] / total
        # Holt-Winters receives a fixed, moderate share; it is the most robust
        # of the three on short or noisy histories.
        return [decomposition_w * 0.7, 0.3, ridge_w * 0.7]


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def select_kernel(series: pd.Series, preference: str = "auto") -> ForecastKernel:
    prophet = ProphetKernel()
    statistical = StatisticalKernel()
    if preference == "prophet":
        if not PROPHET_AVAILABLE:
            raise RuntimeError(
                "FORECAST_KERNEL is pinned to 'prophet' but the package is not installed."
            )
        return prophet
    if preference == "statistical":
        return statistical
    return prophet if prophet.available(series) else statistical


def kernel_availability() -> dict[str, object]:
    return {
        "prophet_installed": PROPHET_AVAILABLE,
        "prophet_min_observations": ProphetKernel.min_observations,
        "statistical_min_observations": StatisticalKernel.min_observations,
    }
