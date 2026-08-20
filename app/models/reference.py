"""Reference (lookup) data: economic sectors, Zambian regions, seasonal factors."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, Float, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SeasonalFactorType


class Sector(BaseModel):
    """An economic sector an SME can operate in."""

    __tablename__ = "sectors"
    __serialize__ = (
        "id", "code", "name", "description", "typical_gross_margin",
        "typical_inventory_turnover", "icon", "sort_order",
    )

    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text())
    typical_gross_margin: Mapped[float] = mapped_column(Float, default=0.30, nullable=False)
    typical_inventory_turnover: Mapped[float] = mapped_column(Float, default=6.0, nullable=False)
    typical_expense_ratio: Mapped[float] = mapped_column(Float, default=0.62, nullable=False)
    seasonality_strength: Mapped[float] = mapped_column(Float, default=0.35, nullable=False)
    icon: Mapped[str] = mapped_column(String(40), default="store", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    businesses = relationship("Business", back_populates="sector")

    __table_args__ = (
        CheckConstraint("typical_gross_margin >= 0 AND typical_gross_margin <= 1",
                        name="ck_sector_margin_range"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Sector {self.code}>"


class Region(BaseModel):
    """A Zambian province / operating region."""

    __tablename__ = "regions"
    __serialize__ = ("id", "code", "name", "province", "capital", "population", "is_active")

    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    province: Mapped[str] = mapped_column(String(80), nullable=False)
    capital: Mapped[str | None] = mapped_column(String(80))
    population: Mapped[int | None] = mapped_column(Integer)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    economic_notes: Mapped[str | None] = mapped_column(Text())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    businesses = relationship("Business", back_populates="region")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Region {self.code}>"


class SeasonalFactor(BaseModel):
    """A recurring, date-anchored demand modifier.

    Zambian SMEs experience strongly localised demand cycles driven by
    traditional ceremonies, national holidays and the agricultural calendar.
    Each factor carries an impact multiplier which the forecasting kernel
    converts into an additive regressor.
    """

    __tablename__ = "seasonal_factors"
    __serialize__ = (
        "id", "name", "factor_type", "start_month", "start_day", "end_month",
        "end_day", "region_code", "sector_code", "impact_multiplier",
        "confidence", "description", "is_active",
    )

    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    factor_type: Mapped[str] = mapped_column(String(30), default=SeasonalFactorType.CEREMONY.value, nullable=False)
    start_month: Mapped[int] = mapped_column(Integer, nullable=False)
    start_day: Mapped[int] = mapped_column(Integer, nullable=False)
    end_month: Mapped[int] = mapped_column(Integer, nullable=False)
    end_day: Mapped[int] = mapped_column(Integer, nullable=False)
    region_code: Mapped[str] = mapped_column(String(40), default="national", nullable=False, index=True)
    sector_code: Mapped[str | None] = mapped_column(String(40), index=True)
    impact_multiplier: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)
    lead_days: Mapped[int] = mapped_column(Integer, default=7, nullable=False)
    lag_days: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    description: Mapped[str | None] = mapped_column(Text())
    source: Mapped[str | None] = mapped_column(String(200))
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    __table_args__ = (
        CheckConstraint("start_month BETWEEN 1 AND 12", name="ck_factor_start_month"),
        CheckConstraint("end_month BETWEEN 1 AND 12", name="ck_factor_end_month"),
        CheckConstraint("start_day BETWEEN 1 AND 31", name="ck_factor_start_day"),
        CheckConstraint("end_day BETWEEN 1 AND 31", name="ck_factor_end_day"),
        CheckConstraint("impact_multiplier > 0", name="ck_factor_multiplier_positive"),
        Index("ix_seasonal_factor_active_region", "is_active", "region_code"),
    )

    # -- behaviour --------------------------------------------------------
    def window_for_year(self, year: int) -> tuple[date, date]:
        """Materialise the factor's date window for a calendar year."""
        start = _safe_date(year, self.start_month, self.start_day)
        end_year = year if (self.end_month, self.end_day) >= (self.start_month, self.start_day) else year + 1
        end = _safe_date(end_year, self.end_month, self.end_day)
        return start, end

    def applies_to(self, when: date | datetime) -> bool:
        day = when.date() if isinstance(when, datetime) else when
        start, end = self.window_for_year(day.year)
        if start <= day <= end:
            return True
        # Handle windows that wrapped from the previous year.
        start_prev, end_prev = self.window_for_year(day.year - 1)
        return start_prev <= day <= end_prev

    def intensity(self, when: date | datetime) -> float:
        """Return 0..1 intensity including ramp-up and ramp-down shoulders."""
        day = when.date() if isinstance(when, datetime) else when
        for year in (day.year, day.year - 1):
            start, end = self.window_for_year(year)
            lead = start.toordinal() - self.lead_days
            lag = end.toordinal() + self.lag_days
            ordinal = day.toordinal()
            if lead <= ordinal <= lag:
                if start.toordinal() <= ordinal <= end.toordinal():
                    return 1.0
                if ordinal < start.toordinal():
                    span = max(self.lead_days, 1)
                    return round(1 - (start.toordinal() - ordinal) / (span + 1), 4)
                span = max(self.lag_days, 1)
                return round(1 - (ordinal - end.toordinal()) / (span + 1), 4)
        return 0.0

    def label(self) -> str:
        return f"{self.name} ({self.region_code.title()})"

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SeasonalFactor {self.name} x{self.impact_multiplier}>"


def _safe_date(year: int, month: int, day: int) -> date:
    """Clamp a day-of-month to the length of the month (handles 29 Feb)."""
    import calendar

    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day, last))


class SectorBenchmark(BaseModel):
    """Rolling aggregate statistics used by the comparative analytics engine."""

    __tablename__ = "sector_benchmarks"
    __serialize__ = (
        "id", "sector_code", "region_code", "period_start", "period_end",
        "median_monthly_revenue", "median_gross_margin", "median_growth_rate",
        "median_health_score", "sample_size",
    )

    sector_code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    region_code: Mapped[str] = mapped_column(String(40), default="national", nullable=False, index=True)
    period_start: Mapped[date] = mapped_column(nullable=False)
    period_end: Mapped[date] = mapped_column(nullable=False)
    median_monthly_revenue: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    p25_monthly_revenue: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    p75_monthly_revenue: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    median_gross_margin: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    median_growth_rate: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    median_health_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    __table_args__ = (
        Index("ix_benchmark_sector_region_period", "sector_code", "region_code", "period_end"),
    )
