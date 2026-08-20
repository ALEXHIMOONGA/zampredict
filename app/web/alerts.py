"""Alert centre."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import Alert, AlertCategory, AlertSeverity, AlertStatus
from app.repositories import AlertRepository
from app.security import scoped_or_404
from app.services.alerts import AlertEngine
from app.utils.errors import ZamPredictError
from app.services.billing import current_entitlements
from app.utils.pagination import PageRequest

alerts_bp = Blueprint("alerts", __name__)


@alerts_bp.before_request
@login_required
def _require_business():
    if not current_user.businesses:
        return redirect(url_for("auth.onboarding"))
    return None


@alerts_bp.route("/")
def index():
    business = g.active_business
    repo = AlertRepository()
    page_request = PageRequest.from_request(default_per_page=20)
    stmt = repo.search_select(
        business.id,
        status=request.args.get("status") or None,
        severity=request.args.get("severity") or None,
        category=request.args.get("category") or None,
        search=page_request.search,
    )
    page = repo.paginate(stmt, page_request)

    # Free accounts see their three most urgent alerts. The repository sorts
    # by severity then recency, so trimming the page keeps the ones that
    # matter rather than an arbitrary three.
    entitlements = current_entitlements()
    hidden_alerts = 0
    if entitlements.max_alerts >= 0:
        total = page.total if hasattr(page, "total") else len(page.items)
        page.items = entitlements.clamp_alerts(list(page.items))
        hidden_alerts = max(0, total - len(page.items))

    return render_template(
        "alerts/index.html",
        page=page,
        hidden_alerts=hidden_alerts,
        page_request=page_request,
        summary=AlertEngine().summary(business),
        severities=AlertSeverity.values(),
        statuses=AlertStatus.values(),
        categories=AlertCategory.values(),
    )


@alerts_bp.route("/refresh", methods=["POST"])
def refresh():
    business = g.active_business
    try:
        created = AlertEngine().evaluate(business, actor=current_user)
        if created:
            flash(f"{len(created)} new insight(s) found.", "success")
        else:
            flash("No new insights — everything currently within tolerance.", "info")
    except ZamPredictError as exc:
        flash(exc.message, "warning")
    return redirect(url_for("alerts.index"))


@alerts_bp.route("/<int:alert_id>")
def detail(alert_id: int):
    alert = scoped_or_404(Alert, alert_id)
    return render_template("alerts/detail.html", alert=alert)


@alerts_bp.route("/<int:alert_id>/<action>", methods=["POST"])
def update(alert_id: int, action: str):
    alert = scoped_or_404(Alert, alert_id)
    engine = AlertEngine()
    handlers = {
        "acknowledge": engine.acknowledge,
        "resolve": engine.resolve,
        "dismiss": engine.dismiss,
    }
    handler = handlers.get(action)
    if handler is None:
        flash("Unknown action.", "danger")
    else:
        handler(alert, current_user)
        flash(f"Alert {action}d.", "info")
    return redirect(request.referrer or url_for("alerts.index"))


@alerts_bp.route("/bulk", methods=["POST"])
def bulk():
    business = g.active_business
    action = request.form.get("action", "")
    ids = [int(i) for i in request.form.getlist("alert_ids") if i.isdigit()]
    if not ids:
        flash("Select at least one alert.", "warning")
    elif action not in {"acknowledge", "resolve", "dismiss"}:
        flash("Unknown action.", "danger")
    else:
        count = AlertEngine().bulk_update(business, ids, action, current_user)
        flash(f"{count} alert(s) updated.", "info")
    return redirect(url_for("alerts.index"))
