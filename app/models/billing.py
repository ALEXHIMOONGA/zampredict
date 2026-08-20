"""Commercial models: plans, subscriptions and mobile-money payments.

The pricing catalogue lives in :mod:`app.services.billing.plans` — this module
stores only what must survive a restart. A :class:`Subscription` is a per-user
singleton; :class:`Payment` is an append-only ledger of PawaPay deposit
attempts, one row per initiated deposit, never mutated except to advance its
status along the PawaPay lifecycle.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import (
    BaseModel,
    BillingCycle,
    MobileNetwork,
    PaymentStatus,
    PlanTier,
    PublicIdMixin,
    SubscriptionStatus,
    utcnow,
)


class Subscription(BaseModel, PublicIdMixin):
    """The single source of truth for what a user is entitled to.

    Every user gets exactly one row, created at registration with a 14-day
    trial. ``effective_tier`` is the only property callers should read — it
    collapses trial expiry, period expiry and cancellation into one answer.
    """

    __tablename__ = "subscriptions"
    __serialize__ = (
        "id", "public_id", "tier", "status", "billing_cycle",
        "trial_ends_at", "current_period_end", "created_at",
    )
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_subscription_user"),
        CheckConstraint(
            "tier IN ('trial', 'free', 'pro')", name="ck_subscription_tier"
        ),
        Index("ix_subscription_status_period", "status", "current_period_end"),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    tier: Mapped[str] = mapped_column(
        String(20), default=PlanTier.TRIAL.value, nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(20), default=SubscriptionStatus.TRIALING.value, nullable=False, index=True
    )
    billing_cycle: Mapped[str | None] = mapped_column(String(20))

    trial_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_reason: Mapped[str | None] = mapped_column(Text())

    # Denormalised counters so the paywall never has to aggregate at read time.
    lifetime_paid_zmw: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    renewal_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    trial_extended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Set by an administrator to grant Pro without payment (pilots, partners).
    comped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    comped_note: Mapped[str | None] = mapped_column(Text())

    user = relationship("User", back_populates="subscription")
    payments = relationship(
        "Payment",
        back_populates="subscription",
        order_by="Payment.created_at.desc()",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    # -- lifecycle -----------------------------------------------------------

    @classmethod
    def start_trial(cls, user_id: int, *, days: int = 14) -> "Subscription":
        now = utcnow()
        return cls(
            user_id=user_id,
            tier=PlanTier.TRIAL.value,
            status=SubscriptionStatus.TRIALING.value,
            trial_started_at=now,
            trial_ends_at=now + timedelta(days=days),
        )

    # -- derived state -------------------------------------------------------

    @property
    def effective_tier(self) -> PlanTier:
        """What the user actually gets right now, expiry included.

        Reading ``tier`` directly is a bug: a row can say ``pro`` while its
        period has lapsed. This property is what every guard consults.
        """
        if self.comped:
            return PlanTier.PRO
        now = utcnow()
        if self.tier == PlanTier.PRO.value:
            if self.current_period_end and self.current_period_end > now:
                return PlanTier.PRO
            return PlanTier.FREE
        if self.tier == PlanTier.TRIAL.value:
            if self.trial_ends_at and self.trial_ends_at > now:
                return PlanTier.PRO
            return PlanTier.FREE
        return PlanTier.FREE

    @property
    def is_pro(self) -> bool:
        return self.effective_tier is PlanTier.PRO

    @property
    def on_trial(self) -> bool:
        return (
            not self.comped
            and self.tier == PlanTier.TRIAL.value
            and bool(self.trial_ends_at)
            and self.trial_ends_at > utcnow()
        )

    @property
    def trial_expired(self) -> bool:
        return (
            self.tier == PlanTier.TRIAL.value
            and bool(self.trial_ends_at)
            and self.trial_ends_at <= utcnow()
        )

    @property
    def days_remaining(self) -> int:
        """Whole days left on whichever clock is running. 0 when nothing is."""
        end = self.trial_ends_at if self.on_trial else self.current_period_end
        if end is None:
            return 0
        delta = end - utcnow()
        return max(0, delta.days + (1 if delta.seconds else 0))

    @property
    def expires_at(self) -> datetime | None:
        return self.trial_ends_at if self.on_trial else self.current_period_end

    @property
    def state_label(self) -> str:
        if self.comped:
            return "Pro (complimentary)"
        if self.on_trial:
            days = self.days_remaining
            return f"Free trial — {days} day{'s' if days != 1 else ''} left"
        if self.is_pro:
            return f"Pro — renews in {self.days_remaining} days"
        if self.trial_expired:
            return "Free plan — trial ended"
        return "Free plan"

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Subscription user={self.user_id} {self.effective_tier.value}>"


class Payment(BaseModel, PublicIdMixin):
    """One PawaPay deposit attempt.

    ``deposit_id`` is the UUID we generate and hand to PawaPay; it is the
    idempotency key for the whole exchange and is what the callback quotes
    back to us, so it carries a unique index.
    """

    __tablename__ = "payments"
    __serialize__ = (
        "id", "public_id", "deposit_id", "amount", "currency", "network",
        "phone_number", "status", "billing_cycle", "created_at", "completed_at",
    )
    __table_args__ = (
        UniqueConstraint("deposit_id", name="uq_payment_deposit_id"),
        CheckConstraint("amount > 0", name="ck_payment_amount_positive"),
        Index("ix_payment_user_created", "user_id", "created_at"),
        Index("ix_payment_status_created", "status", "created_at"),
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subscription_id: Mapped[int | None] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="SET NULL"), index=True
    )

    deposit_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="ZMW", nullable=False)

    network: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    correspondent: Mapped[str] = mapped_column(String(40), nullable=False)
    phone_number: Mapped[str] = mapped_column(String(20), nullable=False)

    status: Mapped[str] = mapped_column(
        String(24), default=PaymentStatus.PENDING.value, nullable=False, index=True
    )
    billing_cycle: Mapped[str] = mapped_column(
        String(20), default=BillingCycle.MONTHLY.value, nullable=False
    )
    plan_code: Mapped[str] = mapped_column(String(40), default="pro", nullable=False)

    failure_code: Mapped[str | None] = mapped_column(String(60))
    failure_message: Mapped[str | None] = mapped_column(Text())
    provider_reference: Mapped[str | None] = mapped_column(String(80))
    financial_transaction_id: Mapped[str | None] = mapped_column(String(80))

    environment: Mapped[str] = mapped_column(String(20), default="sandbox", nullable=False)
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    poll_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Full request/response envelopes, kept for dispute resolution and audit.
    request_payload: Mapped[dict | None] = mapped_column(JSONB)
    response_payload: Mapped[dict | None] = mapped_column(JSONB)
    callback_payload: Mapped[dict | None] = mapped_column(JSONB)

    user = relationship("User", back_populates="payments")
    subscription = relationship("Subscription", back_populates="payments")

    @property
    def status_enum(self) -> PaymentStatus:
        return PaymentStatus.coerce(self.status, PaymentStatus.PENDING)

    @property
    def network_enum(self) -> MobileNetwork:
        return MobileNetwork.coerce(self.network, MobileNetwork.MTN)

    @property
    def is_settled(self) -> bool:
        return self.status_enum.is_successful

    @property
    def is_open(self) -> bool:
        return not self.status_enum.is_terminal

    @property
    def masked_phone(self) -> str:
        digits = "".join(c for c in self.phone_number if c.isdigit())
        return f"{digits[:3]}•••{digits[-3:]}" if len(digits) >= 7 else self.phone_number

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Payment {self.deposit_id[:8]} {self.status} {self.amount:.2f}>"
