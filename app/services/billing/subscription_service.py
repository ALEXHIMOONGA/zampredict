"""Subscription lifecycle: start a trial, activate Pro, let it lapse.

The only writer of :class:`Subscription` rows. Keeping mutation in one place
means the invariant "a paid period always extends from whichever is later,
now or the current period end" is stated once and cannot be got wrong by a
caller who forgets to check.
"""

from __future__ import annotations

from datetime import timedelta

from app.extensions import db
from app.models import (
    BillingCycle,
    PlanTier,
    Subscription,
    SubscriptionStatus,
    User,
    utcnow,
)
from app.services.billing.plans import PRO_PLAN, TRIAL_DAYS

# How long a paid period lasts. Annual is 365 days rather than 12 calendar
# months so the renewal date never lands on a day that does not exist.
PERIOD_DAYS = {BillingCycle.MONTHLY: 30, BillingCycle.ANNUAL: 365}


class SubscriptionService:
    """Creates and advances subscriptions."""

    # -- creation ------------------------------------------------------------

    @staticmethod
    def ensure(user: User, *, commit: bool = True) -> Subscription:
        """Return the user's subscription, starting a trial if they have none.

        Called from registration and, defensively, from the request lifecycle —
        an account created before this feature shipped still gets its trial the
        first time it signs in.
        """
        if user.subscription is not None:
            return user.subscription

        subscription = Subscription.start_trial(user.id, days=TRIAL_DAYS)
        db.session.add(subscription)
        if commit:
            db.session.commit()
        else:
            db.session.flush()
        user.subscription = subscription
        return subscription

    # -- activation ----------------------------------------------------------

    @staticmethod
    def activate_pro(
        user: User,
        *,
        cycle: BillingCycle | str = BillingCycle.MONTHLY,
        amount: float | None = None,
        commit: bool = True,
    ) -> Subscription:
        """Grant or extend Pro after a successful payment.

        Extends from ``max(now, current_period_end)`` so a user who renews
        early keeps the time they already paid for.
        """
        cycle = BillingCycle.coerce(cycle, BillingCycle.MONTHLY)
        subscription = SubscriptionService.ensure(user, commit=False)

        now = utcnow()
        anchor = now
        if (
            subscription.tier == PlanTier.PRO.value
            and subscription.current_period_end
            and subscription.current_period_end > now
        ):
            anchor = subscription.current_period_end

        subscription.tier = PlanTier.PRO.value
        subscription.status = SubscriptionStatus.ACTIVE.value
        subscription.billing_cycle = cycle.value
        subscription.current_period_start = now if anchor == now else subscription.current_period_start
        subscription.current_period_end = anchor + timedelta(days=PERIOD_DAYS[cycle])
        subscription.cancelled_at = None
        subscription.cancellation_reason = None
        subscription.renewal_count = (subscription.renewal_count or 0) + 1
        subscription.lifetime_paid_zmw = (subscription.lifetime_paid_zmw or 0.0) + float(
            amount if amount is not None else PRO_PLAN.price_for(cycle)
        )

        if commit:
            db.session.commit()
        return subscription

    # -- downgrade -----------------------------------------------------------

    @staticmethod
    def cancel(user: User, *, reason: str | None = None, commit: bool = True) -> Subscription:
        """Cancel renewal. The user keeps Pro until the period they paid for ends."""
        subscription = SubscriptionService.ensure(user, commit=False)
        subscription.status = SubscriptionStatus.CANCELLED.value
        subscription.cancelled_at = utcnow()
        subscription.cancellation_reason = reason
        if commit:
            db.session.commit()
        return subscription

    @staticmethod
    def expire_lapsed() -> int:
        """Move expired trials and periods to the free tier.

        Not required for correctness — ``effective_tier`` already treats a
        lapsed row as free — but it keeps the stored state honest so admin
        reporting and the database agree with what users actually see.
        """
        now = utcnow()
        changed = 0

        lapsed_trials = (
            db.session.query(Subscription)
            .filter(
                Subscription.tier == PlanTier.TRIAL.value,
                Subscription.trial_ends_at.isnot(None),
                Subscription.trial_ends_at <= now,
            )
            .all()
        )
        for subscription in lapsed_trials:
            subscription.tier = PlanTier.FREE.value
            subscription.status = SubscriptionStatus.EXPIRED.value
            changed += 1

        lapsed_paid = (
            db.session.query(Subscription)
            .filter(
                Subscription.tier == PlanTier.PRO.value,
                Subscription.comped.is_(False),
                Subscription.current_period_end.isnot(None),
                Subscription.current_period_end <= now,
            )
            .all()
        )
        for subscription in lapsed_paid:
            subscription.tier = PlanTier.FREE.value
            subscription.status = SubscriptionStatus.EXPIRED.value
            changed += 1

        if changed:
            db.session.commit()
        return changed

    # -- administrative ------------------------------------------------------

    @staticmethod
    def comp(user: User, *, note: str | None = None, commit: bool = True) -> Subscription:
        """Grant Pro indefinitely without payment (pilots, partners, staff)."""
        subscription = SubscriptionService.ensure(user, commit=False)
        subscription.comped = True
        subscription.comped_note = note
        subscription.status = SubscriptionStatus.ACTIVE.value
        if commit:
            db.session.commit()
        return subscription

    @staticmethod
    def uncomp(user: User, *, commit: bool = True) -> Subscription:
        subscription = SubscriptionService.ensure(user, commit=False)
        subscription.comped = False
        subscription.comped_note = None
        if commit:
            db.session.commit()
        return subscription

    @staticmethod
    def extend_trial(user: User, *, days: int = 7, commit: bool = True) -> Subscription:
        """One-time goodwill extension, guarded so it cannot be repeated."""
        subscription = SubscriptionService.ensure(user, commit=False)
        if subscription.trial_extended:
            return subscription
        base = subscription.trial_ends_at or utcnow()
        subscription.trial_ends_at = max(base, utcnow()) + timedelta(days=days)
        subscription.tier = PlanTier.TRIAL.value
        subscription.status = SubscriptionStatus.TRIALING.value
        subscription.trial_extended = True
        if commit:
            db.session.commit()
        return subscription
