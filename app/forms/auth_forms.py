"""Authentication forms."""

from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import (
    DataRequired,
    Email,
    EqualTo,
    Length,
    Optional,
    Regexp,
    ValidationError,
)

PASSWORD_HELP = (
    "At least 10 characters, including an uppercase letter, a lowercase letter and a number."
)


class _PasswordMixin:
    @staticmethod
    def validate_password_strength(field) -> None:
        value = field.data or ""
        if len(value) < 10:
            raise ValidationError("Use at least 10 characters.")
        if not any(c.isupper() for c in value):
            raise ValidationError("Include at least one uppercase letter.")
        if not any(c.islower() for c in value):
            raise ValidationError("Include at least one lowercase letter.")
        if not any(c.isdigit() for c in value):
            raise ValidationError("Include at least one number.")


class LoginForm(FlaskForm):
    email = StringField(
        "Email address",
        validators=[DataRequired("Enter your email address."), Email("That does not look like a valid email address."), Length(max=190)],
        render_kw={"autocomplete": "email", "placeholder": "you@business.co.zm", "autofocus": True},
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired("Enter your password.")],
        render_kw={"autocomplete": "current-password", "placeholder": "••••••••••"},
    )
    remember = BooleanField("Keep me signed in on this device")
    submit = SubmitField("Sign in")


class RegistrationForm(FlaskForm, _PasswordMixin):
    full_name = StringField(
        "Full name",
        validators=[DataRequired("Enter your name."), Length(min=2, max=120)],
        render_kw={"autocomplete": "name", "placeholder": "Chanda Mwale", "autofocus": True},
    )
    email = StringField(
        "Work email",
        validators=[DataRequired("Enter your email address."), Email(), Length(max=190)],
        render_kw={"autocomplete": "email", "placeholder": "you@business.co.zm"},
    )
    phone = StringField(
        "Mobile number",
        validators=[Optional(), Length(max=32),
                    Regexp(r"^[\d\s+()\-]{6,32}$", message="Use digits, spaces and + ( ) - only.")],
        render_kw={"autocomplete": "tel", "placeholder": "+260 97 000 0000"},
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired("Choose a password."), Length(min=10, max=128)],
        description=PASSWORD_HELP,
        render_kw={"autocomplete": "new-password"},
    )
    confirm = PasswordField(
        "Confirm password",
        validators=[DataRequired("Confirm your password."), EqualTo("password", "The passwords do not match.")],
        render_kw={"autocomplete": "new-password"},
    )
    accept_terms = BooleanField(
        "I agree to the terms of use and privacy policy",
        validators=[DataRequired("You need to accept the terms to continue.")],
    )
    submit = SubmitField("Create account")

    def validate_password(self, field) -> None:
        self.validate_password_strength(field)


class ForgotPasswordForm(FlaskForm):
    email = StringField(
        "Email address",
        validators=[DataRequired("Enter your email address."), Email(), Length(max=190)],
        render_kw={"autocomplete": "email", "autofocus": True},
    )
    submit = SubmitField("Send reset link")


class ResetPasswordForm(FlaskForm, _PasswordMixin):
    password = PasswordField(
        "New password",
        validators=[DataRequired("Choose a new password."), Length(min=10, max=128)],
        description=PASSWORD_HELP,
        render_kw={"autocomplete": "new-password", "autofocus": True},
    )
    confirm = PasswordField(
        "Confirm new password",
        validators=[DataRequired(), EqualTo("password", "The passwords do not match.")],
        render_kw={"autocomplete": "new-password"},
    )
    submit = SubmitField("Set new password")

    def validate_password(self, field) -> None:
        self.validate_password_strength(field)


class ChangePasswordForm(FlaskForm, _PasswordMixin):
    current_password = PasswordField(
        "Current password", validators=[DataRequired("Enter your current password.")],
        render_kw={"autocomplete": "current-password"},
    )
    password = PasswordField(
        "New password",
        validators=[DataRequired(), Length(min=10, max=128)],
        description=PASSWORD_HELP,
        render_kw={"autocomplete": "new-password"},
    )
    confirm = PasswordField(
        "Confirm new password",
        validators=[DataRequired(), EqualTo("password", "The passwords do not match.")],
        render_kw={"autocomplete": "new-password"},
    )
    submit = SubmitField("Update password")

    def validate_password(self, field) -> None:
        self.validate_password_strength(field)
