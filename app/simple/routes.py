"""ZamPredict Simple — the whole interface, one screen per question.

This blueprint is a second face on the existing system. It creates no tables,
computes no business figures of its own and duplicates no service logic: it
calls the same :class:`DataImporter`, the same :class:`AnalyticsPipeline`, the
same repositories and the same entitlements as the advanced UI, and differs
only in what it chooses to show and how it says it.

Two conventions run through every view:

* **One primary action.** Each render passes exactly one obvious next thing to
  do. Where there is genuinely nothing to do, the screen says so in words
  rather than showing a disabled button.
* **Never a raw status.** Job states, severities, score bands and plan keys
  are translated in :mod:`app.simple.language` before they reach a template.
"""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    flash,
    g,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Dataset, SalesRecord
from app.repositories import ReferenceRepository, SalesRepository
from app.security import scoped_or_404
from app.services.analytics import AnalyticsPipeline
from app.services.audit_service import AuditService
from app.services.billing import current_entitlements
from app.services.business_service import BusinessService
from app.services.ingestion import DataImporter
from app.services.ingestion.schema import SCHEMAS
from app.simple import charts, language, summary
from app.utils.dates import today
from app.utils.errors import ZamPredictError
from app.utils.pagination import PageRequest

simple_bp = Blueprint("simple", __name__)

# Screens that must stay reachable before there is a business to look at.
NO_BUSINESS_ENDPOINTS = {
    "simple.start",
    "simple.setup_business",
    "simple.help_page",
}

# The three columns a first-time user is asked for. The full sales schema has
# nine; showing all nine is what makes people give up on the upload screen.
EXAMPLE_COLUMNS = ("transaction_date", "category", "revenue")

SALES_PER_PAGE = 20


@simple_bp.before_request
@login_required
def _require_business():
    """Nobody reaches a screen that cannot answer its own question.

    Without a business there is no data, no forecast and no score, so every
    screen except the guided setup would be an apology. Send them to the one
    screen that can actually move them forward.
    """
    if g.get("active_business") is None and request.endpoint not in NO_BUSINESS_ENDPOINTS:
        return redirect(url_for("simple.start"))
    return None


@simple_bp.app_context_processor
def _simple_context():
    """Values every simple template needs, on every request.

    Registered app-wide rather than per-blueprint because the layout is also
    rendered for error pages, where the request may not be routed here.
    """
    return {"simple_language": language}


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------


@simple_bp.route("/")
def home():
    """The one screen that matters: how are things, and what do I do now?"""
    business = g.active_business
    entitlements = current_entitlements()

    steps = summary.setup_steps(business)
    done = summary.steps_done(steps)
    records = summary.record_count(business)

    # A brand-new business is not shown an empty chart and a headline of K0.
    # It is shown the same guided path as the Get started screen, because at
    # that moment the honest answer to "how is my business doing" is "add a
    # day's sales and I will tell you".
    if records == 0:
        return render_template(
            "simple/home.html",
            first_run=True,
            steps=steps,
            steps_done=done,
            progress=language.progress_sentence(done, len(steps)),
            job=AnalyticsPipeline.active_job(business.id),
        )

    week = summary.week_view(business)
    days = summary.recent_days(business)
    outlook = summary.outlook(business, entitlements, days=summary.WEEK)

    return render_template(
        "simple/home.html",
        first_run=False,
        week=week,
        chart=charts.daily_sales(days),
        outlook=outlook,
        advice=summary.advice(business, entitlements),
        alerts_hidden=max(
            0, summary.open_alert_total(business) - len(summary.advice(business, entitlements))
        ),
        days_recorded=summary.days_recorded(business),
        steps=steps,
        steps_done=done,
        progress=language.progress_sentence(done, len(steps)),
        job=AnalyticsPipeline.active_job(business.id),
    )


# ---------------------------------------------------------------------------
# Getting started
# ---------------------------------------------------------------------------


@simple_bp.route("/start")
def start():
    """The guided path, with progress counted from the database."""
    business = g.get("active_business")
    steps = summary.setup_steps(business)
    done = summary.steps_done(steps)
    return render_template(
        "simple/start.html",
        steps=steps,
        steps_done=done,
        progress=language.progress_sentence(done, len(steps)),
        has_business=business is not None,
    )


@simple_bp.route("/start/business", methods=["GET", "POST"])
def setup_business():
    """Step one: three questions, then there is something to work with."""
    from app.forms import SimpleBusinessForm

    entitlements = current_entitlements()
    existing = list(current_user.businesses)

    # The free plan covers one business. Say so here rather than letting the
    # save fail after the form has been filled in.
    if entitlements.business_quota_reached(len(existing)):
        return render_template(
            "simple/setup_business.html",
            form=None,
            quota_reached=True,
            upgrade_url=url_for(
                "billing.upgrade", feature="unlimited_businesses", next=request.path
            ),
        )

    reference = ReferenceRepository()
    form = SimpleBusinessForm()
    form.sector_id.choices = reference.sector_choices()
    form.region_id.choices = [(r.id, r.province) for r in reference.regions()]

    if form.validate_on_submit():
        try:
            business = BusinessService().create(
                current_user,
                name=form.name.data,
                sector_id=form.sector_id.data,
                region_id=form.region_id.data,
            )
            db.session.commit()
            BusinessService.set_active(current_user, business.id)
            flash(f"{business.display_name} is set up.", "success")
            return redirect(url_for("simple.add_sales"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    return render_template(
        "simple/setup_business.html", form=form, quota_reached=False, upgrade_url=None
    )


# ---------------------------------------------------------------------------
# Adding sales
# ---------------------------------------------------------------------------


@simple_bp.route("/add", methods=["GET", "POST"])
def add_sales():
    """A day's takings in three questions, one of them pre-answered."""
    from app.forms import SimpleSalesForm

    business = g.active_business
    form = SimpleSalesForm()

    if form.validate_on_submit():
        try:
            DataImporter().ingest_manual(
                business,
                [
                    {
                        "transaction_date": form.sold_on.data,
                        # A blank answer is fine — most people selling one kind
                        # of thing have no use for product lines at all.
                        "category": (form.what_sold.data or "").strip() or "Daily sales",
                        "revenue": float(form.amount.data or 0),
                    }
                ],
                schema="sales",
                actor=current_user,
            )
            _reanalyse_after_entry()
            return redirect(url_for("simple.add_sales", saved=1))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    saved = request.args.get("saved") == "1"
    return render_template(
        "simple/add.html",
        form=form,
        saved=saved,
        confirmation=(
            language.records_saved_sentence(summary.days_recorded(business)) if saved else None
        ),
        job=AnalyticsPipeline.active_job(business.id),
        today_label=language.friendly_date(today()),
    )


# ---------------------------------------------------------------------------
# Uploading a file
# ---------------------------------------------------------------------------


@simple_bp.route("/upload", methods=["GET", "POST"])
def upload():
    """A guided file upload, explained before anything is asked for."""
    from app.forms import SimpleUploadForm

    business = g.active_business
    entitlements = current_entitlements()
    form = SimpleUploadForm()

    if form.validate_on_submit():
        storage = form.file.data
        extension = Path(storage.filename or "").suffix.lower().lstrip(".")
        # Excel import is a Pro capability. Refuse it here, in words, instead
        # of letting the importer raise a technical error about extensions.
        if extension in {"xlsx", "xls"} and not entitlements.can("excel_import"):
            flash(
                "Excel files are part of the paid plan. You can save your file as "
                "a CSV and upload that instead — it is free.",
                "warning",
            )
            return redirect(
                url_for("billing.upgrade", feature="excel_import", next=request.path)
            )
        try:
            result = DataImporter().ingest_upload(
                business,
                storage,
                schema="sales",
                uploaded_by=current_user,
                commit_immediately=True,
            )
            # Imported rows are inert until the pipeline has looked at them,
            # so the run is queued here rather than waiting for the user to
            # find a button they have no reason to look for.
            _start_analysis(dataset_id=result.dataset.id)
            return redirect(url_for("simple.upload_result", dataset_id=result.dataset.id))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    return render_template(
        "simple/upload.html",
        form=form,
        columns=[
            spec for spec in SCHEMAS["sales"] if spec.key in EXAMPLE_COLUMNS
        ],
        can_use_excel=entitlements.can("excel_import"),
    )


@simple_bp.route("/upload/<int:dataset_id>")
def upload_result(dataset_id: int):
    """What the file turned into, in one paragraph."""
    dataset = scoped_or_404(Dataset, dataset_id)
    return render_template(
        "simple/upload_result.html",
        dataset=dataset,
        job=AnalyticsPipeline.active_job(g.active_business.id),
    )


@simple_bp.route("/upload/example.csv")
def example_file():
    """A three-column example built from the real import schema.

    Generated rather than shipped as a static file so it can never drift from
    the column names the importer actually recognises.
    """
    specs = [spec for spec in SCHEMAS["sales"] if spec.key in EXAMPLE_COLUMNS]
    headers = [spec.label for spec in specs]

    buffer = io.StringIO()
    buffer.write(",".join(headers) + "\n")
    # Dated relative to today so the file is obviously an example the user is
    # meant to replace, not data about their business.
    for offset in (3, 2, 1):
        day = today() - timedelta(days=offset)
        buffer.write(f"{day.isoformat()},Vegetables,{1200 + offset * 150}\n")

    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=example-sales.csv"},
    )


# ---------------------------------------------------------------------------
# My sales
# ---------------------------------------------------------------------------


@simple_bp.route("/sales")
def sales():
    """A readable list of what has been recorded, newest first."""
    business = g.active_business
    repository = SalesRepository()
    page_request = PageRequest.from_request(
        default_sort="transaction_date",
        allowed_sorts=("transaction_date",),
        default_per_page=SALES_PER_PAGE,
        max_per_page=SALES_PER_PAGE,
    )
    page = repository.paginate(
        repository.search_select(business.id, sort="transaction_date", direction="desc"),
        page_request,
    )
    return render_template(
        "simple/sales.html",
        page=page,
        totals=repository.totals(business.id),
        days_recorded=summary.days_recorded(business),
    )


@simple_bp.route("/sales/<int:record_id>/delete", methods=["POST"])
def delete_sale(record_id: int):
    """Remove one mistake. Tenant-checked before anything is touched."""
    record = scoped_or_404(SalesRecord, record_id)
    day = record.transaction_date
    db.session.delete(record)
    AuditService.record(
        "delete",
        actor=current_user,
        entity_type="SalesRecord",
        entity_id=record_id,
        description=f"Deleted a sales record dated {day} from the simple interface",
    )
    db.session.commit()
    flash(f"Removed the sales for {language.friendly_date(day)}.", "info")
    return redirect(url_for("simple.sales"))


# ---------------------------------------------------------------------------
# What's coming
# ---------------------------------------------------------------------------


@simple_bp.route("/forecast")
def forecast():
    """The prediction, in a sentence, with one soft line under it."""
    business = g.active_business
    entitlements = current_entitlements()
    view = summary.outlook(business, entitlements)

    return render_template(
        "simple/forecast.html",
        outlook=view,
        chart=charts.expected_sales(view.points) if view.available else None,
        days_recorded=summary.days_recorded(business),
        job=AnalyticsPipeline.active_job(business.id),
        upgrade_url=url_for(
            "billing.upgrade", feature="extended_forecast", next=request.path
        ),
        seasons=_upcoming_seasons(business, entitlements, view.days or 30),
    )


# ---------------------------------------------------------------------------
# How am I doing
# ---------------------------------------------------------------------------


@simple_bp.route("/health")
def health():
    """The health score as sentences — or an honest account of what it is.

    Deliberately *not* decorated with ``require_feature``: bouncing a free
    user straight to a payment page teaches them nothing. They get the same
    screen, explaining what the score measures and what it would tell them,
    with one link they can ignore.
    """
    business = g.active_business
    entitlements = current_entitlements()
    allowed = entitlements.can("viability_scoring")

    return render_template(
        "simple/health.html",
        allowed=allowed,
        health=summary.health(business) if allowed else None,
        days_recorded=summary.days_recorded(business),
        job=AnalyticsPipeline.active_job(business.id),
        upgrade_url=url_for(
            "billing.upgrade", feature="viability_scoring", next=request.path
        ),
    )


# ---------------------------------------------------------------------------
# Help
# ---------------------------------------------------------------------------


@simple_bp.route("/help")
def help_page():
    """Short, plain answers to the questions people actually ask."""
    return render_template(
        "simple/help.html",
        columns=[spec for spec in SCHEMAS["sales"] if spec.key in EXAMPLE_COLUMNS],
    )


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _start_analysis(*, dataset_id: int | None = None, trigger: str = "import") -> None:
    """Queue the pipeline for the active business.

    Imported from the advanced UI on purpose: the decision about when a run is
    worth starting, and the promise that a failure to queue never breaks the
    user's save, belong in one place for both interfaces.
    """
    from app.web.data import _start_analysis as start

    start(dataset_id=dataset_id, trigger=trigger)


def _reanalyse_after_entry() -> None:
    """Re-run the analysis on the same cadence the advanced UI uses."""
    from app.web.data import _maybe_reanalyse

    _maybe_reanalyse()


def _upcoming_seasons(business, entitlements, horizon_days: int) -> list[dict]:
    """Zambian events falling inside the forecast window.

    Pro-only, because the seasonal catalogue is a paid capability — and empty
    rather than invented for everyone else.
    """
    if not entitlements.can("seasonality"):
        return []

    from app.services.forecasting import SeasonalityCatalogue

    start_day = today()
    catalogue = SeasonalityCatalogue.for_business(business)
    events = []
    for window in catalogue.summary(start_day, start_day + timedelta(days=horizon_days), top=3):
        from app.utils.dates import as_date

        begins = as_date(window["start"])
        events.append(
            {
                "name": window["name"],
                "when": language.friendly_date(begins),
                "sentence": (
                    f"Around {window['name']}, starting {language.friendly_date(begins)}, "
                    f"businesses like yours usually sell "
                    f"{'more' if window['uplift_pct'] >= 0 else 'less'} than normal."
                ),
            }
        )
    return events
