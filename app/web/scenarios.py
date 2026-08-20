"""What-if simulator surface."""

from __future__ import annotations

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Scenario
from app.repositories import ScenarioRepository
from app.security import clamp_int, scoped_or_404
from app.services.charts import builder
from app.services.simulation import LEVERS, ScenarioSimulator
from app.services.billing import gate
from app.utils.errors import ZamPredictError

scenarios_bp = Blueprint("scenarios", __name__)


@scenarios_bp.before_request
@login_required
def _require_business():
    if not current_user.businesses:
        return redirect(url_for("auth.onboarding"))
    return None


# Entire surface is a Pro capability.
scenarios_bp.before_request(gate("simulator"))


@scenarios_bp.route("/", methods=["GET", "POST"])
def index():
    business = g.active_business
    simulator = ScenarioSimulator()
    horizon = clamp_int(request.values.get("horizon", 90), 30, 365, 90)

    assumptions = simulator.default_assumptions()
    result = None
    error = None

    if request.method == "POST":
        assumptions = simulator.sanitise(
            {key: request.form.get(key, spec["default"]) for key, spec in LEVERS.items()}
        )
        try:
            result = simulator.run(business, assumptions, horizon_days=horizon)
        except ZamPredictError as exc:
            error = exc.message
    else:
        try:
            result = simulator.run(business, assumptions, horizon_days=horizon)
        except ZamPredictError as exc:
            error = exc.message

    charts = {}
    if result:
        charts = {
            "revenue": builder.scenario_comparison(result.series, key="revenue"),
            "profit": builder.scenario_comparison(result.series, key="profit"),
            "cash": builder.scenario_comparison(result.series, key="cash"),
        }

    return render_template(
        "scenarios/index.html",
        levers=LEVERS,
        assumptions=assumptions,
        result=result,
        error=error,
        charts=charts,
        horizon=horizon,
        saved=ScenarioRepository().recent(business.id, 12),
    )


@scenarios_bp.route("/simulate", methods=["POST"])
def simulate():
    """JSON endpoint powering the live-updating slider panel."""
    business = g.active_business
    payload = request.get_json(silent=True) or {}
    horizon = clamp_int(payload.get("horizon", 90), 30, 365, 90)
    simulator = ScenarioSimulator()
    try:
        result = simulator.run(business, payload.get("assumptions", {}), horizon_days=horizon)
    except ZamPredictError as exc:
        return jsonify(exc.to_dict()), exc.status_code
    return jsonify(
        {
            **result.to_dict(),
            "charts": {
                "revenue": builder.scenario_comparison(result.series, key="revenue"),
                "profit": builder.scenario_comparison(result.series, key="profit"),
                "cash": builder.scenario_comparison(result.series, key="cash"),
            },
        }
    )


@scenarios_bp.route("/save", methods=["POST"])
def save():
    business = g.active_business
    simulator = ScenarioSimulator()
    horizon = clamp_int(request.form.get("horizon", 90), 30, 365, 90)
    assumptions = simulator.sanitise(
        {key: request.form.get(key, spec["default"]) for key, spec in LEVERS.items()}
    )
    try:
        result = simulator.run(business, assumptions, horizon_days=horizon)
        scenario = simulator.save(
            business, request.form.get("name", ""), result, horizon_days=horizon, actor=current_user
        )
        flash(f"Scenario '{scenario.name}' saved.", "success")
        return redirect(url_for("scenarios.detail", scenario_id=scenario.id))
    except ZamPredictError as exc:
        flash(exc.message, "danger")
    return redirect(url_for("scenarios.index"))


@scenarios_bp.route("/<int:scenario_id>")
def detail(scenario_id: int):
    scenario = scoped_or_404(Scenario, scenario_id)
    charts = {
        "revenue": builder.scenario_comparison(scenario.series or {}, key="revenue"),
        "profit": builder.scenario_comparison(scenario.series or {}, key="profit"),
        "cash": builder.scenario_comparison(scenario.series or {}, key="cash"),
    }
    return render_template("scenarios/detail.html", scenario=scenario, charts=charts, levers=LEVERS)


@scenarios_bp.route("/<int:scenario_id>/delete", methods=["POST"])
def delete(scenario_id: int):
    scenario = scoped_or_404(Scenario, scenario_id)
    db.session.delete(scenario)
    db.session.commit()
    flash("Scenario deleted.", "info")
    return redirect(url_for("scenarios.index"))


@scenarios_bp.route("/<int:scenario_id>/pin", methods=["POST"])
def pin(scenario_id: int):
    scenario = scoped_or_404(Scenario, scenario_id)
    scenario.is_pinned = not scenario.is_pinned
    db.session.commit()
    return redirect(request.referrer or url_for("scenarios.index"))
