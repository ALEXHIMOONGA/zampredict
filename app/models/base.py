"""Shared model primitives: mixins, enumerations and helpers."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.extensions import db


def utcnow() -> datetime:
    """Timezone-aware UTC now (never use naive datetimes in the schema)."""
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return uuid.uuid4().hex


class TimestampMixin:
    """Adds server-maintained created/updated timestamps."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
    )


class PublicIdMixin:
    """Adds an opaque public identifier so internal integer keys never leak."""

    @declared_attr
    def public_id(cls) -> Mapped[str]:  # noqa: N805
        return mapped_column(
            String(32), nullable=False, unique=True, default=new_uuid, index=True
        )


class SerializerMixin:
    """Minimal, explicit serialisation helper."""

    __serialize__: tuple[str, ...] = ()

    def to_dict(self, *, fields: tuple[str, ...] | None = None) -> dict[str, Any]:
        keys = fields or self.__serialize__ or tuple(
            c.key for c in self.__table__.columns  # type: ignore[attr-defined]
        )
        payload: dict[str, Any] = {}
        for key in keys:
            value = getattr(self, key, None)
            if isinstance(value, datetime):
                payload[key] = value.isoformat()
            elif isinstance(value, enum.Enum):
                payload[key] = value.value
            else:
                payload[key] = value
        return payload


class BaseModel(db.Model, TimestampMixin, SerializerMixin):
    """Abstract base for every persisted aggregate."""

    __abstract__ = True

    id: Mapped[int] = mapped_column(primary_key=True)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{self.__class__.__name__} id={self.id}>"


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class StrEnum(str, enum.Enum):
    """String-valued enum that serialises cleanly to JSON and PostgreSQL."""

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]

    @classmethod
    def coerce(cls, value, default=None):
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value).lower())
        except (ValueError, AttributeError):
            return default

    def __str__(self) -> str:  # pragma: no cover
        return self.value


class RoleName(StrEnum):
    OWNER = "owner"
    ANALYST = "analyst"
    ADMIN = "admin"
    SUPPORT = "support"


class AccountStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    LOCKED = "locked"


class DatasetStatus(StrEnum):
    UPLOADED = "uploaded"
    VALIDATING = "validating"
    PREVIEW = "preview"
    COMMITTED = "committed"
    REJECTED = "rejected"
    FAILED = "failed"


class RecordSource(StrEnum):
    MANUAL = "manual"
    CSV = "csv"
    EXCEL = "excel"
    API = "api"
    SEED = "seed"


class SeasonalFactorType(StrEnum):
    CEREMONY = "ceremony"
    HOLIDAY = "holiday"
    AGRICULTURAL = "agricultural"
    ECONOMIC = "economic"
    SCHOOL = "school"


class ModelAlgorithm(StrEnum):
    PROPHET = "prophet"
    STATISTICAL = "statistical"
    RANDOM_FOREST = "random_forest"
    GRADIENT_BOOSTING = "gradient_boosting"
    ISOLATION_FOREST = "isolation_forest"
    RIDGE = "ridge"


class ModelPurpose(StrEnum):
    DEMAND_FORECAST = "demand_forecast"
    REVENUE_FORECAST = "revenue_forecast"
    VIABILITY = "viability"
    ANOMALY = "anomaly"


class TrainingStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SUPERSEDED = "superseded"


class AlertSeverity(StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def weight(self) -> int:
        return {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}[self.value]


class AlertStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class AlertCategory(StrEnum):
    CASH_FLOW = "cash_flow"
    INVENTORY = "inventory"
    SALES = "sales"
    REVENUE = "revenue"
    EXPENSE = "expense"
    VIABILITY = "viability"
    SEASONALITY = "seasonality"
    MARKET = "market"
    RISK = "risk"
    DATA_QUALITY = "data_quality"


class ReportFormat(StrEnum):
    PDF = "pdf"
    XLSX = "xlsx"
    CSV = "csv"


class ReportKind(StrEnum):
    EXECUTIVE = "executive"
    FORECAST = "forecast"
    VIABILITY = "viability"
    PERFORMANCE = "performance"
    RISK = "risk"
    FULL = "full"


class ScoreBand(StrEnum):
    CRITICAL = "critical"
    AT_RISK = "at_risk"
    STABLE = "stable"
    HEALTHY = "healthy"
    THRIVING = "thriving"

    @classmethod
    def from_score(cls, score: float) -> "ScoreBand":
        if score < 30:
            return cls.CRITICAL
        if score < 50:
            return cls.AT_RISK
        if score < 68:
            return cls.STABLE
        if score < 84:
            return cls.HEALTHY
        return cls.THRIVING

    @property
    def label(self) -> str:
        return {
            "critical": "Critical",
            "at_risk": "At Risk",
            "stable": "Stable",
            "healthy": "Healthy",
            "thriving": "Thriving",
        }[self.value]


class PlanTier(StrEnum):
    """Commercial tiers. ``TRIAL`` is a time-boxed grant of ``PRO``."""

    TRIAL = "trial"
    FREE = "free"
    PRO = "pro"

    @property
    def label(self) -> str:
        return {"trial": "Free trial", "free": "Free", "pro": "Pro"}[self.value]

    @property
    def is_paid(self) -> bool:
        return self.value == "pro"


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"
    PENDING = "pending"

    @property
    def label(self) -> str:
        return self.value.title()


class BillingCycle(StrEnum):
    MONTHLY = "monthly"
    ANNUAL = "annual"

    @property
    def label(self) -> str:
        return "Monthly" if self.value == "monthly" else "Yearly"


class PaymentStatus(StrEnum):
    """Mirrors the PawaPay deposit lifecycle."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    SUBMITTED = "submitted"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    DUPLICATE_IGNORED = "duplicate_ignored"

    @property
    def is_terminal(self) -> bool:
        return self.value in {"completed", "failed", "rejected", "cancelled", "duplicate_ignored"}

    @property
    def is_successful(self) -> bool:
        return self.value == "completed"

    @property
    def label(self) -> str:
        return {
            "pending": "Waiting for you",
            "accepted": "Accepted by network",
            "submitted": "Sent to your phone",
            "completed": "Paid",
            "failed": "Failed",
            "rejected": "Rejected",
            "cancelled": "Cancelled",
            "duplicate_ignored": "Duplicate",
        }[self.value]


class MobileNetwork(StrEnum):
    MTN = "mtn"
    AIRTEL = "airtel"
    ZAMTEL = "zamtel"

    @property
    def label(self) -> str:
        return {"mtn": "MTN Mobile Money", "airtel": "Airtel Money", "zamtel": "Zamtel Kwacha"}[
            self.value
        ]

    @property
    def short_label(self) -> str:
        return {"mtn": "MTN", "airtel": "Airtel", "zamtel": "Zamtel"}[self.value]


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"

    @property
    def is_terminal(self) -> bool:
        return self.value in {"succeeded", "partial", "failed"}

    @property
    def label(self) -> str:
        return {
            "queued": "Queued",
            "running": "Working",
            "succeeded": "Done",
            "partial": "Partly done",
            "failed": "Failed",
        }[self.value]


class AuditAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    LOGIN = "login"
    LOGOUT = "logout"
    LOGIN_FAILED = "login_failed"
    EXPORT = "export"
    IMPORT = "import"
    TRAIN = "train"
    FORECAST = "forecast"
    SCORE = "score"
    ADMIN = "admin"
    SECURITY = "security"
