"""Checkout and subscription forms."""

from __future__ import annotations

from flask_wtf import FlaskForm
from wtforms import HiddenField, RadioField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional, ValidationError

from app.models.base import BillingCycle, MobileNetwork
from app.services.billing.plans import ANNUAL_MONTHS_FREE, PRO_PLAN
from app.services.payments.pawapay import normalise_phone
from app.utils.errors import PaymentValidationError

NETWORK_CHOICES = [
    (MobileNetwork.MTN.value, "MTN Mobile Money"),
    (MobileNetwork.AIRTEL.value, "Airtel Money"),
    (MobileNetwork.ZAMTEL.value, "Zamtel Kwacha"),
]

CYCLE_CHOICES = [
    (BillingCycle.MONTHLY.value, f"Every month — K{PRO_PLAN.monthly_price:,.0f}"),
    (
        BillingCycle.ANNUAL.value,
        f"Once a year — K{PRO_PLAN.annual_price:,.0f} ({ANNUAL_MONTHS_FREE} months free)",
    ),
]


class CheckoutForm(FlaskForm):
    """Three decisions, in the order a shop owner makes them."""

    billing_cycle = RadioField(
        "How often do you want to pay?",
        choices=CYCLE_CHOICES,
        default=BillingCycle.MONTHLY.value,
        validators=[DataRequired("Choose monthly or yearly.")],
    )
    network = RadioField(
        "Which mobile money do you use?",
        choices=NETWORK_CHOICES,
        default=MobileNetwork.MTN.value,
        validators=[DataRequired("Choose MTN, Airtel or Zamtel.")],
    )
    phone = StringField(
        "Your mobile money number",
        validators=[DataRequired("Enter the number to pay from."), Length(min=9, max=20)],
        description="The phone that will receive the PIN prompt. For example 0977 123 456.",
        render_kw={
            "autocomplete": "tel",
            "inputmode": "tel",
            "placeholder": "0977 123 456",
            "autofocus": True,
        },
    )
    next = HiddenField()
    submit = SubmitField("Send the payment request to my phone")

    def validate_phone(self, field) -> None:
        """Reject a number that contradicts the chosen network before we pay.

        Sending an MTN PIN prompt to an Airtel wallet just fails slowly and
        confusingly at the correspondent, so it is caught here instead.
        """
        try:
            normalise_phone(field.data, expected_network=self.network.data)
        except PaymentValidationError as exc:
            raise ValidationError(exc.message) from exc


class CancelSubscriptionForm(FlaskForm):
    reason = TextAreaField(
        "Why are you cancelling? (optional)",
        validators=[Optional(), Length(max=500)],
        description="This helps us fix what is not working. You can leave it blank.",
        render_kw={"rows": 3, "placeholder": "Too expensive, not using it, missing a feature…"},
    )
    submit = SubmitField("Stop automatic renewal")
