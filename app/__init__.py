"""ZamPredict application factory.

Wiring order matters: configuration -> extensions -> models -> security ->
blueprints -> error handlers -> template environment -> CLI.
"""

from __future__ import annotations

import logging
import time
import uuid
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from app.extensions import cache, csrf, db, limiter, login_manager, mail, migrate
from app.utils.errors import ZamPredictError

__version__ = "2.0.0"


def create_app(config_name: str | None = None) -> Flask:
    from config import resolve_config

    config_class = resolve_config(config_name)

    app = Flask(
        __name__,
        instance_relative_config=True,
        static_folder="static",
        template_folder="templates",
    )
    app.config.from_object(config_class)
    config_class.init_app(app)

    _configure_logging(app)
    _init_extensions(app)
    _register_request_lifecycle(app)
    _register_blueprints(app)
    _register_error_handlers(app)
    _register_template_environment(app)
    _register_cli(app)

    app.logger.info(
        "ZamPredict %s booted in %s mode", __version__, app.config.get("ENV_NAME", "unknown")
    )
    return app


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


def _configure_logging(app: Flask) -> None:
    log_dir = Path(app.config["LOG_DIR"])
    log_dir.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(request_id)s | %(message)s"
    )

    class _RequestIdFilter(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            record.request_id = getattr(g, "request_id", "-") if request else "-"
            return True

    file_handler = RotatingFileHandler(
        log_dir / "zampredict.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(_RequestIdFilter())
    file_handler.setLevel(logging.INFO)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(_RequestIdFilter())

    app.logger.handlers.clear()
    app.logger.addHandler(file_handler)
    app.logger.addHandler(stream_handler)
    app.logger.setLevel(logging.DEBUG if app.debug else logging.INFO)

    for noisy in ("werkzeug", "cmdstanpy", "prophet", "matplotlib"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Extensions
# ---------------------------------------------------------------------------


def _init_extensions(app: Flask) -> None:
    db.init_app(app)
    migrate.init_app(app, db, directory="migrations", compare_type=True)
    login_manager.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)
    cache.init_app(app)
    if app.config.get("RATELIMIT_ENABLED", True):
        limiter.init_app(app)

    import app.models  # noqa: F401  (registers mappers)
    from app.models import User

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    @login_manager.unauthorized_handler
    def unauthorized():
        from flask import flash, redirect, url_for

        if request.path.startswith("/api/"):
            return jsonify({"error": {"code": "unauthenticated", "message": "Sign-in required."}}), 401
        flash("Please sign in to continue.", "info")
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))


# ---------------------------------------------------------------------------
# Request lifecycle
# ---------------------------------------------------------------------------


def _register_request_lifecycle(app: Flask) -> None:
    from app.security import enforce_session_timeout, register_security_headers

    register_security_headers(app)

    @app.before_request
    def _start_timer() -> None:
        g.request_id = uuid.uuid4().hex[:12]
        g.started_at = time.perf_counter()

    app.before_request(enforce_session_timeout)

    @app.before_request
    def _load_active_business() -> None:
        from flask_login import current_user

        g.active_business = None
        g.user_businesses = []
        if current_user.is_authenticated:
            from app.services.billing import SubscriptionService
            from app.services.business_service import BusinessService

            # Accounts that predate the trial feature get theirs on first
            # request, so entitlement resolution never has to handle a null.
            if current_user.subscription is None:
                SubscriptionService.ensure(current_user)

            g.user_businesses = current_user.businesses
            g.active_business = BusinessService.resolve_active(current_user)

    @app.after_request
    def _finish_timer(response):
        started = getattr(g, "started_at", None)
        if started is not None:
            elapsed_ms = (time.perf_counter() - started) * 1000
            response.headers["X-Response-Time"] = f"{elapsed_ms:.1f}ms"
            response.headers["X-Request-Id"] = getattr(g, "request_id", "-")
            if elapsed_ms > 1500:
                app.logger.warning("Slow request %s %s took %.0fms", request.method, request.path, elapsed_ms)
        return response

    @app.teardown_appcontext
    def _remove_session(exception=None):
        if exception is not None:
            db.session.rollback()
        db.session.remove()


# ---------------------------------------------------------------------------
# Blueprints
# ---------------------------------------------------------------------------


def _register_blueprints(app: Flask) -> None:
    from app.api.v1 import api_v1_bp
    from app.simple import simple_bp
    from app.web.admin import admin_bp
    from app.web.alerts import alerts_bp
    from app.web.analysis import analysis_bp
    from app.web.analytics import analytics_bp
    from app.web.auth import auth_bp
    from app.web.billing import billing_bp
    from app.web.dashboard import dashboard_bp
    from app.web.data import data_bp
    from app.web.forecasting import forecasting_bp
    from app.web.public import public_bp
    from app.web.reports import reports_bp
    from app.web.scenarios import scenarios_bp
    from app.web.settings import settings_bp
    from app.web.viability import viability_bp

    app.register_blueprint(public_bp)
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(dashboard_bp, url_prefix="/dashboard")
    app.register_blueprint(data_bp, url_prefix="/data")
    app.register_blueprint(forecasting_bp, url_prefix="/forecasting")
    app.register_blueprint(viability_bp, url_prefix="/viability")
    app.register_blueprint(analytics_bp, url_prefix="/analytics")
    app.register_blueprint(analysis_bp, url_prefix="/analysis")
    app.register_blueprint(alerts_bp, url_prefix="/alerts")
    app.register_blueprint(scenarios_bp, url_prefix="/scenarios")
    app.register_blueprint(reports_bp, url_prefix="/reports")
    app.register_blueprint(settings_bp, url_prefix="/settings")
    app.register_blueprint(billing_bp, url_prefix="/billing")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(api_v1_bp, url_prefix="/api/v1")

    # The simplified interface for users who are not comfortable with the
    # full console. Same services, same database, same entitlements — only
    # the presentation differs.
    app.register_blueprint(simple_bp, url_prefix="/simple")

    csrf.exempt(api_v1_bp)


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


def _wants_json() -> bool:
    if request.path.startswith("/api/"):
        return True
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    accept = request.accept_mimetypes
    return accept.best == "application/json" and accept["application/json"] > accept["text/html"]


def _register_error_handlers(app: Flask) -> None:
    @app.errorhandler(ZamPredictError)
    def _handle_domain_error(error: ZamPredictError):
        app.logger.info("Domain error [%s]: %s", error.code, error.message)
        if _wants_json():
            return jsonify(error.to_dict()), error.status_code
        return (
            render_template(
                "errors/generic.html",
                status_code=error.status_code,
                title=error.code.replace("_", " ").title(),
                message=error.message,
                details=error.details,
            ),
            error.status_code,
        )

    @app.errorhandler(HTTPException)
    def _handle_http_error(error: HTTPException):
        if _wants_json():
            return (
                jsonify(
                    {
                        "error": {
                            "code": error.name.lower().replace(" ", "_"),
                            "message": error.description,
                        }
                    }
                ),
                error.code or 500,
            )
        template = f"errors/{error.code}.html"
        try:
            return render_template(template, error=error), error.code
        except Exception:
            return (
                render_template(
                    "errors/generic.html",
                    status_code=error.code,
                    title=error.name,
                    message=error.description,
                    details=None,
                ),
                error.code or 500,
            )

    @app.errorhandler(Exception)
    def _handle_unexpected(error: Exception):
        db.session.rollback()
        app.logger.exception("Unhandled exception: %s", error)
        if _wants_json():
            return (
                jsonify(
                    {
                        "error": {
                            "code": "internal_error",
                            "message": "An unexpected error occurred. The incident has been logged.",
                            "request_id": getattr(g, "request_id", None),
                        }
                    }
                ),
                500,
            )
        return render_template("errors/500.html", request_id=getattr(g, "request_id", None)), 500


# ---------------------------------------------------------------------------
# Template environment
# ---------------------------------------------------------------------------


def _register_template_environment(app: Flask) -> None:
    from datetime import datetime, timezone

    from app.utils.formatting import JINJA_FILTERS

    app.jinja_env.filters.update(JINJA_FILTERS)
    app.jinja_env.trim_blocks = True
    app.jinja_env.lstrip_blocks = True
    app.jinja_env.add_extension("jinja2.ext.do")

    from app.utils.pagination import page_url, sort_url

    app.jinja_env.globals["page_url"] = page_url
    app.jinja_env.globals["sort_url"] = sort_url

    # Entitlement helpers are registered as environment globals rather than
    # context-processor values because macros imported with `{% from %}` do
    # not receive the template context. A locked-feature macro that cannot see
    # `upgrade_pitch` fails at render time, which is exactly the sort of thing
    # that only shows up for the users who are on the free plan.
    from app.services.billing import feature_available, upgrade_pitch

    app.jinja_env.globals["upgrade_pitch"] = upgrade_pitch
    app.jinja_env.globals["feature_available"] = feature_available

    @app.context_processor
    def _inject_globals():
        from app.navigation import build_navigation

        business = getattr(g, "active_business", None)
        open_alerts = 0
        if business is not None:
            try:
                from app.repositories import AlertRepository

                open_alerts = sum(AlertRepository().counts_by_severity(business.id).values())
            except Exception:  # pragma: no cover - never block rendering on a badge
                open_alerts = 0

        from app.services.billing import (
            FREE_PLAN,
            PRO_PLAN,
            current_entitlements,
            feature_available,
            upgrade_pitch,
        )

        entitlements = current_entitlements()

        return {
            "APP_NAME": app.config["APP_NAME"],
            "APP_VERSION": app.config["APP_VERSION"],
            "APP_TAGLINE": app.config["APP_TAGLINE"],
            "CURRENCY": app.config["DEFAULT_CURRENCY"],
            "CURRENCY_SYMBOL": app.config["DEFAULT_CURRENCY_SYMBOL"],
            "current_year": datetime.now(timezone.utc).year,
            "navigation": build_navigation(),
            "active_business": business,
            "user_businesses": getattr(g, "user_businesses", []),
            "open_alert_count": open_alerts,
            # Entitlements are needed by nearly every template to decide
            # between the real control and the upgrade prompt.
            "entitlements": entitlements,
            "feature_available": feature_available,
            "upgrade_pitch": upgrade_pitch,
            "FREE_PLAN": FREE_PLAN,
            "PRO_PLAN": PRO_PLAN,
        }

    @app.template_global()
    def asset_url(filename: str) -> str:
        """Cache-busted static URL."""
        from flask import url_for

        static_path = Path(app.static_folder or "") / filename
        version = int(static_path.stat().st_mtime) if static_path.exists() else 0
        return url_for("static", filename=filename, v=version)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _register_cli(app: Flask) -> None:
    from app.cli import register_commands

    register_commands(app)
