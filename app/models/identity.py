"""Identity and access management: users, roles, permissions, businesses."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from flask_login import UserMixin
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db
from app.models.base import (
    AccountStatus,
    BaseModel,
    PublicIdMixin,
    RoleName,
    ScoreBand,
    utcnow,
)

role_permissions = Table(
    "role_permissions",
    db.metadata,
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)

user_roles = Table(
    "user_roles",
    db.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
)


class Permission(BaseModel):
    __tablename__ = "permissions"
    __serialize__ = ("id", "code", "name", "group")

    code: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    group: Mapped[str] = mapped_column(String(60), default="general", nullable=False)
    description: Mapped[str | None] = mapped_column(Text())

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Permission {self.code}>"


class Role(BaseModel):
    __tablename__ = "roles"
    __serialize__ = ("id", "name", "label", "description", "is_system")

    name: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text())
    is_system: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    permissions = relationship("Permission", secondary=role_permissions, lazy="selectin")
    users = relationship("User", secondary=user_roles, back_populates="roles")

    def permission_codes(self) -> set[str]:
        return {p.code for p in self.permissions}

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Role {self.name}>"


class User(BaseModel, PublicIdMixin, UserMixin):
    """A platform user. Owns one or more :class:`Business` records."""

    __tablename__ = "users"
    __serialize__ = (
        "id", "public_id", "email", "full_name", "phone", "status",
        "email_verified", "last_login_at", "created_at",
    )

    email: Mapped[str] = mapped_column(String(190), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(32))
    job_title: Mapped[str | None] = mapped_column(String(80))
    avatar_colour: Mapped[str] = mapped_column(String(9), default="#1B4DFF", nullable=False)
    locale: Mapped[str] = mapped_column(String(10), default="en-ZM", nullable=False)
    timezone: Mapped[str] = mapped_column(String(60), default="Africa/Lusaka", nullable=False)

    status: Mapped[str] = mapped_column(
        String(20), default=AccountStatus.ACTIVE.value, nullable=False, index=True
    )
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    email_verification_token: Mapped[str | None] = mapped_column(String(64), index=True)
    email_verification_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reset_token: Mapped[str | None] = mapped_column(String(64), index=True)
    reset_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    failed_login_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_ip: Mapped[str | None] = mapped_column(String(64))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    notify_email: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_alerts: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_weekly_digest: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    preferences: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=dict)

    roles = relationship("Role", secondary=user_roles, back_populates="users", lazy="selectin")
    businesses = relationship(
        "Business",
        back_populates="owner",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="Business.id",
    )
    activities = relationship(
        "ActivityLog", back_populates="user", cascade="all, delete-orphan", lazy="dynamic"
    )
    subscription = relationship(
        "Subscription",
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,
        lazy="selectin",
    )
    payments = relationship(
        "Payment",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="dynamic",
        order_by="Payment.created_at.desc()",
    )

    __table_args__ = (
        Index("ix_users_status_created", "status", "created_at"),
    )

    # -- entitlements -----------------------------------------------------
    @property
    def plan(self):
        """The tier actually in force. Falls back to free if unsubscribed."""
        from app.models.base import PlanTier

        return self.subscription.effective_tier if self.subscription else PlanTier.FREE

    @property
    def is_pro(self) -> bool:
        return bool(self.subscription and self.subscription.is_pro)

    @property
    def on_trial(self) -> bool:
        return bool(self.subscription and self.subscription.on_trial)

    # -- credentials ------------------------------------------------------
    def set_password(self, raw: str) -> None:
        self.password_hash = generate_password_hash(raw, method="pbkdf2:sha256:600000")
        self.password_changed_at = utcnow()

    def check_password(self, raw: str) -> bool:
        return check_password_hash(self.password_hash, raw)

    # -- lockout ----------------------------------------------------------
    @property
    def is_locked(self) -> bool:
        return bool(self.locked_until and self.locked_until > utcnow())

    def register_failed_login(self, max_attempts: int, lockout_minutes: int) -> None:
        self.failed_login_count = (self.failed_login_count or 0) + 1
        if self.failed_login_count >= max_attempts:
            self.locked_until = utcnow() + timedelta(minutes=lockout_minutes)
            self.status = AccountStatus.LOCKED.value

    def register_successful_login(self, ip: str | None) -> None:
        self.failed_login_count = 0
        self.locked_until = None
        if self.status == AccountStatus.LOCKED.value:
            self.status = AccountStatus.ACTIVE.value
        self.last_login_at = utcnow()
        self.last_login_ip = ip

    # -- tokens -----------------------------------------------------------
    def issue_reset_token(self, ttl_minutes: int) -> str:
        self.reset_token = secrets.token_urlsafe(32)[:64]
        self.reset_token_expires_at = utcnow() + timedelta(minutes=ttl_minutes)
        return self.reset_token

    def reset_token_valid(self, token: str) -> bool:
        return bool(
            self.reset_token
            and secrets.compare_digest(self.reset_token, token)
            and self.reset_token_expires_at
            and self.reset_token_expires_at > utcnow()
        )

    def clear_reset_token(self) -> None:
        self.reset_token = None
        self.reset_token_expires_at = None

    def issue_verification_token(self) -> str:
        self.email_verification_token = secrets.token_urlsafe(32)[:64]
        self.email_verification_sent_at = utcnow()
        return self.email_verification_token

    # -- authorisation ----------------------------------------------------
    @property
    def role_names(self) -> set[str]:
        return {r.name for r in self.roles}

    @property
    def is_admin(self) -> bool:
        return RoleName.ADMIN.value in self.role_names

    def has_role(self, *names: str) -> bool:
        return bool(self.role_names.intersection(names))

    def has_permission(self, code: str) -> bool:
        if self.is_admin:
            return True
        return any(code in role.permission_codes() for role in self.roles)

    @property
    def is_active(self) -> bool:  # Flask-Login contract
        return self.status == AccountStatus.ACTIVE.value and not self.is_locked

    def get_id(self) -> str:  # Flask-Login contract
        return str(self.id)

    # -- convenience ------------------------------------------------------
    @property
    def initials(self) -> str:
        parts = [p for p in (self.full_name or self.email).replace(".", " ").split() if p]
        if not parts:
            return "?"
        if len(parts) == 1:
            return parts[0][:2].upper()
        return (parts[0][0] + parts[-1][0]).upper()

    @property
    def primary_business(self) -> "Business | None":
        return self.businesses[0] if self.businesses else None

    def __repr__(self) -> str:  # pragma: no cover
        return f"<User {self.email}>"


class Business(BaseModel, PublicIdMixin):
    """An SME profile. All analytics are scoped to a business, not a user."""

    __tablename__ = "businesses"
    __serialize__ = (
        "id", "public_id", "name", "trading_name", "sector_id", "region_id",
        "founded_on", "employee_count", "monthly_operating_cost",
        "opening_cash_balance", "currency", "is_active",
    )

    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sector_id: Mapped[int] = mapped_column(ForeignKey("sectors.id"), nullable=False, index=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id"), nullable=False, index=True)

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    trading_name: Mapped[str | None] = mapped_column(String(160))
    registration_number: Mapped[str | None] = mapped_column(String(60))
    description: Mapped[str | None] = mapped_column(Text())
    address: Mapped[str | None] = mapped_column(String(255))
    city: Mapped[str | None] = mapped_column(String(80))
    phone: Mapped[str | None] = mapped_column(String(32))
    website: Mapped[str | None] = mapped_column(String(160))

    founded_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    employee_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    monthly_operating_cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    opening_cash_balance: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    target_gross_margin: Mapped[float] = mapped_column(Float, default=0.30, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="ZMW", nullable=False)

    # Cached rollups - refreshed by the analytics service, never hand-edited.
    cached_health_score: Mapped[float | None] = mapped_column(Float)
    cached_viability_score: Mapped[float | None] = mapped_column(Float)
    cached_score_band: Mapped[str | None] = mapped_column(String(20))
    cached_scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    settings: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=dict)

    owner = relationship("User", back_populates="businesses")
    sector = relationship("Sector", back_populates="businesses", lazy="joined")
    region = relationship("Region", back_populates="businesses", lazy="joined")

    sales_records = relationship(
        "SalesRecord", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    expense_records = relationship(
        "ExpenseRecord", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    inventory_snapshots = relationship(
        "InventorySnapshot", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    product_categories = relationship(
        "ProductCategory", back_populates="business", cascade="all, delete-orphan", lazy="selectin"
    )
    datasets = relationship(
        "Dataset", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    model_runs = relationship(
        "ModelRun", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    forecasts = relationship(
        "Forecast", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    assessments = relationship(
        "ViabilityAssessment", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    alerts = relationship(
        "Alert", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    scenarios = relationship(
        "Scenario", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    reports = relationship(
        "Report", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )
    anomalies = relationship(
        "AnomalyEvent", back_populates="business", cascade="all, delete-orphan", lazy="dynamic"
    )

    __table_args__ = (
        UniqueConstraint("owner_id", "name", name="uq_business_owner_name"),
        CheckConstraint("employee_count >= 0", name="ck_business_employee_count"),
        Index("ix_business_sector_region", "sector_id", "region_id"),
    )

    @property
    def display_name(self) -> str:
        return self.trading_name or self.name

    @property
    def score_band(self) -> ScoreBand:
        return ScoreBand.from_score(self.cached_health_score or 0.0)

    @property
    def age_in_months(self) -> int:
        if not self.founded_on:
            return 0
        founded = self.founded_on
        if founded.tzinfo is None:
            founded = founded.replace(tzinfo=timezone.utc)
        delta = utcnow() - founded
        return max(int(delta.days / 30.44), 0)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Business {self.name}>"
