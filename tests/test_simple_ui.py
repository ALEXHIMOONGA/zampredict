"""The simplified interface.

Two things are being protected here. The first is that every screen renders —
including for a brand-new account with nothing in it, which is the *normal*
first-run state now that there is no demo data. The second is the vocabulary:
this interface exists for owners who are not comfortable with technology, and
a stray "viability score" or "anomaly" undoes the whole point of it.
"""

from __future__ import annotations

import io
import re
from datetime import date, timedelta

import pytest

from app.models import AnalysisJob, PlanTier, SubscriptionStatus, utcnow
from app.services.billing import SubscriptionService

SCREENS = [
    "/simple/",
    "/simple/add",
    "/simple/sales",
    "/simple/forecast",
    "/simple/health",
    "/simple/upload",
    "/simple/help",
    "/simple/start",
]

# Words that must never reach this interface. If one appears, either the copy
# regressed or a new surface was built without going through language.py.
BANNED_WORDS = [
    "viability",
    "anomaly",
    "anomalies",
    "dataset",
    "ingest",
    "KPI",
    "MAPE",
    "churn",
    "lorem",
    "coming soon",
    "TODO",
    "placeholder",
]


def _text(response) -> str:
    """Rendered text with markup and scripts stripped, for copy assertions."""
    body = response.get_data(as_text=True)
    body = re.sub(r"<script.*?</script>", " ", body, flags=re.S)
    body = re.sub(r"<style.*?</style>", " ", body, flags=re.S)
    body = re.sub(r"<[^>]+>", " ", body)
    return re.sub(r"\s+", " ", body)


# ---------------------------------------------------------------------------
# Every screen renders
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", SCREENS)
def test_every_screen_renders_for_an_account_with_data(auth_client, business, path):
    response = auth_client.get(path, follow_redirects=True)

    assert response.status_code == 200, f"{path} did not render"
    assert "Traceback" not in response.get_data(as_text=True)


@pytest.mark.parametrize("path", SCREENS)
def test_no_screen_leaks_jargon(auth_client, business, path):
    text = _text(auth_client.get(path, follow_redirects=True)).lower()

    for word in BANNED_WORDS:
        assert word.lower() not in text, f"{path} says '{word}'"


def test_a_brand_new_empty_account_is_guided_rather_than_broken(client, app, db):
    """No demo data ships with this product, so an empty account is the first
    thing every real user sees. It must look deliberate."""
    from app.models import RoleName, User
    from app.repositories import ReferenceRepository, RoleRepository
    from app.services.business_service import BusinessService

    user = User(email="empty@test.zm", full_name="Empty Account", email_verified=True)
    user.set_password("TestPassword123")
    role = RoleRepository().by_name(RoleName.OWNER.value)
    if role:
        user.roles.append(role)
    db.session.add(user)
    db.session.commit()

    reference = ReferenceRepository()
    BusinessService().create(
        user,
        name="Brand New Shop",
        sector_id=reference.sector_by_code("retail").id,
        region_id=reference.region_by_code("lusaka").id,
        employee_count=1,
        monthly_operating_cost=1000,
        opening_cash_balance=2000,
        founded_on=utcnow() - timedelta(days=10),
    )
    db.session.commit()

    client.post(
        "/auth/login",
        data={"email": "empty@test.zm", "password": "TestPassword123"},
        follow_redirects=True,
    )

    for path in SCREENS:
        response = client.get(path, follow_redirects=True)
        assert response.status_code == 200, f"{path} broke on an empty account"
        assert "Traceback" not in response.get_data(as_text=True)


# ---------------------------------------------------------------------------
# It actually does things
# ---------------------------------------------------------------------------


def test_typing_in_a_sale_saves_it(auth_client, app, db, business):
    from app.repositories import SalesRepository

    before = SalesRepository().count(business_id=business.id)

    page = auth_client.get("/simple/add")
    token = re.search(
        r'name="csrf_token"[^>]*value="([^"]+)"', page.get_data(as_text=True)
    )

    response = auth_client.post(
        "/simple/add",
        data={
            "csrf_token": token.group(1) if token else "",
            "sold_on": date.today().isoformat(),
            "what_sold": "Cooking oil",
            "amount": "450",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert SalesRepository().count(business_id=business.id) > before


def test_uploading_a_file_queues_the_analysis(auth_client, app, db, business):
    """The whole reason this interface can show a forecast at all."""
    header = (
        "Date,Product / service,Quantity,Unit price,Revenue,"
        "Cost of goods,Discount,Customers,Channel,Notes\n"
    )
    start = date.today() - timedelta(days=200)
    rows = [
        f"{(start + timedelta(days=i)).isoformat()},Sugar,20,60.00,"
        f"{1200 + i * 4:.2f},{(1200 + i * 4) * 0.7:.2f},0,9,in_store,"
        for i in range(200)
    ]
    payload = (header + "\n".join(rows)).encode()

    before = db.session.query(AnalysisJob).count()
    page = auth_client.get("/simple/upload")
    token = re.search(
        r'name="csrf_token"[^>]*value="([^"]+)"', page.get_data(as_text=True)
    )

    response = auth_client.post(
        "/simple/upload",
        data={
            "csrf_token": token.group(1) if token else "",
            "file": (io.BytesIO(payload), "sales.csv"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert db.session.query(AnalysisJob).count() > before


# ---------------------------------------------------------------------------
# Tiering, seen from the simple interface
# ---------------------------------------------------------------------------


def _make_free(db, owner):
    subscription = SubscriptionService.ensure(owner)
    subscription.tier = PlanTier.FREE.value
    subscription.status = SubscriptionStatus.EXPIRED.value
    subscription.trial_ends_at = utcnow() - timedelta(days=1)
    subscription.current_period_end = None
    subscription.comped = False
    db.session.commit()
    return subscription


def test_a_free_account_sees_an_upgrade_path_not_a_crash(auth_client, db, owner, business):
    _make_free(db, owner)

    response = auth_client.get("/simple/health", follow_redirects=True)
    text = _text(response)

    assert response.status_code == 200
    # Honest about what is behind the upgrade, without the jargon.
    assert "business health" in text.lower() or "how your business" in text.lower()
    assert "/billing" in response.get_data(as_text=True)


def test_the_free_forecast_screen_stays_within_thirty_days(auth_client, db, owner, business):
    _make_free(db, owner)

    response = auth_client.get("/simple/forecast", follow_redirects=True)

    assert response.status_code == 200
    assert "365 days" not in _text(response)


def test_both_interfaces_are_reachable_from_each_other(auth_client, business):
    simple = auth_client.get("/simple/", follow_redirects=True).get_data(as_text=True)
    assert "/dashboard" in simple, "no way back to the full version"

    advanced = auth_client.get("/dashboard/", follow_redirects=True).get_data(as_text=True)
    assert "/simple" in advanced, "no way through to the simple version"
