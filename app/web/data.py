"""Data workspace: records, imports, product lines, expenses, inventory."""

from __future__ import annotations

import io
from datetime import date

from flask import (
    Blueprint,
    Response,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Dataset, DatasetStatus, ExpenseRecord, ProductCategory, SalesRecord
from app.repositories import (
    DatasetRepository,
    ExpenseRepository,
    InventoryRepository,
    ProductCategoryRepository,
    SalesRepository,
)
from app.security import scoped_or_404
from app.services.audit_service import AuditService
from app.services.billing import require_feature
from app.services.ingestion import DataImporter, schema_documentation, template_frame
from app.services.reporting import ReportService
from app.utils.dates import as_date
from app.utils.errors import ZamPredictError
from app.utils.pagination import PageRequest

data_bp = Blueprint("data", __name__)

SORTABLE = ("transaction_date", "revenue", "quantity", "customer_count", "created_at")

# Typing in one sale should not retrain every model, but a steady trickle of
# manual entries must still refresh the analysis eventually. Re-run once this
# many records have been added since the last run.
MANUAL_ENTRY_REANALYSIS_INTERVAL = 10


def _start_analysis(*, dataset_id: int | None = None, trigger: str = "import") -> None:
    """Queue a background analysis run for the active business.

    Failure here must never surface to the user as a failed import — their
    data is safely committed either way, and the run can be retried from the
    dashboard.
    """
    from flask import current_app

    from app.services.analytics import AnalyticsPipeline
    from app.services.billing import current_entitlements

    try:
        AnalyticsPipeline().run_async(
            g.active_business,
            triggered_by=current_user,
            trigger=trigger,
            dataset_id=dataset_id,
            tier_features=current_entitlements().plan.features,
        )
    except Exception:  # pragma: no cover - analysis is best-effort here
        current_app.logger.exception("Could not queue the post-import analysis")


def _maybe_reanalyse() -> None:
    """Re-run the analysis after enough hand-typed records have accumulated.

    Runs immediately for the very first record so a brand-new account sees
    something happen, then every tenth entry after that.
    """
    from app.services.analytics import AnalyticsPipeline

    business = g.active_business
    total = SalesRepository().count(business_id=business.id)
    latest = AnalyticsPipeline.latest_job(business.id)
    if latest is None or total % MANUAL_ENTRY_REANALYSIS_INTERVAL == 0:
        _start_analysis(trigger="manual_entry")


@data_bp.before_request
@login_required
def _require_business():
    if not current_user.businesses:
        return redirect(url_for("auth.onboarding"))
    return None


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@data_bp.route("/")
def index():
    business = g.active_business
    sales = SalesRepository()
    categories = ProductCategoryRepository().for_business(business.id)

    page_request = PageRequest.from_request(
        default_sort="transaction_date", allowed_sorts=SORTABLE, default_per_page=25
    )
    stmt = sales.search_select(
        business.id,
        search=page_request.search,
        category_id=int(request.args["category"]) if request.args.get("category", "").isdigit() else None,
        channel=request.args.get("channel") or None,
        date_from=as_date(request.args.get("from")),
        date_to=as_date(request.args.get("to")),
        sort=page_request.sort,
        direction=page_request.direction,
    )
    page = sales.paginate(stmt, page_request)
    totals = sales.totals(business.id)

    return render_template(
        "data/index.html",
        page=page,
        page_request=page_request,
        categories=categories,
        totals=totals,
        datasets=DatasetRepository().recent(business.id, 8),
        channels=["in_store", "market", "online", "wholesale", "delivery", "other"],
    )


@data_bp.route("/records/new", methods=["GET", "POST"])
def new_record():
    from app.forms import SalesEntryForm

    business = g.active_business
    categories = ProductCategoryRepository()
    form = SalesEntryForm()
    form.category_id.choices = [(0, "— choose a line —")] + [
        (c.id, c.name) for c in categories.for_business(business.id)
    ]

    if form.validate_on_submit():
        try:
            name = (form.new_category.data or "").strip()
            if name:
                category = categories.get_or_create(
                    business.id, name,
                    unit_price=float(form.unit_price.data or 0),
                    unit_cost=float(form.cost_of_goods.data or 0) / float(form.quantity.data or 1),
                )
            else:
                category = categories.get(form.category_id.data)
            row = {
                "transaction_date": form.transaction_date.data,
                "category": category.name if category else "General",
                "quantity": float(form.quantity.data or 0),
                "unit_price": float(form.unit_price.data or 0),
                "revenue": float(form.revenue.data or 0),
                "cost_of_goods": float(form.cost_of_goods.data or 0) or None,
                "customer_count": form.customer_count.data or 0,
                "channel": form.channel.data,
                "notes": form.notes.data,
            }
            DataImporter().ingest_manual(business, [row], schema="sales", actor=current_user)
            _maybe_reanalyse()
            flash("Record added.", "success")
            return redirect(url_for("data.index"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    return render_template("data/record_form.html", form=form, mode="create")


@data_bp.route("/records/<int:record_id>/delete", methods=["POST"])
def delete_record(record_id: int):
    record = scoped_or_404(SalesRecord, record_id)
    business = record.business
    db.session.delete(record)
    AuditService.record(
        "delete", actor=current_user, entity_type="SalesRecord", entity_id=record_id,
        description=f"Deleted a sales record dated {record.transaction_date} from {business.display_name}",
    )
    db.session.commit()
    flash("Record deleted.", "info")
    return redirect(request.referrer or url_for("data.index"))


@data_bp.route("/records/bulk", methods=["POST"])
def bulk_records():
    business = g.active_business
    action = request.form.get("action")
    ids = [int(i) for i in request.form.getlist("record_ids") if i.isdigit()]
    if not ids:
        flash("Select at least one record first.", "warning")
        return redirect(url_for("data.index"))

    records = (
        db.session.query(SalesRecord)
        .filter(SalesRecord.business_id == business.id, SalesRecord.id.in_(ids))
        .all()
    )
    if action == "delete":
        for record in records:
            db.session.delete(record)
        AuditService.record(
            "delete", actor=current_user, entity_type="SalesRecord",
            description=f"Bulk deleted {len(records)} records from {business.display_name}",
        )
        db.session.commit()
        flash(f"{len(records)} record(s) deleted.", "info")
    elif action == "export":
        buffer = ReportService().export_records_csv(business, records)
        return send_file(
            buffer, mimetype="text/csv", as_attachment=True,
            download_name=f"zampredict-records-{date.today():%Y%m%d}.csv",
        )
    return redirect(url_for("data.index"))


@data_bp.route("/export.csv")
@require_feature("data_export")
def export_csv():
    business = g.active_business
    sales = SalesRepository()
    stmt = sales.search_select(
        business.id,
        search=request.args.get("q"),
        category_id=int(request.args["category"]) if request.args.get("category", "").isdigit() else None,
        date_from=as_date(request.args.get("from")),
        date_to=as_date(request.args.get("to")),
    )
    records = db.session.execute(stmt).scalars().all()
    buffer = ReportService().export_records_csv(business, records)
    AuditService.record(
        "export", actor=current_user, entity_type="SalesRecord",
        description=f"Exported {len(records)} records from {business.display_name}", commit=True,
    )
    return send_file(
        buffer, mimetype="text/csv", as_attachment=True,
        download_name=f"zampredict-{business.public_id[:8]}-records.csv",
    )


# ---------------------------------------------------------------------------
# Imports
# ---------------------------------------------------------------------------


@data_bp.route("/import", methods=["GET", "POST"])
def import_wizard():
    from app.forms import UploadForm

    business = g.active_business
    form = UploadForm()
    result = None

    if form.validate_on_submit():
        try:
            result = DataImporter().ingest_upload(
                business,
                form.file.data,
                schema=form.schema.data,
                uploaded_by=current_user,
                commit_immediately=not form.review_before_import.data,
            )
            if result.dataset.status == DatasetStatus.COMMITTED.value:
                flash(
                    f"Imported {result.dataset.accepted_rows:,} row(s). "
                    f"{result.dataset.duplicate_rows} duplicate(s) skipped, "
                    f"{result.dataset.rejected_rows} row(s) rejected.",
                    "success",
                )
                # Imported data is worthless until it has been analysed. Kick
                # the pipeline off now rather than waiting for the user to
                # discover a "run analysis" button they have no reason to look
                # for — this is what makes charts appear after an upload.
                _start_analysis(dataset_id=result.dataset.id, trigger="import")
                return redirect(url_for("data.dataset_detail", dataset_id=result.dataset.id))
            flash(
                f"{result.dataset.accepted_rows:,} row(s) ready to import. Review the report below.",
                "info",
            )
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    return render_template(
        "data/import.html",
        form=form,
        result=result,
        schema_docs=schema_documentation("sales"),
        expense_docs=schema_documentation("expenses"),
        datasets=DatasetRepository().recent(business.id, 12),
    )


@data_bp.route("/import/template.csv")
def import_template():
    schema = request.args.get("schema", "sales")
    frame = template_frame(schema if schema in {"sales", "expenses"} else "sales")
    buffer = io.StringIO()
    frame.to_csv(buffer, index=False)
    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=zampredict-{schema}-template.csv"},
    )


@data_bp.route("/datasets/<int:dataset_id>")
def dataset_detail(dataset_id: int):
    dataset = scoped_or_404(Dataset, dataset_id)
    return render_template("data/dataset_detail.html", dataset=dataset)


@data_bp.route("/datasets/<int:dataset_id>/commit", methods=["POST"])
def commit_dataset(dataset_id: int):
    dataset = scoped_or_404(Dataset, dataset_id)
    flash(
        "Pending imports are held in memory for the current session only. "
        "Re-upload the file with review turned off to import it.",
        "warning",
    )
    return redirect(url_for("data.dataset_detail", dataset_id=dataset.id))


@data_bp.route("/datasets/<int:dataset_id>/delete", methods=["POST"])
def delete_dataset(dataset_id: int):
    dataset = scoped_or_404(Dataset, dataset_id)
    removed = DataImporter().delete_dataset(dataset, actor=current_user)
    flash(f"Dataset removed along with {removed:,} record(s).", "info")
    return redirect(url_for("data.import_wizard"))


# ---------------------------------------------------------------------------
# Product lines
# ---------------------------------------------------------------------------


@data_bp.route("/products", methods=["GET", "POST"])
def products():
    from app.forms import ProductCategoryForm

    business = g.active_business
    repo = ProductCategoryRepository()
    form = ProductCategoryForm()
    if form.validate_on_submit():
        if repo.exists(business_id=business.id, name=form.name.data.strip()):
            flash("A product line with that name already exists.", "warning")
        else:
            repo.create(
                business_id=business.id,
                name=form.name.data.strip(),
                kind=form.kind.data,
                unit=form.unit.data or "unit",
                unit_cost=float(form.unit_cost.data or 0),
                unit_price=float(form.unit_price.data or 0),
                reorder_level=float(form.reorder_level.data or 0),
                is_seasonal=form.is_seasonal.data,
            )
            db.session.commit()
            flash("Product line added.", "success")
            return redirect(url_for("data.products"))

    sales = SalesRepository()
    breakdown = {row["category_id"]: row for row in sales.category_breakdown(business.id, limit=100)}
    return render_template(
        "data/products.html",
        form=form,
        categories=repo.for_business(business.id),
        breakdown=breakdown,
    )


@data_bp.route("/products/<int:category_id>/delete", methods=["POST"])
def delete_product(category_id: int):
    category = scoped_or_404(ProductCategory, category_id)
    db.session.delete(category)
    db.session.commit()
    flash("Product line removed. Historical records were kept and are now unassigned.", "info")
    return redirect(url_for("data.products"))


# ---------------------------------------------------------------------------
# Expenses & inventory
# ---------------------------------------------------------------------------


@data_bp.route("/expenses", methods=["GET", "POST"])
def expenses():
    from app.forms import ExpenseEntryForm

    business = g.active_business
    form = ExpenseEntryForm()
    if form.validate_on_submit():
        try:
            DataImporter().ingest_manual(
                business,
                [
                    {
                        "expense_date": form.expense_date.data,
                        "category": form.category.data,
                        "description": form.description.data,
                        "amount": float(form.amount.data or 0),
                        "is_recurring": form.is_recurring.data,
                    }
                ],
                schema="expenses",
                actor=current_user,
            )
            # Expenses move margin, runway and the health score, so a new one
            # invalidates the current assessment just as a sale does.
            _maybe_reanalyse()
            flash("Expense recorded.", "success")
            return redirect(url_for("data.expenses"))
        except ZamPredictError as exc:
            flash(exc.message, "danger")

    repo = ExpenseRepository()
    page_request = PageRequest.from_request(default_sort="expense_date", default_per_page=25)
    from sqlalchemy import select

    stmt = (
        select(ExpenseRecord)
        .where(ExpenseRecord.business_id == business.id)
        .order_by(ExpenseRecord.expense_date.desc())
    )
    page = repo.paginate(stmt, page_request)
    return render_template(
        "data/expenses.html",
        form=form,
        page=page,
        page_request=page_request,
        by_category=repo.by_category(business.id),
        total=repo.totals(business.id),
    )


@data_bp.route("/expenses/<int:expense_id>/delete", methods=["POST"])
def delete_expense(expense_id: int):
    expense = scoped_or_404(ExpenseRecord, expense_id)
    db.session.delete(expense)
    db.session.commit()
    flash("Expense deleted.", "info")
    return redirect(url_for("data.expenses"))


@data_bp.route("/inventory")
def inventory():
    business = g.active_business
    repo = InventoryRepository()
    positions = repo.latest_positions(business.id)
    return render_template(
        "data/inventory.html",
        positions=positions,
        stock_value=sum(p["stock_value"] for p in positions),
        at_risk=[p for p in positions if p["below_reorder"]],
    )
