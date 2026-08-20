"""Mobile-money payment orchestration.

The one place that turns a PawaPay deposit into a paid subscription. Three
different actors can settle the same deposit — the provider callback, the
waiting page polling, and a user reopening the payment later — so settlement is
written once here and guarded by a status transition rather than trusted to
each caller.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.extensions import db
from app.models import BillingCycle, MobileNetwork, Payment, PaymentStatus, User, utcnow
from app.services.billing.plans import PRO_PLAN
from app.services.billing.subscription_service import SubscriptionService
from app.services.payments.pawapay import (
    CORRESPONDENTS,
    CURRENCY,
    DepositResult,
    PawaPayClient,
    SimulationContext,
    ZambianNumber,
    get_client,
    mask_msisdn,
    new_deposit_id,
    normalise_phone,
)
from app.utils.errors import NotFoundError, PaymentValidationError

logger = logging.getLogger(__name__)

# A deposit older than this will never settle on its own — the payer walked
# away from the PIN prompt. Shown to the user as a countdown, and used to stop
# the waiting page polling forever.
DEPOSIT_TIMEOUT_SECONDS = 300


class PaymentService:
    """Creates, advances and reports on mobile-money payments."""

    def __init__(self, client: PawaPayClient | None = None) -> None:
        self.client = client or get_client()

    # -- initiation ----------------------------------------------------------

    def initiate(
        self,
        user: User,
        *,
        cycle: BillingCycle | str = BillingCycle.MONTHLY,
        network: MobileNetwork | str,
        phone: str,
        commit: bool = True,
    ) -> Payment:
        """Create the ledger row and ask the payer's network for the money.

        The row is written *before* the provider call so that a deposit which
        succeeds upstream but crashes on the way back is still recoverable: the
        deposit id is ours, and the poller will find it.
        """
        cycle = BillingCycle.coerce(cycle, BillingCycle.MONTHLY)
        number: ZambianNumber = normalise_phone(phone, expected_network=network)
        amount = PRO_PLAN.price_for(cycle)

        subscription = SubscriptionService.ensure(user, commit=False)
        payment = Payment(
            user_id=user.id,
            subscription_id=subscription.id,
            deposit_id=new_deposit_id(),
            amount=amount,
            currency=CURRENCY,
            network=number.network.value,
            correspondent=CORRESPONDENTS[number.network],
            phone_number=number.msisdn,
            status=PaymentStatus.PENDING.value,
            billing_cycle=cycle.value,
            plan_code=PRO_PLAN.code,
            environment=self.client.environment,
            is_simulated=self.client.simulated,
        )
        payment.request_payload = self.client.build_deposit_payload(
            payment.deposit_id, amount, number
        )
        db.session.add(payment)
        db.session.flush()

        try:
            result = self.client.initiate_deposit(
                deposit_id=payment.deposit_id, amount=amount, phone=number
            )
        except Exception:
            # Keep the attempt on the ledger: support needs to see the ones that
            # never left the building just as much as the ones that failed.
            payment.status = PaymentStatus.FAILED.value
            payment.failure_code = "NOT_SUBMITTED"
            payment.failure_message = "We could not send the payment request. Please try again."
            payment.completed_at = utcnow()
            if commit:
                db.session.commit()
            raise

        payment.response_payload = result.raw
        payment.submitted_at = utcnow()
        self._apply(payment, result)

        if commit:
            db.session.commit()
        logger.info(
            "Deposit %s initiated: %s %s %.2f (%s)",
            payment.deposit_id,
            number.network.short_label,
            CURRENCY,
            amount,
            "simulated" if payment.is_simulated else self.client.environment,
        )
        return payment

    # -- polling -------------------------------------------------------------

    def refresh(self, payment: Payment, *, commit: bool = True) -> Payment:
        """Poll the provider and advance the row. Safe to call repeatedly."""
        if payment.status_enum.is_terminal:
            return payment

        if self.expired(payment):
            return self._expire(payment, commit=commit)

        payment.poll_count = (payment.poll_count or 0) + 1
        payment.last_checked_at = utcnow()

        result = self.client.fetch_deposit(
            payment.deposit_id,
            simulation=SimulationContext(
                msisdn=payment.phone_number,
                started_at=payment.submitted_at or payment.created_at,
                poll_count=payment.poll_count,
            ),
        )
        payment.response_payload = result.raw
        self._apply(payment, result)

        if commit:
            db.session.commit()
        return payment

    # -- callback ------------------------------------------------------------

    def handle_callback(self, payload: dict[str, Any], *, commit: bool = True) -> Payment | None:
        """Settle from a provider callback. Returns ``None`` for unknown deposits."""
        result = self.client.parse_callback(payload)
        payment = self.by_deposit_id(result.deposit_id)
        if payment is None:
            logger.warning("Callback for unknown deposit %s ignored", result.deposit_id)
            return None

        payment.callback_payload = payload
        payment.last_checked_at = utcnow()
        self._apply(payment, result)

        if commit:
            db.session.commit()
        return payment

    # -- settlement ----------------------------------------------------------

    def _apply(self, payment: Payment, result: DepositResult) -> Payment:
        """Advance a payment to the provider's view of it, exactly once.

        The transition guard is the whole point: a callback and a poll can land
        within milliseconds of each other, and both would otherwise call
        ``activate_pro`` and grant two billing periods for one payment.
        """
        previous = payment.status_enum
        if previous.is_terminal:
            return payment

        # Lock the row so a concurrent worker settling the same deposit blocks
        # here rather than racing us through the transition check below.
        locked = db.session.get(Payment, payment.id, with_for_update=True)
        if locked is not None:
            payment = locked
            previous = payment.status_enum
            if previous.is_terminal:
                return payment

        payment.status = result.status.value
        if result.provider_reference:
            payment.provider_reference = result.provider_reference
        if result.financial_transaction_id:
            payment.financial_transaction_id = result.financial_transaction_id
        if result.failure_code:
            payment.failure_code = result.failure_code
        if result.failure_message:
            payment.failure_message = result.failure_message

        if result.status is PaymentStatus.COMPLETED:
            payment.completed_at = utcnow()
            SubscriptionService.activate_pro(
                payment.user,
                cycle=payment.billing_cycle,
                amount=payment.amount,
                commit=False,
            )
            logger.info(
                "Deposit %s completed — Pro granted to user %s",
                payment.deposit_id,
                payment.user_id,
            )
        elif result.status.is_terminal:
            payment.completed_at = utcnow()
            logger.info(
                "Deposit %s ended as %s (%s)",
                payment.deposit_id,
                result.status.value,
                result.failure_code or "no code",
            )
        return payment

    def _expire(self, payment: Payment, *, commit: bool = True) -> Payment:
        payment.status = PaymentStatus.CANCELLED.value
        payment.failure_code = "TIMEOUT"
        payment.failure_message = (
            "Nobody entered the PIN in time, so the request was cancelled. "
            "You have not been charged — you can try again."
        )
        payment.completed_at = utcnow()
        if commit:
            db.session.commit()
        return payment

    # -- queries -------------------------------------------------------------

    @staticmethod
    def expired(payment: Payment) -> bool:
        started = payment.submitted_at or payment.created_at
        if started is None:
            return False
        return (utcnow() - started).total_seconds() > DEPOSIT_TIMEOUT_SECONDS

    @staticmethod
    def seconds_remaining(payment: Payment) -> int:
        started = payment.submitted_at or payment.created_at
        if started is None:
            return DEPOSIT_TIMEOUT_SECONDS
        elapsed = (utcnow() - started).total_seconds()
        return max(0, int(DEPOSIT_TIMEOUT_SECONDS - elapsed))

    @staticmethod
    def by_deposit_id(deposit_id: str) -> Payment | None:
        return db.session.scalar(select(Payment).where(Payment.deposit_id == deposit_id))

    @staticmethod
    def for_user(user: User, public_id: str) -> Payment:
        """Fetch one of *user*'s payments, or 404 — never another tenant's."""
        payment = db.session.scalar(
            select(Payment).where(
                Payment.public_id == public_id, Payment.user_id == user.id
            )
        )
        if payment is None:
            raise NotFoundError("That payment could not be found.")
        return payment

    @staticmethod
    def history(user: User, *, limit: int = 50) -> list[Payment]:
        return list(
            db.session.scalars(
                select(Payment)
                .where(Payment.user_id == user.id)
                .order_by(Payment.created_at.desc())
                .limit(limit)
            )
        )

    @staticmethod
    def open_payment(user: User) -> Payment | None:
        """The payment the user is currently being prompted for, if any."""
        candidates = db.session.scalars(
            select(Payment)
            .where(
                Payment.user_id == user.id,
                Payment.status.in_(
                    [
                        PaymentStatus.PENDING.value,
                        PaymentStatus.ACCEPTED.value,
                        PaymentStatus.SUBMITTED.value,
                    ]
                ),
            )
            .order_by(Payment.created_at.desc())
            .limit(1)
        )
        payment = candidates.first()
        if payment is not None and PaymentService.expired(payment):
            return None
        return payment

    # -- presentation --------------------------------------------------------

    @staticmethod
    def state_payload(payment: Payment) -> dict[str, Any]:
        """The JSON the waiting page polls for."""
        status = payment.status_enum
        return {
            "public_id": payment.public_id,
            "deposit_id": payment.deposit_id,
            "status": status.value,
            "label": status.label,
            "terminal": status.is_terminal,
            "successful": status.is_successful,
            "amount": payment.amount,
            "currency": payment.currency,
            "network": payment.network_enum.short_label,
            "phone": mask_msisdn(payment.phone_number),
            "billing_cycle": payment.billing_cycle,
            "simulated": payment.is_simulated,
            "poll_count": payment.poll_count,
            "seconds_remaining": PaymentService.seconds_remaining(payment),
            "failure_code": payment.failure_code,
            "message": PaymentService.message_for(payment),
        }

    @staticmethod
    def message_for(payment: Payment) -> str:
        """One sentence, in plain English, about where the money is."""
        status = payment.status_enum
        if status is PaymentStatus.COMPLETED:
            return "Payment received. Your Pro plan is active."
        if status is PaymentStatus.PENDING:
            return "We are sending the request to your phone."
        if status is PaymentStatus.ACCEPTED:
            return f"{payment.network_enum.short_label} has accepted the request. Watch your phone."
        if status is PaymentStatus.SUBMITTED:
            return "Enter your Mobile Money PIN on your phone to approve the payment."
        if status is PaymentStatus.DUPLICATE_IGNORED:
            return "This request was a duplicate, so it was ignored. You have not been charged twice."
        return payment.failure_message or "The payment did not go through. You can try again."


def validate_checkout_phone(phone: str, network: MobileNetwork | str) -> ZambianNumber:
    """Form-level helper so the checkout form and the service agree exactly."""
    if not phone:
        raise PaymentValidationError("Enter the mobile money number to pay from.", field="phone")
    return normalise_phone(phone, expected_network=network)
