"""Analysis runs: trigger the pipeline and report its progress.

The browser polls :func:`status` while a run is in flight. Both the Pro
interface and the simplified free interface use these same endpoints, so the
behaviour cannot diverge between them.
"""

from __future__ import annotations

from flask import Blueprint, flash, g, jsonify, redirect, request, url_for
from flask_login import current_user, login_required

from app.services.analytics import AnalyticsPipeline
from app.services.billing import current_entitlements
from app.utils.errors import NotFoundError

analysis_bp = Blueprint("analysis", __name__)


@analysis_bp.before_request
@login_required
def _require_business():
    if g.get("active_business") is None:
        if request.path.endswith("/status"):
            return jsonify({"state": "none", "running": False}), 200
        return redirect(url_for("auth.onboarding"))
    return None


def _job_payload(job) -> dict:
    """The shape both UIs poll. Keep it stable."""
    if job is None:
        return {"state": "none", "running": False, "progress": 0}
    return {
        "state": job.status,
        "running": job.is_running,
        "progress": job.progress,
        "step": job.current_step,
        "message": job.message,
        "steps_done": job.steps_done,
        "steps_total": job.steps_total,
        "results": job.step_results or [],
        "error": job.error,
        "duration": job.duration_seconds,
        "public_id": job.public_id,
        "finished": bool(job.finished_at),
    }


@analysis_bp.route("/run", methods=["POST"])
def run():
    """Kick off an analysis run for the active business."""
    business = g.active_business
    pipeline = AnalyticsPipeline()

    existing = pipeline.active_job(business.id)
    if existing is not None:
        if _wants_json():
            return jsonify({"queued": False, **_job_payload(existing)})
        flash("An analysis is already running. Give it a moment.", "info")
        return redirect(_back())

    job = pipeline.run_async(
        business,
        triggered_by=current_user,
        trigger=request.form.get("trigger", "manual"),
        tier_features=current_entitlements().plan.features,
    )

    if _wants_json():
        return jsonify({"queued": True, **_job_payload(job)}), 202

    flash(
        "Analysis started. Your charts will update automatically when it finishes.",
        "info",
    )
    return redirect(_back())


@analysis_bp.route("/status")
def status():
    """Current or most recent job for the active business."""
    business = g.active_business
    pipeline = AnalyticsPipeline()
    job = pipeline.active_job(business.id) or pipeline.latest_job(business.id)
    return jsonify(_job_payload(job))


@analysis_bp.route("/status/<public_id>")
def status_for(public_id: str):
    """Poll one specific job, so a page can follow the run it started."""
    from app.extensions import db
    from app.models import AnalysisJob

    job = (
        db.session.query(AnalysisJob)
        .filter(AnalysisJob.public_id == public_id)
        .first()
    )
    if job is None or job.business_id != g.active_business.id:
        raise NotFoundError("That analysis run could not be found.")
    return jsonify(_job_payload(job))


def _wants_json() -> bool:
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    )


def _back() -> str:
    target = request.form.get("next") or request.referrer
    # Only ever bounce back inside the application.
    if target and target.startswith("/"):
        return target
    if target and request.host_url and target.startswith(request.host_url):
        return target
    return url_for("dashboard.overview")
