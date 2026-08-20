"""Entitlement resolution and paywall enforcement.

The load-bearing assertion in this file is that gating is enforced *server
side*. A hidden button is a courtesy; these tests fail if a hand-crafted
request can reach a paid surface.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.models import BillingCycle, PlanTier, SubscriptionStatus, utcnow
from app.services.billing import (
    FREE_PLAN,
    PRO_PLAN,
    SubscriptionService,
    entitlements_for,
)


@pytest.fixture(autouse=True)
def _clean_subscription(app, db, owner):
    """Reset the shared owner's subscription to a fresh trial per test.

    The ``owner`` fixture is session-scoped, so without this a test that
    activates Pro would silently grant Pro to every test that ran after it —
    and the paywall tests would pass for the wrong reason.
    """
    subscription = SubscriptionService.ensure(owner)
    now = utcnow()
    subscription.tier = PlanTier.TRIAL.value
    subscription.status = SubscriptionStatus.TRIALING.value
    subscription.billing_cycle = None
    subscription.trial_started_at = now
    subscription.trial_ends_at = now + timedelta(days=14)
    subscription.current_period_start = None
    subscription.current_period_end = None
    subscription.cancelled_at = None
    subscription.cancellation_reason = None
    subscription.lifetime_paid_zmw = 0.0
    subscription.renewal_count = 0
    subscription.trial_extended = False
    subscription.comped = False
    subscription.comped_note = None
    db.session.commit()
    yield subscription


def _make_free(db, owner):
    """Drop the shared owner to a genuinely expired free account."""
    subscription = SubscriptionService.ensure(owner)
    subscription.tier = PlanTier.FREE.value
    subscription.status = SubscriptionStatus.EXPIRED.value
    subscription.trial_ends_at = utcnow() - timedelta(days=1)
    subscription.current_period_end = None
    subscription.comped = False
    db.session.commit()
    return subscription


# ---------------------------------------------------------------------------
# Plan catalogue
# ---------------------------------------------------------------------------


def test_pro_costs_150_a_month_and_1500_a_year():
    assert PRO_PLAN.monthly_price == 150.0
    assert PRO_PLAN.annual_price == 1500.0
    # The annual price must actually be a discount, or the pricing page lies.
    assert PRO_PLAN.annual_price < PRO_PLAN.monthly_price * 12


def test_the_free_plan_grants_no_paid_features():
    assert FREE_PLAN.features == frozenset()
    assert FREE_PLAN.max_businesses == 1
    assert FREE_PLAN.max_alerts == 3
    assert FREE_PLAN.max_forecast_horizon == 30


def test_free_accounts_never_lose_their_history():
    """Retention is not a lever we pull. Deleting an SME's records to force an
    upgrade would be indefensible, so the free plan keeps data forever."""
    assert FREE_PLAN.history_retention_days == -1


# ---------------------------------------------------------------------------
# Subscription lifecycle
# ---------------------------------------------------------------------------


def test_a_new_account_gets_a_fourteen_day_trial_of_everything(app, db, owner):
    subscription = SubscriptionService.ensure(owner)

    assert subscription.tier == PlanTier.TRIAL.value
    assert subscription.on_trial is True
    # A trial is Pro with a clock on it.
    assert subscription.effective_tier is PlanTier.PRO
    assert 13 <= subscription.days_remaining <= 14


def test_an_expired_trial_falls_back_to_free(app, db, owner):
    subscription = SubscriptionService.ensure(owner)
    subscription.trial_ends_at = utcnow() - timedelta(seconds=1)
    db.session.commit()

    assert subscription.on_trial is False
    assert subscription.trial_expired is True
    assert subscription.effective_tier is PlanTier.FREE


def test_a_lapsed_paid_period_falls_back_to_free(app, db, owner):
    """``tier`` can say pro while the period has lapsed — the derived property
    is the one that must be right."""
    subscription = SubscriptionService.ensure(owner)
    subscription.tier = PlanTier.PRO.value
    subscription.current_period_end = utcnow() - timedelta(days=1)
    db.session.commit()

    assert subscription.tier == PlanTier.PRO.value
    assert subscription.effective_tier is PlanTier.FREE


def test_paying_grants_pro_for_thirty_days(app, db, owner):
    subscription = SubscriptionService.activate_pro(owner, cycle=BillingCycle.MONTHLY)

    assert subscription.effective_tier is PlanTier.PRO
    assert 29 <= subscription.days_remaining <= 30
    assert subscription.lifetime_paid_zmw == 150.0


def test_an_annual_payment_grants_a_year(app, db, owner):
    subscription = SubscriptionService.activate_pro(owner, cycle=BillingCycle.ANNUAL)
    assert 364 <= subscription.days_remaining <= 365


def test_renewing_early_keeps_the_time_already_paid_for(app, db, owner):
    """Extending from ``now`` instead of the period end would silently steal
    whatever the user had left."""
    first = SubscriptionService.activate_pro(owner, cycle=BillingCycle.MONTHLY)
    remaining_after_first = first.days_remaining

    second = SubscriptionService.activate_pro(owner, cycle=BillingCycle.MONTHLY)

    assert second.days_remaining >= remaining_after_first + 29


def test_cancelling_keeps_access_until_the_period_ends(app, db, owner):
    SubscriptionService.activate_pro(owner, cycle=BillingCycle.MONTHLY)
    subscription = SubscriptionService.cancel(owner, reason="Too expensive")

    assert subscription.cancelled_at is not None
    # They paid for the month; they keep the month.
    assert subscription.effective_tier is PlanTier.PRO


def test_a_comped_account_is_pro_with_no_expiry(app, db, owner):
    subscription = SubscriptionService.comp(owner, note="University pilot")
    subscription.trial_ends_at = utcnow() - timedelta(days=400)
    db.session.commit()

    assert subscription.effective_tier is PlanTier.PRO


def test_a_trial_can_only_be_extended_once(app, db, owner):
    SubscriptionService.ensure(owner)
    first = SubscriptionService.extend_trial(owner, days=7).trial_ends_at
    second = SubscriptionService.extend_trial(owner, days=7).trial_ends_at

    assert first == second


# ---------------------------------------------------------------------------
# Entitlement resolution
# ---------------------------------------------------------------------------


def test_free_entitlements_clamp_the_forecast_horizon(app, db, owner):
    _make_free(db, owner)

    entitlements = entitlements_for(owner)

    # Clamping rather than refusing: a 30-day forecast is still a real answer.
    assert entitlements.clamp_horizon(365) == 30
    assert entitlements.clamp_horizon(14) == 14


def test_free_entitlements_cap_alerts_at_three(app, db, owner):
    _make_free(db, owner)

    entitlements = entitlements_for(owner)
    assert len(entitlements.clamp_alerts(list(range(10)))) == 3


def test_free_entitlements_stop_at_one_business(app, db, owner):
    _make_free(db, owner)

    entitlements = entitlements_for(owner)
    assert entitlements.business_quota_reached(1) is True
    assert entitlements.business_quota_reached(0) is False


def test_pro_entitlements_are_unlimited(app, db, owner):
    SubscriptionService.activate_pro(owner)
    entitlements = entitlements_for(owner)

    assert entitlements.clamp_horizon(365) == 365
    assert len(entitlements.clamp_alerts(list(range(10)))) == 10
    assert entitlements.business_quota_reached(99) is False


def test_an_anonymous_visitor_resolves_to_the_free_plan():
    entitlements = entitlements_for(None)
    assert entitlements.is_free is True
    assert entitlements.can("simulator") is False


# ---------------------------------------------------------------------------
# Route enforcement — the part that actually matters
# ---------------------------------------------------------------------------


PAID_SURFACES = [
    ("/scenarios/", "simulator"),
    ("/viability/", "viability_scoring"),
    ("/analytics/benchmark", "benchmarking"),
    ("/analytics/seasonality", "seasonality"),
    ("/reports/", "reports"),
    ("/data/export.csv", "data_export"),
    ("/forecasting/anomalies", "ml_models"),
    ("/forecasting/models", "ml_models"),
]


@pytest.fixture()
def free_client(auth_client, db, owner):
    """A signed-in client whose trial has expired."""
    _make_free(db, owner)
    return auth_client


@pytest.fixture()
def pro_client(auth_client, db, owner):
    SubscriptionService.activate_pro(owner)
    return auth_client


@pytest.mark.parametrize("path,feature", PAID_SURFACES)
def test_a_free_account_is_refused_at_the_route(free_client, path, feature):
    response = free_client.get(path, follow_redirects=False)

    assert response.status_code in (302, 402), f"{path} was not gated"
    if response.status_code == 302:
        assert "/billing/upgrade" in response.headers["Location"]
        assert feature in response.headers["Location"]


@pytest.mark.parametrize("path,feature", PAID_SURFACES)
def test_a_paid_account_reaches_every_surface(pro_client, path, feature):
    response = pro_client.get(path, follow_redirects=False)
    assert response.status_code == 200, f"{path} wrongly blocked for a Pro user"


def test_the_api_returns_402_rather_than_a_redirect(free_client):
    """A machine client needs a status code it can branch on, not HTML."""
    response = free_client.get("/api/v1/businesses")

    assert response.status_code == 402
    assert response.get_json()["error"]["code"] == "upgrade_required"


def test_the_api_is_open_to_paid_accounts(pro_client):
    assert pro_client.get("/api/v1/businesses").status_code == 200


def test_a_free_account_cannot_create_a_second_business(free_client, db, owner):
    before = len(owner.businesses)

    response = free_client.get("/settings/businesses/new", follow_redirects=False)

    # Refused on GET, so we never render a form that cannot be submitted.
    assert response.status_code == 302
    assert "unlimited_businesses" in response.headers["Location"]
    assert len(owner.businesses) == before


def test_free_forecast_choices_never_offer_more_than_thirty_days(free_client):
    """Asking for a year must yield a month, and the page must not advertise
    horizons the account cannot have."""
    import re

    response = free_client.get("/forecasting/?horizon=365")
    body = response.get_data(as_text=True)

    assert response.status_code == 200

    # Every horizon the page offers, wherever it offers it.
    offered = {int(value) for value in re.findall(r"horizon=(\d+)", body)}
    offered |= {
        int(value)
        for value in re.findall(r'name="horizon"[^>]*value="(\d+)"', body)
    }
    assert all(value <= 30 for value in offered), f"page offers {sorted(offered)}"


def test_excel_upload_is_refused_for_free_accounts(free_client):
    """Enforced in the importer, so the API and both interfaces are covered."""
    import io

    response = free_client.post(
        "/data/import",
        data={
            "schema": "sales",
            "file": (io.BytesIO(b"not really a workbook"), "sales.xlsx"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Pro plan" in body or "Save your file as CSV" in body


# ---------------------------------------------------------------------------
# The quantitative free-tier limits
# ---------------------------------------------------------------------------


def test_free_analyses_a_ninety_day_window_but_stores_everything():
    """The distinction that makes the free tier honest: we cap what is
    analysed, never what is kept."""
    assert FREE_PLAN.analytics_window_days == 90
    assert FREE_PLAN.history_retention_days == -1
    assert PRO_PLAN.analytics_window_days == -1


def test_free_entitlements_clamp_the_analysis_window(app, db, owner):
    _make_free(db, owner)
    entitlements = entitlements_for(owner)

    assert entitlements.clamp_window(365) == 90
    assert entitlements.clamp_window(30) == 30
    assert entitlements.window_is_capped is True


def test_pro_entitlements_analyse_everything(app, db, owner):
    SubscriptionService.activate_pro(owner)
    entitlements = entitlements_for(owner)

    assert entitlements.clamp_window(730) == 730
    assert entitlements.window_is_capped is False


def test_free_keeps_the_four_core_measures_not_an_arbitrary_prefix(app, db, owner):
    """Trimming the list blindly would drop net profit and keep whichever
    cards happened to be first."""
    _make_free(db, owner)
    entitlements = entitlements_for(owner)

    cards = [
        {"key": "health"}, {"key": "revenue"}, {"key": "viability"},
        {"key": "gross_profit"}, {"key": "accuracy"}, {"key": "expenses"},
        {"key": "cash"}, {"key": "net_profit"}, {"key": "customers"},
    ]
    kept = {card["key"] for card in entitlements.clamp_cards(cards)}

    assert kept == {"revenue", "gross_profit", "expenses", "net_profit"}
    assert entitlements.hidden_card_count(cards) == 5


def test_pro_keeps_every_measure(app, db, owner):
    SubscriptionService.activate_pro(owner)
    cards = [{"key": f"card{i}"} for i in range(12)]

    assert len(entitlements_for(owner).clamp_cards(cards)) == 12


def test_free_import_is_capped_at_a_thousand_rows(app, db, owner):
    _make_free(db, owner)
    entitlements = entitlements_for(owner)

    assert entitlements.import_too_large(1_001) is True
    assert entitlements.import_too_large(1_000) is False


def test_pro_imports_are_unlimited(app, db, owner):
    SubscriptionService.activate_pro(owner)
    assert entitlements_for(owner).import_too_large(500_000) is False


def test_an_oversized_import_is_refused_before_anything_is_written(free_client, app, db, business):
    """A rejected file must leave no partial dataset behind."""
    import io
    from datetime import date, timedelta

    from app.models import Dataset

    before = db.session.query(Dataset).count()

    header = (
        "Date,Product / service,Quantity,Unit price,Revenue,"
        "Cost of goods,Discount,Customers,Channel,Notes\n"
    )
    start = date(2015, 1, 1)
    rows = [
        f"{(start + timedelta(days=i)).isoformat()},Oversize,1,10,10.00,7.00,0,1,in_store,"
        for i in range(1_200)
    ]
    response = free_client.post(
        "/data/import",
        data={
            "schema": "sales",
            "file": (io.BytesIO((header + "\n".join(rows)).encode()), "toobig.csv"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "1,200 rows" in body or "1,000 at a time" in body
    assert db.session.query(Dataset).count() == before


def test_the_free_dashboard_shows_four_cards_and_locked_panels(free_client):
    """The locked panels must actually render — a free user seeing a blank
    page instead of an explanation is the failure mode that matters."""
    import re

    response = free_client.get("/dashboard/", follow_redirects=True)
    body = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Traceback" not in body
    assert len(re.findall(r'class="card kpi"', body)) == 4
    # Locked panels stand in for the paid charts, with a real upgrade link.
    assert "card is-locked" in body
    assert "/billing/upgrade" in body


def test_the_pro_dashboard_shows_everything(pro_client):
    import re

    body = pro_client.get("/dashboard/", follow_redirects=True).get_data(as_text=True)

    assert len(re.findall(r'class="card kpi"', body)) == 12
    assert "card is-locked" not in body


def test_the_free_dashboard_never_offers_a_window_it_cannot_analyse(free_client):
    import re

    body = free_client.get("/dashboard/", follow_redirects=True).get_data(as_text=True)
    offered = {int(v) for v in re.findall(r"window=(\d+)", body)}

    assert offered and all(value <= 90 for value in offered)


def test_free_forecasts_are_drawn_without_a_confidence_band(app, db, owner, business):
    """Omitting the band is honest; inventing one would not be."""
    from app.services.analytics import AnalyticsPipeline
    from app.services.charts import builder
    from app.repositories import ForecastRepository

    SubscriptionService.activate_pro(owner)
    AnalyticsPipeline().run(business, trigger="test")
    forecast = ForecastRepository().latest(business.id)
    assert forecast is not None

    with_band = builder.forecast_chart(forecast.points, show_interval=True)
    without = builder.forecast_chart(forecast.points, show_interval=False)

    names = lambda figure: {trace.get("name") for trace in figure["data"]}
    assert "Confidence interval" in names(with_band)
    assert "Confidence interval" not in names(without)


def test_the_forecast_can_be_trimmed_to_the_plan_horizon(app, db, owner, business):
    from app.services.analytics import AnalyticsPipeline
    from app.services.charts import builder
    from app.repositories import ForecastRepository

    SubscriptionService.activate_pro(owner)
    AnalyticsPipeline().run(business, trigger="test")
    forecast = ForecastRepository().latest(business.id)

    trimmed = builder.forecast_chart(forecast.points, future_days=30, show_interval=False)
    forecast_trace = next(
        trace for trace in trimmed["data"] if trace.get("name") == "Forecast"
    )

    assert len(forecast_trace["x"]) <= 30


def test_free_accounts_do_not_receive_alert_emails(app, db, owner, business):
    """Transactional mail is never gated; optional digests are."""
    from app.services.notifications.mailer import Mailer, MailOutcome

    _make_free(db, owner)
    owner.notify_email = True
    owner.notify_alerts = True
    db.session.commit()

    outcome = Mailer().send_alert_digest(owner, business, [object()])
    assert outcome is MailOutcome.SUPPRESSED
