"""Account, business and notification settings."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.forms import ChangePasswordForm, NotificationForm
from app.forms.business_forms import BusinessProfileForm, ProfileForm
from app.repositories import ActivityRepository, ReferenceRepository
from app.security import owned_business_or_404
from app.services.auth_service import AuthService
from app.services.business_service import BusinessService
from app.services.billing import current_entitlements, upgrade_pitch
from app.utils.errors import ZamPredictError

settings_bp = Blueprint("settings", __name__)


@settings_bp.before_request
@login_required
def _authenticated():
    return None


@settings_bp.route("/", methods=["GET", "POST"])
def profile():
    form = ProfileForm(obj=current_user)
    password_form = ChangePasswordForm()
    notification_form = NotificationForm(obj=current_user)

    if form.submit.data and form.validate_on_submit():
        try:
            AuthService().update_profile(
                current_user,
                full_name=form.full_name.data,
                email=form.email.data,
                phone=form.phone.data,
                job_title=form.job_title.data,
            )
            flash("Profile updated.", "success")
            return redirect(url_for("settings.profile"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    return render_template(
        "settings/profile.html",
        form=form,
        password_form=password_form,
        notification_form=notification_form,
        activity=ActivityRepository().for_user(current_user.id, 25),
    )


@settings_bp.route("/password", methods=["POST"])
def change_password():
    form = ChangePasswordForm()
    if form.validate_on_submit():
        try:
            AuthService().change_password(
                current_user, form.current_password.data, form.password.data
            )
            flash("Password updated.", "success")
        except ZamPredictError as exc:
            flash(exc.message, "danger")
    else:
        for field, errors in form.errors.items():
            for error in errors:
                flash(error, "danger")
    return redirect(url_for("settings.profile"))


@settings_bp.route("/notifications", methods=["POST"])
def notifications():
    form = NotificationForm()
    if form.validate_on_submit():
        AuthService().update_profile(
            current_user,
            notify_email=form.notify_email.data,
            notify_alerts=form.notify_alerts.data,
            notify_weekly_digest=form.notify_weekly_digest.data,
        )
        flash("Notification preferences saved.", "success")
    return redirect(url_for("settings.profile"))


@settings_bp.route("/businesses")
def businesses():
    return render_template("settings/businesses.html", businesses=current_user.businesses)


@settings_bp.route("/businesses/new", methods=["GET", "POST"])
def new_business():
    # Checked on GET as well as POST: showing a form the user is not allowed
    # to submit is a worse experience than telling them up front.
    entitlements = current_entitlements()
    if entitlements.business_quota_reached(len(current_user.businesses)):
        flash(upgrade_pitch("unlimited_businesses"), "warning")
        return redirect(
            url_for(
                "billing.upgrade",
                feature="unlimited_businesses",
                next=url_for("settings.businesses"),
            )
        )

    reference = ReferenceRepository()
    form = BusinessProfileForm()
    form.sector_id.choices = reference.sector_choices()
    form.region_id.choices = reference.region_choices()

    if form.validate_on_submit():
        try:
            business = BusinessService().create(
                current_user,
                name=form.name.data,
                sector_id=form.sector_id.data,
                region_id=form.region_id.data,
                founded_on=form.founded_on.data,
                employee_count=form.employee_count.data or 1,
                monthly_operating_cost=float(form.monthly_operating_cost.data or 0),
                opening_cash_balance=float(form.opening_cash_balance.data or 0),
                trading_name=form.trading_name.data,
                city=form.city.data,
                address=form.address.data,
                phone=form.phone.data,
                website=form.website.data,
                registration_number=form.registration_number.data,
                description=form.description.data,
            )
            db.session.commit()
            BusinessService.set_active(current_user, business.id)
            flash(f"{business.display_name} created.", "success")
            return redirect(url_for("data.import_wizard"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    return render_template("settings/business_form.html", form=form, mode="create")


@settings_bp.route("/businesses/<int:business_id>", methods=["GET", "POST"])
def edit_business(business_id: int):
    business = owned_business_or_404(business_id)
    reference = ReferenceRepository()
    form = BusinessProfileForm(obj=business)
    form.sector_id.choices = reference.sector_choices()
    form.region_id.choices = reference.region_choices()

    if form.validate_on_submit():
        try:
            BusinessService().update_profile(
                business,
                current_user,
                name=form.name.data,
                trading_name=form.trading_name.data,
                sector_id=form.sector_id.data,
                region_id=form.region_id.data,
                city=form.city.data,
                address=form.address.data,
                phone=form.phone.data,
                website=form.website.data,
                registration_number=form.registration_number.data,
                founded_on=form.founded_on.data,
                employee_count=form.employee_count.data,
                monthly_operating_cost=float(form.monthly_operating_cost.data or 0),
                opening_cash_balance=float(form.opening_cash_balance.data or 0),
                target_gross_margin=float(form.target_gross_margin.data or 0.3),
                description=form.description.data,
            )
            db.session.commit()
            flash("Business profile saved.", "success")
            return redirect(url_for("settings.businesses"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    return render_template(
        "settings/business_form.html", form=form, business=business, mode="edit"
    )


@settings_bp.route("/businesses/<int:business_id>/delete", methods=["POST"])
def delete_business(business_id: int):
    business = owned_business_or_404(business_id)
    if request.form.get("confirm", "").strip().lower() != business.name.strip().lower():
        flash("Type the business name exactly to confirm deletion.", "warning")
        return redirect(url_for("settings.edit_business", business_id=business_id))
    name = business.display_name
    db.session.delete(business)
    db.session.commit()
    flash(f"{name} and all of its records were deleted.", "info")
    return redirect(url_for("settings.businesses"))
