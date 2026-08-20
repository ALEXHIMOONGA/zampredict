"""Entitlement resolution and enforcement.

Two rules govern this module:

1. **Server-side or it does not count.** Hiding a button is a courtesy;
   :func:`require_feature` is the actual control. Every gated route carries the
   decorator, so a hand-crafted request is refused exactly like a click.
2. **One answer, one place.** Templates, views, the API and the simple UI all
   ask :class:`Entitlements` the same question and get the same answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import wraps

from flask import flash, redirect, request, url_for
from flask_login import current_user

from app.models.base import PlanTier
from app.services.billing.plans import PlanDefinition, plan_for, upgrade_pitch
from app.utils.errors import ZamPredictError


class UpgradeRequired(ZamPredictError):
    """Raised when a free account reaches for a Pro capability."""

    code = "upgrade_required"
    status_code = 402

    def __init__(self, feature_key: str, message: str | None = None):
        self.feature_key = feature_key
        super().__init__(
            message or upgrade_pitch(feature_key), details={"feature": feature_key}
        )


@dataclass(frozen=True)
class Entitlements:
    """An immutable snapshot of what one user may do right now."""

    tier: PlanTier
    plan: PlanDefinition
    on_trial: bool
    trial_days_left: int
    expires_at: object | None

    # -- capability questions ------------------------------------------------

    def can(self, feature_key: str) -> bool:
        return self.plan.allows(feature_key)

    def cannot(self, feature_key: str) -> bool:
        return not self.can(feature_key)

    def require(self, feature_key: str) -> None:
        if not self.can(feature_key):
            raise UpgradeRequired(feature_key)

    # -- quantitative limits -------------------------------------------------

    @property
    def max_businesses(self) -> int:
        return self.plan.max_businesses

    @property
    def max_alerts(self) -> int:
        return self.plan.max_alerts

    @property
    def max_forecast_horizon(self) -> int:
        return self.plan.max_forecast_horizon

    def business_quota_reached(self, current_count: int) -> bool:
        limit = self.plan.max_businesses
        return limit >= 0 and current_count >= limit

    def clamp_horizon(self, requested: int) -> int:
        """Trim a forecast horizon to what the plan allows.

        Deliberately silent: a free user asking for 365 days gets 30 rather
        than an error, because a shorter forecast is still a useful answer.
        """
        return max(7, min(int(requested or 30), self.plan.max_forecast_horizon))

    def clamp_alerts(self, alerts: list) -> list:
        limit = self.plan.max_alerts
        return alerts if limit < 0 else alerts[:limit]

    @property
    def analytics_window_days(self) -> int:
        """How far back analytics may look. ``-1`` means everything."""
        return self.plan.analytics_window_days

    def clamp_window(self, requested: int) -> int:
        """Trim an analysis window to what the plan allows.

        Records are never deleted — this limits what is *analysed*, not what
        is stored, so upgrading reveals the full history immediately.
        """
        limit = self.plan.analytics_window_days
        requested = max(7, int(requested or 90))
        return requested if limit < 0 else min(requested, limit)

    @property
    def window_is_capped(self) -> bool:
        return self.plan.analytics_window_days >= 0

    def clamp_cards(self, cards: list) -> list:
        """Keep the core measures; the rest are a paid capability.

        Returns the cards in their original order so the four a free user does
        see are the four that matter most, not an arbitrary prefix.
        """
        limit = self.plan.max_kpi_cards
        if limit < 0:
            return cards
        core = {"revenue", "gross_profit", "expenses", "net_profit"}
        kept = [card for card in cards if card.get("key") in core]
        return kept[:limit] if kept else cards[:limit]

    def hidden_card_count(self, cards: list) -> int:
        return max(0, len(cards) - len(self.clamp_cards(cards)))

    @property
    def max_import_rows(self) -> int:
        return self.plan.max_import_rows

    def import_too_large(self, row_count: int) -> bool:
        limit = self.plan.max_import_rows
        return limit >= 0 and row_count > limit

    # -- presentation --------------------------------------------------------

    @property
    def is_pro(self) -> bool:
        return self.tier is PlanTier.PRO or self.on_trial

    @property
    def is_free(self) -> bool:
        return not self.is_pro

    @property
    def badge(self) -> str:
        if self.on_trial:
            return f"Trial · {self.trial_days_left}d"
        return "Pro" if self.is_pro else "Free"

    @property
    def trial_ending_soon(self) -> bool:
        return self.on_trial and self.trial_days_left <= 3


_FREE = Entitlements(
    tier=PlanTier.FREE,
    plan=plan_for(PlanTier.FREE),
    on_trial=False,
    trial_days_left=0,
    expires_at=None,
)


def entitlements_for(user) -> Entitlements:
    """Resolve a user's entitlements. Anonymous users get the free plan."""
    if user is None or not getattr(user, "is_authenticated", False):
        return _FREE

    subscription = getattr(user, "subscription", None)
    if subscription is None:
        return _FREE

    tier = subscription.effective_tier
    on_trial = subscription.on_trial
    return Entitlements(
        tier=tier,
        # A trial is Pro in every respect except its expiry date, so it
        # resolves to the Pro definition rather than a parallel one.
        plan=plan_for(PlanTier.PRO if tier is PlanTier.PRO else tier),
        on_trial=on_trial,
        trial_days_left=subscription.days_remaining if on_trial else 0,
        expires_at=subscription.expires_at,
    )


def current_entitlements() -> Entitlements:
    """Entitlements for whoever is signed in on this request."""
    return entitlements_for(current_user)


# ---------------------------------------------------------------------------
# Route guards
# ---------------------------------------------------------------------------


def require_feature(feature_key: str):
    """Refuse the request unless the signed-in user's plan includes *feature*.

    HTML requests are redirected to the upgrade page with an explanation;
    JSON and API requests get a 402 so a client can react programmatically.
    """

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            entitlements = current_entitlements()
            if entitlements.can(feature_key):
                return view(*args, **kwargs)

            if request.path.startswith("/api/") or request.headers.get(
                "X-Requested-With"
            ) == "XMLHttpRequest":
                raise UpgradeRequired(feature_key)

            flash(upgrade_pitch(feature_key), "warning")
            return redirect(url_for("billing.upgrade", feature=feature_key, next=request.path))

        wrapper.__zp_feature__ = feature_key  # introspectable by the nav builder
        return wrapper

    return decorator


def gate(feature_key: str):
    """A ``before_request`` guard for a blueprint that is Pro in its entirety.

    Returning a response from ``before_request`` short-circuits the view, so
    every route on the blueprint is covered — including ones added later,
    which is the point: a new route cannot accidentally ship unguarded.
    """

    def guard():
        entitlements = current_entitlements()
        if entitlements.can(feature_key):
            return None

        if request.path.startswith("/api/") or request.headers.get(
            "X-Requested-With"
        ) == "XMLHttpRequest":
            raise UpgradeRequired(feature_key)

        flash(upgrade_pitch(feature_key), "warning")
        return redirect(url_for("billing.upgrade", feature=feature_key, next=request.path))

    guard.__name__ = f"_require_{feature_key}"
    return guard


def feature_available(feature_key: str) -> bool:
    """Template helper: ``{% if feature_available('simulator') %}``."""
    return current_entitlements().can(feature_key)
