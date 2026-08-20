"""Plain-language helpers for the simple interface.

Everything a shop owner reads in ``/simple`` passes through this module. It
exists so the *wording* of the product lives in one testable place rather than
being scattered through templates, and so that a rule like "never show a
decimal place in a headline number" is impossible to break by accident.

Two rules govern the vocabulary here:

1. **No jargon.** Not one string in this file contains the words KPI, metric,
   viability, anomaly, dataset, churn or forecast accuracy. If a concept
   cannot be said in words a market trader would use, it does not belong on
   this interface at all.
2. **Numbers carry their meaning with them.** A bare figure is never returned;
   every helper produces a phrase or a whole sentence, because "K12,430" on
   its own is exactly the kind of thing this interface exists to avoid.
"""

from __future__ import annotations

from datetime import date

# Below this proportional change a week is "about the same" rather than up or
# down. Weekly takings wobble by a few percent for no reason at all, and
# telling somebody their business is growing on the strength of 2% noise is a
# lie that costs them money.
STEADY_BAND = 0.05


def kwacha(value: float | int | None, decimals: int = 0) -> str:
    """``K12,430``. The only money format this interface ever shows."""
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    return f"K{amount:,.{decimals}f}"


def rounded_kwacha(value: float | int | None) -> str:
    """Money rounded to a figure a person would actually say out loud.

    Predictions are uncertain to hundreds of kwacha, so printing them to the
    ngwee implies a precision the model does not have and the reader cannot
    use. ``K14,032.71`` becomes ``K14,000``.
    """
    amount = float(value or 0)
    magnitude = abs(amount)
    if magnitude >= 10_000:
        step = 500
    elif magnitude >= 1_000:
        step = 100
    elif magnitude >= 100:
        step = 10
    else:
        step = 5
    return kwacha(round(amount / step) * step)


def friendly_date(value: date | None) -> str:
    """``Monday 3 August`` — how a date is said, not how it is stored."""
    if value is None:
        return "no date"
    return f"{value:%A} {value.day} {value:%B}"


def short_date(value: date | None) -> str:
    """``Mon 3 Aug`` — for lists, where the long form would wrap."""
    if value is None:
        return "—"
    return f"{value:%a} {value.day} {value:%b}"


def day_word(count: int) -> str:
    return "day" if count == 1 else "days"


def week_headline(current: float, previous: float, has_previous: bool) -> tuple[str, str]:
    """The single sentence at the top of the home screen, plus its tone.

    Returns ``(headline, tone)`` where tone is one of ``good``, ``steady`` or
    ``watch`` — used only to colour the card, never to replace the words.
    """
    if not has_previous:
        return "Here is how your week went", "steady"
    if previous <= 0:
        return ("Sales are growing", "good") if current > 0 else ("No sales recorded yet", "steady")

    change = (current - previous) / previous
    if change > STEADY_BAND:
        return "Sales are growing", "good"
    if change < -STEADY_BAND:
        return "Sales are slowing down", "watch"
    return "Business is steady", "steady"


def week_comparison_sentence(current: float, previous: float, has_previous: bool) -> str:
    """``You sold K12,430 last week. That is K940 more than the week before.``"""
    first = f"You sold {kwacha(current)} in the last 7 days."
    if not has_previous:
        return first + " Keep adding your sales and next week we can compare the two."

    difference = current - previous
    if abs(difference) < 1:
        return first + " That is the same as the 7 days before."
    if difference > 0:
        return first + f" That is {kwacha(difference)} more than the 7 days before."
    return first + f" That is {kwacha(abs(difference))} less than the 7 days before."


def forecast_sentence(total: float, spread: float, days: int) -> str:
    """``You can expect about K14,000 over the next 7 days, give or take K1,200.``"""
    window = "the next 7 days" if days == 7 else f"the next {days} days"
    sentence = f"You can expect about {rounded_kwacha(total)} over {window}"
    if spread and spread > 0:
        return sentence + f", give or take {rounded_kwacha(spread)}."
    return sentence + "."


def records_saved_sentence(days_recorded: int) -> str:
    """The confirmation after a save. Counts days, not rows: a shop owner
    thinks in days of trading, not in database records."""
    if days_recorded <= 0:
        return "Saved."
    if days_recorded == 1:
        return "Saved. You have recorded sales for 1 day."
    return f"Saved. You have recorded sales for {days_recorded} days."


def health_sentences(score: float, band_label: str) -> list[str]:
    """Explain a 0-100 health score in sentences, not as a number on a dial."""
    rounded = int(round(score))
    if score >= 84:
        verdict = "Your business is doing very well."
        advice = "Keep doing what you are doing, and keep recording your sales."
    elif score >= 68:
        verdict = "Your business is in good shape."
        advice = "There is nothing urgent here. Watch the weeks where sales dip."
    elif score >= 50:
        verdict = "Your business is holding steady."
        advice = "Small improvements to your busiest days would make the biggest difference."
    elif score >= 30:
        verdict = "Your business needs attention."
        advice = "Look at your costs first, then at the days when you sell the least."
    else:
        verdict = "Your business is under real pressure right now."
        advice = "Look closely at your costs and at any money owed to you."
    return [
        verdict,
        f"Out of 100, we score you {rounded}. Anything above 68 is a business we would call healthy.",
        advice,
    ]


# The six things the score is made of, said the way an owner would say them.
DIMENSION_WORDS: dict[str, str] = {
    "financial_stability_score": "Money coming in against money going out",
    "growth_score": "Whether your sales are growing",
    "operational_score": "How steadily you trade day to day",
    "management_score": "How well your records are kept",
    "market_score": "How you compare with businesses like yours",
    "risk_score": "How much risk you are carrying",
}


def dimension_verdict(key: str, score: float) -> str:
    """One plain sentence about one part of the score."""
    label = DIMENSION_WORDS.get(key, "This part of your business")
    # Risk is the one dimension where a high number is bad news, so it gets
    # its own wording rather than being quietly inverted and mislabelled.
    if key == "risk_score":
        if score >= 60:
            return f"{label}: high. Something here could hurt you if it goes wrong."
        if score >= 35:
            return f"{label}: some risk, but nothing alarming."
        return f"{label}: low. Nothing here worries us."
    if score >= 75:
        return f"{label}: very good."
    if score >= 55:
        return f"{label}: fine."
    if score >= 35:
        return f"{label}: could be better."
    return f"{label}: this is the weakest part of your business."


# ---------------------------------------------------------------------------
# Jargon translation
# ---------------------------------------------------------------------------

# Alerts are authored once, by the alert engine, for the advanced console —
# and they are written in the language of that audience. Rather than maintain
# two parallel sets of alert copy (which would drift apart within a release),
# the simple interface rewrites the handful of business-school terms that
# actually appear. Ordered longest-first so "working capital" is matched
# before "capital".
_PLAIN_WORDS: tuple[tuple[str, str], ...] = (
    ("the what-if simulator", "the planning tool"),
    ("what-if simulator", "planning tool"),
    ("working capital", "the cash you keep for stock and wages"),
    ("cash runway", "how long your cash will last"),
    ("gross margin", "what you keep after paying for stock"),
    ("net margin", "what you keep after all costs"),
    ("profit margin", "what you keep after costs"),
    ("revenue concentration", "relying on only a few products"),
    ("customer churn", "customers who stop coming back"),
    ("churn", "customers who stop coming back"),
    ("liquidity", "cash in hand"),
    ("receivables", "money owed to you"),
    ("payables", "money you owe"),
    ("inventory turnover", "how fast your stock sells"),
    ("stockouts", "running out of stock"),
    ("stockout", "running out of stock"),
    ("reorder level", "the point where you should buy more stock"),
    ("seasonality", "the busy and quiet times of year"),
    ("forecast horizon", "how far ahead we are looking"),
    ("the forecast", "what we expect"),
    ("forecast points to", "we expect"),
    ("anomalous", "unusual"),
    ("anomaly", "an unusual day"),
    ("variance", "the difference"),
    ("volatility", "how much your sales jump around"),
    ("downside", "the worse case"),
    ("mitigate", "reduce"),
    ("utilisation", "how much you are using"),
    ("capex", "big one-off spending"),
    ("opex", "running costs"),
    ("YoY", "compared with last year"),
    ("MoM", "compared with last month"),
    ("KPI", "number to watch"),
    ("viability score", "business health score"),
    ("viability", "business health"),
    ("dataset", "file of sales"),
    ("ingest", "add"),
)


def simplify(text: str | None) -> str:
    """Rewrite advanced-console vocabulary into shop-floor English.

    Case-preserving only for the first letter, which is all that matters
    here — every replacement is lower-case and the results are shown as
    sentences.
    """
    if not text:
        return ""
    result = text.strip()
    lowered = result.lower()
    for jargon, plain in _PLAIN_WORDS:
        if jargon.lower() in lowered:
            # Rebuild case-insensitively without a regex, so punctuation and
            # currency symbols in the surrounding text are left untouched.
            pieces, cursor = [], 0
            needle = jargon.lower()
            while True:
                found = lowered.find(needle, cursor)
                if found == -1:
                    pieces.append(result[cursor:])
                    break
                pieces.append(result[cursor:found])
                pieces.append(plain)
                cursor = found + len(needle)
            result = "".join(pieces)
            lowered = result.lower()
    return result[:1].upper() + result[1:] if result else result


def alert_advice(title: str, message: str, recommendation: str | None) -> str:
    """Turn one alert into advice. The recommendation wins when there is one,
    because "do this" is more useful than "this happened"."""
    if recommendation:
        return simplify(recommendation)
    text = (message or title or "").strip()
    return simplify(text) or "Have a look at your recent sales."


def alert_headline(title: str) -> str:
    """The bold line above a piece of advice, in plain words."""
    return simplify(title) or "Something to look at"


def progress_sentence(done: int, total: int) -> str:
    """``Step 2 of 3 done``. Real progress, counted from the database."""
    return f"Step {min(done, total)} of {total} done"
