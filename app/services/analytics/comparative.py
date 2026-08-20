"""Comparative analytics: peer benchmarking across sectors and regions."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
from sqlalchemy import func, select

from app.extensions import db
from app.models import Business, Region, SalesRecord, Sector
from app.repositories import BusinessRepository, SalesRepository
from app.services.scoring.metrics import MetricsService
from app.services.scoring.rubric import DIMENSIONS
from app.utils.dates import split_window, today


class ComparativeAnalytics:
    def __init__(self) -> None:
        self.sales = SalesRepository()
        self.businesses = BusinessRepository()
        self.metrics_service = MetricsService()

    # -- peer positioning --------------------------------------------------
    def peer_position(self, business, window_days: int = 180) -> dict[str, Any]:
        peers = self.businesses.peers(business, limit=120)
        start, end = split_window(today(), window_days)

        own = self.metrics_service.compute(business, window_days)
        rows: list[dict[str, Any]] = []
        for peer in peers:
            totals = self.sales.totals(peer.id, start, end)
            if totals["records"] == 0:
                continue
            rows.append(
                {
                    "id": peer.id,
                    "revenue": totals["revenue"],
                    "gross_margin": (
                        totals["gross_profit"] / totals["revenue"] if totals["revenue"] else 0.0
                    ),
                    "average_daily_revenue": totals["average_daily_revenue"],
                    "health": peer.cached_health_score,
                    "region": peer.region.name if peer.region else None,
                }
            )

        cohort_size = len(rows)
        result: dict[str, Any] = {
            "sector": business.sector.name,
            "region": business.region.name,
            "cohort_size": cohort_size,
            "window_days": window_days,
            "has_cohort": cohort_size >= 3,
            "own": {
                "revenue": own.revenue,
                "gross_margin": own.gross_margin,
                "average_daily_revenue": own.average_daily_revenue,
                "health": business.cached_health_score,
            },
        }

        if cohort_size >= 3:
            for field in ("revenue", "gross_margin", "average_daily_revenue"):
                values = np.array([r[field] for r in rows], dtype=float)
                own_value = float(result["own"][field] or 0)
                result[field] = {
                    "own": round(own_value, 4),
                    "median": round(float(np.median(values)), 4),
                    "p25": round(float(np.percentile(values, 25)), 4),
                    "p75": round(float(np.percentile(values, 75)), 4),
                    "best": round(float(values.max()), 4),
                    "percentile": round(float((values < own_value).mean() * 100), 1),
                }
            health_values = np.array(
                [r["health"] for r in rows if r["health"] is not None], dtype=float
            )
            if len(health_values) >= 3 and business.cached_health_score is not None:
                result["health"] = {
                    "own": business.cached_health_score,
                    "median": round(float(np.median(health_values)), 1),
                    "percentile": round(
                        float((health_values < business.cached_health_score).mean() * 100), 1
                    ),
                    "cohort_size": int(len(health_values)),
                }
        else:
            result["note"] = (
                "Peer benchmarking becomes available once at least three comparable businesses "
                f"in {business.sector.name} are trading on the platform."
            )
        return result

    # -- platform-wide aggregates -----------------------------------------
    def sector_performance(self, window_days: int = 180) -> list[dict[str, Any]]:
        start, end = split_window(today(), window_days)
        stmt = (
            select(
                Sector.code,
                Sector.name,
                func.count(func.distinct(Business.id)).label("businesses"),
                func.coalesce(func.sum(SalesRecord.revenue), 0.0).label("revenue"),
                func.coalesce(func.sum(SalesRecord.cost_of_goods), 0.0).label("cogs"),
                func.coalesce(func.avg(Business.cached_health_score), 0.0).label("health"),
            )
            .select_from(Sector)
            .join(Business, Business.sector_id == Sector.id, isouter=True)
            .join(
                SalesRecord,
                (SalesRecord.business_id == Business.id)
                & (SalesRecord.transaction_date >= start)
                & (SalesRecord.transaction_date <= end),
                isouter=True,
            )
            .group_by(Sector.code, Sector.name)
            .order_by(func.coalesce(func.sum(SalesRecord.revenue), 0.0).desc())
        )
        rows = db.session.execute(stmt).all()
        return [
            {
                "sector_code": row.code,
                "sector": row.name,
                "businesses": int(row.businesses or 0),
                "revenue": round(float(row.revenue or 0), 2),
                "gross_margin": round(
                    100 * (float(row.revenue or 0) - float(row.cogs or 0)) / float(row.revenue), 2
                )
                if row.revenue
                else 0.0,
                "average_health": round(float(row.health or 0), 1),
            }
            for row in rows
        ]

    def regional_performance(self, window_days: int = 180) -> list[dict[str, Any]]:
        start, end = split_window(today(), window_days)
        stmt = (
            select(
                Region.code,
                Region.name,
                Region.province,
                func.count(func.distinct(Business.id)).label("businesses"),
                func.coalesce(func.sum(SalesRecord.revenue), 0.0).label("revenue"),
                func.coalesce(func.avg(Business.cached_health_score), 0.0).label("health"),
            )
            .select_from(Region)
            .join(Business, Business.region_id == Region.id, isouter=True)
            .join(
                SalesRecord,
                (SalesRecord.business_id == Business.id)
                & (SalesRecord.transaction_date >= start)
                & (SalesRecord.transaction_date <= end),
                isouter=True,
            )
            .group_by(Region.code, Region.name, Region.province)
            .order_by(func.coalesce(func.sum(SalesRecord.revenue), 0.0).desc())
        )
        return [
            {
                "region_code": row.code,
                "region": row.name,
                "province": row.province,
                "businesses": int(row.businesses or 0),
                "revenue": round(float(row.revenue or 0), 2),
                "average_health": round(float(row.health or 0), 1),
            }
            for row in db.session.execute(stmt).all()
        ]

    # -- self comparison ---------------------------------------------------
    def period_over_period(self, business, window_days: int = 90) -> dict[str, Any]:
        current = self.metrics_service.compute(business, window_days)
        previous_end = current.period_start
        previous = self.metrics_service.compute(business, window_days, as_of=previous_end)

        def _delta(a: float, b: float) -> dict[str, float]:
            change = a - b
            pct = (change / abs(b) * 100) if b else (0.0 if not a else 100.0)
            return {"current": round(a, 2), "previous": round(b, 2),
                    "change": round(change, 2), "change_pct": round(pct, 2)}

        return {
            "window_days": window_days,
            "current_period": f"{current.period_start:%d %b %Y} – {current.period_end:%d %b %Y}",
            "previous_period": f"{previous.period_start:%d %b %Y} – {previous.period_end:%d %b %Y}",
            "revenue": _delta(current.revenue, previous.revenue),
            "gross_profit": _delta(current.gross_profit, previous.gross_profit),
            "net_profit": _delta(current.net_profit, previous.net_profit),
            "customers": _delta(current.customers, previous.customers),
            "units": _delta(current.units_sold, previous.units_sold),
            "average_basket": _delta(current.average_basket, previous.average_basket),
            "gross_margin_pct": _delta(current.gross_margin * 100, previous.gross_margin * 100),
            "trading_days": _delta(current.trading_days, previous.trading_days),
        }

    def dimension_radar(self, business) -> list[dict[str, Any]]:
        """Own dimension scores against the sector average, for the radar chart."""
        from app.repositories import AssessmentRepository

        assessment = AssessmentRepository().latest(business.id)
        if assessment is None:
            return []
        peers = self.businesses.peers(business, limit=120)
        peer_ids = [p.id for p in peers]

        averages: dict[str, float] = {}
        if peer_ids:
            from app.models import ViabilityAssessment

            stmt = (
                select(
                    func.avg(ViabilityAssessment.financial_stability_score),
                    func.avg(ViabilityAssessment.growth_score),
                    func.avg(ViabilityAssessment.operational_score),
                    func.avg(ViabilityAssessment.market_score),
                    func.avg(ViabilityAssessment.management_score),
                    func.avg(100 - ViabilityAssessment.risk_score),
                )
                .where(ViabilityAssessment.business_id.in_(peer_ids))
            )
            row = db.session.execute(stmt).one_or_none()
            if row and row[0] is not None:
                averages = {
                    "financial_stability": float(row[0]),
                    "growth": float(row[1]),
                    "operational": float(row[2]),
                    "market": float(row[3]),
                    "management": float(row[4]),
                    "risk": float(row[5]),
                }

        own = {
            "financial_stability": assessment.financial_stability_score,
            "growth": assessment.growth_score,
            "operational": assessment.operational_score,
            "market": assessment.market_score,
            "management": assessment.management_score,
            "risk": 100 - assessment.risk_score,
        }
        return [
            {
                "dimension": key,
                "label": DIMENSIONS[key][0],
                "own": round(value, 1),
                "peer_average": round(averages.get(key), 1) if averages else None,
            }
            for key, value in own.items()
        ]
