"""ZamPredict REST API, version 1.

Session-authenticated JSON surface consumed by the front-end and available to
integrators. Every response is an envelope: successful payloads under `data`,
failures under `error`, list endpoints additionally carry `meta`.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

api_v1_bp = Blueprint("api_v1", __name__)


def ok(data, meta: dict | None = None, status: int = 200):
    payload = {"data": data}
    if meta:
        payload["meta"] = meta
    return jsonify(payload), status


def fail(code: str, message: str, status: int = 400, details=None):
    error = {"code": code, "message": message}
    if details is not None:
        error["details"] = details
    return jsonify({"error": error}), status


@api_v1_bp.before_request
def _require_authentication():
    if request.endpoint in {"api_v1.meta", "api_v1.health"}:
        return None
    if not current_user.is_authenticated:
        return fail("unauthenticated", "Sign in to use the API.", 401)

    # Programmatic access is a paid capability. Checked here so every current
    # and future endpoint is covered by one rule.
    from app.services.billing import current_entitlements, upgrade_pitch

    if not current_entitlements().can("api_access"):
        return fail("upgrade_required", upgrade_pitch("api_access"), 402)
    return None


from app.api.v1 import routes  # noqa: E402,F401  (registers the endpoints)

__all__ = ["api_v1_bp", "fail", "ok"]
