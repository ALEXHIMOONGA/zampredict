"""Composite scoring: business health, viability, risk and sub-dimensions."""

from __future__ import annotations

from typing import Any

import numpy as np

from app.extensions import db
from app.models import ScoreBand, ScoreComponent, ViabilityAssessment, utcnow
from app.repositories import AssessmentRepository, BusinessRepository
from app.services.audit_service import AuditService
from app.services.ml.viability_model import ViabilityModel
from app.services.scoring.metrics import BusinessMetrics, MetricsService
from app.services.scoring.rubric import DIMENSIONS
from app.utils.errors import InsufficientDataError


class ViabilityService:
    """Turns raw metrics into explainable scores and persists the assessment."""

    def __init__(self) -> None:
        self.metrics_service = MetricsService()
        self.assessments = AssessmentRepository()
        self.businesses = BusinessRepository()
        self.survival = ViabilityModel()

    # -- public ------------------------------------------------------------
    def assess(
        self,
        business,
        *,
        window_days: int = 180,
        persist: bool = True,
        requested_by=None,
    ) -> ViabilityAssessment:
        from flask import current_app

        metrics = self.metrics_service.compute(business, window_days)
        minimum = current_app.config["MIN_RECORDS_FOR_VIABILITY"]
        if metrics.record_count < minimum:
            raise InsufficientDataError(
                f"At least {minimum} sales records are required before a viability "
                f"assessment can be produced. You have {metrics.record_count}.",
                required=minimum,
                available=metrics.record_count,
            )

        dimension_scores, components = self._score_dimensions(metrics)
        health, health_caps = self._composite(dimension_scores, metrics)
        survival = self.survival.predict_survival(business)
        viability = self._viability(health, dimension_scores, metrics, survival)
        confidence = self._confidence(metrics, survival)

        assessment = ViabilityAssessment(
            business_id=business.id,
            requested_by_id=getattr(requested_by, "id", None),
            assessed_at=utcnow(),
            window_days=window_days,
            health_score=round(health, 2),
            viability_score=round(viability, 2),
            risk_score=round(100 - dimension_scores["risk"], 2),
            growth_score=round(dimension_scores["growth"], 2),
            financial_stability_score=round(dimension_scores["financial_stability"], 2),
            management_score=round(dimension_scores["management"], 2),
            operational_score=round(dimension_scores["operational"], 2),
            market_score=round(dimension_scores["market"], 2),
            band=ScoreBand.from_score(health).value,
            confidence=round(confidence, 3),
            survival_probability_12m=(
                round(survival["probability"], 4) if survival else None
            ),
            metrics=metrics.to_dict(),
            recommendations=self._recommendations(metrics, dimension_scores, components),
        )
        assessment.summary = self._summary(
            business, assessment, metrics, dimension_scores, survival, health_caps
        )
        assessment.components = components

        if persist:
            db.session.add(assessment)
            db.session.flush()
            business.cached_health_score = assessment.health_score
            business.cached_viability_score = assessment.viability_score
            business.cached_score_band = assessment.band
            business.cached_scored_at = assessment.assessed_at
            AuditService.record(
                "score",
                actor=requested_by,
                entity_type="ViabilityAssessment",
                entity_id=assessment.id,
                description=(
                    f"Scored {business.display_name}: health {assessment.health_score:.0f}, "
                    f"viability {assessment.viability_score:.0f} ({assessment.band})"
                ),
            )
            AuditService.activity(
                f"Business health assessed at {assessment.health_score:.0f}/100 "
                f"({ScoreBand.from_score(assessment.health_score).label})",
                user=requested_by,
                business=business,
                action="score",
                entity_type="ViabilityAssessment",
                entity_id=assessment.id,
                icon="gauge",
            )
            db.session.commit()
        return assessment

    # -- scoring -----------------------------------------------------------
    @staticmethod
    def _score_dimensions(
        metrics: BusinessMetrics,
    ) -> tuple[dict[str, float], list[ScoreComponent]]:
        dimension_scores: dict[str, float] = {}
        components: list[ScoreComponent] = []
        order = 0

        for key, (label, indicators, _) in DIMENSIONS.items():
            total_weight = sum(i.weight for i in indicators) or 1.0
            weighted = 0.0
            for indicator in indicators:
                raw, score = indicator.score(metrics)
                contribution = score * indicator.weight / total_weight
                weighted += contribution
                components.append(
                    ScoreComponent(
                        dimension=key,
                        label=indicator.label,
                        score=round(score, 2),
                        weight=round(indicator.weight / total_weight, 4),
                        contribution=round(contribution, 2),
                        value=round(raw, 4),
                        unit=indicator.unit,
                        benchmark=indicator.benchmark,
                        direction=indicator.direction,
                        explanation=indicator.explain(raw, score),
                        sort_order=order,
                    )
                )
                order += 1
            dimension_scores[key] = round(weighted, 2)
        return dimension_scores, components

    @staticmethod
    def _composite(
        dimension_scores: dict[str, float], metrics: BusinessMetrics
    ) -> tuple[float, list[str]]:
        """Weighted composite, with ceilings that no strong dimension may mask.

        A business can be operationally excellent and still be failing. Without
        these ceilings, high scores on trading consistency, data discipline and
        gross margin can lift an out-of-cash, loss-making business into the
        'stable' band, which would be actively misleading.
        """
        total_weight = sum(weight for _, _, weight in DIMENSIONS.values())
        total = sum(
            dimension_scores[key] * weight for key, (_, _, weight) in DIMENSIONS.items()
        )
        score = max(0.0, min(100.0, total / total_weight))

        caps: list[str] = []
        if metrics.cash_out and metrics.monthly_burn > 0:
            score = min(score, 42.0)
            caps.append(
                "Capped at 42: the estimated cash position is exhausted while the business is "
                "still burning cash each month."
            )
        elif metrics.cash_runway_months < 1.5 and metrics.monthly_burn > 0:
            score = min(score, 48.0)
            caps.append(
                f"Capped at 48: cash cover is only {metrics.cash_runway_months:.1f} months at the "
                "current burn rate."
            )
        if metrics.net_margin < -0.15:
            score = min(score, 50.0)
            caps.append(
                f"Capped at 50: the business is running a {abs(metrics.net_margin) * 100:.0f}% net loss."
            )
        if metrics.data_recency_days > 120:
            score = min(score, 62.0)
            caps.append(
                f"Capped at 62: the most recent record is {metrics.data_recency_days} days old, so "
                "the assessment cannot describe the current position."
            )
        return score, caps

    @staticmethod
    def _viability(
        health: float,
        dimensions: dict[str, float],
        metrics: BusinessMetrics,
        survival: dict[str, Any] | None,
    ) -> float:
        """Forward-looking score: health, weighted toward survival evidence."""
        # Base: health with financial stability and risk resilience emphasised.
        base = (
            health * 0.50
            + dimensions["financial_stability"] * 0.22
            + dimensions["risk"] * 0.16
            + dimensions["growth"] * 0.12
        )
        if survival:
            model_score = survival["probability"] * 100
            # Blend weight rises with the amount of evidence behind the model.
            samples = (survival.get("metrics") or {}).get("samples", 0)
            blend = min(0.45, 0.15 + samples / 400)
            base = base * (1 - blend) + model_score * blend

        # Hard constraints that no composite should be allowed to mask.
        if metrics.cash_runway_months < 1 and metrics.monthly_burn > 0:
            base = min(base, 42.0)
        if metrics.net_margin < -0.20:
            base = min(base, 48.0)
        if metrics.data_recency_days > 90:
            base = min(base, 65.0)
        return max(0.0, min(100.0, base))

    @staticmethod
    def _confidence(metrics: BusinessMetrics, survival: dict[str, Any] | None) -> float:
        """How much evidence stands behind the score (0-1)."""
        history = min(metrics.history_days / 540, 1.0)
        density = min((metrics.record_count / max(metrics.history_days, 1)) / 2.0, 1.0)
        recency = max(0.0, 1.0 - metrics.data_recency_days / 90)
        expense = 1.0 if metrics.operating_expenses > 0 else 0.55
        model = 0.0
        if survival:
            auc = (survival.get("metrics") or {}).get("roc_auc")
            model = min(max(((auc or 0.5) - 0.5) * 2, 0.0), 1.0)
        return round(
            0.30 * history + 0.20 * density + 0.22 * recency + 0.13 * expense + 0.15 * model, 3
        )

    # -- narrative ---------------------------------------------------------
    @staticmethod
    def _summary(
        business,
        assessment: ViabilityAssessment,
        metrics: BusinessMetrics,
        dimensions: dict[str, float],
        survival: dict[str, Any] | None,
        caps: list[str] | None = None,
    ) -> str:
        band = ScoreBand.from_score(assessment.health_score)
        strongest = max(dimensions.items(), key=lambda item: item[1])
        weakest = min(dimensions.items(), key=lambda item: item[1])
        strongest_label = DIMENSIONS[strongest[0]][0]
        weakest_label = DIMENSIONS[weakest[0]][0]

        parts = [
            f"{business.display_name} scores {assessment.health_score:.0f}/100 for overall "
            f"business health, placing it in the {band.label.lower()} band.",
            f"Over the last {metrics.window_days} days the business turned over "
            f"K{metrics.revenue:,.0f} at a {metrics.gross_margin * 100:.1f}% gross margin, "
            f"with revenue {metrics.revenue_growth_pct:+.1f}% against the previous comparable period.",
            f"{strongest_label} is the strongest dimension ({strongest[1]:.0f}/100); "
            f"{weakest_label} is the weakest ({weakest[1]:.0f}/100) and offers the fastest improvement.",
        ]
        if metrics.cash_out and metrics.monthly_burn > 0:
            parts.append(
                f"The business is consuming K{metrics.monthly_burn:,.0f} of cash per month and the "
                "estimated cash position is already exhausted — this is the binding constraint and "
                "everything else is secondary until it is fixed."
            )
        elif metrics.monthly_burn > 0:
            parts.append(
                f"At the current burn rate of K{metrics.monthly_burn:,.0f} per month the cash "
                f"position covers approximately {metrics.cash_runway_months:.1f} months."
            )
        else:
            parts.append("Trading currently generates more cash than it consumes.")
        if caps:
            parts.append(" ".join(caps))
        if survival:
            parts.append(
                f"The trained survival classifier puts the probability of remaining viable over "
                f"the next quarter at {survival['probability'] * 100:.0f}%, based on "
                f"{(survival.get('metrics') or {}).get('samples', 0)} labelled trading windows."
            )
        parts.append(
            f"Confidence in this assessment is {assessment.confidence * 100:.0f}%, reflecting "
            f"{metrics.history_days} days of history and data that is "
            f"{metrics.data_recency_days} day(s) old."
        )
        return " ".join(parts)

    @staticmethod
    def _recommendations(
        metrics: BusinessMetrics, dimensions: dict[str, float], components: list[ScoreComponent]
    ) -> list[dict[str, Any]]:
        """Rank the weakest indicators and attach concrete, costed actions."""
        playbook: dict[str, dict[str, Any]] = {
            "gross_margin": {
                "action": "Rebuild pricing on your three largest lines",
                "detail": (
                    "Recalculate landed cost per unit and set a floor price that protects at least a "
                    "30% margin. Renegotiate with suppliers on the two highest-volume items first."
                ),
                "effort": "medium",
                "impact": "high",
            },
            "net_margin": {
                "action": "Cut the two largest non-essential cost lines",
                "detail": (
                    "Rank operating expenses by size, then challenge the top two that do not directly "
                    "generate sales. A 10% reduction here moves net margin more than a 10% sales lift."
                ),
                "effort": "medium",
                "impact": "high",
            },
            "cash_runway_months": {
                "action": "Build a 13-week cash plan",
                "detail": (
                    "List every expected inflow and outflow week by week. Delay discretionary purchases "
                    "into weeks with confirmed receipts, and negotiate staged payment on the largest bill."
                ),
                "effort": "low",
                "impact": "critical",
            },
            "expense_ratio": {
                "action": "Set a monthly operating-cost ceiling",
                "detail": (
                    "Cap operating expenses at 45% of the trailing three-month average revenue and review "
                    "any commitment that breaches it before signing."
                ),
                "effort": "low",
                "impact": "medium",
            },
            "trading_consistency": {
                "action": "Close the gaps in trading days",
                "detail": (
                    "Identify why sales were not recorded on inactive days — closure, stockout or missed "
                    "data entry — and fix the most frequent cause first."
                ),
                "effort": "low",
                "impact": "medium",
            },
            "inventory_health": {
                "action": "Reorder the lines sitting below their trigger point",
                "detail": (
                    "Stockouts on fast lines cost more than the carrying cost of holding them. Raise the "
                    "reorder level on any line that has run out more than once."
                ),
                "effort": "low",
                "impact": "high",
            },
            "diversification": {
                "action": "Add a second revenue line",
                "detail": (
                    "One line carrying most of the turnover leaves the business exposed to a single "
                    "supplier or demand shock. Test one adjacent product with a small purchase order."
                ),
                "effort": "high",
                "impact": "medium",
            },
            "top_category_share": {
                "action": "Reduce dependence on your largest line",
                "detail": "Grow the second and third lines rather than pushing more volume through the first.",
                "effort": "medium",
                "impact": "medium",
            },
            "revenue_volatility": {
                "action": "Smooth demand with a standing-order offer",
                "detail": (
                    "Offer regular customers a weekly or monthly standing order at a small discount to "
                    "convert unpredictable walk-in demand into a predictable base."
                ),
                "effort": "medium",
                "impact": "medium",
            },
            "data_recency_days": {
                "action": "Bring your records up to date",
                "detail": (
                    "Forecast accuracy falls sharply once records are more than a week behind. Set a "
                    "fixed 10-minute slot at the end of each trading day to capture sales."
                ),
                "effort": "low",
                "impact": "high",
            },
            "expense_tracking": {
                "action": "Start recording operating expenses",
                "detail": (
                    "Without expense records the platform can only estimate profit from your declared "
                    "monthly cost. Capturing real expenses unlocks accurate margin and runway figures."
                ),
                "effort": "low",
                "impact": "high",
            },
            "loss_making_months": {
                "action": "Investigate the loss-making months",
                "detail": (
                    "Compare the cost base in loss-making months against profitable ones. The difference "
                    "is usually one recurring commitment rather than a broad decline."
                ),
                "effort": "medium",
                "impact": "high",
            },
            "revenue_growth_pct": {
                "action": "Run a targeted demand push before the next peak event",
                "detail": (
                    "Use the seasonal calendar to time promotion two weeks ahead of the next high-uplift "
                    "event in your region rather than spreading spend evenly."
                ),
                "effort": "medium",
                "impact": "high",
            },
            "history_days": {
                "action": "Backfill historical sales",
                "detail": (
                    "Importing older records immediately improves seasonal detection — the models need at "
                    "least one full year to learn annual patterns."
                ),
                "effort": "medium",
                "impact": "high",
            },
        }

        ranked = sorted(components, key=lambda c: (c.score, -c.weight))
        recommendations: list[dict[str, Any]] = []
        seen: set[str] = set()
        for component in ranked:
            key = component.label.lower().replace(" ", "_")
            match = None
            for candidate, entry in playbook.items():
                if candidate in key or key in candidate:
                    match = (candidate, entry)
                    break
            if match is None:
                continue
            candidate, entry = match
            if candidate in seen or component.score >= 72:
                continue
            seen.add(candidate)
            recommendations.append(
                {
                    "priority": len(recommendations) + 1,
                    "dimension": component.dimension,
                    "indicator": component.label,
                    "current_score": component.score,
                    "action": entry["action"],
                    "detail": entry["detail"],
                    "effort": entry["effort"],
                    "impact": entry["impact"],
                    "evidence": component.explanation,
                }
            )
            if len(recommendations) >= 6:
                break

        if not recommendations:
            recommendations.append(
                {
                    "priority": 1,
                    "dimension": "growth",
                    "indicator": "Scale",
                    "current_score": dimensions["growth"],
                    "action": "Protect what is working and plan the next expansion step",
                    "detail": (
                        "No dimension is currently under strain. Use the what-if simulator to size the "
                        "impact of adding stock, staff or a new location before committing capital."
                    ),
                    "effort": "medium",
                    "impact": "medium",
                    "evidence": "All scored indicators are at or above 72/100.",
                }
            )
        return recommendations

    # -- comparisons -------------------------------------------------------
    def percentile_in_sector(self, business) -> float | None:
        if business.cached_health_score is None:
            return None
        cohort = self.businesses.cohort_scores(business.sector_id)
        if len(cohort) < 3:
            return None
        below = sum(1 for score in cohort if score < business.cached_health_score)
        return round(100.0 * below / len(cohort), 1)

    def trend(self, business, limit: int = 12) -> list[dict[str, Any]]:
        return [
            {
                "date": a.assessed_at.date().isoformat(),
                "health": a.health_score,
                "viability": a.viability_score,
                "risk": a.risk_score,
                "band": a.band,
            }
            for a in self.assessments.trend(business.id, limit)
        ]
