"""Pricing, upgrade and mobile-money checkout.

The paywall's public face. Every screen here is written for someone who may be
paying for software from a phone for the first time: one decision per page,
plain English, and the money always visible.
"""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from app.extensions import csrf
from app.forms.billing_forms import CancelSubscriptionForm, CheckoutForm
from app.models.base import BillingCycle, MobileNetwork, PlanTier
from app.services.audit_service import AuditService
from app.services.billing.entitlements import current_entitlements
from app.services.billing.plans import (
    ANNUAL_MONTHS_FREE,
    FREE_PLAN,
    PRO_PLAN,
    TRIAL_DAYS,
    comparison_rows,
    feature,
    upgrade_pitch,
)
from app.services.billing.subscription_service import SubscriptionService
from app.services.payments import PaymentService, get_client
from app.utils.errors import PaymentValidationError, ZamPredictError

billing_bp = Blueprint("billing", __name__)

NETWORK_CARDS = [
    {
        "value": MobileNetwork.MTN.value,
        "name": MobileNetwork.MTN.label,
        "short": MobileNetwork.MTN.short_label,
        "prefixes": "096 and 076",
        "icon": "wallet",
    },
    {
        "value": MobileNetwork.AIRTEL.value,
        "name": MobileNetwork.AIRTEL.label,
        "short": MobileNetwork.AIRTEL.short_label,
        "prefixes": "097 and 077",
        "icon": "coins",
    },
    {
        "value": MobileNetwork.ZAMTEL.value,
        "name": MobileNetwork.ZAMTEL.label,
        "short": MobileNetwork.ZAMTEL.short_label,
        "prefixes": "095 and 075",
        "icon": "banknote",
    },
]

PRICING_FAQS = [
    {
        "question": "How do I pay?",
        "answer": (
            "With MTN Mobile Money, Airtel Money or Zamtel Kwacha. You enter your number, we send "
            "a request to your phone, and you approve it with your usual PIN. No bank card is "
            "needed at any point."
        ),
    },
    {
        "question": "Will money leave my wallet before I agree?",
        "answer": (
            "No. Nothing moves until you type your PIN on your own phone. If you ignore the "
            "prompt, the request expires by itself and you are not charged."
        ),
    },
    {
        "question": "What happens when the free trial ends?",
        "answer": (
            f"Nothing is deleted. After {TRIAL_DAYS} days your account moves to the Free plan and "
            "keeps working — you keep every record you entered, your dashboard and a 30-day "
            "forecast. The Pro-only tools wait for you until you upgrade."
        ),
    },
    {
        "question": "Can I stop paying?",
        "answer": (
            "Yes, at any time, from your payment history page. You keep Pro until the period you "
            "already paid for runs out, and nothing renews after that."
        ),
    },
]


def _plan_context() -> dict:
    """Everything the pricing, upgrade and checkout screens share."""
    monthly_equivalent = PRO_PLAN.annual_price / 12
    return {
        "free_plan": FREE_PLAN,
        "pro_plan": PRO_PLAN,
        "rows": comparison_rows(),
        "trial_days": TRIAL_DAYS,
        "annual_months_free": ANNUAL_MONTHS_FREE,
        "annual_saving": PRO_PLAN.monthly_price * 12 - PRO_PLAN.annual_price,
        "annual_monthly_equivalent": monthly_equivalent,
        "entitlements": current_entitlements(),
        "networks": NETWORK_CARDS,
    }


# ---------------------------------------------------------------------------
# Public pricing
# ---------------------------------------------------------------------------


@billing_bp.route("/pricing")
def pricing():
    """The price list. Deliberately readable while signed out."""
    return render_template("billing/pricing.html", faqs=PRICING_FAQS, **_plan_context())


@billing_bp.route("/upgrade")
def upgrade():
    """The wall a Pro-only feature sends people to, with the reason attached."""
    feature_key = (request.args.get("feature") or "").strip()
    next_path = request.args.get("next") or ""
    # Only same-origin relative paths survive, so the upgrade link cannot be
    # used to bounce a signed-in user off to somebody else's site.
    if not next_path.startswith("/") or next_path.startswith("//"):
        next_path = ""

    return render_template(
        "billing/upgrade.html",
        blocked_feature=feature(feature_key),
        pitch=upgrade_pitch(feature_key) if feature_key else None,
        next_path=next_path,
        **_plan_context(),
    )


# ---------------------------------------------------------------------------
# Checkout
# ---------------------------------------------------------------------------


@billing_bp.route("/checkout", methods=["GET", "POST"])
@login_required
def checkout():
    client = get_client()
    form = CheckoutForm()

    requested_cycle = BillingCycle.coerce(request.args.get("cycle"), None)
    if request.method == "GET":
        if requested_cycle is not None:
            form.billing_cycle.data = requested_cycle.value
        form.next.data = request.args.get("next") or ""
        # Most owners pay from the number they registered with, so offer it.
        if not form.phone.data and getattr(current_user, "phone", None):
            form.phone.data = current_user.phone

    if form.validate_on_submit():
        try:
            payment = PaymentService(client).initiate(
                current_user,
                cycle=form.billing_cycle.data,
                network=form.network.data,
                phone=form.phone.data,
            )
        except PaymentValidationError as exc:
            form.phone.errors.append(exc.message)
        except ZamPredictError as exc:
            flash(exc.message, "danger")
        else:
            AuditService.record(
                "create",
                actor=current_user,
                entity_type="payment",
                entity_id=payment.id,
                description=f"Initiated {payment.billing_cycle} Pro deposit of K{payment.amount:,.0f}",
                commit=True,
            )
            return redirect(url_for("billing.payment_status", public_id=payment.public_id))

    open_payment = PaymentService.open_payment(current_user)
    return render_template(
        "billing/checkout.html",
        form=form,
        open_payment=open_payment,
        availability=client.availability(),
        mode_label=client.mode_label,
        simulated=client.simulated,
        **_plan_context(),
    )


@billing_bp.route("/payment/<public_id>")
@login_required
def payment_status(public_id: str):
    """The "check your phone" screen. One instruction, one countdown."""
    service = PaymentService()
    payment = service.for_user(current_user, public_id)
    return render_template(
        "billing/payment_status.html",
        payment=payment,
        state=service.state_payload(payment),
        pro_plan=PRO_PLAN,
    )


@billing_bp.route("/payment/<public_id>/poll")
@login_required
def payment_poll(public_id: str):
    """JSON heartbeat for the waiting page.

    Polling is also what advances an open deposit, so a user watching this
    screen does not depend on the provider callback reaching us — important
    when the app is running behind a laptop with no public URL.
    """
    service = PaymentService()
    payment = service.for_user(current_user, public_id)
    try:
        service.refresh(payment)
    except ZamPredictError as exc:
        # A provider hiccup must not break the page: report the last known
        # state and let the next tick try again.
        current_app.logger.info("Poll for %s failed: %s", payment.deposit_id, exc.message)

    return jsonify({"data": service.state_payload(payment)})


# ---------------------------------------------------------------------------
# Provider callback
# ---------------------------------------------------------------------------


@billing_bp.route("/callback/pawapay", methods=["POST"])
@csrf.exempt
def callback():
    """PawaPay's server-to-server deposit update.

    Always answers 200 for anything well-formed, including deposits we do not
    recognise: a non-2xx makes PawaPay retry a callback that will never succeed.
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": {"code": "bad_request", "message": "Expected a JSON object."}}), 400

    try:
        payment = PaymentService().handle_callback(payload)
    except ZamPredictError as exc:
        current_app.logger.warning("Unusable PawaPay callback: %s", exc.message)
        return jsonify({"status": "ignored", "reason": exc.code}), 200

    if payment is None:
        return jsonify({"status": "ignored", "reason": "unknown_deposit"}), 200
    return jsonify({"status": "accepted", "payment_status": payment.status}), 200


# ---------------------------------------------------------------------------
# Account
# ---------------------------------------------------------------------------


@billing_bp.route("/history")
@login_required
def history():
    service = PaymentService()
    subscription = SubscriptionService.ensure(current_user)
    return render_template(
        "billing/history.html",
        payments=service.history(current_user),
        subscription=subscription,
        cancel_form=CancelSubscriptionForm(),
        entitlements=current_entitlements(),
        pro_plan=PRO_PLAN,
    )


@billing_bp.route("/cancel", methods=["POST"])
@login_required
def cancel():
    form = CancelSubscriptionForm()
    if not form.validate_on_submit():
        flash("We could not process that request. Please try again.", "danger")
        return redirect(url_for("billing.history"))

    subscription = SubscriptionService.cancel(current_user, reason=form.reason.data or None)
    AuditService.record(
        "update",
        actor=current_user,
        entity_type="subscription",
        entity_id=subscription.id,
        description="Cancelled automatic renewal",
        commit=True,
    )

    if subscription.effective_tier is PlanTier.PRO and subscription.current_period_end:
        flash(
            "Automatic renewal is off. You keep Pro until "
            f"{subscription.current_period_end.strftime('%d %B %Y')}.",
            "info",
        )
    else:
        flash("Automatic renewal is off. Your account is on the Free plan.", "info")
    return redirect(url_for("billing.history"))
