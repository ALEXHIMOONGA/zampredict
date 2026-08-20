"""Authorisation guards, ownership checks and session hardening."""

from __future__ import annotations

from datetime import timedelta
from functools import wraps
from typing import Callable

from flask import abort, current_app, flash, g, redirect, request, session, url_for
from flask_login import current_user, logout_user

from app.models.base import RoleName, utcnow
from app.utils.errors import AuthorizationError, NotFoundError

SESSION_ACTIVITY_KEY = "_last_seen"


# ---------------------------------------------------------------------------
# Decorators
# ---------------------------------------------------------------------------


def roles_required(*roles: str) -> Callable:
    """Allow the view only for users holding at least one of `roles`."""

    def decorator(view: Callable) -> Callable:
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                return current_app.login_manager.unauthorized()
            if not current_user.has_role(*roles) and not current_user.is_admin:
                _deny("You do not have permission to open that page.")
            return view(*args, **kwargs)

        return wrapper

    return decorator


def admin_required(view: Callable) -> Callable:
    return roles_required(RoleName.ADMIN.value)(view)


def permission_required(code: str) -> Callable:
    def decorator(view: Callable) -> Callable:
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                return current_app.login_manager.unauthorized()
            if not current_user.has_permission(code):
                _deny(f"Missing permission: {code}.")
            return view(*args, **kwargs)

        return wrapper

    return decorator


def _deny(message: str):
    if request.blueprint and request.blueprint.startswith("api"):
        raise AuthorizationError(message)
    abort(403, description=message)


# ---------------------------------------------------------------------------
# Ownership resolution
# ---------------------------------------------------------------------------


def owned_business_or_404(business_id: int):
    """Fetch a business the current user is allowed to see, else 404.

    Returning 404 rather than 403 avoids leaking the existence of other
    tenants' records.
    """
    from app.models import Business

    business = current_app.extensions["sqlalchemy"].session.get(Business, business_id)
    if business is None:
        raise NotFoundError("Business not found.")
    if business.owner_id != current_user.id and not current_user.is_admin:
        raise NotFoundError("Business not found.")
    return business


def scoped_or_404(model, entity_id: int, *, business_attr: str = "business_id"):
    """Fetch any business-scoped entity, enforcing tenant isolation."""
    from app.extensions import db

    entity = db.session.get(model, entity_id)
    if entity is None:
        raise NotFoundError(f"{model.__name__} not found.")
    business_id = getattr(entity, business_attr, None)
    if business_id is None:
        raise NotFoundError(f"{model.__name__} not found.")
    owned_business_or_404(business_id)
    return entity


# ---------------------------------------------------------------------------
# Session lifecycle
# ---------------------------------------------------------------------------


def enforce_session_timeout() -> None:
    """Idle-timeout logout, executed as a before_request hook."""
    if not current_user.is_authenticated:
        return
    timeout = timedelta(minutes=current_app.config["SESSION_TIMEOUT_MINUTES"])
    now = utcnow()
    last_seen_raw = session.get(SESSION_ACTIVITY_KEY)
    if last_seen_raw:
        try:
            from datetime import datetime

            last_seen = datetime.fromisoformat(last_seen_raw)
            if now - last_seen > timeout:
                logout_user()
                session.clear()
                flash("Your session expired after a period of inactivity.", "warning")
                g.session_expired = True
                return
        except ValueError:
            pass
    session[SESSION_ACTIVITY_KEY] = now.isoformat()
    session.permanent = True


def redirect_target(default_endpoint: str = "dashboard.overview") -> str:
    """Safe `next` handling - only same-host relative paths are honoured."""
    target = request.args.get("next") or request.form.get("next")
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return url_for(default_endpoint)


def safe_redirect(default_endpoint: str = "dashboard.overview"):
    return redirect(redirect_target(default_endpoint))
