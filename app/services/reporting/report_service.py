"""Report orchestration: payload assembly, PDF/Excel/CSV rendering, persistence."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import current_app

from app.extensions import db
from app.models import Report, ReportFormat, ReportKind, ScoreBand, utcnow
from app.repositories import (
    AlertRepository,
    AssessmentRepository,
    ExpenseRepository,
    ForecastRepository,
    InventoryRepository,
    ReportRepository,
    SalesRepository,
)
from app.security.sanitize import csv_safe, safe_filename
from app.services.analytics.comparative import ComparativeAnalytics
from app.services.analytics.kpi_service import KpiService
from app.services.audit_service import AuditService
from app.services.charts import builder
from app.services.reporting.pdf_report import PdfReportBuilder
from app.services.scoring.metrics import MetricsService
from app.utils.errors import ReportGenerationError
from app.utils.formatting import compact_money, money, percent


class ReportService:
    def __init__(self) -> None:
        self.sales = SalesRepository()
        self.expenses = ExpenseRepository()
        self.inventory = InventoryRepository()
        self.alerts = AlertRepository()
        self.assessments = AssessmentRepository()
        self.forecasts = ForecastRepository()
        self.reports = ReportRepository()
        self.metrics_service = MetricsService()
        self.kpis = KpiService()
        self.comparative = ComparativeAnalytics()

    # -- public ------------------------------------------------------------
    def generate(
        self,
        business,
        *,
        kind: str = ReportKind.EXECUTIVE.value,
        fmt: str = ReportFormat.PDF.value,
        window_days: int = 180,
        actor=None,
    ) -> Report:
        payload = self.build_payload(business, kind=kind, window_days=window_days)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        directory = Path(current_app.config["EXPORT_DIR"]) / f"business_{business.id}"
        directory.mkdir(parents=True, exist_ok=True)
        base_name = safe_filename(f"{business.display_name}-{kind}-{stamp}")

        try:
            if fmt == ReportFormat.PDF.value:
                path = directory / f"{base_name}.pdf"
                PdfReportBuilder(currency=business.currency and "K" or "K").build(payload, path)
            elif fmt == ReportFormat.XLSX.value:
                path = directory / f"{base_name}.xlsx"
                self._build_excel(business, payload, path, window_days)
            else:
                path = directory / f"{base_name}.csv"
                self._build_csv(business, path, window_days)
        except Exception as exc:
            current_app.logger.exception("Report generation failed")
            raise ReportGenerationError(f"The report could not be generated: {exc}") from exc

        report = Report(
            business_id=business.id,
            generated_by_id=getattr(actor, "id", None),
            kind=kind,
            format=fmt,
            title=payload["title"],
            period_start=payload["period_start"],
            period_end=payload["period_end"],
            file_path=str(path),
            file_size=path.stat().st_size,
            parameters={"window_days": window_days, "kind": kind, "format": fmt},
        )
        db.session.add(report)
        AuditService.record(
            "export", actor=actor, entity_type="Report", entity_id=None,
            description=f"Generated {fmt.upper()} {kind} report for {business.display_name}",
        )
        AuditService.activity(
            f"Generated the {kind} report ({fmt.upper()})",
            user=actor, business=business, action="export", entity_type="Report", icon="file-text",
        )
        db.session.commit()
        return report

    # -- payload -----------------------------------------------------------
    def build_payload(self, business, *, kind: str, window_days: int) -> dict[str, Any]:
        metrics = self.metrics_service.compute(business, window_days)
        assessment = self.assessments.latest(business.id)
        forecast = self.forecasts.latest(business.id)
        alerts = self.alerts.open_alerts(business.id, limit=20)
        comparison = self.comparative.period_over_period(business, min(window_days, 90))
        snapshot = self.kpis.snapshot(business, window_days)

        titles = {
            ReportKind.EXECUTIVE.value: "Executive Business Report",
            ReportKind.FORECAST.value: "Demand Forecast Report",
            ReportKind.VIABILITY.value: "Business Viability Report",
            ReportKind.PERFORMANCE.value: "Trading Performance Report",
            ReportKind.RISK.value: "Risk Assessment Report",
            ReportKind.FULL.value: "Complete Analytics Dossier",
        }

        payload: dict[str, Any] = {
            "title": titles.get(kind, "Business Report"),
            "subtitle": (
                f"{business.display_name} · {metrics.period_start:%d %B %Y} to "
                f"{metrics.period_end:%d %B %Y}"
            ),
            "period": f"{metrics.period_start:%d %b %Y} – {metrics.period_end:%d %b %Y}",
            "period_start": metrics.period_start,
            "period_end": metrics.period_end,
            "business": {
                "name": business.display_name,
                "sector": business.sector.name,
                "region": (
                    business.region.name
                    if business.region.name == business.region.province
                    else f"{business.region.name}, {business.region.province}"
                ),
                "owner": business.owner.full_name if business.owner else "—",
                "employees": business.employee_count,
            },
            "summary_paragraphs": self._summary_paragraphs(business, metrics, assessment, forecast, comparison),
            "kpis": self._kpi_rows(snapshot["cards"]),
            "performance_rows": self._performance_rows(comparison),
            "assessment": self._assessment_block(assessment),
            "components": self._component_rows(assessment),
            "forecast": self._forecast_block(forecast),
            "seasonal_factors": (forecast.seasonality or {}).get("factors", []) if forecast else [],
            "alerts": [
                {
                    "title": a.title,
                    "severity": a.severity,
                    "category": a.category,
                    "message": a.message,
                    "recommendation": a.recommendation,
                }
                for a in alerts
            ],
            "recommendations": (assessment.recommendations if assessment else []) or [],
            "methodology": self._methodology_text(),
            "methodology_rows": self._methodology_rows(business, metrics, forecast, assessment),
        }
        payload["charts"] = self._render_charts(business, snapshot, forecast, assessment, kind)
        return payload

    # -- payload helpers ---------------------------------------------------
    @staticmethod
    def _summary_paragraphs(business, metrics, assessment, forecast, comparison) -> list[str]:
        paragraphs = [
            f"Over the {metrics.window_days}-day period ending {metrics.period_end:%d %B %Y}, "
            f"{business.display_name} recorded revenue of {money(metrics.revenue)} across "
            f"{metrics.transactions:,} transactions on {metrics.trading_days} trading days. "
            f"Gross profit was {money(metrics.gross_profit)}, a margin of "
            f"{metrics.gross_margin * 100:.1f}%, and net profit after operating costs of "
            f"{money(metrics.operating_expenses)} was {money(metrics.net_profit)}."
        ]
        revenue_delta = comparison["revenue"]
        paragraphs.append(
            f"Compared with the preceding {comparison['window_days']} days, revenue moved "
            f"{revenue_delta['change_pct']:+.1f}% ({money(revenue_delta['change'])}), customers "
            f"{comparison['customers']['change_pct']:+.1f}% and average basket value "
            f"{comparison['average_basket']['change_pct']:+.1f}%."
        )
        if assessment:
            paragraphs.append(assessment.summary)
        if forecast and forecast.narrative:
            paragraphs.append(forecast.narrative)
        if metrics.monthly_burn > 0:
            paragraphs.append(
                f"The estimated cash position of {money(metrics.cash_balance)} covers approximately "
                f"{metrics.cash_runway_months:.1f} months at the current monthly shortfall of "
                f"{money(metrics.monthly_burn)}. This is the single most important number to monitor "
                "in the coming quarter."
            )
        return paragraphs

    @staticmethod
    def _kpi_rows(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = []
        for card in cards:
            value = card.get("value")
            fmt = card.get("format")
            if value is None:
                value_text = "—"
            elif fmt == "money":
                value_text = compact_money(value)
            elif fmt == "percent":
                value_text = f"{value:.0f}%"
            elif fmt == "signed_percent":
                value_text = f"{value:+.1f}%"
            elif fmt == "score":
                value_text = f"{value:.0f}"
            elif fmt == "months":
                value_text = "24+" if value >= 24 else f"{value:.1f}m"
            else:
                value_text = f"{value:,.0f}"
            change = card.get("change")
            change_text = ""
            direction = "flat"
            if change is not None:
                suffix = card.get("change_suffix", "%")
                change_text = f"{change:+.1f}{suffix}" if not card.get("change_is_absolute") else f"{change:.1f}{suffix}"
                direction = "up" if change > 0 else "down" if change < 0 else "flat"
                if card.get("invert"):
                    direction = {"up": "down", "down": "up"}.get(direction, direction)
            rows.append(
                {
                    "label": card["label"],
                    "value_text": value_text,
                    "change_text": change_text,
                    "direction": direction,
                    "sublabel": card.get("sublabel", ""),
                }
            )
        return rows

    @staticmethod
    def _performance_rows(comparison: dict[str, Any]) -> list[list[str]]:
        fields = [
            ("Revenue", "revenue", "money"),
            ("Gross profit", "gross_profit", "money"),
            ("Net profit", "net_profit", "money"),
            ("Customers", "customers", "number"),
            ("Units sold", "units", "number"),
            ("Average basket", "average_basket", "money"),
            ("Gross margin", "gross_margin_pct", "percent"),
            ("Trading days", "trading_days", "number"),
        ]
        rows = []
        for label, key, fmt in fields:
            block = comparison.get(key)
            if not block:
                continue
            if fmt == "money":
                current, previous = money(block["current"]), money(block["previous"])
            elif fmt == "percent":
                current, previous = percent(block["current"]), percent(block["previous"])
            else:
                current, previous = f"{block['current']:,.0f}", f"{block['previous']:,.0f}"
            rows.append([label, current, previous, f"{block['change_pct']:+.1f}%"])
        return rows

    @staticmethod
    def _assessment_block(assessment) -> dict[str, Any] | None:
        if assessment is None:
            return None
        return {
            "health_score": assessment.health_score,
            "viability_score": assessment.viability_score,
            "risk_score": assessment.risk_score,
            "growth_score": assessment.growth_score,
            "financial_stability_score": assessment.financial_stability_score,
            "operational_score": assessment.operational_score,
            "market_score": assessment.market_score,
            "management_score": assessment.management_score,
            "band": assessment.band,
            "confidence": assessment.confidence,
            "survival_probability_12m": assessment.survival_probability_12m,
            "summary": assessment.summary or "",
        }

    @staticmethod
    def _component_rows(assessment) -> list[dict[str, Any]]:
        if assessment is None:
            return []
        rows = []
        for component in sorted(assessment.components, key=lambda c: c.score):
            unit = component.unit or ""
            value_text = (
                f"{component.value:.1f}{unit}" if unit in {"%", ""} else f"{component.value:,.1f} {unit}"
            )
            benchmark_text = (
                f"{component.benchmark:,.1f}{unit if unit == '%' else ''}"
                if component.benchmark is not None
                else "—"
            )
            rows.append(
                {
                    "label": component.label,
                    "score": component.score,
                    "value_text": value_text,
                    "benchmark_text": benchmark_text,
                    "explanation": component.explanation,
                }
            )
        return rows

    @staticmethod
    def _forecast_block(forecast) -> dict[str, Any] | None:
        if forecast is None or not forecast.summary:
            return None
        summary = forecast.summary
        return {
            "horizon_days": forecast.horizon_days,
            "predicted_total_text": money(summary.get("predicted_total", 0)),
            "daily_average_text": money(summary.get("predicted_daily_average", 0)),
            "lower_total_text": money(summary.get("lower_total", 0)),
            "upper_total_text": money(summary.get("upper_total", 0)),
            "change_text": f"{summary.get('change_pct', 0):+.1f}% vs prior window",
            "peak_text": (
                f"{summary.get('peak_date', '—')} at {money(summary.get('peak_value', 0))}"
            ),
            "confidence": forecast.confidence_level * 100,
            "accuracy": summary.get("accuracy", 0) or 0,
            "kernel": forecast.kernel,
            "narrative": forecast.narrative or "",
        }

    @staticmethod
    def _methodology_text() -> str:
        return (
            "ZamPredict derives every figure in this report from the transactional records held for "
            "the business. Demand forecasting uses Facebook Prophet where the history supports it, "
            "with an STL + Holt-Winters + ridge-regression kernel as an automatic fallback; both are "
            "supplied with a catalogue of Zambian ceremonies, public holidays and agricultural "
            "events matched to the business's province and sector. Forecast accuracy is measured by "
            "rolling-origin cross-validation on held-out periods, never on the training data. "
            "Business health is a weighted composite of six scored dimensions, each built from "
            "documented indicators with explicit piecewise scales. Viability additionally blends a "
            "calibrated random-forest classifier trained on rolling historical windows labelled by "
            "the realised 90-day outcome. Anomalies are identified by an Isolation Forest confirmed "
            "against a robust residual z-score."
        )

    @staticmethod
    def _methodology_rows(business, metrics, forecast, assessment) -> list[list[str]]:
        rows = [
            ["Data source", f"{metrics.record_count:,} transactional records held for this business"],
            ["History available", f"{metrics.history_days} days"],
            ["Data recency", f"Most recent record is {metrics.data_recency_days} day(s) old"],
            ["Assessment window", f"{metrics.window_days} days"],
            ["Seasonal catalogue", f"{business.region.name} province, {business.sector.name} sector"],
        ]
        if forecast:
            rows.append(["Forecast kernel", forecast.kernel.replace("_", " ").title()])
            rows.append(
                ["Forecast validation",
                 f"{(forecast.summary or {}).get('accuracy', 0):.0f}% accuracy "
                 f"(MAPE {(forecast.summary or {}).get('mape') or 0:.1f}%)"]
            )
        if assessment:
            rows.append(["Assessment confidence", f"{assessment.confidence * 100:.0f}%"])
            if assessment.survival_probability_12m is not None:
                rows.append(
                    ["Survival classifier",
                     f"Calibrated random forest, {assessment.survival_probability_12m * 100:.0f}% probability"]
                )
        return rows

    # -- chart rendering ---------------------------------------------------
    def _render_charts(self, business, snapshot, forecast, assessment, kind: str) -> dict[str, bytes]:
        figures: dict[str, Any] = {}
        if kind in {ReportKind.EXECUTIVE.value, ReportKind.PERFORMANCE.value, ReportKind.FULL.value}:
            figures["revenue_trend"] = builder.revenue_trend(snapshot["daily"])
            figures["monthly"] = builder.monthly_performance(snapshot["monthly"])
        if kind in {ReportKind.EXECUTIVE.value, ReportKind.VIABILITY.value, ReportKind.FULL.value} and assessment:
            figures["radar"] = builder.dimension_radar(self.comparative.dimension_radar(business))
        if kind in {
            ReportKind.EXECUTIVE.value, ReportKind.FORECAST.value, ReportKind.FULL.value
        } and forecast:
            figures["forecast"] = builder.forecast_chart(forecast.points, history_days=180)

        rendered: dict[str, bytes] = {}
        for name, figure in figures.items():
            image = _to_png(figure)
            if image:
                rendered[name] = image
        return rendered

    # -- excel -------------------------------------------------------------
    def _build_excel(self, business, payload: dict[str, Any], path: Path, window_days: int) -> None:
        import xlsxwriter

        workbook = xlsxwriter.Workbook(str(path), {"in_memory": True, "default_date_format": "yyyy-mm-dd"})
        fmt = {
            "title": workbook.add_format({"bold": True, "font_size": 16, "font_color": "#1E293B"}),
            "subtitle": workbook.add_format({"font_size": 10, "font_color": "#64748B"}),
            "header": workbook.add_format(
                {"bold": True, "bg_color": "#1B4DFF", "font_color": "#FFFFFF",
                 "border": 1, "border_color": "#CBD5E1", "align": "center", "valign": "vcenter",
                 "text_wrap": True}
            ),
            "cell": workbook.add_format({"border": 1, "border_color": "#E2E8F0"}),
            "money": workbook.add_format(
                {"num_format": '"K"#,##0.00', "border": 1, "border_color": "#E2E8F0"}
            ),
            "number": workbook.add_format({"num_format": "#,##0.00", "border": 1, "border_color": "#E2E8F0"}),
            "percent": workbook.add_format({"num_format": '0.0"%"', "border": 1, "border_color": "#E2E8F0"}),
            "date": workbook.add_format({"num_format": "yyyy-mm-dd", "border": 1, "border_color": "#E2E8F0"}),
            "bold": workbook.add_format({"bold": True}),
        }

        # -- Summary -------------------------------------------------------
        sheet = workbook.add_worksheet("Summary")
        sheet.set_column("A:A", 34)
        sheet.set_column("B:D", 20)
        sheet.write(0, 0, payload["title"], fmt["title"])
        sheet.write(1, 0, payload["subtitle"], fmt["subtitle"])
        row = 3
        sheet.write_row(row, 0, ["Measure", "Value", "Sub-detail"], fmt["header"])
        row += 1
        for card in payload["kpis"]:
            sheet.write(row, 0, card["label"], fmt["cell"])
            sheet.write(row, 1, card["value_text"], fmt["cell"])
            sheet.write(row, 2, card["sublabel"] or card["change_text"], fmt["cell"])
            row += 1

        row += 1
        sheet.write(row, 0, "Executive summary", fmt["bold"])
        row += 1
        for paragraph in payload["summary_paragraphs"]:
            sheet.write(row, 0, paragraph)
            sheet.set_row(row, 30)
            row += 1

        # -- Daily records ---------------------------------------------------
        daily_sheet = workbook.add_worksheet("Daily performance")
        daily = self.sales.daily_series(business.id)
        headers = ["Date", "Revenue", "Cost of goods", "Gross profit", "Quantity", "Customers", "Transactions"]
        daily_sheet.write_row(0, 0, headers, fmt["header"])
        daily_sheet.set_column("A:A", 12)
        daily_sheet.set_column("B:G", 16)
        for index, record in enumerate(daily.to_dict(orient="records"), start=1):
            daily_sheet.write_datetime(index, 0, record["date"].to_pydatetime(), fmt["date"])
            daily_sheet.write_number(index, 1, float(record["revenue"]), fmt["money"])
            daily_sheet.write_number(index, 2, float(record["cost_of_goods"]), fmt["money"])
            daily_sheet.write_number(index, 3, float(record["revenue"] - record["cost_of_goods"]), fmt["money"])
            daily_sheet.write_number(index, 4, float(record["quantity"]), fmt["number"])
            daily_sheet.write_number(index, 5, float(record["customers"]), fmt["number"])
            daily_sheet.write_number(index, 6, float(record["transactions"]), fmt["number"])
        if len(daily) > 1:
            chart = workbook.add_chart({"type": "line"})
            chart.add_series(
                {
                    "name": "Revenue",
                    "categories": ["Daily performance", 1, 0, len(daily), 0],
                    "values": ["Daily performance", 1, 1, len(daily), 1],
                    "line": {"color": "#1B4DFF", "width": 1.5},
                }
            )
            chart.set_title({"name": "Daily revenue"})
            chart.set_legend({"position": "bottom"})
            chart.set_size({"width": 900, "height": 340})
            daily_sheet.insert_chart("I2", chart)

        # -- Monthly ---------------------------------------------------------
        monthly_sheet = workbook.add_worksheet("Monthly")
        monthly_sheet.write_row(
            0, 0, ["Month", "Revenue", "Expenses", "Gross profit", "Net profit"], fmt["header"]
        )
        monthly_sheet.set_column("A:A", 14)
        monthly_sheet.set_column("B:E", 16)
        metrics = self.metrics_service.compute(business, window_days)
        for index, record in enumerate(metrics.series.get("monthly", []), start=1):
            monthly_sheet.write(index, 0, record["period"], fmt["cell"])
            monthly_sheet.write_number(index, 1, record["revenue"], fmt["money"])
            monthly_sheet.write_number(index, 2, record["expenses"], fmt["money"])
            monthly_sheet.write_number(index, 3, record["gross_profit"], fmt["money"])
            monthly_sheet.write_number(index, 4, record["net_profit"], fmt["money"])

        # -- Categories -------------------------------------------------------
        cat_sheet = workbook.add_worksheet("Product lines")
        cat_sheet.write_row(
            0, 0, ["Product line", "Revenue", "Gross profit", "Units", "Share %", "Margin %"], fmt["header"]
        )
        cat_sheet.set_column("A:A", 28)
        cat_sheet.set_column("B:F", 15)
        categories = self.sales.category_breakdown(
            business.id, metrics.period_start, metrics.period_end, limit=50
        )
        for index, record in enumerate(categories, start=1):
            cat_sheet.write(index, 0, record["name"], fmt["cell"])
            cat_sheet.write_number(index, 1, record["revenue"], fmt["money"])
            cat_sheet.write_number(index, 2, record["gross_profit"], fmt["money"])
            cat_sheet.write_number(index, 3, record["quantity"], fmt["number"])
            cat_sheet.write_number(index, 4, record["share"], fmt["percent"])
            cat_sheet.write_number(index, 5, record["margin"], fmt["percent"])

        # -- Forecast ---------------------------------------------------------
        forecast = self.forecasts.latest(business.id)
        if forecast:
            fc_sheet = workbook.add_worksheet("Forecast")
            fc_sheet.write_row(
                0, 0, ["Date", "Predicted", "Lower bound", "Upper bound", "Actual", "Events"], fmt["header"]
            )
            fc_sheet.set_column("A:A", 12)
            fc_sheet.set_column("B:E", 16)
            fc_sheet.set_column("F:F", 32)
            for index, point in enumerate(forecast.points, start=1):
                fc_sheet.write_datetime(
                    index, 0, datetime.combine(point.period_date, datetime.min.time()), fmt["date"]
                )
                fc_sheet.write_number(index, 1, point.predicted, fmt["money"])
                fc_sheet.write_number(index, 2, point.lower_bound or 0, fmt["money"])
                fc_sheet.write_number(index, 3, point.upper_bound or 0, fmt["money"])
                if point.actual is not None:
                    fc_sheet.write_number(index, 4, point.actual, fmt["money"])
                else:
                    fc_sheet.write_blank(index, 4, None, fmt["cell"])
                fc_sheet.write(index, 5, ", ".join(point.factor_labels or []), fmt["cell"])

        # -- Assessment -------------------------------------------------------
        if payload["assessment"]:
            score_sheet = workbook.add_worksheet("Viability")
            score_sheet.set_column("A:A", 34)
            score_sheet.set_column("B:D", 18)
            score_sheet.write_row(0, 0, ["Indicator", "Score", "Value", "Benchmark"], fmt["header"])
            for index, component in enumerate(payload["components"], start=1):
                score_sheet.write(index, 0, component["label"], fmt["cell"])
                score_sheet.write_number(index, 1, component["score"], fmt["number"])
                score_sheet.write(index, 2, component["value_text"], fmt["cell"])
                score_sheet.write(index, 3, component["benchmark_text"], fmt["cell"])

        # -- Alerts ------------------------------------------------------------
        if payload["alerts"]:
            alert_sheet = workbook.add_worksheet("Risk register")
            alert_sheet.set_column("A:A", 46)
            alert_sheet.set_column("B:C", 16)
            alert_sheet.set_column("D:D", 60)
            alert_sheet.write_row(0, 0, ["Finding", "Severity", "Category", "Recommended action"], fmt["header"])
            for index, alert in enumerate(payload["alerts"], start=1):
                alert_sheet.write(index, 0, alert["title"], fmt["cell"])
                alert_sheet.write(index, 1, alert["severity"].title(), fmt["cell"])
                alert_sheet.write(index, 2, alert["category"].replace("_", " ").title(), fmt["cell"])
                alert_sheet.write(index, 3, alert["recommendation"] or "", fmt["cell"])

        workbook.close()

    # -- csv ---------------------------------------------------------------
    def _build_csv(self, business, path: Path, window_days: int) -> None:
        daily = self.sales.daily_series(business.id)
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                ["date", "revenue", "cost_of_goods", "gross_profit", "quantity", "customers", "transactions"]
            )
            for record in daily.to_dict(orient="records"):
                writer.writerow(
                    [
                        record["date"].date().isoformat(),
                        f"{record['revenue']:.2f}",
                        f"{record['cost_of_goods']:.2f}",
                        f"{record['revenue'] - record['cost_of_goods']:.2f}",
                        f"{record['quantity']:.2f}",
                        int(record["customers"]),
                        int(record["transactions"]),
                    ]
                )

    # -- exports -----------------------------------------------------------
    def export_records_csv(self, business, records) -> io.BytesIO:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            ["date", "product_line", "quantity", "unit_price", "revenue",
             "cost_of_goods", "discount", "customers", "channel", "notes"]
        )
        for record in records:
            writer.writerow(
                [
                    record.transaction_date.isoformat(),
                    csv_safe(record.category.name if record.category else "Unassigned"),
                    f"{record.quantity:.2f}",
                    f"{record.unit_price:.2f}",
                    f"{record.revenue:.2f}",
                    f"{record.cost_of_goods:.2f}",
                    f"{record.discount:.2f}",
                    record.customer_count,
                    csv_safe(record.channel),
                    csv_safe(record.notes or ""),
                ]
            )
        output = io.BytesIO(buffer.getvalue().encode("utf-8-sig"))
        output.seek(0)
        return output


def _to_png(figure: dict[str, Any]) -> bytes | None:
    """Render a Plotly figure dictionary to PNG, tolerating a missing engine."""
    try:
        import plotly.graph_objects as go
        import plotly.io as pio

        fig = go.Figure(data=figure.get("data", []), layout=figure.get("layout", {}))
        fig.update_layout(paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF")
        return pio.to_image(fig, format="png", width=1180, height=520, scale=2, engine="kaleido")
    except Exception as exc:  # pragma: no cover - Kaleido may be unavailable
        current_app.logger.warning("Chart could not be rendered for PDF: %s", exc)
        return None
