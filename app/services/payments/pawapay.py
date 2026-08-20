"""PawaPay mobile-money client for Zambia (MTN, Airtel, Zamtel).

This module owns everything that knows what PawaPay's wire format looks like.
Nothing above it should ever see a correspondent code, a PawaPay status string
or an HTTP status code — the rest of the application deals in
:class:`~app.models.base.PaymentStatus`, :class:`~app.models.base.MobileNetwork`
and :class:`DepositResult`.

Sandbox simulation
------------------
When ``PAWAPAY_API_TOKEN`` is empty the client runs a self-contained simulator
instead of making network calls, so the entire checkout flow is demonstrable on
a laptop with no credentials and no internet. Simulated deposits are marked
``Payment.is_simulated = True`` and advance ``pending -> submitted -> completed``
across successive status polls (or after
:data:`SIMULATED_SETTLE_SECONDS` seconds, whichever comes first).

The outcome is chosen from the last six digits of the number, so every network
has a working test number for every path:

===================  ===============================  =======================
Number ends in       Outcome                          Example (MTN / Airtel)
===================  ===============================  =======================
``000000``           Fails: not enough money           0966000000 / 0977000000
``111111``           Rejected: payer cancelled the PIN 0966111111 / 0977111111
``222222``           Fails: the phone never answers    0966222222 / 0977222222
``999999``           Succeeds on the very first poll   0966999999 / 0977999999
anything else        Succeeds after two polls          0966123456 / 0977123456
===================  ===============================  =======================

Setting a real ``PAWAPAY_API_TOKEN`` in ``.env`` switches every call to the
live/sandbox HTTP API with no code change.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Final

import requests

from app.models.base import MobileNetwork, PaymentStatus, utcnow
from app.utils.errors import PaymentProviderError, PaymentValidationError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Zambian mobile-money constants
# ---------------------------------------------------------------------------

CURRENCY: Final[str] = "ZMW"
COUNTRY_CODE: Final[str] = "260"

CORRESPONDENTS: Final[dict[MobileNetwork, str]] = {
    MobileNetwork.MTN: "MTN_MOMO_ZMB",
    MobileNetwork.AIRTEL: "AIRTEL_OAPI_ZMB",
    MobileNetwork.ZAMTEL: "ZAMTEL_ZMB",
}

# The prefix decides the network, not the user. ZICTA allocated 096/076 to MTN,
# 097/077 to Airtel and 095/075 to Zamtel; the 07x ranges are the newer
# allocations issued once the 09x ranges filled up.
NETWORK_PREFIXES: Final[dict[MobileNetwork, tuple[str, ...]]] = {
    MobileNetwork.MTN: ("096", "076"),
    MobileNetwork.AIRTEL: ("097", "077"),
    MobileNetwork.ZAMTEL: ("095", "075"),
}

PREFIX_TO_NETWORK: Final[dict[str, MobileNetwork]] = {
    prefix: network for network, prefixes in NETWORK_PREFIXES.items() for prefix in prefixes
}

BASE_URLS: Final[dict[str, str]] = {
    "sandbox": "https://api.sandbox.pawapay.io",
    "production": "https://api.pawapay.io",
}

# (connect, read). A hung correspondent must never hold a worker thread: the
# user is standing at a till watching a spinner, and PawaPay is asynchronous
# anyway — the callback and the poller both settle the payment later.
HTTP_TIMEOUT: Final[tuple[int, int]] = (5, 20)

STATEMENT_DESCRIPTION: Final[str] = "ZamPredict Pro"

STATUS_MAP: Final[dict[str, PaymentStatus]] = {
    "PENDING": PaymentStatus.PENDING,
    "ENQUEUED": PaymentStatus.ACCEPTED,
    "ACCEPTED": PaymentStatus.ACCEPTED,
    "SUBMITTED": PaymentStatus.SUBMITTED,
    "PROCESSING": PaymentStatus.SUBMITTED,
    "COMPLETED": PaymentStatus.COMPLETED,
    "FAILED": PaymentStatus.FAILED,
    "REJECTED": PaymentStatus.REJECTED,
    "CANCELLED": PaymentStatus.CANCELLED,
    "DUPLICATE_IGNORED": PaymentStatus.DUPLICATE_IGNORED,
}

# PawaPay's rejection codes are written for engineers. These are written for a
# shop owner holding a phone, which is who actually reads them.
FAILURE_MESSAGES: Final[dict[str, str]] = {
    "PAYER_LIMIT_REACHED": "That number has reached its mobile money limit for now. Try a smaller amount or a different number.",
    "PAYER_NOT_FOUND": "That number is not registered for mobile money. Check the number and try again.",
    "PAYMENT_NOT_APPROVED": "The payment was not approved on the phone. You can try again.",
    "INSUFFICIENT_BALANCE": "There is not enough money in that mobile money wallet.",
    "TRANSACTION_ALREADY_IN_PROCESS": "A payment from that number is already going through. Wait a moment and check again.",
    "AMOUNT_OUT_OF_BOUNDS": "That amount is outside the limits your network allows.",
    "AMOUNT_TOO_SMALL": "That amount is below the minimum your network allows.",
    "AMOUNT_TOO_LARGE": "That amount is above the maximum your network allows.",
    "INVALID_AMOUNT": "The network would not accept that amount.",
    "INVALID_CURRENCY": "The network would not accept payment in Kwacha for that number.",
    "INVALID_PAYER_FORMAT": "That does not look like a valid Zambian mobile money number.",
    "CORRESPONDENT_TEMPORARILY_UNAVAILABLE": "That network is temporarily unavailable. Please try again shortly.",
    "OTHER_ERROR": "The payment did not go through. Please try again.",
    "TIMEOUT": "Nobody answered the PIN prompt in time. Please try again.",
    "UNSPECIFIED_FAILURE": "The payment did not go through. Please try again.",
}

DEFAULT_FAILURE_MESSAGE: Final[str] = "The payment did not go through. Please try again."


# ---------------------------------------------------------------------------
# Simulation constants
# ---------------------------------------------------------------------------

SIMULATED_SETTLE_SECONDS: Final[int] = 8
SIMULATED_POLLS_TO_SETTLE: Final[int] = 2

SIMULATED_OUTCOMES: Final[dict[str, tuple[PaymentStatus, str]]] = {
    "000000": (PaymentStatus.FAILED, "INSUFFICIENT_BALANCE"),
    "111111": (PaymentStatus.REJECTED, "PAYMENT_NOT_APPROVED"),
    "222222": (PaymentStatus.FAILED, "TIMEOUT"),
}
SIMULATED_INSTANT_SUFFIX: Final[str] = "999999"

# Correspondent health changes on the order of minutes, and the checkout page
# must not pay for an extra round trip on every view.
AVAILABILITY_TTL_SECONDS: Final[int] = 120
_availability_cache: dict[str, tuple[float, dict[MobileNetwork, bool]]] = {}


# ---------------------------------------------------------------------------
# Value objects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ZambianNumber:
    """A validated Zambian mobile-money number and the network that owns it."""

    msisdn: str            # 260966123456 — what PawaPay wants, no plus sign
    local: str             # 0966123456 — what the owner recognises
    prefix: str            # 096
    network: MobileNetwork

    @property
    def display(self) -> str:
        """Grouped for reading aloud over a phone: +260 96 612 3456."""
        return f"+{self.msisdn[:3]} {self.msisdn[3:5]} {self.msisdn[5:8]} {self.msisdn[8:]}"

    @property
    def masked(self) -> str:
        return f"{self.local[:4]} ••• {self.local[-3:]}"


@dataclass(frozen=True)
class DepositResult:
    """The outcome of one exchange with PawaPay, in our vocabulary."""

    deposit_id: str
    status: PaymentStatus
    raw: dict[str, Any] = field(default_factory=dict)
    provider_reference: str | None = None
    financial_transaction_id: str | None = None
    failure_code: str | None = None
    failure_message: str | None = None
    simulated: bool = False

    @property
    def is_terminal(self) -> bool:
        return self.status.is_terminal

    @property
    def is_successful(self) -> bool:
        return self.status.is_successful


@dataclass(frozen=True)
class SimulationContext:
    """What the simulator needs from the stored payment to decide an outcome.

    Passing the persisted values in (rather than keeping state in the client)
    means a simulated deposit survives a restart and behaves identically across
    worker processes.
    """

    msisdn: str
    started_at: datetime
    poll_count: int = 0


# ---------------------------------------------------------------------------
# Phone number handling
# ---------------------------------------------------------------------------

_NON_DIGITS = re.compile(r"[^\d]")


def normalise_phone(
    raw: str | None, *, expected_network: MobileNetwork | str | None = None
) -> ZambianNumber:
    """Turn anything a Zambian user might type into a validated MSISDN.

    Accepts ``0977123456``, ``+260977123456``, ``260977123456``,
    ``0977 123 456``, ``097-712-3456`` and the bare ``977123456``.

    The network is derived from the prefix. ``expected_network`` is only used to
    catch a contradiction — if the user ticked MTN and typed an Airtel number,
    that is a mistake worth stopping, because the PIN prompt would go to a
    wallet they did not choose.
    """
    if raw is None or not str(raw).strip():
        raise PaymentValidationError("Enter the mobile money number to pay from.", field="phone")

    digits = _NON_DIGITS.sub("", str(raw))
    # A leading 00 is the old international dialling prefix (00260...).
    if digits.startswith("00"):
        digits = digits[2:]

    if digits.startswith(COUNTRY_CODE) and len(digits) == 12:
        national = digits[len(COUNTRY_CODE):]
    elif digits.startswith("0") and len(digits) == 10:
        national = digits[1:]
    elif len(digits) == 9 and digits[0] in {"9", "7"}:
        national = digits
    else:
        raise PaymentValidationError(
            "That number does not look right. Enter your 10-digit number, like 0977 123 456.",
            field="phone",
        )

    local = "0" + national
    prefix = local[:3]
    network = PREFIX_TO_NETWORK.get(prefix)
    if network is None:
        raise PaymentValidationError(
            f"{prefix} is not a Zambian mobile money number. "
            "Use an MTN (096, 076), Airtel (097, 077) or Zamtel (095, 075) number.",
            field="phone",
        )

    if expected_network is not None:
        chosen = MobileNetwork.coerce(expected_network, None)
        if chosen is not None and chosen is not network:
            raise PaymentValidationError(
                f"That looks like {'an' if network is MobileNetwork.AIRTEL else 'a'} "
                f"{network.short_label} number. Choose {network.short_label}, "
                f"or enter your {chosen.short_label} number.",
                field="phone",
            )

    return ZambianNumber(
        msisdn=COUNTRY_CODE + national, local=local, prefix=prefix, network=network
    )


def mask_msisdn(value: str | None) -> str:
    """``260966123456`` -> ``0966 ••• 456``.

    Shown back to the payer so they can confirm it is the right handset without
    the full number sitting in a page they might screenshot.
    """
    digits = _NON_DIGITS.sub("", value or "")
    if len(digits) < 7:
        return value or ""
    local = "0" + digits[len(COUNTRY_CODE):] if digits.startswith(COUNTRY_CODE) else digits
    return f"{local[:4]} ••• {local[-3:]}"


def network_for_phone(raw: str) -> MobileNetwork:
    """The network that owns a number, ignoring anything the user selected."""
    return normalise_phone(raw).network


def correspondent_for(network: MobileNetwork | str) -> str:
    resolved = MobileNetwork.coerce(network, None)
    if resolved is None:
        raise PaymentValidationError("Choose MTN, Airtel or Zamtel.", field="network")
    return CORRESPONDENTS[resolved]


def new_deposit_id() -> str:
    """PawaPay requires a client-generated UUID v4 as the idempotency key."""
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class PawaPayClient:
    """Talks to PawaPay, or simulates it when no token is configured."""

    def __init__(
        self,
        *,
        api_token: str | None = None,
        environment: str = "sandbox",
        callback_url: str | None = None,
        enabled: bool = True,
        session: requests.Session | None = None,
    ) -> None:
        self.api_token = (api_token or "").strip()
        self.environment = (environment or "sandbox").strip().lower()
        if self.environment not in BASE_URLS:
            self.environment = "sandbox"
        self.callback_url = (callback_url or "").strip() or None
        self.enabled = enabled
        self._session = session

    # -- configuration -------------------------------------------------------

    @classmethod
    def from_config(cls, config) -> "PawaPayClient":
        return cls(
            api_token=config.get("PAWAPAY_API_TOKEN", ""),
            environment=config.get("PAWAPAY_ENVIRONMENT", "sandbox"),
            callback_url=config.get("PAWAPAY_CALLBACK_URL", ""),
            enabled=bool(config.get("PAWAPAY_ENABLED", True)),
        )

    @property
    def simulated(self) -> bool:
        """No token means no network calls — run the built-in simulator."""
        return not self.api_token

    @property
    def base_url(self) -> str:
        return BASE_URLS[self.environment]

    @property
    def mode_label(self) -> str:
        if self.simulated:
            return "Demonstration mode"
        return "Sandbox" if self.environment == "sandbox" else "Live"

    # -- public API ----------------------------------------------------------

    def initiate_deposit(
        self,
        *,
        deposit_id: str,
        amount: float,
        phone: ZambianNumber,
        description: str = STATEMENT_DESCRIPTION,
    ) -> DepositResult:
        """Ask the payer's network to prompt them for their mobile money PIN."""
        if not self.enabled:
            raise PaymentProviderError(
                "Mobile money payments are switched off at the moment. "
                "Please contact support to upgrade."
            )
        if amount <= 0:
            raise PaymentValidationError("The amount to pay must be more than zero.")

        payload = self.build_deposit_payload(deposit_id, amount, phone, description)

        if self.simulated:
            return self._simulated_initiate(deposit_id, phone, payload)

        body = self._post("/deposits", payload)
        return self._result_from(deposit_id, body, fallback=PaymentStatus.ACCEPTED)

    def fetch_deposit(
        self, deposit_id: str, *, simulation: SimulationContext | None = None
    ) -> DepositResult:
        """Ask PawaPay where a deposit has got to."""
        if self.simulated:
            return self._simulated_status(deposit_id, simulation)

        body = self._get(f"/deposits/{deposit_id}")
        # v1 answers with a single-element list; an unknown id gives an empty one.
        if isinstance(body, list):
            if not body:
                raise PaymentProviderError(
                    "The mobile money service has no record of that payment yet.",
                    details={"deposit_id": deposit_id},
                )
            body = body[0]
        return self._result_from(deposit_id, body, fallback=PaymentStatus.SUBMITTED)

    def parse_callback(self, payload: dict[str, Any]) -> DepositResult:
        """Read the deposit object PawaPay POSTs to our callback URL."""
        if not isinstance(payload, dict):
            raise PaymentValidationError("The payment callback body was not an object.")
        deposit_id = str(payload.get("depositId") or payload.get("deposit_id") or "").strip()
        if not deposit_id:
            raise PaymentValidationError("The payment callback did not name a deposit.")
        return self._result_from(deposit_id, payload, fallback=PaymentStatus.PENDING)

    def availability(self) -> dict[MobileNetwork, bool]:
        """Which networks are currently accepting deposits.

        Used to warn a user before they waste a minute on a correspondent that
        PawaPay has marked down. Never raises: an unknown answer is treated as
        "available", because refusing a payment on the strength of a failed
        health check would be worse than letting it fail honestly.
        """
        if self.simulated:
            return {network: True for network in MobileNetwork}

        cached = _availability_cache.get(self.environment)
        if cached and (time.monotonic() - cached[0]) < AVAILABILITY_TTL_SECONDS:
            return dict(cached[1])

        try:
            body = self._get("/active-conf")
        except PaymentProviderError:
            return {network: True for network in MobileNetwork}

        operational = {network: True for network in MobileNetwork}
        countries = body.get("countries", []) if isinstance(body, dict) else []
        for country in countries:
            if country.get("country") != "ZMB":
                continue
            for correspondent in country.get("correspondents", []):
                code = correspondent.get("correspondent")
                network = next((n for n, c in CORRESPONDENTS.items() if c == code), None)
                if network is None:
                    continue
                deposits = [
                    op
                    for op in correspondent.get("operationTypes", [])
                    if op.get("operationType") == "DEPOSIT"
                ]
                if deposits:
                    operational[network] = all(
                        op.get("status", "OPERATIONAL") == "OPERATIONAL" for op in deposits
                    )

        _availability_cache[self.environment] = (time.monotonic(), dict(operational))
        return operational

    # -- payload construction ------------------------------------------------

    def build_deposit_payload(
        self,
        deposit_id: str,
        amount: float,
        phone: ZambianNumber,
        description: str = STATEMENT_DESCRIPTION,
    ) -> dict[str, Any]:
        """The exact JSON body sent to ``POST /deposits`` — also stored for audit."""
        payload: dict[str, Any] = {
            "depositId": deposit_id,
            "amount": f"{float(amount):.2f}",
            "currency": CURRENCY,
            "correspondent": CORRESPONDENTS[phone.network],
            "payer": {"type": "MSISDN", "address": {"value": phone.msisdn}},
            "customerTimestamp": utcnow().isoformat().replace("+00:00", "Z"),
            # PawaPay caps this at 22 characters and prints it on the payer's
            # mobile money statement, so it has to be recognisable, not verbose.
            "statementDescription": description[:22],
        }
        if self.callback_url:
            payload["callbackUrl"] = self.callback_url
        return payload

    # -- response translation ------------------------------------------------

    def _result_from(
        self, deposit_id: str, body: Any, *, fallback: PaymentStatus
    ) -> DepositResult:
        if not isinstance(body, dict):
            raise PaymentProviderError(
                "The mobile money service sent back something we could not read."
            )

        raw_status = str(body.get("status") or "").upper()
        status = STATUS_MAP.get(raw_status, fallback)

        failure_code = (
            body.get("rejectionReason", {}).get("rejectionCode")
            if isinstance(body.get("rejectionReason"), dict)
            else None
        ) or (
            body.get("failureReason", {}).get("failureCode")
            if isinstance(body.get("failureReason"), dict)
            else None
        )
        failure_message = None
        if status in (PaymentStatus.FAILED, PaymentStatus.REJECTED, PaymentStatus.CANCELLED):
            failure_message = FAILURE_MESSAGES.get(
                str(failure_code or ""), DEFAULT_FAILURE_MESSAGE
            )

        return DepositResult(
            deposit_id=deposit_id,
            status=status,
            raw=body,
            provider_reference=body.get("correspondentIds", {}).get("MTN_INIT")
            if isinstance(body.get("correspondentIds"), dict)
            else None,
            financial_transaction_id=body.get("financialTransactionId"),
            failure_code=failure_code,
            failure_message=failure_message,
            simulated=False,
        )

    # -- HTTP ----------------------------------------------------------------

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
        return self._session

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        return self._request("POST", path, json=payload)

    def _get(self, path: str) -> Any:
        return self._request("GET", path)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self.base_url}{path}"
        try:
            response = self.session.request(
                method, url, headers=self._headers(), timeout=HTTP_TIMEOUT, **kwargs
            )
        except requests.Timeout as exc:
            logger.warning("PawaPay %s %s timed out", method, path)
            raise PaymentProviderError(
                "The mobile money service is taking too long to answer. "
                "Please try again in a moment.",
                cause=exc,
            ) from exc
        except requests.RequestException as exc:
            logger.warning("PawaPay %s %s failed: %s", method, path, exc)
            raise PaymentProviderError(
                "We could not reach the mobile money service. "
                "Check your connection and try again.",
                cause=exc,
            ) from exc

        if response.status_code == 401 or response.status_code == 403:
            logger.error("PawaPay rejected our credentials (%s)", response.status_code)
            raise PaymentProviderError(
                "Mobile money is not set up correctly on our side. "
                "Please contact support — you have not been charged."
            )
        if response.status_code >= 500:
            raise PaymentProviderError(
                "The mobile money service is having problems. Please try again shortly.",
                details={"status": response.status_code},
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise PaymentProviderError(
                "The mobile money service sent back something we could not read.", cause=exc
            ) from exc

        if response.status_code >= 400:
            message = ""
            if isinstance(body, dict):
                message = str(body.get("errorMessage") or body.get("message") or "")
            raise PaymentProviderError(
                message or "The mobile money service refused that request.",
                details={"status": response.status_code},
            )
        return body

    # -- simulator -----------------------------------------------------------

    def _simulated_initiate(
        self, deposit_id: str, phone: ZambianNumber, payload: dict[str, Any]
    ) -> DepositResult:
        """Accept the deposit exactly as PawaPay would, then settle on polling."""
        body = {
            "depositId": deposit_id,
            "status": "ACCEPTED",
            "created": utcnow().isoformat().replace("+00:00", "Z"),
            "simulated": True,
            "request": payload,
        }
        logger.info("Simulated PawaPay deposit %s accepted for %s", deposit_id, phone.masked)
        return DepositResult(
            deposit_id=deposit_id,
            status=PaymentStatus.ACCEPTED,
            raw=body,
            provider_reference=f"SIM-{deposit_id[:8].upper()}",
            simulated=True,
        )

    def _simulated_status(
        self, deposit_id: str, simulation: SimulationContext | None
    ) -> DepositResult:
        if simulation is None:
            # Nothing to reason about — treat it as still waiting rather than
            # inventing a settlement the caller cannot justify to the payer.
            return DepositResult(
                deposit_id=deposit_id,
                status=PaymentStatus.SUBMITTED,
                raw={"depositId": deposit_id, "status": "SUBMITTED", "simulated": True},
                simulated=True,
            )

        status, failure_code = self._simulated_outcome(simulation)
        body: dict[str, Any] = {
            "depositId": deposit_id,
            "status": status.value.upper(),
            "simulated": True,
            "polls": simulation.poll_count,
        }
        failure_message = None
        if failure_code:
            body["failureReason"] = {"failureCode": failure_code}
            failure_message = FAILURE_MESSAGES.get(failure_code, DEFAULT_FAILURE_MESSAGE)

        return DepositResult(
            deposit_id=deposit_id,
            status=status,
            raw=body,
            provider_reference=f"SIM-{deposit_id[:8].upper()}",
            financial_transaction_id=(
                f"SIMFT{deposit_id[:10].replace('-', '').upper()}"
                if status is PaymentStatus.COMPLETED
                else None
            ),
            failure_code=failure_code,
            failure_message=failure_message,
            simulated=True,
        )

    @staticmethod
    def _simulated_outcome(simulation: SimulationContext) -> tuple[PaymentStatus, str | None]:
        suffix = simulation.msisdn[-6:]
        scripted = SIMULATED_OUTCOMES.get(suffix)
        if scripted is not None:
            status, code = scripted
            return status, code

        started = simulation.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        elapsed = utcnow() - started

        settled = (
            suffix == SIMULATED_INSTANT_SUFFIX
            or simulation.poll_count >= SIMULATED_POLLS_TO_SETTLE
            or elapsed >= timedelta(seconds=SIMULATED_SETTLE_SECONDS)
        )
        return (PaymentStatus.COMPLETED if settled else PaymentStatus.SUBMITTED), None


# ---------------------------------------------------------------------------
# Application-bound accessor
# ---------------------------------------------------------------------------


def get_client() -> PawaPayClient:
    """Build a client from the running application's configuration."""
    from flask import current_app

    return PawaPayClient.from_config(current_app.config)
