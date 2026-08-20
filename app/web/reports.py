"""Report generation and download."""

from __future__ import annotations

from pathlib import Path

from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Report, ReportFormat, ReportKind
from app.repositories import ReportRepository
from app.security import clamp_int, scoped_or_404
from app.services.reporting import ReportService
from app.services.billing import gate
from app.utils.errors import ZamPredictError

reports_bp = Blueprint("reports", __name__)

REPORT_KINDS = [
    (ReportKind.EXECUTIVE.value, "Executive report",
     "Headline KPIs, performance, viability, forecast, risks and recommendations."),
    (ReportKind.FORECAST.value, "Forecast report",
     "Projection detail, prediction intervals and the seasonal factors applied."),
    (ReportKind.VIABILITY.value, "Viability report",
     "Full scoring breakdown with every indicator, benchmark and explanation."),
    (ReportKind.PERFORMANCE.value, "Performance report",
     "Trading performance, product-line composition and period comparison."),
    (ReportKind.RISK.value, "Risk report",
     "Open risks, anomalies and the recommended mitigations."),
    (ReportKind.FULL.value, "Complete dossier",
     "Everything above in one document, suitable for a bank or investor pack."),
]

FORMATS = [
    (ReportFormat.PDF.value, "PDF", "Formatted document with embedded charts."),
    (ReportFormat.XLSX.value, "Excel", "Multi-sheet workbook with the underlying data."),
    (ReportFormat.CSV.value, "CSV", "Flat daily performance extract."),
]


@reports_bp.before_request
@login_required
def _require_business():
    if not current_user.businesses:
        return redirect(url_for("auth.onboarding"))
    return None


# Entire surface is a Pro capability.
reports_bp.before_request(gate("reports"))


@reports_bp.route("/")
def index():
    business = g.active_business
    return render_template(
        "reports/index.html",
        reports=ReportRepository().recent(business.id, 30),
        kinds=REPORT_KINDS,
        formats=FORMATS,
    )


@reports_bp.route("/generate", methods=["POST"])
def generate():
    business = g.active_business
    kind = request.form.get("kind", ReportKind.EXECUTIVE.value)
    fmt = request.form.get("format", ReportFormat.PDF.value)
    window = clamp_int(request.form.get("window", 180), 30, 730, 180)
    if kind not in {k for k, _, _ in REPORT_KINDS}:
        kind = ReportKind.EXECUTIVE.value
    if fmt not in {f for f, _, _ in FORMATS}:
        fmt = ReportFormat.PDF.value

    try:
        report = ReportService().generate(
            business, kind=kind, fmt=fmt, window_days=window, actor=current_user
        )
        flash(f"{report.title} generated.", "success")
        return redirect(url_for("reports.download", report_id=report.id))
    except ZamPredictError as exc:
        flash(exc.message, "danger")
    return redirect(url_for("reports.index"))


@reports_bp.route("/<int:report_id>/download")
def download(report_id: int):
    report = scoped_or_404(Report, report_id)
    path = Path(report.file_path)
    if not path.exists():
        abort(404, description="The report file is no longer on disk. Generate it again.")
    report.download_count += 1
    db.session.commit()
    mimetypes = {
        "pdf": "application/pdf",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "csv": "text/csv",
    }
    return send_file(
        path,
        mimetype=mimetypes.get(report.format, "application/octet-stream"),
        as_attachment=True,
        download_name=path.name,
    )


@reports_bp.route("/<int:report_id>/delete", methods=["POST"])
def delete(report_id: int):
    report = scoped_or_404(Report, report_id)
    path = Path(report.file_path)
    if path.exists():
        path.unlink()
    db.session.delete(report)
    db.session.commit()
    flash("Report deleted.", "info")
    return redirect(url_for("reports.index"))


@reports_bp.route("/preview")
def preview():
    """Printable HTML view of the executive report."""
    business = g.active_business
    window = clamp_int(request.args.get("window", 180), 30, 730, 180)
    payload = ReportService().build_payload(
        business, kind=ReportKind.EXECUTIVE.value, window_days=window
    )
    return render_template("reports/preview.html", payload=payload, window=window)
