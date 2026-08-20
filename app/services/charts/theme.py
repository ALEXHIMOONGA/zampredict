"""Shared Plotly theme.

Every figure in the platform is produced through these helpers so that colour,
typography, grid weight and hover behaviour are identical across the product.
"""

from __future__ import annotations

from typing import Any

# Enterprise palette — deep blue primary, emerald secondary, amber accent.
PALETTE = {
    "primary": "#1B4DFF",
    "primary_soft": "rgba(27, 77, 255, 0.12)",
    "primary_dark": "#0B2FB0",
    "secondary": "#0E9F6E",
    "secondary_soft": "rgba(14, 159, 110, 0.14)",
    "accent": "#E3A008",
    "accent_soft": "rgba(227, 160, 8, 0.16)",
    "danger": "#DC2626",
    "danger_soft": "rgba(220, 38, 38, 0.14)",
    "info": "#0694A2",
    "violet": "#7E3AF2",
    "pink": "#D61F69",
    "slate": "#64748B",
    "grid": "#E8EBF0",
    "axis": "#94A3B8",
    "text": "#1E293B",
    "muted": "#64748B",
    "surface": "#FFFFFF",
}

CATEGORICAL = [
    "#1B4DFF", "#0E9F6E", "#E3A008", "#7E3AF2", "#0694A2",
    "#D61F69", "#5850EC", "#057A55", "#C27803", "#E02424",
    "#2563EB", "#0F766E",
]

SEQUENTIAL = [
    [0.0, "#EEF2FF"], [0.25, "#C7D2FE"], [0.5, "#818CF8"],
    [0.75, "#4F46E5"], [1.0, "#1B4DFF"],
]

DIVERGING = [
    [0.0, "#DC2626"], [0.25, "#F87171"], [0.5, "#F8FAFC"],
    [0.75, "#34D399"], [1.0, "#0E9F6E"],
]

FONT_FAMILY = "Inter, 'Segoe UI', system-ui, -apple-system, sans-serif"


def base_layout(**overrides: Any) -> dict[str, Any]:
    layout: dict[str, Any] = {
        "font": {"family": FONT_FAMILY, "size": 12, "color": PALETTE["text"]},
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "margin": {"l": 56, "r": 20, "t": 16, "b": 44},
        "hoverlabel": {
            "bgcolor": "#0F172A",
            "bordercolor": "#0F172A",
            "font": {"family": FONT_FAMILY, "size": 12, "color": "#F8FAFC"},
        },
        "hovermode": "x unified",
        "showlegend": True,
        "legend": {
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.02,
            "xanchor": "left",
            "x": 0,
            "font": {"size": 11, "color": PALETTE["muted"]},
            "bgcolor": "rgba(0,0,0,0)",
        },
        "xaxis": _axis(),
        "yaxis": _axis(zeroline=True),
        "colorway": CATEGORICAL,
        "transition": {"duration": 350, "easing": "cubic-in-out"},
    }
    _deep_update(layout, overrides)
    return layout


def _axis(*, zeroline: bool = False, **overrides: Any) -> dict[str, Any]:
    axis = {
        "gridcolor": PALETTE["grid"],
        "gridwidth": 1,
        "linecolor": PALETTE["grid"],
        "tickfont": {"size": 11, "color": PALETTE["muted"]},
        "title": {"font": {"size": 11, "color": PALETTE["muted"]}},
        "zeroline": zeroline,
        "zerolinecolor": PALETTE["grid"],
        "zerolinewidth": 1,
        "showspikes": False,
        "automargin": True,
    }
    axis.update(overrides)
    return axis


def config(*, filename: str = "zampredict-chart", static: bool = False) -> dict[str, Any]:
    return {
        "displaylogo": False,
        "responsive": True,
        "staticPlot": static,
        "modeBarButtonsToRemove": [
            "lasso2d", "select2d", "autoScale2d", "hoverClosestCartesian",
            "hoverCompareCartesian", "toggleSpikelines",
        ],
        "toImageButtonOptions": {
            "format": "png",
            "filename": filename,
            "scale": 2,
        },
    }


def _deep_update(target: dict[str, Any], source: dict[str, Any]) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_update(target[key], value)
        else:
            target[key] = value
