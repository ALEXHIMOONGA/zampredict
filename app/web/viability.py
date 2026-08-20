"""Viability and business-health surface."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.models import ViabilityAssessment
from app.repositories import AssessmentRepository, ModelRunRepository
from app.security import clamp_int, scoped_or_404
from app.services.analytics import ComparativeAnalytics
from app.services.charts import builder
from app.services.ml import ViabilityModel
from app.services.scoring import DIMENSIONS, ViabilityService
from app.services.billing import gate
from app.utils.errors import ZamPredictError

viability_bp = Blueprint("viability", __name__)


@viability_bp.before_request
@login_required
def _require_business():
    if not current_user.businesses:
        return redirect(url_for("auth.onboarding"))
    return None


# Entire surface is a Pro capability.
viability_bp.before_request(gate("viability_scoring"))


@viability_bp.route("/")
def index():
    business = g.active_business
    service = ViabilityService()
    assessments = AssessmentRepository()
    latest = assessments.latest(business.id)
    comparative = ComparativeAnalytics()

    charts = {
        "gauge": builder.health_gauge(latest.health_score if latest else 0),
        "trend": builder.score_trend(service.trend(business, 18)),
        "radar": builder.dimension_radar(comparative.dimension_radar(business)),
    }
    if latest:
        charts["components"] = builder.component_bars(latest.components)

    grouped: dict[str, list] = {}
    if latest:
        for component in latest.components:
            grouped.setdefault(component.dimension, []).append(component)

    survival_run = ModelRunRepository().active_for(business.id, "viability")

    return render_template(
        "viability/index.html",
        assessment=latest,
        charts=charts,
        grouped=grouped,
        dimensions=DIMENSIONS,
        history=assessments.trend(business.id, 12),
        percentile=service.percentile_in_sector(business),
        survival_run=survival_run,
    )


@viability_bp.route("/assess", methods=["POST"])
def assess():
    business = g.active_business
    window = clamp_int(request.form.get("window", 180), 30, 730, 180)
    try:
        assessment = ViabilityService().assess(
            business, window_days=window, requested_by=current_user
        )
        flash(
            f"Assessment complete — health {assessment.health_score:.0f}/100, "
            f"viability {assessment.viability_score:.0f}/100.",
            "success",
        )
    except ZamPredictError as exc:
        flash(exc.message, "warning")
    return redirect(url_for("viability.index"))


@viability_bp.route("/train-survival", methods=["POST"])
def train_survival():
    business = g.active_business
    try:
        run = ViabilityModel().train(business, triggered_by=current_user)
        accuracy = (run.metrics or {}).get("accuracy")
        detail = f" at {accuracy * 100:.0f}% cross-validated accuracy" if accuracy else ""
        flash(f"Survival classifier v{run.version} trained{detail}.", "success")
    except ZamPredictError as exc:
        flash(exc.message, "warning")
    return redirect(url_for("viability.index"))


@viability_bp.route("/<int:assessment_id>")
def detail(assessment_id: int):
    assessment = scoped_or_404(ViabilityAssessment, assessment_id)
    grouped: dict[str, list] = {}
    for component in assessment.components:
        grouped.setdefault(component.dimension, []).append(component)
    return render_template(
        "viability/detail.html",
        assessment=assessment,
        grouped=grouped,
        dimensions=DIMENSIONS,
        charts={
            "gauge": builder.health_gauge(assessment.health_score),
            "components": builder.component_bars(assessment.components),
        },
    )
