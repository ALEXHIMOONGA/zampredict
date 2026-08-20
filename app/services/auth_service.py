"""Authentication, registration, verification and password recovery."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from flask import current_app, request
from flask_login import login_user, logout_user

from app.extensions import db
from app.models import AccountStatus, RoleName, User, utcnow
from app.repositories import RoleRepository, UserRepository
from app.security.sanitize import clean_text, normalise_email
from app.services.audit_service import AuditService
from app.services.notifications.mailer import Mailer, MailOutcome
from app.utils.errors import AuthenticationError, ConflictError, ValidationError


@dataclass(frozen=True)
class PasswordResetRequest:
    """Outcome of a reset request, for the caller's eyes only.

    `account_exists` must never reach an anonymous visitor — the public
    forgot-password page shows the same message either way. It is here so that
    development builds and operators can distinguish "no such account" from
    "email is broken", which is otherwise impossible to tell apart.
    """

    account_exists: bool
    token: str | None
    outcome: MailOutcome | None

AVATAR_PALETTE = [
    "#1B4DFF", "#0E9F6E", "#7E3AF2", "#E3A008", "#E02424",
    "#0694A2", "#5850EC", "#C27803", "#057A55", "#D61F69",
]


class AuthService:
    def __init__(self) -> None:
        self.users = UserRepository()
        self.roles = RoleRepository()
        self.mailer = Mailer()

    # -- registration ------------------------------------------------------
    def register(
        self,
        *,
        email: str,
        password: str,
        full_name: str,
        phone: str | None = None,
        job_title: str | None = None,
    ) -> User:
        email = normalise_email(email)
        full_name = clean_text(full_name, max_length=120, allow_newlines=False)
        self._validate_password(password)

        if self.users.email_taken(email):
            raise ConflictError("An account with that email address already exists.")

        user = User(
            email=email,
            full_name=full_name or email.split("@")[0].title(),
            phone=clean_text(phone, max_length=32, allow_newlines=False) or None,
            job_title=clean_text(job_title, max_length=80, allow_newlines=False) or None,
            status=AccountStatus.ACTIVE.value,
            avatar_colour=AVATAR_PALETTE[abs(hash(email)) % len(AVATAR_PALETTE)],
        )
        user.set_password(password)
        owner_role = self.roles.by_name(RoleName.OWNER.value)
        if owner_role:
            user.roles.append(owner_role)
        db.session.add(user)
        db.session.flush()

        token = user.issue_verification_token()
        self.mailer.send_verification(user, token)

        AuditService.record(
            "create", actor=user, entity_type="User", entity_id=user.id,
            description=f"Registered account {user.email}",
        )
        AuditService.activity(
            "Created a ZamPredict account", user=user, action="create", icon="user-plus"
        )
        return user

    @staticmethod
    def _validate_password(password: str) -> None:
        min_length = current_app.config["PASSWORD_MIN_LENGTH"]
        issues = []
        if len(password or "") < min_length:
            issues.append(f"at least {min_length} characters")
        if not any(c.isupper() for c in password or ""):
            issues.append("an uppercase letter")
        if not any(c.islower() for c in password or ""):
            issues.append("a lowercase letter")
        if not any(c.isdigit() for c in password or ""):
            issues.append("a number")
        if issues:
            raise ValidationError("Your password needs " + ", ".join(issues) + ".")

    # -- login -------------------------------------------------------------
    def authenticate(self, email: str, password: str, *, remember: bool = False) -> User:
        email = normalise_email(email)
        user = self.users.by_email(email)
        ip = (request.headers.get("X-Forwarded-For", request.remote_addr) or "").split(",")[0].strip()

        if user is None:
            AuditService.record(
                "login_failed", entity_type="User", description=f"Unknown email {email}",
                outcome="failure", commit=True,
            )
            raise AuthenticationError("Those credentials do not match our records.")

        if user.is_locked:
            AuditService.record(
                "login_failed", actor=user, entity_type="User", entity_id=user.id,
                description="Login attempt on locked account", outcome="failure", commit=True,
            )
            raise AuthenticationError(
                "This account is temporarily locked after repeated failed sign-in attempts. "
                "Try again shortly or reset your password."
            )

        if user.status == AccountStatus.SUSPENDED.value:
            raise AuthenticationError("This account has been suspended. Contact your administrator.")

        if not user.check_password(password):
            user.register_failed_login(
                current_app.config["MAX_FAILED_LOGINS"],
                current_app.config["ACCOUNT_LOCKOUT_MINUTES"],
            )
            AuditService.record(
                "login_failed", actor=user, entity_type="User", entity_id=user.id,
                description=f"Failed sign-in ({user.failed_login_count} consecutive)",
                outcome="failure",
            )
            db.session.commit()
            remaining = current_app.config["MAX_FAILED_LOGINS"] - user.failed_login_count
            if remaining <= 2 and remaining > 0:
                raise AuthenticationError(
                    f"Those credentials do not match our records. {remaining} attempt(s) remaining "
                    "before the account is locked."
                )
            raise AuthenticationError("Those credentials do not match our records.")

        user.register_successful_login(ip)
        login_user(user, remember=remember)
        AuditService.record(
            "login", actor=user, entity_type="User", entity_id=user.id,
            description="Signed in successfully",
        )
        AuditService.activity("Signed in", user=user, action="login", icon="log-in")
        db.session.commit()
        return user

    @staticmethod
    def sign_out(user) -> None:
        if getattr(user, "is_authenticated", False):
            AuditService.record(
                "logout", actor=user, entity_type="User", entity_id=user.id,
                description="Signed out", commit=True,
            )
        logout_user()

    # -- verification ------------------------------------------------------
    def verify_email(self, token: str) -> User:
        user = self.users.by_verification_token(token)
        if user is None:
            raise ValidationError("That verification link is invalid or has already been used.")
        user.email_verified = True
        user.email_verification_token = None
        db.session.commit()
        AuditService.record(
            "update", actor=user, entity_type="User", entity_id=user.id,
            description="Verified email address", commit=True,
        )
        return user

    def resend_verification(self, user) -> MailOutcome:
        token = user.issue_verification_token()
        db.session.commit()
        return self.mailer.send_verification(user, token)

    # -- password recovery -------------------------------------------------
    def request_password_reset(self, email: str) -> PasswordResetRequest:
        """Always succeeds from the caller's perspective (no account enumeration).

        The returned record carries the issued token and the delivery outcome.
        Callers must not leak either to the public: it exists so that the
        development UI can show the reset link when SMTP is unavailable, and so
        that operators can tell a failed send from a suppressed one.
        """
        user = self.users.by_email(normalise_email(email))
        if user is None:
            return PasswordResetRequest(account_exists=False, token=None, outcome=None)
        token = user.issue_reset_token(current_app.config["PASSWORD_RESET_TTL_MINUTES"])
        db.session.commit()
        outcome = self.mailer.send_password_reset(user, token)
        AuditService.record(
            "security", actor=user, entity_type="User", entity_id=user.id,
            description=f"Password reset requested (email {outcome.value})", commit=True,
        )
        return PasswordResetRequest(account_exists=True, token=token, outcome=outcome)

    def reset_password(self, token: str, new_password: str) -> User:
        user = self.users.by_reset_token(token)
        if user is None or not user.reset_token_valid(token):
            raise ValidationError("That reset link is invalid or has expired. Request a new one.")
        self._validate_password(new_password)
        user.set_password(new_password)
        user.clear_reset_token()
        user.failed_login_count = 0
        user.locked_until = None
        if user.status == AccountStatus.LOCKED.value:
            user.status = AccountStatus.ACTIVE.value
        db.session.commit()
        AuditService.record(
            "security", actor=user, entity_type="User", entity_id=user.id,
            description="Password reset completed", commit=True,
        )
        return user

    def change_password(self, user, current_password: str, new_password: str) -> None:
        if not user.check_password(current_password):
            raise ValidationError("Your current password is incorrect.")
        self._validate_password(new_password)
        if user.check_password(new_password):
            raise ValidationError("Choose a password you have not used before.")
        user.set_password(new_password)
        db.session.commit()
        AuditService.record(
            "security", actor=user, entity_type="User", entity_id=user.id,
            description="Password changed", commit=True,
        )

    # -- profile -----------------------------------------------------------
    def update_profile(self, user, **attrs: Any) -> User:
        before = user.to_dict()
        for key in ("full_name", "phone", "job_title", "timezone", "locale"):
            if key in attrs and attrs[key] is not None:
                setattr(user, key, clean_text(attrs[key], max_length=120, allow_newlines=False))
        for key in ("notify_email", "notify_alerts", "notify_weekly_digest"):
            if key in attrs:
                setattr(user, key, bool(attrs[key]))
        new_email = normalise_email(attrs.get("email") or "")
        if new_email and new_email != user.email:
            if self.users.email_taken(new_email, exclude_id=user.id):
                raise ConflictError("That email address is already in use.")
            user.email = new_email
            user.email_verified = False
            token = user.issue_verification_token()
            self.mailer.send_verification(user, token)
        db.session.commit()
        AuditService.record(
            "update", actor=user, entity_type="User", entity_id=user.id,
            description="Updated profile", before=before, after=user.to_dict(), commit=True,
        )
        return user
