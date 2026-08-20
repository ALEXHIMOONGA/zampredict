"""Assembles the plain-language content each simple screen needs.

This is the seam between the shared domain services and a very opinionated
presentation. Nothing here computes a business figure of its own: revenue
comes from :class:`SalesRepository`, predictions from the forecast rows the
pipeline wrote, alerts from :class:`AlertRepository`, the health score from
the assessment the scorer produced. What this module *does* own is the
decision about which of those numbers a nervous first-time user should see,
and in what words.

Keeping it out of the views means the wording can be unit-tested and the
views stay short enough to read in one screen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.repositories import (
    AlertRepository,
    AssessmentRepository,
    ForecastRepository,
    SalesRepository,
)
from app.simple import language
from app.utils.dates import today

# A week is the unit this interface thinks in. Longer windows are what the
# advanced UI is for.
WEEK = 7

# How many days of bars fit on a phone before they turn into a smear.
CHART_DAYS = 14

# Never more than this many pieces of advice on the home screen, whatever the
# plan allows. A wall of warnings is not advice.
HOME_ADVICE_LIMIT = 3


@dataclass(frozen=True)
class Week:
    """Last 7 days against the 7 before, already turned into sentences."""

    revenue: float
    previous_revenue: float
    has_previous: bool
    headline: str
    tone: str
    sentence: str
    start: date
    end: date


@dataclass(frozen=True)
class Outlook:
    """What the stored forecast says, trimmed to what the plan allows."""

    available: bool
    days: int
    total: float
    spread: float
    sentence: str
    points: list = field(default_factory=list)
    clamped: bool = False
    plan_limit: int = 30


@dataclass(frozen=True)
class Advice:
    """One alert, rewritten as something to do."""

    title: str
    text: str
    tone: str


@dataclass(frozen=True)
class Step:
    """One line of the Get-started checklist."""

    number: int
    title: str
    detail: str
    done: bool
    url_endpoint: str | None = None
    action: str | None = None


# ---------------------------------------------------------------------------
# Sales
# ---------------------------------------------------------------------------


def week_view(business) -> Week:
    """The headline block of the home screen."""
    sales = SalesRepository()
    end = today()
    start = end - timedelta(days=WEEK - 1)
    previous_end = start - timedelta(days=1)
    previous_start = previous_end - timedelta(days=WEEK - 1)

    current = sales.totals(business.id, start, end)["revenue"]
    previous = sales.totals(business.id, previous_start, previous_end)
    # "Has a previous week" means they actually traded then — not merely that
    # the calendar has a week before this one. Comparing against a week that
    # predates the account would invent a 100% collapse out of nothing.
    has_previous = previous["records"] > 0

    headline, tone = language.week_headline(current, previous["revenue"], has_previous)
    return Week(
        revenue=current,
        previous_revenue=previous["revenue"],
        has_previous=has_previous,
        headline=headline,
        tone=tone,
        sentence=language.week_comparison_sentence(current, previous["revenue"], has_previous),
        start=start,
        end=end,
    )


def recent_days(business, days: int = CHART_DAYS) -> list[dict[str, Any]]:
    """A dense day-by-day series ending today, zeroes included.

    Gaps are left visible on purpose: a missing day is information ("you did
    not record Sunday"), and silently dropping it would make the chart lie
    about how consistent the record-keeping has been.
    """
    end = today()
    start = end - timedelta(days=days - 1)
    frame = SalesRepository().daily_series(business.id, start, end)

    takings: dict[date, float] = {}
    if not frame.empty:
        for row in frame.to_dict(orient="records"):
            day = row["date"]
            takings[day.date() if hasattr(day, "date") else day] = float(row["revenue"] or 0)

    return [
        {"date": start + timedelta(days=offset), "revenue": takings.get(start + timedelta(days=offset), 0.0)}
        for offset in range((end - start).days + 1)
    ]


def days_recorded(business) -> int:
    """Distinct trading days on file — the number the confirmation screen counts."""
    return SalesRepository().totals(business.id)["trading_days"]


def record_count(business) -> int:
    return SalesRepository().count(business_id=business.id)


# ---------------------------------------------------------------------------
# Predictions
# ---------------------------------------------------------------------------


def outlook(business, entitlements, *, days: int | None = None) -> Outlook:
    """What to expect next, clamped to the plan's horizon.

    ``days`` narrows it further — the home screen only ever asks for a week,
    while the "What's coming" screen asks for everything the plan allows.
    """
    limit = entitlements.max_forecast_horizon
    forecast = ForecastRepository().latest(business.id)
    future = [p for p in (forecast.points if forecast else []) if not p.is_history]

    if not future:
        return Outlook(
            available=False,
            days=0,
            total=0.0,
            spread=0.0,
            sentence="",
            plan_limit=limit,
        )

    # The stored forecast may run further ahead than this plan is allowed to
    # see. Clamping here, on the read path, means a plan downgrade takes
    # effect immediately without touching stored data.
    allowed = entitlements.clamp_horizon(len(future))
    wanted = min(allowed, days) if days else allowed
    window = future[:wanted]

    total = sum(float(p.predicted or 0) for p in window)
    spread = sum(
        (float(p.upper_bound) - float(p.lower_bound)) / 2
        for p in window
        if p.upper_bound is not None and p.lower_bound is not None
    )
    return Outlook(
        available=True,
        days=len(window),
        total=total,
        spread=spread,
        sentence=language.forecast_sentence(total, spread, len(window)),
        points=window,
        clamped=len(future) > allowed,
        plan_limit=limit,
    )


# ---------------------------------------------------------------------------
# Things to act on
# ---------------------------------------------------------------------------

_TONE_BY_SEVERITY = {
    "critical": "watch",
    "high": "watch",
    "medium": "steady",
    "low": "steady",
    "info": "steady",
}


def advice(business, entitlements, *, limit: int = HOME_ADVICE_LIMIT) -> list[Advice]:
    """Open alerts, rewritten as advice and capped by the plan."""
    alerts = entitlements.clamp_alerts(AlertRepository().open_alerts(business.id))
    return [
        Advice(
            title=language.alert_headline(alert.title),
            text=language.alert_advice(alert.title, alert.message, alert.recommendation),
            tone=_TONE_BY_SEVERITY.get(alert.severity, "steady"),
        )
        for alert in alerts[:limit]
    ]


def open_alert_total(business) -> int:
    """Everything open, before any plan cap — used to say "and 4 more"."""
    return len(AlertRepository().open_alerts(business.id))


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


def health(business) -> dict[str, Any] | None:
    """The latest assessment, explained in sentences."""
    assessment = AssessmentRepository().latest(business.id)
    if assessment is None:
        return None

    parts = [
        (key, getattr(assessment, key))
        for key in (
            "financial_stability_score",
            "growth_score",
            "operational_score",
            "management_score",
            "market_score",
            "risk_score",
        )
    ]
    return {
        "score": assessment.health_score,
        "band": assessment.score_band.label,
        "assessed_on": assessment.assessed_at.date() if assessment.assessed_at else None,
        "sentences": language.health_sentences(
            assessment.health_score, assessment.score_band.label
        ),
        "parts": [
            {"key": key, "score": value, "verdict": language.dimension_verdict(key, value)}
            for key, value in parts
        ],
    }


# ---------------------------------------------------------------------------
# Getting started
# ---------------------------------------------------------------------------


def setup_steps(business) -> list[Step]:
    """The three real things standing between a new account and an answer.

    Each is checked against the database rather than a stored flag, so the
    checklist cannot drift out of step with reality.
    """
    has_business = business is not None
    rows = record_count(business) if has_business else 0
    has_forecast = (
        ForecastRepository().latest(business.id) is not None if has_business else False
    )

    return [
        Step(
            number=1,
            title="Tell us about your business",
            detail="Your name, what you sell and where you trade. It takes a minute.",
            done=has_business,
            url_endpoint="simple.setup_business",
            action="Set up my business",
        ),
        Step(
            number=2,
            title="Add your sales",
            detail=(
                f"You have recorded {rows} sale{'s' if rows != 1 else ''} so far."
                if rows
                else "Type in a day's takings, or upload a file from your phone or computer."
            ),
            done=rows > 0,
            url_endpoint="simple.add_sales" if has_business else None,
            action="Add today's sales",
        ),
        Step(
            number=3,
            title="See what is coming",
            detail=(
                "Your prediction is ready."
                if has_forecast
                else "Once you have about three weeks of sales, we can tell you what to expect."
            ),
            done=has_forecast,
            url_endpoint="simple.forecast" if has_business else None,
            action="See what is coming",
        ),
    ]


def steps_done(steps: list[Step]) -> int:
    return sum(1 for step in steps if step.done)
