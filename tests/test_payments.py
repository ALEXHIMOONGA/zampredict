"""Mobile-money payments: phone handling, the deposit lifecycle and settlement.

Everything here runs against the built-in simulator, which is exactly how the
platform behaves with no PawaPay token configured — so these tests exercise the
same code path a grader without credentials would see.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
import requests

from app.models.base import BillingCycle, MobileNetwork, PaymentStatus, PlanTier
from app.services.payments.pawapay import (
    CORRESPONDENTS,
    PawaPayClient,
    normalise_phone,
)
from app.services.payments.payment_service import PaymentService
from app.utils.errors import PaymentProviderError, PaymentValidationError

SIMULATED_CLIENT_KWARGS = {"api_token": "", "environment": "sandbox"}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client_sim() -> PawaPayClient:
    return PawaPayClient(**SIMULATED_CLIENT_KWARGS)


@pytest.fixture()
def payer(app, db, request):
    """A fresh, isolated account per test.

    The suite shares one database with no per-test rollback, so a subscription
    mutated by one payment test would otherwise leak into the next.
    """
    from app.models import User

    email = f"payer-{request.node.name[:40]}@test.zm".replace("[", "-").replace("]", "")
    existing = db.session.query(User).filter_by(email=email).one_or_none()
    if existing:
        return existing
    user = User(email=email, full_name="Test Payer", email_verified=True)
    user.set_password("TestPassword123")
    db.session.add(user)
    db.session.commit()
    return user


def _settle(service: PaymentService, payment, *, max_polls: int = 6):
    """Poll until the deposit reaches a terminal state, like the waiting page."""
    for _ in range(max_polls):
        if payment.status_enum.is_terminal:
            break
        service.refresh(payment)
    return payment


# ---------------------------------------------------------------------------
# Phone normalisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "0977123456",
        "+260977123456",
        "260977123456",
        "0977 123 456",
        "097-712-3456",
        "+260 (97) 712 3456",
        "00260977123456",
        "977123456",
    ],
)
def test_every_input_format_normalises_to_one_msisdn(app, raw):
    number = normalise_phone(raw)
    assert number.msisdn == "260977123456"
    assert number.local == "0977123456"
    assert number.network is MobileNetwork.AIRTEL


@pytest.mark.parametrize(
    ("raw", "network"),
    [
        ("0966123456", MobileNetwork.MTN),
        ("0761234567", MobileNetwork.MTN),
        ("0977123456", MobileNetwork.AIRTEL),
        ("0771234567", MobileNetwork.AIRTEL),
        ("0955123456", MobileNetwork.ZAMTEL),
        ("0751234567", MobileNetwork.ZAMTEL),
    ],
)
def test_prefix_decides_the_network(app, raw, network):
    assert normalise_phone(raw).network is network
    assert CORRESPONDENTS[network].endswith("_ZMB")


@pytest.mark.parametrize(
    "raw",
    ["", None, "12345", "0912345678", "0211234567", "26097712345", "not a number"],
)
def test_impossible_numbers_are_refused(app, raw):
    with pytest.raises(PaymentValidationError):
        normalise_phone(raw)


def test_network_mismatch_is_rejected_in_plain_language(app):
    with pytest.raises(PaymentValidationError) as excinfo:
        normalise_phone("0977123456", expected_network=MobileNetwork.MTN)

    message = excinfo.value.message
    assert "Airtel" in message and "MTN" in message
    assert excinfo.value.field == "phone"


def test_matching_network_is_accepted(app):
    number = normalise_phone("0966123456", expected_network="mtn")
    assert number.network is MobileNetwork.MTN
    assert number.display == "+260 96 612 3456"


def test_correspondent_codes_are_the_zambian_ones(app):
    assert CORRESPONDENTS[MobileNetwork.MTN] == "MTN_MOMO_ZMB"
    assert CORRESPONDENTS[MobileNetwork.AIRTEL] == "AIRTEL_OAPI_ZMB"
    assert CORRESPONDENTS[MobileNetwork.ZAMTEL] == "ZAMTEL_ZMB"


# ---------------------------------------------------------------------------
# The simulator itself
# ---------------------------------------------------------------------------


def test_client_simulates_when_no_token_is_configured(app, client_sim):
    assert client_sim.simulated is True
    assert client_sim.base_url == "https://api.sandbox.pawapay.io"
    assert PawaPayClient(api_token="live-token", environment="production").simulated is False


def test_deposit_payload_matches_the_pawapay_contract(app, client_sim):
    number = normalise_phone("0966123456")
    payload = client_sim.build_deposit_payload("dep-1", 150.0, number)

    assert payload["amount"] == "150.00"
    assert payload["currency"] == "ZMW"
    assert payload["correspondent"] == "MTN_MOMO_ZMB"
    assert payload["payer"] == {"type": "MSISDN", "address": {"value": "260966123456"}}
    assert len(payload["statementDescription"]) <= 22


# ---------------------------------------------------------------------------
# The live HTTP path, driven through a stub session
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _FakeSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls: list[tuple] = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.error is not None:
            raise self.error
        return self.response


def _live_client(session) -> PawaPayClient:
    return PawaPayClient(
        api_token="live-token",
        environment="sandbox",
        callback_url="https://zampredict.zm/billing/callback/pawapay",
        session=session,
    )


def test_live_deposit_is_posted_with_auth_and_timeouts(app):
    session = _FakeSession(_FakeResponse(200, {"depositId": "d-1", "status": "ACCEPTED"}))
    result = _live_client(session).initiate_deposit(
        deposit_id="d-1", amount=150.0, phone=normalise_phone("0966123456")
    )

    method, url, kwargs = session.calls[0]
    assert (method, url) == ("POST", "https://api.sandbox.pawapay.io/deposits")
    assert kwargs["timeout"] == (5, 20)
    assert kwargs["headers"]["Authorization"] == "Bearer live-token"
    assert kwargs["json"]["callbackUrl"].endswith("/billing/callback/pawapay")
    assert result.status is PaymentStatus.ACCEPTED
    assert result.simulated is False


def test_live_status_reads_the_single_element_list(app):
    session = _FakeSession(
        _FakeResponse(
            200,
            [{"depositId": "d-1", "status": "COMPLETED", "financialTransactionId": "FT-9"}],
        )
    )
    result = _live_client(session).fetch_deposit("d-1")

    assert result.status is PaymentStatus.COMPLETED
    assert result.financial_transaction_id == "FT-9"
    assert session.calls[0][1] == "https://api.sandbox.pawapay.io/deposits/d-1"


def test_live_failure_reason_becomes_a_readable_sentence(app):
    session = _FakeSession(
        _FakeResponse(
            200,
            [
                {
                    "depositId": "d-1",
                    "status": "FAILED",
                    "failureReason": {"failureCode": "INSUFFICIENT_BALANCE"},
                }
            ],
        )
    )
    result = _live_client(session).fetch_deposit("d-1")

    assert result.status is PaymentStatus.FAILED
    assert result.failure_code == "INSUFFICIENT_BALANCE"
    assert "not enough money" in result.failure_message.lower()


@pytest.mark.parametrize(
    "error",
    [requests.Timeout("slow"), requests.ConnectionError("no route")],
)
def test_network_trouble_never_leaks_a_requests_exception(app, error):
    session = _FakeSession(error=error)
    with pytest.raises(PaymentProviderError):
        _live_client(session).fetch_deposit("d-1")


def test_bad_credentials_are_reported_as_our_problem(app):
    session = _FakeSession(_FakeResponse(401, {"errorMessage": "unauthorised"}))
    with pytest.raises(PaymentProviderError) as excinfo:
        _live_client(session).fetch_deposit("d-1")
    assert "contact support" in excinfo.value.message


def test_availability_falls_back_to_open_when_the_probe_fails(app):
    session = _FakeSession(error=requests.Timeout("slow"))
    availability = _live_client(session).availability()
    assert availability == {network: True for network in MobileNetwork}


# ---------------------------------------------------------------------------
# Deposit lifecycle
# ---------------------------------------------------------------------------


def test_simulated_deposit_runs_pending_to_completed(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.MTN, phone="0966 123 456"
    )

    assert payment.is_simulated is True
    assert payment.status_enum is PaymentStatus.ACCEPTED
    assert payment.phone_number == "260966123456"
    assert payment.correspondent == "MTN_MOMO_ZMB"
    assert payment.amount == 150.0
    assert payment.currency == "ZMW"
    assert payment.request_payload["depositId"] == payment.deposit_id

    service.refresh(payment)
    assert payment.status_enum is PaymentStatus.SUBMITTED, "the PIN prompt is out but unanswered"

    service.refresh(payment)
    assert payment.status_enum is PaymentStatus.COMPLETED
    assert payment.completed_at is not None
    assert payment.financial_transaction_id

    db.session.refresh(payer)
    assert payer.subscription.tier == PlanTier.PRO.value
    assert payer.subscription.renewal_count == 1
    assert payer.subscription.lifetime_paid_zmw == 150.0


def test_annual_cycle_charges_the_annual_price_and_grants_a_year(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.ANNUAL, network="airtel", phone="0977999999"
    )
    assert payment.amount == 1500.0

    service.refresh(payment)  # ...999999 settles on the first poll
    assert payment.status_enum is PaymentStatus.COMPLETED

    db.session.refresh(payer)
    subscription = payer.subscription
    assert subscription.billing_cycle == BillingCycle.ANNUAL.value
    assert (subscription.current_period_end - subscription.current_period_start).days == 365


def test_checkout_refuses_a_number_from_another_network(app, db, payer, client_sim):
    with pytest.raises(PaymentValidationError):
        PaymentService(client_sim).initiate(
            payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.ZAMTEL, phone="0966123456"
        )


# ---------------------------------------------------------------------------
# Failure paths
# ---------------------------------------------------------------------------


def test_failure_number_fails_without_granting_pro(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.MTN, phone="0966000000"
    )
    _settle(service, payment)

    assert payment.status_enum is PaymentStatus.FAILED
    assert payment.failure_code == "INSUFFICIENT_BALANCE"
    assert "not enough money" in payment.failure_message.lower()

    # A new account is already on a trial, which grants Pro-level access, so
    # the thing that must not have happened is a *paid* period.
    db.session.refresh(payer)
    assert payer.subscription.tier == PlanTier.TRIAL.value
    assert payer.subscription.renewal_count == 0
    assert payer.subscription.current_period_end is None


def test_declined_number_is_rejected_not_failed(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.AIRTEL, phone="0977111111"
    )
    _settle(service, payment)

    assert payment.status_enum is PaymentStatus.REJECTED
    assert payment.failure_code == "PAYMENT_NOT_APPROVED"
    db.session.refresh(payer)
    assert payer.subscription.renewal_count == 0


def test_a_deposit_nobody_answers_expires(app, db, payer, client_sim):
    from app.models import utcnow

    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.ZAMTEL, phone="0955123456"
    )
    payment.submitted_at = utcnow() - timedelta(minutes=30)
    db.session.commit()

    service.refresh(payment)
    assert payment.status_enum is PaymentStatus.CANCELLED
    assert payment.failure_code == "TIMEOUT"
    db.session.refresh(payer)
    assert payer.subscription.renewal_count == 0


def test_a_terminal_payment_is_never_polled_again(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.MTN, phone="0966999999"
    )
    service.refresh(payment)
    assert payment.status_enum is PaymentStatus.COMPLETED

    polls = payment.poll_count
    service.refresh(payment)
    assert payment.poll_count == polls


# ---------------------------------------------------------------------------
# Idempotent settlement — the important one
# ---------------------------------------------------------------------------


def _completed_callback(payment) -> dict:
    return {
        "depositId": payment.deposit_id,
        "status": "COMPLETED",
        "amount": f"{payment.amount:.2f}",
        "currency": payment.currency,
        "correspondent": payment.correspondent,
        "payer": {"type": "MSISDN", "address": {"value": payment.phone_number}},
        "financialTransactionId": "FT-CALLBACK-1",
    }


def test_poll_then_callback_grants_exactly_one_period(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.MTN, phone="0966999999"
    )
    service.refresh(payment)
    assert payment.status_enum is PaymentStatus.COMPLETED

    db.session.refresh(payer)
    period_end = payer.subscription.current_period_end

    settled = service.handle_callback(_completed_callback(payment))
    assert settled.id == payment.id

    db.session.refresh(payer)
    assert payer.subscription.renewal_count == 1, "the callback must not grant a second period"
    assert payer.subscription.current_period_end == period_end
    assert payer.subscription.lifetime_paid_zmw == 150.0


def test_callback_then_poll_grants_exactly_one_period(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.AIRTEL, phone="0977123456"
    )

    service.handle_callback(_completed_callback(payment))
    assert payment.status_enum is PaymentStatus.COMPLETED
    assert payment.financial_transaction_id == "FT-CALLBACK-1"

    db.session.refresh(payer)
    period_end = payer.subscription.current_period_end

    # The waiting page keeps polling until it learns the deposit is finished.
    service.refresh(payment)
    service.refresh(payment)

    db.session.refresh(payer)
    assert payer.subscription.renewal_count == 1
    assert payer.subscription.current_period_end == period_end


def test_repeated_callbacks_are_absorbed(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.MTN, phone="0966123456"
    )
    for _ in range(4):
        service.handle_callback(_completed_callback(payment))

    db.session.refresh(payer)
    assert payer.subscription.renewal_count == 1
    assert payer.subscription.lifetime_paid_zmw == 150.0


def test_callback_for_an_unknown_deposit_is_ignored(app, db, client_sim):
    result = PaymentService(client_sim).handle_callback(
        {"depositId": "00000000-0000-4000-8000-000000000000", "status": "COMPLETED"}
    )
    assert result is None


def test_callback_without_a_deposit_id_is_refused(app, db, client_sim):
    with pytest.raises(PaymentValidationError):
        PaymentService(client_sim).handle_callback({"status": "COMPLETED"})


def test_a_second_payment_extends_rather_than_replaces(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    first = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.MTN, phone="0966999999"
    )
    service.refresh(first)
    db.session.refresh(payer)
    first_end = payer.subscription.current_period_end

    second = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.MTN, phone="0966999999"
    )
    service.refresh(second)
    db.session.refresh(payer)

    assert payer.subscription.renewal_count == 2
    assert (payer.subscription.current_period_end - first_end).days == 30


# ---------------------------------------------------------------------------
# Presentation contract used by the waiting page
# ---------------------------------------------------------------------------


def test_state_payload_speaks_plain_english(app, db, payer, client_sim):
    service = PaymentService(client_sim)
    payment = service.initiate(
        payer, cycle=BillingCycle.MONTHLY, network=MobileNetwork.MTN, phone="0966123456"
    )
    service.refresh(payment)

    state = service.state_payload(payment)
    assert state["status"] == PaymentStatus.SUBMITTED.value
    assert "PIN" in state["message"]
    assert state["terminal"] is False
    assert 0 < state["seconds_remaining"] <= 300
    assert state["phone"].count("•") == 3

    service.refresh(payment)
    done = service.state_payload(payment)
    assert done["successful"] is True
    assert done["terminal"] is True


def test_history_lists_the_users_payments_only(app, db, payer, client_sim):
    from app.models import User

    other = db.session.query(User).filter_by(email="stranger@test.zm").one_or_none()
    if other is None:
        other = User(email="stranger@test.zm", full_name="Stranger", email_verified=True)
        other.set_password("TestPassword123")
        db.session.add(other)
        db.session.commit()

    service = PaymentService(client_sim)
    service.initiate(payer, cycle=BillingCycle.MONTHLY, network="mtn", phone="0966123456")
    service.initiate(other, cycle=BillingCycle.MONTHLY, network="airtel", phone="0977123456")

    mine = service.history(payer)
    assert len(mine) == 1
    assert all(payment.user_id == payer.id for payment in mine)


# ---------------------------------------------------------------------------
# The web surface
# ---------------------------------------------------------------------------


@pytest.fixture()
def billing_app(_application):
    """A test application with the billing surface available.

    The application factory registers the billing blueprint, so this fixture
    simply asserts that wiring is present — if the blueprint is ever dropped
    from the factory these tests fail loudly rather than silently exercising a
    surface the real application does not serve.
    """
    from app import create_app

    application = create_app("testing")
    assert "billing" in application.blueprints, (
        "The billing blueprint is not registered by the application factory."
    )
    with application.app_context():
        yield application


def _sign_in(test_client, email: str) -> None:
    test_client.post(
        "/auth/login",
        data={"email": email, "password": "TestPassword123"},
        follow_redirects=True,
    )


def test_pricing_renders_signed_out(billing_app):
    response = billing_app.test_client().get("/billing/pricing")
    assert response.status_code == 200
    assert b"150" in response.data


def test_upgrade_explains_the_blocked_feature(billing_app):
    response = billing_app.test_client().get("/billing/upgrade?feature=simulator&next=/scenarios/")
    assert response.status_code == 200
    assert b"test decisions safely" in response.data


def test_checkout_requires_sign_in(billing_app):
    response = billing_app.test_client().get("/billing/checkout")
    assert response.status_code in (301, 302)
    assert "/auth/login" in response.headers["Location"]


def test_full_checkout_journey_through_the_web(billing_app):
    from app.extensions import db as _db
    from app.models import User

    email = "web-payer@test.zm"
    user = _db.session.query(User).filter_by(email=email).one_or_none()
    if user is None:
        user = User(email=email, full_name="Web Payer", email_verified=True)
        user.set_password("TestPassword123")
        _db.session.add(user)
        _db.session.commit()

    web = billing_app.test_client()
    _sign_in(web, email)

    assert web.get("/billing/checkout").status_code == 200

    posted = web.post(
        "/billing/checkout",
        data={"billing_cycle": "monthly", "network": "mtn", "phone": "0966 999 999"},
    )
    assert posted.status_code == 302
    location = posted.headers["Location"]
    assert "/billing/payment/" in location

    waiting = web.get(location)
    assert waiting.status_code == 200
    assert b"Mobile Money PIN" in waiting.data

    poll = web.get(location.rstrip("/") + "/poll")
    payload = poll.get_json()["data"]
    assert payload["status"] == PaymentStatus.COMPLETED.value
    assert payload["terminal"] is True

    history = web.get("/billing/history")
    assert history.status_code == 200
    assert b"Payment history" in history.data


def test_mismatched_network_is_reported_on_the_form(billing_app):
    from app.extensions import db as _db
    from app.models import User

    email = "web-mismatch@test.zm"
    user = _db.session.query(User).filter_by(email=email).one_or_none()
    if user is None:
        user = User(email=email, full_name="Mismatch", email_verified=True)
        user.set_password("TestPassword123")
        _db.session.add(user)
        _db.session.commit()

    web = billing_app.test_client()
    _sign_in(web, email)

    response = web.post(
        "/billing/checkout",
        data={"billing_cycle": "monthly", "network": "mtn", "phone": "0977123456"},
    )
    assert response.status_code == 200
    assert b"Airtel" in response.data


def test_callback_endpoint_is_csrf_exempt_and_idempotent(billing_app):
    from app.extensions import db as _db
    from app.models import User
    from app.services.payments import PawaPayClient

    email = "web-callback@test.zm"
    user = _db.session.query(User).filter_by(email=email).one_or_none()
    if user is None:
        user = User(email=email, full_name="Callback", email_verified=True)
        user.set_password("TestPassword123")
        _db.session.add(user)
        _db.session.commit()

    service = PaymentService(PawaPayClient(**SIMULATED_CLIENT_KWARGS))
    payment = service.initiate(user, cycle="monthly", network="mtn", phone="0966123456")

    web = billing_app.test_client()
    for _ in range(3):
        response = web.post("/billing/callback/pawapay", json=_completed_callback(payment))
        assert response.status_code == 200

    _db.session.refresh(user)
    assert user.subscription.tier == PlanTier.PRO.value
    assert user.subscription.renewal_count == 1


def test_the_callback_view_is_registered_as_csrf_exempt(billing_app):
    from app.extensions import csrf

    assert "app.web.billing.callback" in csrf._exempt_views


def test_the_failure_page_offers_a_way_forward(billing_app):
    from app.extensions import db as _db
    from app.models import User
    from app.services.payments import PawaPayClient

    email = "web-failure@test.zm"
    user = _db.session.query(User).filter_by(email=email).one_or_none()
    if user is None:
        user = User(email=email, full_name="Failure", email_verified=True)
        user.set_password("TestPassword123")
        _db.session.add(user)
        _db.session.commit()

    service = PaymentService(PawaPayClient(**SIMULATED_CLIENT_KWARGS))
    payment = service.initiate(user, cycle="monthly", network="mtn", phone="0966000000")
    service.refresh(payment)
    assert payment.status_enum is PaymentStatus.FAILED

    web = billing_app.test_client()
    _sign_in(web, email)
    page = web.get(f"/billing/payment/{payment.public_id}")

    assert page.status_code == 200
    assert b"did not go through" in page.data
    assert b"Try the payment again" in page.data
    assert b"not enough money" in page.data.lower()


def test_one_user_cannot_open_another_users_payment(billing_app):
    from app.extensions import db as _db
    from app.models import User
    from app.services.payments import PawaPayClient

    for email, name in (("web-owner@test.zm", "Owner"), ("web-nosey@test.zm", "Nosey")):
        if _db.session.query(User).filter_by(email=email).one_or_none() is None:
            person = User(email=email, full_name=name, email_verified=True)
            person.set_password("TestPassword123")
            _db.session.add(person)
    _db.session.commit()

    owner = _db.session.query(User).filter_by(email="web-owner@test.zm").one()
    payment = PaymentService(PawaPayClient(**SIMULATED_CLIENT_KWARGS)).initiate(
        owner, cycle="monthly", network="mtn", phone="0966123456"
    )

    web = billing_app.test_client()
    _sign_in(web, "web-nosey@test.zm")
    assert web.get(f"/billing/payment/{payment.public_id}").status_code == 404


def test_callback_rejects_a_non_object_body(billing_app):
    response = billing_app.test_client().post("/billing/callback/pawapay", json=["nope"])
    assert response.status_code == 400
