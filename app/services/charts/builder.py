"""Plotly figure factory.

Returns plain dictionaries (``{"data": [...], "layout": {...}, "config": {...}}``)
which are serialised into the page and handed to ``Plotly.react`` on the
client. The same dictionaries are rendered to PNG by Kaleido for PDF reports,
so on-screen and printed charts are pixel-identical.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

from app.services.charts.theme import (
    CATEGORICAL,
    DIVERGING,
    PALETTE,
    SEQUENTIAL,
    base_layout,
    config,
)

Figure = dict[str, Any]


def _json_safe(value: Any) -> Any:
    """Recursively replace NaN/Infinity and numpy scalars with JSON-legal values.

    Figures are serialised straight into the page, and `NaN` is not valid JSON —
    a single missing cell in a pivot would otherwise break the whole chart at
    parse time. Plotly renders `null` as a gap, which is the intended meaning.
    """
    import math

    import numpy as np

    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    return value


def _figure(data: list[dict[str, Any]], layout: dict[str, Any], name: str) -> Figure:
    return {
        "data": _json_safe(data),
        "layout": _json_safe(layout),
        "config": config(filename=f"zampredict-{name}"),
    }


def empty_state(message: str = "No data available yet") -> Figure:
    return _figure(
        [],
        base_layout(
            xaxis={"visible": False},
            yaxis={"visible": False},
            showlegend=False,
            annotations=[
                {
                    "text": message,
                    "showarrow": False,
                    "font": {"size": 13, "color": PALETTE["muted"]},
                    "xref": "paper",
                    "yref": "paper",
                    "x": 0.5,
                    "y": 0.5,
                }
            ],
        ),
        "empty",
    )


# ---------------------------------------------------------------------------
# Time series
# ---------------------------------------------------------------------------


def forecast_chart(
    points: Sequence[Any],
    *,
    currency: str = "K",
    target: str = "revenue",
    history_days: int | None = None,
    future_days: int | None = None,
    show_interval: bool = True,
) -> Figure:
    """Actual history, fitted line, forecast and confidence band.

    `history_days` trims the visible history. Several years of daily points
    compress into an unreadable band at dashboard width, so callers that only
    need context pass a window; the forecast detail page passes None to show
    everything.

    `future_days` trims how far ahead is drawn, which is how a free account
    sees only the next 30 days of a forecast that was computed further out.

    `show_interval` draws the upper/lower band. Free accounts get the central
    projection without it — the band is a paid capability, and omitting it is
    honest in a way that inventing a fake one would not be.
    """
    if not points:
        return empty_state("Run a forecast to see projections")

    history = [p for p in points if p.is_history]
    future = [p for p in points if not p.is_history]
    if history_days and len(history) > history_days:
        history = history[-history_days:]
    if future_days and len(future) > future_days:
        future = future[:future_days]

    data: list[dict[str, Any]] = []

    if future and show_interval:
        band_x = [str(p.period_date) for p in future] + [str(p.period_date) for p in reversed(future)]
        band_y = [p.upper_bound for p in future] + [p.lower_bound for p in reversed(future)]
        data.append(
            {
                "type": "scatter",
                "x": band_x,
                "y": band_y,
                "fill": "toself",
                "fillcolor": PALETTE["primary_soft"],
                "line": {"color": "rgba(0,0,0,0)"},
                "hoverinfo": "skip",
                "name": "Confidence interval",
                "showlegend": True,
            }
        )

    if history:
        data.append(
            {
                "type": "scatter",
                "mode": "lines",
                "x": [str(p.period_date) for p in history],
                "y": [p.actual for p in history],
                "name": "Actual",
                "line": {"color": PALETTE["slate"], "width": 1.8},
                "hovertemplate": f"%{{x|%d %b %Y}}<br>Actual: {currency}%{{y:,.0f}}<extra></extra>",
            }
        )
        data.append(
            {
                "type": "scatter",
                "mode": "lines",
                "x": [str(p.period_date) for p in history],
                "y": [p.predicted] if len(history) == 1 else [p.predicted for p in history],
                "name": "Model fit",
                "line": {"color": PALETTE["secondary"], "width": 1.4, "dash": "dot"},
                "hovertemplate": f"%{{x|%d %b %Y}}<br>Fit: {currency}%{{y:,.0f}}<extra></extra>",
            }
        )

    if future:
        data.append(
            {
                "type": "scatter",
                "mode": "lines",
                "x": [str(p.period_date) for p in future],
                "y": [p.predicted for p in future],
                "name": "Forecast",
                "line": {"color": PALETTE["primary"], "width": 2.6},
                "hovertemplate": f"%{{x|%d %b %Y}}<br>Forecast: {currency}%{{y:,.0f}}<extra></extra>",
            }
        )

    shapes = []
    annotations = []
    if history and future:
        boundary = str(future[0].period_date)
        shapes.append(
            {
                "type": "line",
                "x0": boundary,
                "x1": boundary,
                "y0": 0,
                "y1": 1,
                "yref": "paper",
                "line": {"color": PALETTE["axis"], "width": 1, "dash": "dash"},
            }
        )
        annotations.append(
            {
                "x": boundary,
                "y": 1.04,
                "yref": "paper",
                "text": "Forecast starts",
                "showarrow": False,
                "font": {"size": 10, "color": PALETTE["muted"]},
                "xanchor": "left",
            }
        )

    layout = base_layout(
        yaxis={"title": {"text": target.title()}, "tickprefix": currency if target == "revenue" else ""},
        xaxis={"title": {"text": ""}, "type": "date"},
        shapes=shapes,
        annotations=annotations,
    )
    return _figure(data, layout, "forecast")


def revenue_trend(daily: Sequence[dict[str, Any]], *, currency: str = "K") -> Figure:
    if not daily:
        return empty_state("Import sales records to see your revenue trend")
    x = [row["date"] for row in daily]
    y = [row["revenue"] for row in daily]
    rolling = _rolling_mean(y, 7)
    data = [
        {
            "type": "scatter",
            "mode": "lines",
            "x": x,
            "y": y,
            "name": "Daily revenue",
            "line": {"color": PALETTE["primary"], "width": 1.2},
            "fill": "tozeroy",
            "fillcolor": PALETTE["primary_soft"],
            "hovertemplate": f"%{{x|%d %b %Y}}<br>{currency}%{{y:,.0f}}<extra></extra>",
        },
        {
            "type": "scatter",
            "mode": "lines",
            "x": x,
            "y": rolling,
            "name": "7-day average",
            "line": {"color": PALETTE["accent"], "width": 2.4},
            "hovertemplate": f"7-day avg: {currency}%{{y:,.0f}}<extra></extra>",
        },
    ]
    return _figure(
        data,
        base_layout(yaxis={"tickprefix": currency}, xaxis={"type": "date"}),
        "revenue-trend",
    )


def monthly_performance(monthly: Sequence[dict[str, Any]], *, currency: str = "K") -> Figure:
    if not monthly:
        return empty_state("Monthly performance appears once you have a month of data")
    x = [row["period"] for row in monthly]
    data = [
        {
            "type": "bar",
            "x": x,
            "y": [row["revenue"] for row in monthly],
            "name": "Revenue",
            "marker": {"color": PALETTE["primary"], "line": {"width": 0}},
            "hovertemplate": f"%{{x|%b %Y}}<br>Revenue: {currency}%{{y:,.0f}}<extra></extra>",
        },
        {
            "type": "bar",
            "x": x,
            "y": [row.get("expenses", 0) for row in monthly],
            "name": "Expenses",
            "marker": {"color": PALETTE["accent"], "line": {"width": 0}},
            "hovertemplate": f"%{{x|%b %Y}}<br>Expenses: {currency}%{{y:,.0f}}<extra></extra>",
        },
        {
            "type": "scatter",
            "mode": "lines+markers",
            "x": x,
            "y": [row.get("net_profit", row.get("gross_profit", 0)) for row in monthly],
            "name": "Net profit",
            "line": {"color": PALETTE["secondary"], "width": 2.6},
            "marker": {"size": 6},
            "yaxis": "y2",
            "hovertemplate": f"%{{x|%b %Y}}<br>Net profit: {currency}%{{y:,.0f}}<extra></extra>",
        },
    ]
    layout = base_layout(
        barmode="group",
        bargap=0.28,
        yaxis={"title": {"text": "Revenue & expenses"}, "tickprefix": currency},
        yaxis2={
            "title": {"text": "Net profit"},
            "overlaying": "y",
            "side": "right",
            "showgrid": False,
            "tickprefix": currency,
            "tickfont": {"size": 11, "color": PALETTE["muted"]},
        },
        xaxis={"type": "date"},
    )
    return _figure(data, layout, "monthly-performance")


def cash_flow_waterfall(monthly: Sequence[dict[str, Any]], *, currency: str = "K") -> Figure:
    if not monthly:
        return empty_state("Cash flow appears once expenses are recorded")
    recent = list(monthly)[-6:]
    labels, values, measures = [], [], []
    for row in recent:
        labels.append(row["period"])
        values.append(round(row.get("net_profit", 0), 2))
        measures.append("relative")
    labels.append("Net position")
    values.append(0)
    measures.append("total")
    data = [
        {
            "type": "waterfall",
            "x": labels,
            "y": values,
            "measure": measures,
            "connector": {"line": {"color": PALETTE["grid"]}},
            "increasing": {"marker": {"color": PALETTE["secondary"]}},
            "decreasing": {"marker": {"color": PALETTE["danger"]}},
            "totals": {"marker": {"color": PALETTE["primary"]}},
            "hovertemplate": f"%{{x}}<br>{currency}%{{y:,.0f}}<extra></extra>",
        }
    ]
    return _figure(
        data, base_layout(showlegend=False, yaxis={"tickprefix": currency}), "cash-flow"
    )


# ---------------------------------------------------------------------------
# Composition
# ---------------------------------------------------------------------------


def category_treemap(categories: Sequence[dict[str, Any]], *, currency: str = "K") -> Figure:
    if not categories:
        return empty_state("Add product lines to see revenue composition")
    data = [
        {
            "type": "treemap",
            "labels": [c["name"] for c in categories],
            "parents": ["" for _ in categories],
            "values": [c["revenue"] for c in categories],
            "textinfo": "label+percent entry",
            "marker": {
                "colors": CATEGORICAL[: len(categories)],
                "line": {"width": 2, "color": "#FFFFFF"},
            },
            "hovertemplate": (
                f"<b>%{{label}}</b><br>{currency}%{{value:,.0f}}<br>%{{percentEntry}} of revenue<extra></extra>"
            ),
            "pathbar": {"visible": False},
        }
    ]
    return _figure(
        data, base_layout(margin={"l": 4, "r": 4, "t": 4, "b": 4}, showlegend=False), "categories"
    )


def category_bar(categories: Sequence[dict[str, Any]], *, currency: str = "K") -> Figure:
    if not categories:
        return empty_state("No category data yet")
    ordered = sorted(categories, key=lambda c: c["revenue"])
    data = [
        {
            "type": "bar",
            "orientation": "h",
            "x": [c["revenue"] for c in ordered],
            "y": [c["name"] for c in ordered],
            "marker": {
                "color": [c["margin"] for c in ordered],
                "colorscale": SEQUENTIAL,
                "line": {"width": 0},
                "colorbar": {
                    "title": {"text": "Margin %", "font": {"size": 10}},
                    "thickness": 10,
                    "len": 0.8,
                    "tickfont": {"size": 10},
                },
            },
            "customdata": [[c["margin"], c["share"]] for c in ordered],
            "hovertemplate": (
                f"<b>%{{y}}</b><br>Revenue: {currency}%{{x:,.0f}}"
                "<br>Margin: %{customdata[0]:.1f}%<br>Share: %{customdata[1]:.1f}%<extra></extra>"
            ),
        }
    ]
    return _figure(
        data,
        base_layout(showlegend=False, xaxis={"tickprefix": currency}, margin={"l": 140}),
        "category-bar",
    )


def expense_donut(expenses: Sequence[dict[str, Any]], *, currency: str = "K") -> Figure:
    if not expenses:
        return empty_state("Record expenses to see the cost breakdown")
    data = [
        {
            "type": "pie",
            "hole": 0.62,
            "labels": [e["category"].replace("_", " ").title() for e in expenses],
            "values": [e["amount"] for e in expenses],
            "marker": {"colors": CATEGORICAL[: len(expenses)], "line": {"color": "#FFFFFF", "width": 2}},
            "textinfo": "percent",
            "textposition": "inside",
            "hovertemplate": f"<b>%{{label}}</b><br>{currency}%{{value:,.0f}}<br>%{{percent}}<extra></extra>",
        }
    ]
    return _figure(
        data,
        base_layout(
            margin={"l": 8, "r": 8, "t": 8, "b": 8},
            legend={"orientation": "v", "x": 1.02, "y": 0.5, "yanchor": "middle"},
        ),
        "expenses",
    )


# ---------------------------------------------------------------------------
# Scoring & comparison
# ---------------------------------------------------------------------------


def health_gauge(score: float | None, *, label: str = "Business health") -> Figure:
    value = float(score or 0)
    colour = (
        PALETTE["danger"] if value < 30
        else PALETTE["accent"] if value < 50
        else PALETTE["info"] if value < 68
        else PALETTE["secondary"] if value < 84
        else PALETTE["primary"]
    )
    data = [
        {
            "type": "indicator",
            "mode": "gauge+number",
            "value": round(value, 1),
            "number": {"font": {"size": 34, "color": PALETTE["text"]}, "suffix": ""},
            "gauge": {
                "axis": {
                    "range": [0, 100],
                    "tickwidth": 1,
                    "tickcolor": PALETTE["axis"],
                    "tickmode": "array",
                    "tickvals": [0, 25, 50, 75, 100],
                    "tickfont": {"size": 9, "color": PALETTE["muted"]},
                },
                "bar": {"color": colour, "thickness": 0.72},
                "bgcolor": "#F1F5F9",
                "borderwidth": 0,
                "steps": [
                    {"range": [0, 30], "color": "rgba(220,38,38,0.10)"},
                    {"range": [30, 50], "color": "rgba(227,160,8,0.10)"},
                    {"range": [50, 68], "color": "rgba(6,148,162,0.10)"},
                    {"range": [68, 84], "color": "rgba(14,159,110,0.10)"},
                    {"range": [84, 100], "color": "rgba(27,77,255,0.10)"},
                ],
                "threshold": {
                    "line": {"color": PALETTE["text"], "width": 2},
                    "thickness": 0.8,
                    "value": round(value, 1),
                },
            },
        }
    ]
    return _figure(
        data,
        base_layout(margin={"l": 38, "r": 38, "t": 16, "b": 10}, showlegend=False, height=230),
        "health-gauge",
    )


def dimension_radar(dimensions: Sequence[dict[str, Any]]) -> Figure:
    if not dimensions:
        return empty_state("Run an assessment to see the dimension profile")
    labels = [d["label"] for d in dimensions] + [dimensions[0]["label"]]
    own = [d["own"] for d in dimensions] + [dimensions[0]["own"]]
    data = [
        {
            "type": "scatterpolar",
            "r": own,
            "theta": labels,
            "fill": "toself",
            "name": "This business",
            "fillcolor": PALETTE["primary_soft"],
            "line": {"color": PALETTE["primary"], "width": 2.2},
            "hovertemplate": "%{theta}<br>%{r:.0f}/100<extra></extra>",
        }
    ]
    if any(d.get("peer_average") is not None for d in dimensions):
        peers = [d.get("peer_average") or 0 for d in dimensions]
        peers.append(peers[0])
        data.append(
            {
                "type": "scatterpolar",
                "r": peers,
                "theta": labels,
                "name": "Sector average",
                "line": {"color": PALETTE["accent"], "width": 1.8, "dash": "dot"},
                "hovertemplate": "%{theta}<br>Sector: %{r:.0f}/100<extra></extra>",
            }
        )
    layout = base_layout(
        polar={
            "radialaxis": {
                "visible": True,
                "range": [0, 100],
                "gridcolor": PALETTE["grid"],
                "tickfont": {"size": 9, "color": PALETTE["muted"]},
            },
            "angularaxis": {
                "gridcolor": PALETTE["grid"],
                "tickfont": {"size": 11, "color": PALETTE["text"]},
            },
            "bgcolor": "rgba(0,0,0,0)",
        },
        margin={"l": 60, "r": 60, "t": 40, "b": 40},
        xaxis={"visible": False},
        yaxis={"visible": False},
    )
    return _figure(data, layout, "radar")


def score_trend(trend: Sequence[dict[str, Any]]) -> Figure:
    if len(trend) < 2:
        return empty_state("The score trend appears after two or more assessments")
    # Categorical rather than date axis: assessments are irregular and several
    # can land on one day, which collapses a datetime axis into microseconds.
    seen: dict[str, int] = {}
    x = []
    for row in trend:
        label = row["date"]
        seen[label] = seen.get(label, 0) + 1
        x.append(label if seen[label] == 1 else f"{label} ({seen[label]})")
    data = [
        {
            "type": "scatter",
            "mode": "lines+markers",
            "x": x,
            "y": [row["health"] for row in trend],
            "name": "Health",
            "line": {"color": PALETTE["primary"], "width": 2.4, "shape": "spline"},
            "marker": {"size": 6},
        },
        {
            "type": "scatter",
            "mode": "lines+markers",
            "x": x,
            "y": [row["viability"] for row in trend],
            "name": "Viability",
            "line": {"color": PALETTE["secondary"], "width": 2.4, "shape": "spline"},
            "marker": {"size": 6},
        },
        {
            "type": "scatter",
            "mode": "lines",
            "x": x,
            "y": [row["risk"] for row in trend],
            "name": "Risk",
            "line": {"color": PALETTE["danger"], "width": 1.6, "dash": "dot"},
        },
    ]
    return _figure(
        data,
        base_layout(
            yaxis={"range": [0, 100], "title": {"text": "Score"}},
            xaxis={"type": "category", "tickangle": -30},
        ),
        "score-trend",
    )


def component_bars(components: Sequence[Any]) -> Figure:
    if not components:
        return empty_state("No scored indicators yet")
    # Plotly draws the last horizontal-bar entry at the top, so sorting
    # descending puts the weakest indicator where the eye lands first.
    ordered = sorted(components, key=lambda c: c.score, reverse=True)
    colours = [
        PALETTE["danger"] if c.score < 40
        else PALETTE["accent"] if c.score < 60
        else PALETTE["secondary"] if c.score < 80
        else PALETTE["primary"]
        for c in ordered
    ]
    data = [
        {
            "type": "bar",
            "orientation": "h",
            "x": [round(c.score, 1) for c in ordered],
            "y": [c.label for c in ordered],
            "marker": {"color": colours, "line": {"width": 0}},
            "customdata": [[c.dimension.replace("_", " ").title(), c.explanation] for c in ordered],
            "hovertemplate": "<b>%{y}</b><br>%{x:.0f}/100 · %{customdata[0]}<extra></extra>",
        }
    ]
    return _figure(
        data,
        base_layout(showlegend=False, xaxis={"range": [0, 100]}, margin={"l": 190}),
        "components",
    )


def peer_comparison(position: dict[str, Any], *, currency: str = "K") -> Figure:
    if not position.get("has_cohort"):
        return empty_state(position.get("note", "Peer data not available yet"))
    metrics = [
        ("revenue", "Revenue", currency),
        ("average_daily_revenue", "Daily revenue", currency),
        ("gross_margin", "Gross margin", ""),
    ]
    labels, own_values, median_values, best_values = [], [], [], []
    for key, label, _ in metrics:
        block = position.get(key)
        if not block:
            continue
        scale = 100 if key == "gross_margin" else 1
        labels.append(label)
        own_values.append(round(block["own"] * scale, 2))
        median_values.append(round(block["median"] * scale, 2))
        best_values.append(round(block["best"] * scale, 2))

    data = [
        {"type": "bar", "x": labels, "y": own_values, "name": "This business",
         "marker": {"color": PALETTE["primary"]}},
        {"type": "bar", "x": labels, "y": median_values, "name": "Sector median",
         "marker": {"color": PALETTE["slate"]}},
        {"type": "bar", "x": labels, "y": best_values, "name": "Sector best",
         "marker": {"color": PALETTE["secondary"], "opacity": 0.7}},
    ]
    return _figure(data, base_layout(barmode="group", bargap=0.3), "peer-comparison")


# ---------------------------------------------------------------------------
# Seasonality & anomalies
# ---------------------------------------------------------------------------


def seasonality_heatmap(daily: Sequence[dict[str, Any]]) -> Figure:
    if len(daily) < 28:
        return empty_state("A month of data is needed for the seasonality heatmap")
    import pandas as pd

    frame = pd.DataFrame(daily)
    frame["date"] = pd.to_datetime(frame["date"])
    frame["month"] = frame["date"].dt.strftime("%b %Y")
    frame["dow"] = frame["date"].dt.dayofweek
    pivot = frame.pivot_table(index="dow", columns="month", values="revenue", aggfunc="mean")
    day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    data = [
        {
            "type": "heatmap",
            "z": pivot.to_numpy().tolist(),
            "x": list(pivot.columns),
            "y": [day_names[i] for i in pivot.index],
            "colorscale": SEQUENTIAL,
            "hovertemplate": "%{x} · %{y}<br>Average: K%{z:,.0f}<extra></extra>",
            "colorbar": {"thickness": 10, "len": 0.85, "tickfont": {"size": 10}},
        }
    ]
    return _figure(data, base_layout(showlegend=False, hovermode="closest"), "seasonality")


def weekday_profile(profile: Sequence[dict[str, Any]], *, currency: str = "K") -> Figure:
    if not profile:
        return empty_state("No weekday pattern detected yet")
    order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    lookup = {row["day"]: row for row in profile}
    ordered = [lookup[d] for d in order if d in lookup]
    values = [row["average_revenue"] for row in ordered]
    peak = max(values) if values else 0
    data = [
        {
            "type": "bar",
            "x": [row["day"][:3] for row in ordered],
            "y": values,
            "marker": {
                "color": [PALETTE["primary"] if v == peak else PALETTE["primary_soft"] for v in values],
                "line": {"color": PALETTE["primary"], "width": 1},
            },
            "hovertemplate": f"%{{x}}<br>Average: {currency}%{{y:,.0f}}<extra></extra>",
        }
    ]
    return _figure(
        data, base_layout(showlegend=False, yaxis={"tickprefix": currency}), "weekday"
    )


def seasonal_factor_impact(factors: Sequence[dict[str, Any]]) -> Figure:
    if not factors:
        return empty_state("No seasonal events in this window")
    ordered = sorted(factors, key=lambda f: f["uplift_pct"])
    colours = [
        PALETTE["secondary"] if f["uplift_pct"] >= 0 else PALETTE["danger"] for f in ordered
    ]
    data = [
        {
            "type": "bar",
            "orientation": "h",
            "x": [f["uplift_pct"] for f in ordered],
            "y": [f["name"] for f in ordered],
            "marker": {"color": colours, "line": {"width": 0}},
            "customdata": [[f["start"], f["end"], f["region"], f["confidence"]] for f in ordered],
            "hovertemplate": (
                "<b>%{y}</b><br>Impact: %{x:+.0f}%<br>%{customdata[0]} → %{customdata[1]}"
                "<br>Region: %{customdata[2]}<br>Confidence: %{customdata[3]:.0%}<extra></extra>"
            ),
        }
    ]
    return _figure(
        data,
        base_layout(
            showlegend=False,
            xaxis={"title": {"text": "Expected demand impact (%)"}, "zeroline": True},
            margin={"l": 170},
        ),
        "seasonal-factors",
    )


def anomaly_scatter(daily: Sequence[dict[str, Any]], anomalies: Sequence[Any], *, currency: str = "K") -> Figure:
    if not daily:
        return empty_state("No trading data to analyse")
    anomaly_dates = {a.observed_on.isoformat(): a for a in anomalies}
    data = [
        {
            "type": "scatter",
            "mode": "lines",
            "x": [row["date"] for row in daily],
            "y": [row["revenue"] for row in daily],
            "name": "Daily revenue",
            "line": {"color": PALETTE["slate"], "width": 1.3},
            "hovertemplate": f"%{{x|%d %b %Y}}<br>{currency}%{{y:,.0f}}<extra></extra>",
        }
    ]
    spikes = [(d, a) for d, a in anomaly_dates.items() if a.direction == "up"]
    drops = [(d, a) for d, a in anomaly_dates.items() if a.direction == "down"]
    for name, subset, colour, symbol in (
        ("Unusual high", spikes, PALETTE["secondary"], "triangle-up"),
        ("Unusual low", drops, PALETTE["danger"], "triangle-down"),
    ):
        if not subset:
            continue
        data.append(
            {
                "type": "scatter",
                "mode": "markers",
                "x": [d for d, _ in subset],
                "y": [a.observed_value for _, a in subset],
                "name": name,
                "marker": {"color": colour, "size": 11, "symbol": symbol,
                           "line": {"color": "#FFFFFF", "width": 1.5}},
                "customdata": [[a.expected_value, a.deviation_pct] for _, a in subset],
                "hovertemplate": (
                    f"%{{x|%d %b %Y}}<br>Actual: {currency}%{{y:,.0f}}"
                    f"<br>Expected: {currency}%{{customdata[0]:,.0f}}"
                    "<br>Deviation: %{customdata[1]:+.0f}%<extra></extra>"
                ),
            }
        )
    return _figure(
        data, base_layout(yaxis={"tickprefix": currency}, xaxis={"type": "date"}), "anomalies"
    )


# ---------------------------------------------------------------------------
# Scenario & admin
# ---------------------------------------------------------------------------


def scenario_comparison(series: dict[str, Any], *, currency: str = "K", key: str = "revenue") -> Figure:
    if not series or not series.get("dates"):
        return empty_state("Adjust the levers to see a projection")
    baseline_key = "baseline" if key == "revenue" else f"baseline_{key}"
    scenario_key = "scenario" if key == "revenue" else f"scenario_{key}"
    data = [
        {
            "type": "scatter",
            "mode": "lines",
            "x": series["dates"],
            "y": series[baseline_key],
            "name": "Baseline",
            "line": {"color": PALETTE["slate"], "width": 2, "dash": "dot"},
            "hovertemplate": f"%{{x|%d %b}}<br>Baseline: {currency}%{{y:,.0f}}<extra></extra>",
        },
        {
            "type": "scatter",
            "mode": "lines",
            "x": series["dates"],
            "y": series[scenario_key],
            "name": "Scenario",
            "line": {"color": PALETTE["primary"], "width": 2.8},
            "fill": "tonexty",
            "fillcolor": PALETTE["primary_soft"],
            "hovertemplate": f"%{{x|%d %b}}<br>Scenario: {currency}%{{y:,.0f}}<extra></extra>",
        },
    ]
    return _figure(
        data, base_layout(yaxis={"tickprefix": currency}, xaxis={"type": "date"}), "scenario"
    )


def feature_importance(features: Sequence[dict[str, Any]]) -> Figure:
    if not features:
        return empty_state("Train a model to see which signals drive predictions")
    ordered = sorted(features, key=lambda f: f["importance"])[-12:]
    data = [
        {
            "type": "bar",
            "orientation": "h",
            "x": [round(f["importance"] * 100, 2) for f in ordered],
            "y": [f.get("label", f["feature"]) for f in ordered],
            "marker": {"color": PALETTE["violet"], "line": {"width": 0}},
            "hovertemplate": "<b>%{y}</b><br>Contribution: %{x:.1f}%<extra></extra>",
        }
    ]
    return _figure(
        data,
        base_layout(
            showlegend=False,
            xaxis={"title": {"text": "Relative importance (%)"}},
            margin={"l": 200},
        ),
        "feature-importance",
    )


def platform_growth(signups: Sequence[dict[str, Any]]) -> Figure:
    if not signups:
        return empty_state("No sign-up history yet")
    data = [
        {
            "type": "bar",
            "x": [row["period"] for row in signups],
            "y": [row["count"] for row in signups],
            "name": "New accounts",
            "marker": {"color": PALETTE["primary"], "line": {"width": 0}},
            "hovertemplate": "%{x|%b %Y}<br>%{y} new account(s)<extra></extra>",
        }
    ]
    return _figure(data, base_layout(showlegend=False, xaxis={"type": "date"}), "platform-growth")


def distribution_bar(rows: Sequence[dict[str, Any]], label_key: str, value_key: str) -> Figure:
    if not rows:
        return empty_state("No data yet")
    data = [
        {
            "type": "bar",
            "x": [str(r[label_key]).replace("_", " ").title() for r in rows],
            "y": [r[value_key] for r in rows],
            "marker": {"color": CATEGORICAL[: len(rows)], "line": {"width": 0}},
            "hovertemplate": "<b>%{x}</b><br>%{y}<extra></extra>",
        }
    ]
    return _figure(data, base_layout(showlegend=False), "distribution")


def _rolling_mean(values: Sequence[float], window: int) -> list[float | None]:
    result: list[float | None] = []
    running: list[float] = []
    for value in values:
        running.append(float(value))
        if len(running) > window:
            running.pop(0)
        result.append(round(sum(running) / len(running), 2) if len(running) >= min(window, 3) else None)
    return result
