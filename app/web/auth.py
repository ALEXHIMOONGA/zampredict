"""Authentication surface: register, sign in, verify, recover, onboard."""

from __future__ import annotations

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from app.extensions import limiter
from app.forms import (
    ForgotPasswordForm,
    LoginForm,
    RegistrationForm,
    ResetPasswordForm,
)
from app.forms.business_forms import BusinessProfileForm
from app.repositories import ReferenceRepository
from app.security import safe_redirect
from app.services.auth_service import AuthService
from app.services.business_service import BusinessService
from app.services.notifications.mailer import Mailer, MailOutcome
from app.utils.errors import ZamPredictError

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("12 per hour", methods=["POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.overview"))
    form = RegistrationForm()
    if form.validate_on_submit():
        try:
            user = AuthService().register(
                email=form.email.data,
                password=form.password.data,
                full_name=form.full_name.data,
                phone=form.phone.data,
            )
            from app.extensions import db

            db.session.commit()
            AuthService().authenticate(form.email.data, form.password.data)
            flash(f"Welcome to ZamPredict, {user.full_name.split()[0]}.", "success")
            return redirect(url_for("auth.onboarding"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")
    return render_template("auth/register.html", form=form)


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("20 per 15 minutes", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.overview"))
    form = LoginForm()
    if form.validate_on_submit():
        try:
            user = AuthService().authenticate(
                form.email.data, form.password.data, remember=form.remember.data
            )
            flash(f"Signed in as {user.full_name}.", "success")
            if not user.businesses:
                return redirect(url_for("auth.onboarding"))
            return safe_redirect("dashboard.overview")
        except ZamPredictError as exc:
            flash(exc.message, "danger")
    return render_template("auth/login.html", form=form, next=request.args.get("next", ""))


@auth_bp.route("/logout", methods=["GET", "POST"])
@login_required
def logout():
    AuthService.sign_out(current_user)
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("public.landing"))


@auth_bp.route("/verify/<token>")
def verify_email(token: str):
    try:
        AuthService().verify_email(token)
        flash("Your email address is confirmed.", "success")
    except ZamPredictError as exc:
        flash(exc.message, "danger")
    return redirect(url_for("dashboard.overview") if current_user.is_authenticated else url_for("auth.login"))


@auth_bp.route("/verify/resend", methods=["POST"])
@login_required
@limiter.limit("4 per hour")
def resend_verification():
    # This is a signed-in user acting on their own address, so unlike the
    # forgot-password path there is nothing to keep from them: tell them the
    # truth about whether a message actually left the server.
    outcome = AuthService().resend_verification(current_user)
    if outcome is MailOutcome.SENT:
        flash("Verification email sent. Check your inbox and spam folder.", "info")
    elif outcome is MailOutcome.FAILED:
        flash(
            "The mail server refused the message, so nothing was sent. "
            "An administrator can diagnose it with `flask mail-test`.",
            "danger",
        )
    else:
        flash(
            "Email is not configured on this installation, so no message was sent. "
            "The verification link is in the application log.",
            "warning",
        )
    return redirect(url_for("settings.profile"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("8 per hour", methods=["POST"])
def forgot_password():
    form = ForgotPasswordForm()
    # DEBUG is the developer's own machine. There, and only there, we expose
    # the mail configuration verdict and the reset link itself, so a password
    # reset can always be completed even with no SMTP server at all.
    debug = bool(current_app.debug)
    diagnosis = Mailer().diagnose() if debug else None

    if form.validate_on_submit():
        result = AuthService().request_password_reset(form.email.data)
        # Identical wording whether or not the account exists: the public path
        # must never confirm an address.
        flash(
            "If an account exists for that address, a reset link is on its way. "
            "Check your inbox and spam folder.",
            "info",
        )
        if not debug:
            return redirect(url_for("auth.login"))

        if diagnosis is not None and not diagnosis.ok:
            flash(f"Developer note — {diagnosis.summary()} {diagnosis.next_action}", "warning")
        elif result.outcome is MailOutcome.FAILED:
            flash(
                "Developer note — the SMTP server refused the message. The exact error is in "
                "var/logs/zampredict.log; run `flask mail-test --to you@example.com` to see it "
                "in full.",
                "danger",
            )

        if not result.account_exists:
            flash(
                "Developer note — no account exists for that address, so no email was generated. "
                "This notice is only shown in development.",
                "info",
            )
            return render_template("auth/forgot_password.html", form=form, diagnosis=diagnosis)

        reset_link = url_for("auth.reset_password", token=result.token, _external=True)
        return render_template(
            "auth/forgot_password.html",
            form=form,
            diagnosis=diagnosis,
            reset_link=reset_link,
            reset_ttl_minutes=current_app.config["PASSWORD_RESET_TTL_MINUTES"],
            mail_outcome=result.outcome.value if result.outcome else None,
        )

    return render_template("auth/forgot_password.html", form=form, diagnosis=diagnosis)


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def reset_password(token: str):
    form = ResetPasswordForm()
    if form.validate_on_submit():
        try:
            AuthService().reset_password(token, form.password.data)
            flash("Your password has been changed. Sign in with the new one.", "success")
            return redirect(url_for("auth.login"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")
    return render_template("auth/reset_password.html", form=form, token=token)


@auth_bp.route("/onboarding", methods=["GET", "POST"])
@login_required
def onboarding():
    """First-run wizard: create the initial business profile."""
    if current_user.businesses:
        return redirect(url_for("dashboard.overview"))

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
                phone=form.phone.data,
                description=form.description.data,
            )
            from app.extensions import db

            db.session.commit()
            BusinessService.set_active(current_user, business.id)
            flash(
                f"{business.display_name} is set up. Import your trading history to unlock forecasting.",
                "success",
            )
            return redirect(url_for("data.import_wizard"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    return render_template(
        "auth/onboarding.html",
        form=form,
        sectors=reference.sectors(),
        regions=reference.regions(),
    )
