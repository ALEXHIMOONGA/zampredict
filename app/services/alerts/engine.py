"""Alert engine: evaluates the rule set, de-duplicates and persists alerts."""

from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

from app.extensions import db
from app.models import Alert, AlertStatus, utcnow
from app.repositories import (
    AlertRepository,
    AnomalyRepository,
    AssessmentRepository,
    ForecastRepository,
    InventoryRepository,
)
from app.services.alerts.rules import RULES, AlertDraft, RuleContext
from app.services.audit_service import AuditService
from app.services.forecasting.seasonality import SeasonalityCatalogue
from app.services.scoring.metrics import MetricsService
from app.utils.dates import today

ALERT_TTL_DAYS = 21


class AlertEngine:
    def __init__(self) -> None:
        self.alerts = AlertRepository()
        self.metrics_service = MetricsService()
        self.assessments = AssessmentRepository()
        self.forecasts = ForecastRepository()
        self.anomalies = AnomalyRepository()
        self.inventory = InventoryRepository()

    # -- evaluation --------------------------------------------------------
    def evaluate(
        self, business, *, window_days: int = 180, persist: bool = True, actor=None
    ) -> list[Alert]:
        metrics = self.metrics_service.compute(business, window_days)
        assessment = self.assessments.latest(business.id)
        forecast = self.forecasts.latest(business.id)
        anomalies = self.anomalies.recent(business.id, 60)
        inventory = self.inventory.latest_positions(business.id)

        catalogue = SeasonalityCatalogue.for_business(business)
        horizon_end = today() + timedelta(days=60)
        seasonal = catalogue.summary(today(), horizon_end, top=6)

        context = RuleContext(
            business=business,
            metrics=metrics,
            assessment=assessment,
            forecast=forecast,
            anomalies=anomalies,
            inventory=inventory,
            benchmark=self._benchmark(business),
            seasonal=seasonal,
        )

        drafts: list[AlertDraft] = []
        for rule in RULES:
            try:
                draft = rule(context)
            except Exception as exc:  # a broken rule must not break the run
                from flask import current_app

                current_app.logger.warning("Alert rule %s failed: %s", rule.__name__, exc)
                continue
            if draft is not None:
                drafts.append(draft)

        if not persist:
            return [self._to_alert(business, d) for d in drafts]

        created: list[Alert] = []
        seen_fingerprints: set[str] = set()
        for draft in drafts:
            fingerprint = self._fingerprint(business, draft)
            seen_fingerprints.add(fingerprint)
            existing = self.alerts.find_open_by_fingerprint(business.id, fingerprint)
            if existing:
                existing.message = draft.message
                existing.explanation = draft.explanation
                existing.recommendation = draft.recommendation
                existing.metric_value = draft.metric_value
                existing.severity = draft.severity.value
                existing.priority = draft.priority
                existing.expires_at = utcnow() + timedelta(days=ALERT_TTL_DAYS)
                continue
            alert = self._to_alert(business, draft, fingerprint)
            db.session.add(alert)
            created.append(alert)

        # Auto-resolve alerts whose condition no longer holds.
        for alert in self.alerts.open_alerts(business.id):
            if alert.fingerprint not in seen_fingerprints:
                alert.status = AlertStatus.RESOLVED.value
                alert.resolved_at = utcnow()

        db.session.flush()
        if created:
            AuditService.activity(
                f"{len(created)} new insight(s) generated for {business.display_name}",
                user=actor,
                business=business,
                action="update",
                entity_type="Alert",
                icon="bell-ring",
            )
        db.session.commit()
        return created

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _to_alert(business, draft: AlertDraft, fingerprint: str | None = None) -> Alert:
        return Alert(
            business_id=business.id,
            rule_code=draft.code,
            category=draft.category.value,
            severity=draft.severity.value,
            status=AlertStatus.OPEN.value,
            priority=draft.priority,
            title=draft.title,
            message=draft.message,
            explanation=draft.explanation,
            recommendation=draft.recommendation,
            metric_value=draft.metric_value,
            threshold_value=draft.threshold_value,
            context=draft.context,
            fingerprint=fingerprint or AlertEngine._fingerprint(business, draft),
            expires_at=utcnow() + timedelta(days=ALERT_TTL_DAYS),
        )

    @staticmethod
    def _fingerprint(business, draft: AlertDraft) -> str:
        payload = f"{business.id}|{draft.code}|{draft.category.value}"
        return hashlib.sha256(payload.encode()).hexdigest()[:32]

    def _benchmark(self, business) -> dict[str, Any] | None:
        from app.repositories import BusinessRepository

        if business.cached_health_score is None:
            return None
        cohort = BusinessRepository().cohort_scores(business.sector_id)
        if len(cohort) < 3:
            return None
        below = sum(1 for score in cohort if score < business.cached_health_score)
        return {
            "sector": business.sector.name,
            "cohort_size": len(cohort),
            "health_percentile": round(100.0 * below / len(cohort), 1),
        }

    # -- lifecycle ---------------------------------------------------------
    def acknowledge(self, alert: Alert, actor) -> Alert:
        alert.status = AlertStatus.ACKNOWLEDGED.value
        alert.acknowledged_at = utcnow()
        alert.acknowledged_by_id = getattr(actor, "id", None)
        AuditService.record(
            "update", actor=actor, entity_type="Alert", entity_id=alert.id,
            description=f"Acknowledged alert '{alert.title}'",
        )
        db.session.commit()
        return alert

    def resolve(self, alert: Alert, actor) -> Alert:
        alert.status = AlertStatus.RESOLVED.value
        alert.resolved_at = utcnow()
        AuditService.record(
            "update", actor=actor, entity_type="Alert", entity_id=alert.id,
            description=f"Resolved alert '{alert.title}'",
        )
        db.session.commit()
        return alert

    def dismiss(self, alert: Alert, actor) -> Alert:
        alert.status = AlertStatus.DISMISSED.value
        alert.resolved_at = utcnow()
        AuditService.record(
            "update", actor=actor, entity_type="Alert", entity_id=alert.id,
            description=f"Dismissed alert '{alert.title}'",
        )
        db.session.commit()
        return alert

    def bulk_update(self, business, alert_ids: list[int], action: str, actor) -> int:
        alerts = [
            a for a in self.alerts.list_by(business_id=business.id) if a.id in set(alert_ids)
        ]
        for alert in alerts:
            if action == "acknowledge":
                alert.status = AlertStatus.ACKNOWLEDGED.value
                alert.acknowledged_at = utcnow()
                alert.acknowledged_by_id = getattr(actor, "id", None)
            elif action == "resolve":
                alert.status = AlertStatus.RESOLVED.value
                alert.resolved_at = utcnow()
            elif action == "dismiss":
                alert.status = AlertStatus.DISMISSED.value
                alert.resolved_at = utcnow()
        db.session.commit()
        return len(alerts)

    def summary(self, business) -> dict[str, Any]:
        counts = self.alerts.counts_by_severity(business.id)
        return {
            "total_open": sum(counts.values()),
            "critical": counts.get("critical", 0),
            "high": counts.get("high", 0),
            "medium": counts.get("medium", 0),
            "low": counts.get("low", 0),
            "info": counts.get("info", 0),
            "by_severity": counts,
        }
