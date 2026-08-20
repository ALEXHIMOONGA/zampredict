"""Repositories for analytical artefacts and platform administration."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Select, and_, desc, func, or_, select

from app.models import (
    ActivityLog,
    Alert,
    AlertStatus,
    AnomalyEvent,
    AuditLog,
    Business,
    Dataset,
    Forecast,
    ModelRun,
    Report,
    Scenario,
    Sector,
    SeasonalFactor,
    SystemEvent,
    TrainingStatus,
    User,
    ViabilityAssessment,
    utcnow,
)
from app.repositories.base import BaseRepository


class ModelRunRepository(BaseRepository[ModelRun]):
    model = ModelRun

    def active_for(self, business_id: int, purpose: str) -> ModelRun | None:
        stmt = (
            select(ModelRun)
            .where(
                ModelRun.business_id == business_id,
                ModelRun.purpose == purpose,
                ModelRun.is_active.is_(True),
                ModelRun.status == TrainingStatus.SUCCEEDED.value,
            )
            .order_by(ModelRun.version.desc())
            .limit(1)
        )
        return self.session.execute(stmt).scalars().first()

    def next_version(self, business_id: int, purpose: str) -> int:
        current = self.session.execute(
            select(func.coalesce(func.max(ModelRun.version), 0)).where(
                ModelRun.business_id == business_id, ModelRun.purpose == purpose
            )
        ).scalar_one()
        return int(current) + 1

    def deactivate_all(
        self, business_id: int, purpose: str, *, exclude_id: int | None = None
    ) -> None:
        """Retire the previously active run(s) for a purpose.

        `exclude_id` protects the run currently being promoted — without it a
        caller that marks its own run active before calling this would have its
        status flipped to `superseded`.
        """
        runs = self.list_by(business_id=business_id, purpose=purpose, is_active=True)
        for run in runs:
            if exclude_id is not None and run.id == exclude_id:
                continue
            run.is_active = False
            if run.status == TrainingStatus.SUCCEEDED.value:
                run.status = TrainingStatus.SUPERSEDED.value
        self.session.flush()

    def history(self, business_id: int, limit: int = 25) -> list[ModelRun]:
        stmt = (
            select(ModelRun)
            .where(ModelRun.business_id == business_id)
            .order_by(ModelRun.created_at.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def needs_retraining(self, business_id: int, purpose: str, interval_days: int) -> bool:
        run = self.active_for(business_id, purpose)
        if run is None or run.finished_at is None:
            return True
        return (utcnow() - run.finished_at) > timedelta(days=interval_days)

    def platform_summary(self) -> dict[str, Any]:
        rows = self.session.execute(
            select(ModelRun.algorithm, ModelRun.status, func.count(ModelRun.id))
            .group_by(ModelRun.algorithm, ModelRun.status)
        ).all()
        summary: dict[str, Any] = {"by_algorithm": {}, "total": 0}
        for algorithm, status, count in rows:
            summary["by_algorithm"].setdefault(algorithm, {})[status] = int(count)
            summary["total"] += int(count)
        return summary


class ForecastRepository(BaseRepository[Forecast]):
    model = Forecast

    def latest(self, business_id: int, target: str = "revenue") -> Forecast | None:
        stmt = (
            select(Forecast)
            .where(Forecast.business_id == business_id, Forecast.target == target)
            .order_by(Forecast.created_at.desc())
            .limit(1)
        )
        return self.session.execute(stmt).scalars().first()

    def recent(self, business_id: int, limit: int = 10) -> list[Forecast]:
        stmt = (
            select(Forecast)
            .where(Forecast.business_id == business_id)
            .order_by(Forecast.created_at.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def prune(self, business_id: int, keep: int = 20) -> int:
        keep_ids = [
            row[0]
            for row in self.session.execute(
                select(Forecast.id)
                .where(Forecast.business_id == business_id)
                .order_by(Forecast.created_at.desc())
                .limit(keep)
            ).all()
        ]
        stale = self.session.execute(
            select(Forecast).where(
                Forecast.business_id == business_id, Forecast.id.notin_(keep_ids or [0])
            )
        ).scalars().all()
        for forecast in stale:
            self.session.delete(forecast)
        return len(stale)


class AssessmentRepository(BaseRepository[ViabilityAssessment]):
    model = ViabilityAssessment

    def latest(self, business_id: int) -> ViabilityAssessment | None:
        stmt = (
            select(ViabilityAssessment)
            .where(ViabilityAssessment.business_id == business_id)
            .order_by(ViabilityAssessment.assessed_at.desc())
            .limit(1)
        )
        return self.session.execute(stmt).scalars().first()

    def trend(self, business_id: int, limit: int = 24) -> list[ViabilityAssessment]:
        stmt = (
            select(ViabilityAssessment)
            .where(ViabilityAssessment.business_id == business_id)
            .order_by(ViabilityAssessment.assessed_at.desc())
            .limit(limit)
        )
        return list(reversed(self.session.execute(stmt).scalars().all()))


class AlertRepository(BaseRepository[Alert]):
    model = Alert

    def open_alerts(self, business_id: int, limit: int | None = None) -> list[Alert]:
        stmt = (
            select(Alert)
            .where(Alert.business_id == business_id, Alert.status == AlertStatus.OPEN.value)
            .order_by(Alert.priority.desc(), Alert.created_at.desc())
        )
        if limit:
            stmt = stmt.limit(limit)
        return list(self.session.execute(stmt).scalars().all())

    def search_select(
        self,
        business_id: int,
        *,
        status: str | None = None,
        severity: str | None = None,
        category: str | None = None,
        search: str | None = None,
    ) -> Select:
        stmt = select(Alert).where(Alert.business_id == business_id)
        if status:
            stmt = stmt.where(Alert.status == status)
        if severity:
            stmt = stmt.where(Alert.severity == severity)
        if category:
            stmt = stmt.where(Alert.category == category)
        if search:
            like = f"%{search.lower()}%"
            stmt = stmt.where(
                or_(func.lower(Alert.title).like(like), func.lower(Alert.message).like(like))
            )
        return stmt.order_by(Alert.priority.desc(), Alert.created_at.desc())

    def counts_by_severity(self, business_id: int) -> dict[str, int]:
        rows = self.session.execute(
            select(Alert.severity, func.count(Alert.id))
            .where(Alert.business_id == business_id, Alert.status == AlertStatus.OPEN.value)
            .group_by(Alert.severity)
        ).all()
        return {severity: int(count) for severity, count in rows}

    def find_open_by_fingerprint(self, business_id: int, fingerprint: str) -> Alert | None:
        stmt = select(Alert).where(
            Alert.business_id == business_id,
            Alert.fingerprint == fingerprint,
            Alert.status.in_([AlertStatus.OPEN.value, AlertStatus.ACKNOWLEDGED.value]),
        )
        return self.session.execute(stmt).scalars().first()


class AnomalyRepository(BaseRepository[AnomalyEvent]):
    model = AnomalyEvent

    def recent(self, business_id: int, limit: int = 30) -> list[AnomalyEvent]:
        stmt = (
            select(AnomalyEvent)
            .where(AnomalyEvent.business_id == business_id)
            .order_by(AnomalyEvent.observed_on.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def replace_for_window(self, business_id: int, start: date, end: date) -> None:
        stale = self.session.execute(
            select(AnomalyEvent).where(
                AnomalyEvent.business_id == business_id,
                AnomalyEvent.observed_on >= start,
                AnomalyEvent.observed_on <= end,
            )
        ).scalars().all()
        for event in stale:
            self.session.delete(event)
        self.session.flush()


class ScenarioRepository(BaseRepository[Scenario]):
    model = Scenario

    def recent(self, business_id: int, limit: int = 20) -> list[Scenario]:
        stmt = (
            select(Scenario)
            .where(Scenario.business_id == business_id)
            .order_by(Scenario.is_pinned.desc(), Scenario.created_at.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())


class ReportRepository(BaseRepository[Report]):
    model = Report

    def recent(self, business_id: int, limit: int = 30) -> list[Report]:
        stmt = (
            select(Report)
            .where(Report.business_id == business_id)
            .order_by(Report.created_at.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())


class DatasetRepository(BaseRepository[Dataset]):
    model = Dataset

    def recent(self, business_id: int, limit: int = 20) -> list[Dataset]:
        stmt = (
            select(Dataset)
            .where(Dataset.business_id == business_id)
            .order_by(Dataset.created_at.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def find_by_hash(self, business_id: int, content_hash: str) -> Dataset | None:
        return self.get_by(business_id=business_id, content_hash=content_hash)


class SeasonalFactorRepository(BaseRepository[SeasonalFactor]):
    model = SeasonalFactor

    def active_for(self, region_code: str, sector_code: str | None = None) -> list[SeasonalFactor]:
        stmt = select(SeasonalFactor).where(
            SeasonalFactor.is_active.is_(True),
            or_(
                SeasonalFactor.region_code == region_code,
                SeasonalFactor.region_code == "national",
            ),
        )
        if sector_code:
            stmt = stmt.where(
                or_(SeasonalFactor.sector_code.is_(None), SeasonalFactor.sector_code == sector_code)
            )
        else:
            stmt = stmt.where(SeasonalFactor.sector_code.is_(None))
        return list(self.session.execute(stmt.order_by(SeasonalFactor.start_month)).scalars().all())

    def search_select(self, *, search: str | None = None, factor_type: str | None = None,
                      region: str | None = None) -> Select:
        stmt = select(SeasonalFactor)
        if search:
            like = f"%{search.lower()}%"
            stmt = stmt.where(func.lower(SeasonalFactor.name).like(like))
        if factor_type:
            stmt = stmt.where(SeasonalFactor.factor_type == factor_type)
        if region:
            stmt = stmt.where(SeasonalFactor.region_code == region)
        return stmt.order_by(SeasonalFactor.start_month, SeasonalFactor.start_day)


class ActivityRepository(BaseRepository[ActivityLog]):
    model = ActivityLog

    def feed(self, business_id: int, limit: int = 15) -> list[ActivityLog]:
        stmt = (
            select(ActivityLog)
            .where(ActivityLog.business_id == business_id)
            .order_by(ActivityLog.created_at.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def for_user(self, user_id: int, limit: int = 50) -> list[ActivityLog]:
        stmt = (
            select(ActivityLog)
            .where(ActivityLog.user_id == user_id)
            .order_by(ActivityLog.created_at.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())


class AuditRepository(BaseRepository[AuditLog]):
    model = AuditLog

    def search_select(
        self,
        *,
        search: str | None = None,
        action: str | None = None,
        outcome: str | None = None,
        since: datetime | None = None,
    ) -> Select:
        stmt = select(AuditLog)
        if search:
            like = f"%{search.lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(func.coalesce(AuditLog.actor_email, "")).like(like),
                    func.lower(func.coalesce(AuditLog.description, "")).like(like),
                    func.lower(func.coalesce(AuditLog.entity_type, "")).like(like),
                    func.coalesce(AuditLog.ip_address, "").like(like),
                )
            )
        if action:
            stmt = stmt.where(AuditLog.action == action)
        if outcome:
            stmt = stmt.where(AuditLog.outcome == outcome)
        if since:
            stmt = stmt.where(AuditLog.created_at >= since)
        return stmt.order_by(AuditLog.created_at.desc())


class SystemEventRepository(BaseRepository[SystemEvent]):
    model = SystemEvent

    def recent(self, limit: int = 100, level: str | None = None) -> list[SystemEvent]:
        stmt = select(SystemEvent).order_by(SystemEvent.created_at.desc()).limit(limit)
        if level:
            stmt = select(SystemEvent).where(SystemEvent.level == level).order_by(
                SystemEvent.created_at.desc()
            ).limit(limit)
        return list(self.session.execute(stmt).scalars().all())


class PlatformRepository(BaseRepository[Business]):
    """Cross-tenant queries used exclusively by the admin console."""

    model = Business

    def business_search_select(
        self, *, search: str | None = None, sector_id: int | None = None,
        region_id: int | None = None, active: bool | None = None
    ) -> Select:
        stmt = select(Business)
        if search:
            like = f"%{search.lower()}%"
            stmt = stmt.join(User, Business.owner_id == User.id).where(
                or_(
                    func.lower(Business.name).like(like),
                    func.lower(func.coalesce(Business.trading_name, "")).like(like),
                    func.lower(User.email).like(like),
                )
            )
        if sector_id:
            stmt = stmt.where(Business.sector_id == sector_id)
        if region_id:
            stmt = stmt.where(Business.region_id == region_id)
        if active is not None:
            stmt = stmt.where(Business.is_active.is_(active))
        return stmt.order_by(Business.created_at.desc())

    def user_search_select(self, *, search: str | None = None, status: str | None = None) -> Select:
        stmt = select(User)
        if search:
            like = f"%{search.lower()}%"
            stmt = stmt.where(
                or_(
                    func.lower(User.email).like(like),
                    func.lower(User.full_name).like(like),
                    func.coalesce(User.phone, "").like(like),
                )
            )
        if status:
            stmt = stmt.where(User.status == status)
        return stmt.order_by(User.created_at.desc())

    def platform_counters(self) -> dict[str, int]:
        def _count(model) -> int:
            return int(self.session.execute(select(func.count()).select_from(model)).scalar_one())

        active_alerts = int(
            self.session.execute(
                select(func.count()).select_from(Alert).where(Alert.status == AlertStatus.OPEN.value)
            ).scalar_one()
        )
        return {
            "users": _count(User),
            "businesses": _count(Business),
            "datasets": _count(Dataset),
            "model_runs": _count(ModelRun),
            "forecasts": _count(Forecast),
            "assessments": _count(ViabilityAssessment),
            "reports": _count(Report),
            "open_alerts": active_alerts,
            "seasonal_factors": _count(SeasonalFactor),
        }

    def signups_by_month(self, months: int = 12) -> list[dict[str, Any]]:
        stmt = (
            select(func.date_trunc("month", User.created_at).label("period"), func.count(User.id))
            .group_by("period")
            .order_by("period")
        )
        rows = self.session.execute(stmt).all()[-months:]
        return [{"period": row[0].date(), "count": int(row[1])} for row in rows]

    def sector_distribution(self) -> list[dict[str, Any]]:
        stmt = (
            select(Sector.name, func.count(Business.id))
            .join(Business, Business.sector_id == Sector.id, isouter=True)
            .group_by(Sector.name)
            .order_by(desc(func.count(Business.id)))
        )
        return [
            {"sector": row[0], "count": int(row[1])}
            for row in self.session.execute(stmt).all()
        ]

    def health_distribution(self) -> list[dict[str, Any]]:
        stmt = (
            select(Business.cached_score_band, func.count(Business.id))
            .where(Business.cached_score_band.isnot(None))
            .group_by(Business.cached_score_band)
        )
        return [
            {"band": row[0], "count": int(row[1])}
            for row in self.session.execute(stmt).all()
        ]
