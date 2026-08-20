"""Localised seasonality: turning Zambian ceremonies, holidays and the
agricultural calendar into model-ready regressors.

This is the component that differentiates ZamPredict from a generic
time-series tool. Off-the-shelf holiday sets do not contain Kuomboka, Ncwala,
Likumbi Lya Mize or the Zambian planting/harvest cycle, and those events move
SME demand by 40-120% in the affected provinces.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.models import SeasonalFactor
from app.repositories import SeasonalFactorRepository


@dataclass(slots=True)
class FactorWindow:
    """A materialised occurrence of a seasonal factor."""

    name: str
    factor_type: str
    region_code: str
    start: date
    end: date
    multiplier: float
    confidence: float
    lead_days: int
    lag_days: int

    @property
    def uplift(self) -> float:
        """Additive uplift expressed as a fraction of baseline (0.6 = +60%)."""
        return self.multiplier - 1.0

    @property
    def label(self) -> str:
        return self.name

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "type": self.factor_type,
            "region": self.region_code,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "multiplier": round(self.multiplier, 3),
            "uplift_pct": round(self.uplift * 100, 1),
            "confidence": round(self.confidence, 2),
        }


class SeasonalityCatalogue:
    """Loads the factors relevant to a business and materialises them by year."""

    def __init__(self, factors: list[SeasonalFactor]):
        self.factors = [f for f in factors if f.is_active]

    @classmethod
    def for_business(cls, business) -> "SeasonalityCatalogue":
        repo = SeasonalFactorRepository()
        factors = repo.active_for(business.region.code, business.sector.code)
        # Region-specific factors take precedence over the national duplicate
        # of the same name (e.g. a provincial Christmas trading pattern).
        seen: dict[str, SeasonalFactor] = {}
        for factor in factors:
            key = factor.name.lower()
            if key not in seen or factor.region_code != "national":
                seen[key] = factor
        return cls(list(seen.values()))

    def windows(self, start: date, end: date) -> list[FactorWindow]:
        """Every factor occurrence overlapping [start, end]."""
        occurrences: list[FactorWindow] = []
        for year in range(start.year - 1, end.year + 2):
            for factor in self.factors:
                win_start, win_end = factor.window_for_year(year)
                if win_end + timedelta(days=factor.lag_days) < start:
                    continue
                if win_start - timedelta(days=factor.lead_days) > end:
                    continue
                occurrences.append(
                    FactorWindow(
                        name=factor.name,
                        factor_type=factor.factor_type,
                        region_code=factor.region_code,
                        start=win_start,
                        end=win_end,
                        multiplier=factor.impact_multiplier,
                        confidence=factor.confidence,
                        lead_days=factor.lead_days,
                        lag_days=factor.lag_days,
                    )
                )
        return sorted(occurrences, key=lambda w: w.start)

    # -- regressor construction -------------------------------------------
    def regressor_frame(self, index: pd.DatetimeIndex) -> pd.DataFrame:
        """One column per factor holding its 0..1 intensity on each date."""
        if len(index) == 0:
            return pd.DataFrame(index=index)
        start, end = index.min().date(), index.max().date()
        frame = pd.DataFrame(index=index)
        occurrences = self.windows(start, end)
        for factor in self.factors:
            column = _column_name(factor.name)
            series = np.zeros(len(index), dtype=float)
            for window in occurrences:
                if window.name != factor.name:
                    continue
                series = np.maximum(series, _intensity_curve(index, window))
            frame[column] = series
        return frame

    def uplift_series(self, index: pd.DatetimeIndex) -> pd.Series:
        """Combined multiplicative uplift for each date (1.0 = no effect)."""
        if len(index) == 0:
            return pd.Series(dtype=float)
        total = pd.Series(1.0, index=index)
        for window in self.windows(index.min().date(), index.max().date()):
            intensity = _intensity_curve(index, window)
            total *= 1.0 + intensity * window.uplift * window.confidence
        return total

    def labels_by_date(self, index: pd.DatetimeIndex) -> dict[pd.Timestamp, list[str]]:
        labels: dict[pd.Timestamp, list[str]] = {}
        if len(index) == 0:
            return labels
        for window in self.windows(index.min().date(), index.max().date()):
            intensity = _intensity_curve(index, window)
            for stamp, value in zip(index, intensity):
                if value > 0.15:
                    labels.setdefault(stamp, []).append(window.name)
        return labels

    def prophet_holidays(self, start: date, end: date) -> pd.DataFrame:
        """Holiday frame in the schema Prophet expects."""
        rows = []
        for window in self.windows(start, end):
            span = (window.end - window.start).days
            rows.append(
                {
                    "holiday": _column_name(window.name),
                    "ds": pd.Timestamp(window.start),
                    "lower_window": -int(window.lead_days),
                    "upper_window": int(span + window.lag_days),
                }
            )
        if not rows:
            return pd.DataFrame(columns=["holiday", "ds", "lower_window", "upper_window"])
        return pd.DataFrame(rows)

    def summary(self, start: date, end: date, top: int = 8) -> list[dict]:
        windows = self.windows(start, end)
        ranked = sorted(windows, key=lambda w: abs(w.uplift), reverse=True)
        seen: set[str] = set()
        result = []
        for window in ranked:
            if window.name in seen:
                continue
            seen.add(window.name)
            result.append(window.to_dict())
            if len(result) >= top:
                break
        return result

    @property
    def factor_names(self) -> list[str]:
        return [f.name for f in self.factors]


def _column_name(name: str) -> str:
    return "sf_" + "".join(ch if ch.isalnum() else "_" for ch in name.lower()).strip("_")


def _intensity_curve(index: pd.DatetimeIndex, window: FactorWindow) -> np.ndarray:
    """Trapezoidal intensity: ramp up, plateau across the event, ramp down."""
    ordinals = np.array([d.toordinal() for d in index.date])
    start_o, end_o = window.start.toordinal(), window.end.toordinal()
    lead = max(window.lead_days, 1)
    lag = max(window.lag_days, 1)

    curve = np.zeros(len(index), dtype=float)
    plateau = (ordinals >= start_o) & (ordinals <= end_o)
    curve[plateau] = 1.0

    ramp_up = (ordinals >= start_o - lead) & (ordinals < start_o)
    curve[ramp_up] = 1.0 - (start_o - ordinals[ramp_up]) / (lead + 1)

    ramp_down = (ordinals > end_o) & (ordinals <= end_o + lag)
    curve[ramp_down] = 1.0 - (ordinals[ramp_down] - end_o) / (lag + 1)

    return np.clip(curve, 0.0, 1.0)
