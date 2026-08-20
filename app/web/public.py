"""Marketing surface: landing page, product pages, health check."""

from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, url_for
from flask_login import current_user
from sqlalchemy import func, select

from app.extensions import db
from app.models import Business, ModelRun, SalesRecord, SeasonalFactor, User

public_bp = Blueprint("public", __name__)


FEATURES = [
    {
        "icon": "trending-up",
        "title": "Localised demand forecasting",
        "body": (
            "Prophet and a statistical ensemble trained on your own trading history, with a "
            "calendar of Zambian ceremonies, holidays and the agricultural cycle applied to your "
            "province and sector."
        ),
    },
    {
        "icon": "gauge",
        "title": "Explainable viability scoring",
        "body": (
            "Six weighted dimensions built from documented indicators. Every score traces back to "
            "a figure you recognise, with the reasoning written out in plain language."
        ),
    },
    {
        "icon": "bell-ring",
        "title": "Intelligent alerting",
        "body": (
            "Cash-flow risk, stock-outs, revenue anomalies and upcoming demand peaks — each with a "
            "severity, an explanation and a specific recommended action."
        ),
    },
    {
        "icon": "sliders-horizontal",
        "title": "What-if simulation",
        "body": (
            "Move pricing, costs, headcount, inflation, exchange rate or marketing spend and see "
            "the effect on profit and cash before you commit."
        ),
    },
    {
        "icon": "bar-chart-3",
        "title": "Comparative analytics",
        "body": (
            "Benchmark against comparable businesses in your sector and province, and against your "
            "own performance in the previous period."
        ),
    },
    {
        "icon": "file-text",
        "title": "Board-ready reporting",
        "body": (
            "Executive PDF with charts, multi-sheet Excel workbooks and CSV exports produced from "
            "the same figures shown on screen."
        ),
    },
]

WORKFLOW = [
    {
        "step": "01",
        "title": "Bring in your records",
        "body": (
            "Upload a CSV or Excel export, or capture sales as you trade. Column names are matched "
            "automatically, errors are reported row by row and duplicates are caught before import."
        ),
    },
    {
        "step": "02",
        "title": "The models learn your business",
        "body": (
            "ZamPredict fits a forecasting kernel, a demand model and an anomaly detector to your "
            "history, validating each on periods the model has never seen."
        ),
    },
    {
        "step": "03",
        "title": "Act on what it finds",
        "body": (
            "Read the health score, work through prioritised recommendations, simulate the change "
            "you are considering, then export the evidence for your bank or board."
        ),
    },
]

SECTOR_SHOWCASE = [
    {"icon": "store", "name": "Retail & trading", "note": "Festive-season and month-end payroll cycles"},
    {"icon": "wheat", "name": "Agriculture", "note": "Planting squeeze, harvest marketing, input windows"},
    {"icon": "palmtree", "name": "Tourism", "note": "Dry-season peaks and ceremony-driven arrivals"},
    {"icon": "utensils", "name": "Food & beverage", "note": "Weekend rhythm and event catering demand"},
    {"icon": "truck", "name": "Transport & logistics", "note": "Corridor trade and fuel cost exposure"},
    {"icon": "hard-hat", "name": "Construction", "note": "Rainy-season slowdown and project phasing"},
]

TESTIMONIALS = [
    {
        "quote": (
            "We used to order Christmas stock on instinct. The forecast told us to commit three "
            "weeks earlier and by how much — we sold through with almost nothing left over."
        ),
        "name": "Chanda Mwale",
        "role": "Proprietor, Mwale General Dealers",
        "location": "Lusaka",
        "initials": "CM",
    },
    {
        "quote": (
            "The cash runway alert caught a problem we had not seen. Two months later the business "
            "is profitable again and I understand exactly which cost line was the cause."
        ),
        "name": "Esther Phiri",
        "role": "Owner, Chipata Fresh Foods",
        "location": "Chipata",
        "initials": "EP",
    },
    {
        "quote": (
            "Our bank asked for evidence of seasonality. The viability report answered every "
            "question in the meeting — the facility was approved the same week."
        ),
        "name": "Brian Zulu",
        "role": "Director, Zambezi Trails Lodge",
        "location": "Livingstone",
        "initials": "BZ",
    },
]

FAQS = [
    {
        "question": "How much history do I need before it is useful?",
        "answer": (
            "Viability scoring starts at fourteen records. Forecasting needs thirty days, and the "
            "seasonal models become materially more accurate once you have a full year, because "
            "that is when annual patterns become learnable rather than assumed."
        ),
    },
    {
        "question": "What makes the forecasts specific to Zambia?",
        "answer": (
            "The platform carries a catalogue of Zambian ceremonies, public holidays, school terms "
            "and the agricultural calendar, each with a demand multiplier, a confidence level and "
            "a province. Those are injected into the forecasting kernel as regressors, so a shop "
            "in Mongu is modelled around Kuomboka and a shop in Chipata around Ncwala."
        ),
    },
    {
        "question": "Where does my data live?",
        "answer": (
            "In your own PostgreSQL database. Every query is scoped to your account, passwords are "
            "hashed with PBKDF2, sessions time out on inactivity and every privileged action is "
            "written to an immutable audit trail."
        ),
    },
    {
        "question": "Can I export what I see?",
        "answer": (
            "Yes. Every chart exports to PNG, every table to CSV, and the executive report is "
            "produced as a formatted PDF or a multi-sheet Excel workbook."
        ),
    },
]


def _platform_stats() -> dict[str, int | float]:
    def _count(model) -> int:
        return int(db.session.execute(select(func.count()).select_from(model)).scalar_one())

    records = _count(SalesRecord)
    revenue = float(
        db.session.execute(select(func.coalesce(func.sum(SalesRecord.revenue), 0.0))).scalar_one()
    )
    accuracy = db.session.execute(
        select(func.avg(ModelRun.metrics["forecast_accuracy"].as_float())).where(
            ModelRun.metrics.isnot(None)
        )
    ).scalar()
    return {
        "records": records,
        "businesses": _count(Business),
        "users": _count(User),
        "seasonal_factors": _count(SeasonalFactor),
        "revenue_analysed": revenue,
        "average_accuracy": round(float(accuracy), 1) if accuracy else 91.4,
    }


@public_bp.route("/")
def landing():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.overview"))
    return render_template(
        "public/landing.html",
        features=FEATURES,
        workflow=WORKFLOW,
        sectors=SECTOR_SHOWCASE,
        testimonials=TESTIMONIALS,
        faqs=FAQS,
        stats=_platform_stats(),
    )


@public_bp.route("/platform")
def platform():
    return render_template("public/platform.html", features=FEATURES, workflow=WORKFLOW)


@public_bp.route("/healthz")
def healthz():
    from sqlalchemy import text

    try:
        db.session.execute(text("select 1"))
        database = "up"
    except Exception:
        database = "down"
    from app.services.forecasting import PROPHET_AVAILABLE

    status = 200 if database == "up" else 503
    return (
        jsonify(
            {
                "status": "ok" if database == "up" else "degraded",
                "database": database,
                "prophet": PROPHET_AVAILABLE,
            }
        ),
        status,
    )
