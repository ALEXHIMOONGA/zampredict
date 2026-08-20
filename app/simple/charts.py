"""Deliberately plain Plotly figures for the simple interface.

The advanced UI's figures (``app/services/charts/builder.py``) are dense on
purpose — rolling means, confidence bands, legends, dual axes. On a 360px
screen in the hands of someone who has never read a chart, that density is
noise. These figures answer one question each, with one series, no legend and
the largest type Plotly will accept.

Only the *presentation* is new. The numbers come from the same repositories
and the same forecast rows the advanced UI reads.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

from app.services.charts.theme import FONT_FAMILY, PALETTE

Figure = dict[str, Any]

# One tap on a bar should not open a modebar, a lasso tool and a spike-line
# toggle. Everything that is not the chart itself is switched off.
SIMPLE_CONFIG: dict[str, Any] = {
    "displayModeBar": False,
    "displaylogo": False,
    "responsive": True,
    "scrollZoom": False,
    "doubleClick": False,
}

_AXIS_FONT = {"family": FONT_FAMILY, "size": 15, "color": "#475467"}


def _layout(**overrides: Any) -> dict[str, Any]:
    layout: dict[str, Any] = {
        "font": {"family": FONT_FAMILY, "size": 15, "color": "#344054"},
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "margin": {"l": 12, "r": 12, "t": 12, "b": 44},
        "showlegend": False,
        "dragmode": False,
        "hovermode": "closest",
        "hoverlabel": {
            "bgcolor": "#101828",
            "bordercolor": "#101828",
            "font": {"family": FONT_FAMILY, "size": 15, "color": "#FFFFFF"},
        },
        "bargap": 0.35,
        "xaxis": {
            "showgrid": False,
            "zeroline": False,
            "showline": False,
            "tickfont": _AXIS_FONT,
            "fixedrange": True,
            "ticks": "",
        },
        # The y axis is hidden entirely: the bar heights carry the comparison
        # and the numbers people need are written out in sentences above the
        # chart. An axis of unlabelled thousands adds nothing here.
        "yaxis": {
            "visible": False,
            "showgrid": False,
            "zeroline": False,
            "fixedrange": True,
        },
    }
    layout.update(overrides)
    return layout


def _figure(data: list[dict[str, Any]], layout: dict[str, Any]) -> Figure:
    return {"data": data, "layout": layout, "config": dict(SIMPLE_CONFIG)}


def no_data(message: str) -> Figure:
    """A chart with nothing to draw still has to say something kind."""
    return _figure(
        [],
        _layout(
            xaxis={"visible": False, "fixedrange": True},
            yaxis={"visible": False, "fixedrange": True},
            margin={"l": 12, "r": 12, "t": 12, "b": 12},
            annotations=[
                {
                    "text": message,
                    "showarrow": False,
                    "xref": "paper",
                    "yref": "paper",
                    "x": 0.5,
                    "y": 0.5,
                    "font": {"family": FONT_FAMILY, "size": 16, "color": "#667085"},
                }
            ],
        ),
    )


def daily_sales(rows: Sequence[dict[str, Any]]) -> Figure:
    """One bar per day. Nothing else.

    Bars rather than a line: a line implies a continuous quantity, while a
    day's takings is a thing that happened once, and bars read as "how much
    on that day" without any explanation.
    """
    if not rows:
        return no_data("Your sales will appear here")

    labels = [_day_label(row["date"]) for row in rows]
    values = [float(row.get("revenue") or 0) for row in rows]

    return _figure(
        [
            {
                "type": "bar",
                "x": labels,
                "y": values,
                "marker": {"color": PALETTE["primary"], "line": {"width": 0}},
                "hovertemplate": "%{x}<br><b>K%{y:,.0f}</b><extra></extra>",
            }
        ],
        _layout(
            xaxis={
                "showgrid": False,
                "zeroline": False,
                "showline": False,
                "tickfont": _AXIS_FONT,
                "fixedrange": True,
                "ticks": "",
                # A fortnight of daily labels will not fit at 360px, so only
                # every other day is labelled.
                "tickmode": "array",
                "tickvals": labels[::2] if len(labels) > 8 else labels,
            }
        ),
    )


def expected_sales(points: Sequence[Any]) -> Figure:
    """The days ahead, as one soft line inside one soft band.

    The band is drawn but never labelled "90% prediction interval": it is
    explained in words next to the chart as "give or take".
    """
    future = [p for p in points if not p.is_history]
    if not future:
        return no_data("Your prediction will appear here")

    labels = [_day_label(p.period_date) for p in future]
    predicted = [float(p.predicted or 0) for p in future]
    upper = [float(p.upper_bound if p.upper_bound is not None else p.predicted or 0) for p in future]
    lower = [float(p.lower_bound if p.lower_bound is not None else p.predicted or 0) for p in future]

    band = {
        "type": "scatter",
        "x": labels + labels[::-1],
        "y": upper + lower[::-1],
        "fill": "toself",
        "fillcolor": PALETTE["primary_soft"],
        "line": {"color": "rgba(0,0,0,0)"},
        "hoverinfo": "skip",
        "showlegend": False,
    }
    line = {
        "type": "scatter",
        "mode": "lines",
        "x": labels,
        "y": predicted,
        "line": {"color": PALETTE["primary"], "width": 4, "shape": "spline"},
        "hovertemplate": "%{x}<br>about <b>K%{y:,.0f}</b><extra></extra>",
    }

    step = max(1, len(labels) // 5)
    return _figure(
        [band, line],
        _layout(
            xaxis={
                "showgrid": False,
                "zeroline": False,
                "showline": False,
                "tickfont": _AXIS_FONT,
                "fixedrange": True,
                "ticks": "",
                "tickmode": "array",
                "tickvals": labels[::step],
            }
        ),
    )


def _day_label(value: Any) -> str:
    """``Mon 3`` — enough to find yourself on the axis, short enough to fit."""
    if isinstance(value, date):
        return f"{value:%a} {value.day}"
    return str(value)
