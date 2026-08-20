"""Audit, activity and system observability tables."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import AuditAction, BaseModel


class ActivityLog(BaseModel):
    """User-visible activity feed ("you uploaded 412 rows", "forecast run")."""

    __tablename__ = "activity_logs"
    __serialize__ = ("id", "action", "entity_type", "entity_id", "summary", "created_at")

    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    business_id: Mapped[int | None] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    entity_type: Mapped[str | None] = mapped_column(String(60))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str] = mapped_column(String(400), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    icon: Mapped[str] = mapped_column(String(40), default="activity", nullable=False)

    user = relationship("User", back_populates="activities")

    __table_args__ = (
        Index("ix_activity_business_created", "business_id", "created_at"),
    )


class AuditLog(BaseModel):
    """Immutable security/compliance trail. Never updated, never deleted."""

    __tablename__ = "audit_logs"
    __serialize__ = (
        "id", "actor_email", "action", "entity_type", "entity_id",
        "ip_address", "outcome", "created_at",
    )

    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_email: Mapped[str | None] = mapped_column(String(190), index=True)
    action: Mapped[str] = mapped_column(String(40), default=AuditAction.UPDATE.value, nullable=False, index=True)
    entity_type: Mapped[str | None] = mapped_column(String(60), index=True)
    entity_id: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text())
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ip_address: Mapped[str | None] = mapped_column(String(64), index=True)
    user_agent: Mapped[str | None] = mapped_column(String(400))
    request_id: Mapped[str | None] = mapped_column(String(40), index=True)
    outcome: Mapped[str] = mapped_column(String(20), default="success", nullable=False)

    __table_args__ = (
        Index("ix_audit_action_created", "action", "created_at"),
    )


class SystemEvent(BaseModel):
    """Application-level telemetry surfaced in the admin console."""

    __tablename__ = "system_events"
    __serialize__ = ("id", "level", "component", "message", "duration_ms", "created_at")

    level: Mapped[str] = mapped_column(String(16), default="info", nullable=False, index=True)
    component: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    message: Mapped[str] = mapped_column(Text(), nullable=False)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    duration_ms: Mapped[float | None] = mapped_column(Float)
    request_id: Mapped[str | None] = mapped_column(String(40), index=True)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    __table_args__ = (
        Index("ix_system_event_level_created", "level", "created_at"),
    )


class SystemSetting(BaseModel):
    """Runtime-editable platform configuration managed from the admin console."""

    __tablename__ = "system_settings"
    __serialize__ = ("key", "value", "value_type", "group", "label", "description")

    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    value: Mapped[str | None] = mapped_column(Text())
    value_type: Mapped[str] = mapped_column(String(16), default="string", nullable=False)
    group: Mapped[str] = mapped_column(String(40), default="general", nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text())
    is_editable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    def typed_value(self) -> Any:
        raw = self.value
        if raw is None:
            return None
        if self.value_type == "int":
            try:
                return int(raw)
            except ValueError:
                return 0
        if self.value_type == "float":
            try:
                return float(raw)
            except ValueError:
                return 0.0
        if self.value_type == "bool":
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        return raw
