"""Administration console."""

from __future__ import annotations

from datetime import timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import (
    AccountStatus,
    Business,
    Role,
    SeasonalFactor,
    SeasonalFactorType,
    SystemSetting,
    User,
    utcnow,
)
from app.repositories import (
    AuditRepository,
    ModelRunRepository,
    PlatformRepository,
    ReferenceRepository,
    SeasonalFactorRepository,
    SystemEventRepository,
)
from app.security import admin_required
from app.services.analytics import ComparativeAnalytics
from app.services.audit_service import AuditService
from app.services.charts import builder
from app.services.ml import ModelRegistry
from app.utils.pagination import PageRequest

admin_bp = Blueprint("admin", __name__)


@admin_bp.before_request
@login_required
@admin_required
def _admin_only():
    return None


@admin_bp.route("/")
def overview():
    platform = PlatformRepository()
    counters = platform.platform_counters()
    comparative = ComparativeAnalytics()
    return render_template(
        "admin/overview.html",
        counters=counters,
        charts={
            "signups": builder.platform_growth(platform.signups_by_month(12)),
            "sectors": builder.distribution_bar(platform.sector_distribution(), "sector", "count"),
            "health": builder.distribution_bar(platform.health_distribution(), "band", "count"),
            "sector_revenue": builder.distribution_bar(
                comparative.sector_performance(180), "sector", "revenue"
            ),
        },
        recent_events=SystemEventRepository().recent(12),
        model_summary=ModelRunRepository().platform_summary(),
        registry=ModelRegistry().disk_usage(),
    )


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


@admin_bp.route("/users")
def users():
    platform = PlatformRepository()
    page_request = PageRequest.from_request(default_per_page=25)
    stmt = platform.user_search_select(
        search=page_request.search, status=request.args.get("status") or None
    )
    page = platform.paginate(stmt, page_request)
    return render_template(
        "admin/users.html",
        page=page,
        page_request=page_request,
        statuses=AccountStatus.values(),
        roles=db.session.query(Role).order_by(Role.name).all(),
    )


@admin_bp.route("/users/<int:user_id>")
def user_detail(user_id: int):
    user = db.session.get(User, user_id)
    if user is None:
        flash("User not found.", "danger")
        return redirect(url_for("admin.users"))
    from app.repositories import ActivityRepository

    return render_template(
        "admin/user_detail.html",
        user=user,
        roles=db.session.query(Role).order_by(Role.name).all(),
        activity=ActivityRepository().for_user(user.id, 40),
    )


@admin_bp.route("/users/<int:user_id>/update", methods=["POST"])
def update_user(user_id: int):
    user = db.session.get(User, user_id)
    if user is None:
        flash("User not found.", "danger")
        return redirect(url_for("admin.users"))
    if user.id == current_user.id and request.form.get("status") == AccountStatus.SUSPENDED.value:
        flash("You cannot suspend your own account.", "warning")
        return redirect(url_for("admin.user_detail", user_id=user_id))

    before = user.to_dict()
    status = request.form.get("status")
    if status in AccountStatus.values():
        user.status = status
        if status == AccountStatus.ACTIVE.value:
            user.locked_until = None
            user.failed_login_count = 0
    role_names = set(request.form.getlist("roles"))
    if role_names:
        user.roles = db.session.query(Role).filter(Role.name.in_(role_names)).all()
    AuditService.record(
        "admin", actor=current_user, entity_type="User", entity_id=user.id,
        description=f"Updated account {user.email}", before=before, after=user.to_dict(),
    )
    db.session.commit()
    flash(f"{user.email} updated.", "success")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@admin_bp.route("/users/<int:user_id>/unlock", methods=["POST"])
def unlock_user(user_id: int):
    user = db.session.get(User, user_id)
    if user:
        user.locked_until = None
        user.failed_login_count = 0
        user.status = AccountStatus.ACTIVE.value
        AuditService.record(
            "admin", actor=current_user, entity_type="User", entity_id=user.id,
            description=f"Unlocked account {user.email}",
        )
        db.session.commit()
        flash(f"{user.email} unlocked.", "success")
    return redirect(url_for("admin.users"))


# ---------------------------------------------------------------------------
# Businesses
# ---------------------------------------------------------------------------


@admin_bp.route("/businesses")
def businesses():
    platform = PlatformRepository()
    reference = ReferenceRepository()
    page_request = PageRequest.from_request(default_per_page=25)
    stmt = platform.business_search_select(
        search=page_request.search,
        sector_id=int(request.args["sector"]) if request.args.get("sector", "").isdigit() else None,
        region_id=int(request.args["region"]) if request.args.get("region", "").isdigit() else None,
    )
    page = platform.paginate(stmt, page_request)
    return render_template(
        "admin/businesses.html",
        page=page,
        page_request=page_request,
        sectors=reference.sectors(),
        regions=reference.regions(),
    )


@admin_bp.route("/businesses/<int:business_id>")
def business_detail(business_id: int):
    business = db.session.get(Business, business_id)
    if business is None:
        flash("Business not found.", "danger")
        return redirect(url_for("admin.businesses"))
    from app.repositories import AlertRepository, AssessmentRepository, DatasetRepository

    return render_template(
        "admin/business_detail.html",
        business=business,
        datasets=DatasetRepository().recent(business.id, 10),
        runs=ModelRunRepository().history(business.id, 10),
        assessment=AssessmentRepository().latest(business.id),
        alerts=AlertRepository().open_alerts(business.id, 10),
    )


# ---------------------------------------------------------------------------
# Seasonal factors
# ---------------------------------------------------------------------------


@admin_bp.route("/seasonal-factors")
def seasonal_factors():
    repo = SeasonalFactorRepository()
    page_request = PageRequest.from_request(default_per_page=50)
    stmt = repo.search_select(
        search=page_request.search,
        factor_type=request.args.get("type") or None,
        region=request.args.get("region") or None,
    )
    page = repo.paginate(stmt, page_request)
    return render_template(
        "admin/seasonal_factors.html",
        page=page,
        page_request=page_request,
        types=SeasonalFactorType.values(),
        regions=ReferenceRepository().regions(),
    )


@admin_bp.route("/seasonal-factors/new", methods=["GET", "POST"])
@admin_bp.route("/seasonal-factors/<int:factor_id>", methods=["GET", "POST"])
def edit_seasonal_factor(factor_id: int | None = None):
    from app.forms.business_forms import SeasonalFactorForm

    reference = ReferenceRepository()
    factor = db.session.get(SeasonalFactor, factor_id) if factor_id else None
    form = SeasonalFactorForm(obj=factor)
    form.region_code.choices = [("national", "National")] + [
        (r.code, r.name) for r in reference.regions()
    ]
    form.sector_code.choices = [("", "All sectors")] + [
        (s.code, s.name) for s in reference.sectors()
    ]

    if form.validate_on_submit():
        payload = {
            "name": form.name.data,
            "factor_type": form.factor_type.data,
            "start_month": form.start_month.data,
            "start_day": form.start_day.data,
            "end_month": form.end_month.data,
            "end_day": form.end_day.data,
            "region_code": form.region_code.data,
            "sector_code": form.sector_code.data or None,
            "impact_multiplier": float(form.impact_multiplier.data),
            "confidence": float(form.confidence.data),
            "lead_days": form.lead_days.data or 0,
            "lag_days": form.lag_days.data or 0,
            "description": form.description.data,
            "is_active": form.is_active.data,
        }
        if factor is None:
            factor = SeasonalFactor(**payload)
            db.session.add(factor)
            action = "Created"
        else:
            for key, value in payload.items():
                setattr(factor, key, value)
            action = "Updated"
        AuditService.record(
            "admin", actor=current_user, entity_type="SeasonalFactor",
            entity_id=factor.id, description=f"{action} seasonal factor '{factor.name}'",
        )
        db.session.commit()
        flash(f"{action} seasonal factor '{factor.name}'.", "success")
        return redirect(url_for("admin.seasonal_factors"))

    return render_template("admin/seasonal_factor_form.html", form=form, factor=factor)


@admin_bp.route("/seasonal-factors/<int:factor_id>/delete", methods=["POST"])
def delete_seasonal_factor(factor_id: int):
    factor = db.session.get(SeasonalFactor, factor_id)
    if factor:
        AuditService.record(
            "admin", actor=current_user, entity_type="SeasonalFactor", entity_id=factor.id,
            description=f"Deleted seasonal factor '{factor.name}'",
        )
        db.session.delete(factor)
        db.session.commit()
        flash("Seasonal factor deleted.", "info")
    return redirect(url_for("admin.seasonal_factors"))


@admin_bp.route("/seasonal-factors/reseed", methods=["POST"])
def reseed_seasonal_factors():
    from app.seeds import seed_seasonal_factors

    created = seed_seasonal_factors(replace=request.form.get("replace") == "1")
    db.session.commit()
    flash(f"Seasonal catalogue refreshed ({created} new entries).", "success")
    return redirect(url_for("admin.seasonal_factors"))


# ---------------------------------------------------------------------------
# Models, audit, system
# ---------------------------------------------------------------------------


@admin_bp.route("/models")
def models():
    from app.models import ModelRun
    from sqlalchemy import select

    page_request = PageRequest.from_request(default_per_page=30)
    repo = ModelRunRepository()
    stmt = select(ModelRun).order_by(ModelRun.created_at.desc())
    if request.args.get("purpose"):
        stmt = stmt.where(ModelRun.purpose == request.args["purpose"])
    if request.args.get("status"):
        stmt = stmt.where(ModelRun.status == request.args["status"])
    page = repo.paginate(stmt, page_request)
    return render_template(
        "admin/models.html",
        page=page,
        page_request=page_request,
        summary=repo.platform_summary(),
        registry=ModelRegistry().disk_usage(),
    )


@admin_bp.route("/audit")
def audit():
    repo = AuditRepository()
    page_request = PageRequest.from_request(default_per_page=50)
    since = None
    if request.args.get("days", "").isdigit():
        since = utcnow() - timedelta(days=int(request.args["days"]))
    stmt = repo.search_select(
        search=page_request.search,
        action=request.args.get("action") or None,
        outcome=request.args.get("outcome") or None,
        since=since,
    )
    page = repo.paginate(stmt, page_request)
    return render_template("admin/audit.html", page=page, page_request=page_request)


@admin_bp.route("/system", methods=["GET", "POST"])
def system():
    settings = db.session.query(SystemSetting).order_by(
        SystemSetting.group, SystemSetting.label
    ).all()
    if request.method == "POST":
        for setting in settings:
            if not setting.is_editable:
                continue
            key = f"setting_{setting.key}"
            if key in request.form:
                setting.value = request.form.get(key, "").strip()
        AuditService.record(
            "admin", actor=current_user, entity_type="SystemSetting",
            description="Updated platform settings",
        )
        db.session.commit()
        flash("Settings saved.", "success")
        return redirect(url_for("admin.system"))

    grouped: dict[str, list[SystemSetting]] = {}
    for setting in settings:
        grouped.setdefault(setting.group, []).append(setting)

    from app.services.forecasting import kernel_availability

    return render_template(
        "admin/system.html",
        grouped=grouped,
        events=SystemEventRepository().recent(60),
        kernels=kernel_availability(),
        registry=ModelRegistry().disk_usage(),
        counters=PlatformRepository().platform_counters(),
    )
