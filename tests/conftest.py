"""Shared pytest fixtures.

The suite runs against a real PostgreSQL database (TEST_DATABASE_URL) because
the schema depends on PostgreSQL-only features. Reference data is seeded once
per session; a compact synthetic business is created for the tests that need
trading history.
"""

from __future__ import annotations

import os
from datetime import date, timedelta

import pytest

os.environ.setdefault("APP_ENV", "testing")

from app import create_app  # noqa: E402
from app.extensions import db as _db  # noqa: E402


@pytest.fixture(scope="session")
def _application():
    application = create_app("testing")
    with application.app_context():
        _db.drop_all()
        _db.create_all()
        from app.seeds import seed_all

        seed_all()
        _db.session.remove()
    return application


@pytest.fixture()
def app(_application):
    """Push a fresh application context per test.

    Flask reuses an already-pushed application context for incoming requests,
    so a session-scoped context would leak `g` — including Flask-Login's cached
    user — between tests. One context per test keeps them genuinely isolated.
    """
    with _application.app_context():
        yield _application
        _db.session.remove()


@pytest.fixture()
def db(app):
    """The shared session.

    Nothing is torn down per test: each request pops an application context,
    which detaches ORM instances, so fixtures re-query rather than caching
    objects across a request boundary.
    """
    return _db


@pytest.fixture()
def client(app):
    return app.test_client()


def _load_owner():
    """Always return a session-attached owner, creating it on first use."""
    from app.models import RoleName, User
    from app.repositories import RoleRepository, UserRepository

    users = UserRepository()
    existing = users.by_email("owner@test.zm")
    if existing:
        return existing
    user = User(email="owner@test.zm", full_name="Test Owner", email_verified=True)
    user.set_password("TestPassword123")
    role = RoleRepository().by_name(RoleName.OWNER.value)
    if role:
        user.roles.append(role)
    _db.session.add(user)
    _db.session.commit()
    return user


@pytest.fixture()
def owner(app, db):
    """A verified owner account, always on a fresh 14-day trial.

    The account itself is shared across the session for speed, so its
    subscription is reset here rather than left as whatever the previous test
    made it. Without this, a test that expires the trial silently downgrades
    every test that runs after it — and the paywall assertions elsewhere would
    start passing for entirely the wrong reason.
    """
    from datetime import timedelta

    from app.models import PlanTier, SubscriptionStatus, utcnow
    from app.services.billing import SubscriptionService

    user = _load_owner()
    subscription = SubscriptionService.ensure(user, commit=False)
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
    _db.session.commit()
    return user


@pytest.fixture()
def business(app, db):
    """A business with 400 days of synthetic but structured trading history."""
    from app.models import SalesRecord, utcnow
    from app.repositories import ReferenceRepository
    from app.services.business_service import BusinessService

    owner = _load_owner()
    service = BusinessService()
    reference = ReferenceRepository()
    existing = next((b for b in owner.businesses if b.name == "Test Traders"), None)
    if existing:
        return existing

    sector = reference.sector_by_code("retail")
    region = reference.region_by_code("lusaka")
    entity = service.create(
        owner,
        name="Test Traders",
        sector_id=sector.id,
        region_id=region.id,
        employee_count=4,
        monthly_operating_cost=40_000,
        opening_cash_balance=90_000,
        founded_on=utcnow() - timedelta(days=900),
    )
    db.session.commit()

    category = entity.product_categories[0]
    start = date.today() - timedelta(days=400)
    rows = []
    now = utcnow()
    for offset in range(400):
        day = start + timedelta(days=offset)
        weekday_factor = 1.25 if day.weekday() in (4, 5) else 0.9 if day.weekday() == 6 else 1.0
        revenue = (3200 + offset * 3.5) * weekday_factor
        rows.append(
            {
                "business_id": entity.id,
                "category_id": category.id,
                "transaction_date": day,
                "quantity": round(revenue / 240, 2),
                "unit_price": 240.0,
                "revenue": round(revenue, 2),
                "cost_of_goods": round(revenue * 0.7, 2),
                "discount": 0.0,
                "customer_count": 14,
                "channel": "in_store",
                "source": "seed",
                "row_hash": f"test-{entity.id}-{day}",
                "created_at": now,
                "updated_at": now,
            }
        )
    db.session.bulk_insert_mappings(SalesRecord, rows)
    db.session.commit()
    return entity


@pytest.fixture()
def auth_client(client, business, owner):
    """A test client already signed in as the owner, with a business in session.

    Depends on ``owner`` so the subscription reset runs first — otherwise a
    signed-in client could inherit a downgraded plan from an earlier test.
    """
    client.post(
        "/auth/login",
        data={"email": "owner@test.zm", "password": "TestPassword123"},
        follow_redirects=True,
    )
    return client
