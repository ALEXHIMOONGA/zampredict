"""Audit trail, user activity feed and system telemetry recording."""

from __future__ import annotations

from typing import Any

from flask import g, has_request_context, request

from app.extensions import db
from app.models import ActivityLog, AuditAction, AuditLog, SystemEvent


def _request_context() -> dict[str, Any]:
    if not has_request_context():
        return {"ip_address": None, "user_agent": None, "request_id": None}
    return {
        "ip_address": (request.headers.get("X-Forwarded-For", request.remote_addr) or "").split(",")[0].strip()
        or None,
        "user_agent": (request.user_agent.string or "")[:400] or None,
        "request_id": getattr(g, "request_id", None),
    }


class AuditService:
    """Writes the immutable security trail and the friendly activity feed."""

    @staticmethod
    def record(
        action: str | AuditAction,
        *,
        actor=None,
        entity_type: str | None = None,
        entity_id: int | None = None,
        description: str | None = None,
        before: dict[str, Any] | None = None,
        after: dict[str, Any] | None = None,
        outcome: str = "success",
        commit: bool = False,
    ) -> AuditLog:
        ctx = _request_context()
        entry = AuditLog(
            actor_id=getattr(actor, "id", None),
            actor_email=getattr(actor, "email", None),
            action=str(action),
            entity_type=entity_type,
            entity_id=entity_id,
            description=description,
            before_state=before,
            after_state=after,
            outcome=outcome,
            **ctx,
        )
        db.session.add(entry)
        if commit:
            db.session.commit()
        else:
            db.session.flush()
        return entry

    @staticmethod
    def activity(
        summary: str,
        *,
        user=None,
        business=None,
        action: str = "update",
        entity_type: str | None = None,
        entity_id: int | None = None,
        icon: str = "activity",
        payload: dict[str, Any] | None = None,
        commit: bool = False,
    ) -> ActivityLog:
        entry = ActivityLog(
            user_id=getattr(user, "id", None),
            business_id=getattr(business, "id", None) if business is not None else None,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            summary=summary[:400],
            icon=icon,
            payload=payload,
        )
        db.session.add(entry)
        if commit:
            db.session.commit()
        else:
            db.session.flush()
        return entry

    @staticmethod
    def system(
        message: str,
        *,
        level: str = "info",
        component: str = "app",
        context: dict[str, Any] | None = None,
        duration_ms: float | None = None,
        commit: bool = False,
    ) -> SystemEvent:
        entry = SystemEvent(
            level=level,
            component=component,
            message=message,
            context=context,
            duration_ms=duration_ms,
            request_id=_request_context()["request_id"],
        )
        db.session.add(entry)
        if commit:
            db.session.commit()
        else:
            db.session.flush()
        return entry
