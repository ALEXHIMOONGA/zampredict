"""Executive PDF reporting built on ReportLab Platypus.

Charts are rendered to PNG through Kaleido from the very same Plotly figure
dictionaries the web UI uses, so a printed report always matches the screen.
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    Image,
    KeepTogether,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

BRAND = colors.HexColor("#1B4DFF")
BRAND_DARK = colors.HexColor("#0B2FB0")
SUCCESS = colors.HexColor("#0E9F6E")
WARNING = colors.HexColor("#E3A008")
DANGER = colors.HexColor("#DC2626")
INK = colors.HexColor("#1E293B")
MUTED = colors.HexColor("#64748B")
LINE = colors.HexColor("#E2E8F0")
SURFACE = colors.HexColor("#F8FAFC")


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "ZPTitle", parent=base["Title"], fontName="Helvetica-Bold", fontSize=26,
            leading=30, textColor=INK, spaceAfter=4, alignment=TA_LEFT,
        ),
        "subtitle": ParagraphStyle(
            "ZPSubtitle", parent=base["Normal"], fontName="Helvetica", fontSize=11.5,
            leading=16, textColor=MUTED, spaceAfter=18,
        ),
        "h1": ParagraphStyle(
            "ZPH1", parent=base["Heading1"], fontName="Helvetica-Bold", fontSize=15,
            leading=19, textColor=INK, spaceBefore=16, spaceAfter=8,
        ),
        "h2": ParagraphStyle(
            "ZPH2", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=11.5,
            leading=15, textColor=BRAND_DARK, spaceBefore=12, spaceAfter=5,
        ),
        "body": ParagraphStyle(
            "ZPBody", parent=base["Normal"], fontName="Helvetica", fontSize=9.6,
            leading=14.5, textColor=INK, alignment=TA_JUSTIFY, spaceAfter=7,
        ),
        "small": ParagraphStyle(
            "ZPSmall", parent=base["Normal"], fontName="Helvetica", fontSize=8.4,
            leading=12, textColor=MUTED,
        ),
        "kpi_value": ParagraphStyle(
            "ZPKpiValue", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=15,
            leading=18, textColor=INK, alignment=TA_CENTER,
        ),
        "kpi_label": ParagraphStyle(
            "ZPKpiLabel", parent=base["Normal"], fontName="Helvetica", fontSize=7.6,
            leading=10, textColor=MUTED, alignment=TA_CENTER,
        ),
        "cell": ParagraphStyle(
            "ZPCell", parent=base["Normal"], fontName="Helvetica", fontSize=8.6,
            leading=12, textColor=INK,
        ),
        "cell_right": ParagraphStyle(
            "ZPCellRight", parent=base["Normal"], fontName="Helvetica", fontSize=8.6,
            leading=12, textColor=INK, alignment=TA_RIGHT,
        ),
        "cell_head": ParagraphStyle(
            "ZPCellHead", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=8.4,
            leading=11, textColor=colors.white,
        ),
    }


class ReportCanvasTemplate(BaseDocTemplate):
    """A4 document with a branded header rule and page footer."""

    def __init__(self, buffer, *, title: str, business_name: str, **kwargs):
        super().__init__(
            buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
            topMargin=22 * mm, bottomMargin=18 * mm, title=title,
            author="ZamPredict", subject=business_name, **kwargs,
        )
        self.report_title = title
        self.business_name = business_name
        frame = Frame(
            self.leftMargin, self.bottomMargin, self.width, self.height, id="body",
            leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0,
        )
        self.addPageTemplates([PageTemplate(id="main", frames=[frame], onPage=self._decorate)])

    def _decorate(self, canvas, doc):
        canvas.saveState()
        width, height = A4
        # Header
        canvas.setFillColor(BRAND)
        canvas.rect(0, height - 10 * mm, width, 10 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 8.5)
        canvas.drawString(18 * mm, height - 6.8 * mm, "ZAMPREDICT")
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(width - 18 * mm, height - 6.8 * mm, self.business_name[:70])
        # Footer
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        canvas.line(18 * mm, 13 * mm, width - 18 * mm, 13 * mm)
        canvas.setFillColor(MUTED)
        canvas.setFont("Helvetica", 7.5)
        canvas.drawString(18 * mm, 9 * mm, self.report_title)
        canvas.drawCentredString(
            width / 2, 9 * mm,
            f"Generated {datetime.now(timezone.utc):%d %B %Y %H:%M} UTC",
        )
        canvas.drawRightString(width - 18 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()


class PdfReportBuilder:
    """Assembles the flowable story for a business report."""

    def __init__(self, *, currency: str = "K"):
        self.styles = _styles()
        self.currency = currency

    # -- public ------------------------------------------------------------
    def build(self, payload: dict[str, Any], destination: Path) -> Path:
        buffer = io.BytesIO()
        doc = ReportCanvasTemplate(
            buffer,
            title=payload["title"],
            business_name=payload["business"]["name"],
        )
        story: list[Any] = []
        story += self._cover(payload)
        story += self._executive_summary(payload)
        story += self._kpi_block(payload)
        if payload.get("charts", {}).get("revenue_trend"):
            story += self._chart_section(
                "Revenue trajectory",
                payload["charts"]["revenue_trend"],
                "Daily takings with the seven-day moving average. The smoothed line removes "
                "day-of-week noise so the underlying direction is visible.",
            )
        story += self._performance_table(payload)
        if payload.get("charts", {}).get("monthly"):
            story += self._chart_section(
                "Monthly performance",
                payload["charts"]["monthly"],
                "Revenue and operating expenses by month with net profit on the secondary axis.",
            )
        story.append(PageBreak())
        story += self._viability_section(payload)
        if payload.get("charts", {}).get("radar"):
            story += self._chart_section(
                "Dimension profile",
                payload["charts"]["radar"],
                "Scored dimensions against the sector average where a peer cohort is available.",
                width=110 * mm,
            )
        story += self._components_table(payload)
        story.append(PageBreak())
        story += self._forecast_section(payload)
        if payload.get("charts", {}).get("forecast"):
            story += self._chart_section(
                "Forecast",
                payload["charts"]["forecast"],
                "Historical actuals, model fit, projected values and the prediction interval.",
            )
        story += self._seasonality_section(payload)
        story += self._risk_section(payload)
        story += self._recommendations(payload)
        story += self._methodology(payload)

        doc.build(story)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(buffer.getvalue())
        return destination

    # -- sections ----------------------------------------------------------
    def _cover(self, payload: dict[str, Any]) -> list[Any]:
        business = payload["business"]
        band = payload.get("assessment", {}).get("band", "not_scored").replace("_", " ").title()
        rows = [
            [Paragraph("<b>Business</b>", self.styles["cell"]), Paragraph(business["name"], self.styles["cell"])],
            [Paragraph("<b>Sector</b>", self.styles["cell"]), Paragraph(business["sector"], self.styles["cell"])],
            [Paragraph("<b>Region</b>", self.styles["cell"]), Paragraph(business["region"], self.styles["cell"])],
            [Paragraph("<b>Reporting period</b>", self.styles["cell"]),
             Paragraph(payload["period"], self.styles["cell"])],
            [Paragraph("<b>Health band</b>", self.styles["cell"]), Paragraph(band, self.styles["cell"])],
            [Paragraph("<b>Prepared for</b>", self.styles["cell"]),
             Paragraph(business.get("owner", "—"), self.styles["cell"])],
        ]
        table = Table(rows, colWidths=[42 * mm, 132 * mm])
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (0, -1), SURFACE),
                    ("LINEBELOW", (0, 0), (-1, -2), 0.5, LINE),
                    ("BOX", (0, 0), (-1, -1), 0.6, LINE),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        return [
            Paragraph(payload["title"], self.styles["title"]),
            Paragraph(payload["subtitle"], self.styles["subtitle"]),
            table,
            Spacer(1, 8 * mm),
        ]

    def _executive_summary(self, payload: dict[str, Any]) -> list[Any]:
        story = [Paragraph("Executive summary", self.styles["h1"])]
        for paragraph in payload["summary_paragraphs"]:
            story.append(Paragraph(paragraph, self.styles["body"]))
        return story

    def _kpi_block(self, payload: dict[str, Any]) -> list[Any]:
        cards = payload["kpis"][:8]
        if not cards:
            return []
        cells: list[list[Any]] = [[], []]
        for card in cards[:4]:
            cells[0].append(self._kpi_cell(card))
        for card in cards[4:8]:
            cells[1].append(self._kpi_cell(card))
        while len(cells[1]) < len(cells[0]):
            cells[1].append("")
        rows = [row for row in cells if any(c != "" for c in row)]
        table = Table(rows, colWidths=[43.5 * mm] * 4, rowHeights=[20 * mm] * len(rows))
        table.setStyle(
            TableStyle(
                [
                    ("BOX", (0, 0), (-1, -1), 0.6, LINE),
                    ("INNERGRID", (0, 0), (-1, -1), 0.5, LINE),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return [Spacer(1, 3 * mm), table, Spacer(1, 5 * mm)]

    def _kpi_cell(self, card: dict[str, Any]) -> Table:
        change = card.get("change_text") or ""
        colour = {"up": SUCCESS, "down": DANGER}.get(card.get("direction", ""), MUTED)
        # ReportLab's mini-markup needs a '#'-prefixed hex triplet; Color.hexval()
        # returns the Python literal form ('0xrrggbb'), so it is reformatted here.
        hex_colour = "#" + colour.hexval()[2:]
        caption = (
            f'<font color="{hex_colour}">{change}</font>'
            if change
            else f'<font color="#94A3B8">{card.get("sublabel", "")}</font>'
        )
        inner = Table(
            [
                [Paragraph(card["label"].upper(), self.styles["kpi_label"])],
                [Paragraph(card["value_text"], self.styles["kpi_value"])],
                [Paragraph(caption, self.styles["kpi_label"])],
            ],
            colWidths=[41 * mm],
        )
        inner.setStyle(
            TableStyle(
                [
                    ("TOPPADDING", (0, 0), (-1, -1), 1),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ]
            )
        )
        return inner

    def _chart_section(
        self, heading: str, image_bytes: bytes, caption: str, *, width: float = 174 * mm
    ) -> list[Any]:
        if not image_bytes:
            return []
        image = Image(io.BytesIO(image_bytes))
        ratio = image.imageHeight / image.imageWidth
        image.drawWidth = width
        image.drawHeight = width * ratio
        return [
            KeepTogether(
                [
                    Paragraph(heading, self.styles["h2"]),
                    image,
                    Paragraph(caption, self.styles["small"]),
                    Spacer(1, 5 * mm),
                ]
            )
        ]

    def _table(self, headers: list[str], rows: list[list[str]], widths: list[float]) -> Table:
        header_cells = [Paragraph(h, self.styles["cell_head"]) for h in headers]
        body = [
            [
                Paragraph(str(cell), self.styles["cell_right"] if index > 0 else self.styles["cell"])
                for index, cell in enumerate(row)
            ]
            for row in rows
        ]
        table = Table([header_cells] + body, colWidths=widths, repeatRows=1)
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), BRAND),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
            ("BOX", (0, 0), (-1, -1), 0.6, LINE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ]
        for index in range(1, len(body) + 1):
            if index % 2 == 0:
                style.append(("BACKGROUND", (0, index), (-1, index), SURFACE))
        table.setStyle(TableStyle(style))
        return table

    def _performance_table(self, payload: dict[str, Any]) -> list[Any]:
        rows = payload.get("performance_rows") or []
        if not rows:
            return []
        return [
            Paragraph("Performance against the previous period", self.styles["h2"]),
            self._table(
                ["Measure", "Current", "Previous", "Change"],
                rows,
                [56 * mm, 40 * mm, 40 * mm, 38 * mm],
            ),
            Spacer(1, 5 * mm),
        ]

    def _viability_section(self, payload: dict[str, Any]) -> list[Any]:
        assessment = payload.get("assessment")
        if not assessment:
            return [
                Paragraph("Viability assessment", self.styles["h1"]),
                Paragraph(
                    "No viability assessment has been produced for this business yet.",
                    self.styles["body"],
                ),
            ]
        rows = [
            ["Business health", f"{assessment['health_score']:.1f} / 100", assessment["band"].replace("_", " ").title()],
            ["Viability", f"{assessment['viability_score']:.1f} / 100", ""],
            ["Risk exposure", f"{assessment['risk_score']:.1f} / 100", ""],
            ["Financial stability", f"{assessment['financial_stability_score']:.1f} / 100", ""],
            ["Growth", f"{assessment['growth_score']:.1f} / 100", ""],
            ["Operational execution", f"{assessment['operational_score']:.1f} / 100", ""],
            ["Market position", f"{assessment['market_score']:.1f} / 100", ""],
            ["Management discipline", f"{assessment['management_score']:.1f} / 100", ""],
        ]
        if assessment.get("survival_probability_12m") is not None:
            rows.append(
                ["Modelled survival probability",
                 f"{assessment['survival_probability_12m'] * 100:.0f}%", "next 90 days"]
            )
        return [
            Paragraph("Viability assessment", self.styles["h1"]),
            Paragraph(assessment["summary"], self.styles["body"]),
            Spacer(1, 2 * mm),
            self._table(["Dimension", "Score", "Band"], rows, [80 * mm, 50 * mm, 44 * mm]),
            Spacer(1, 5 * mm),
        ]

    def _components_table(self, payload: dict[str, Any]) -> list[Any]:
        components = payload.get("components") or []
        if not components:
            return []
        rows = [
            [c["label"], f"{c['score']:.0f}", c["value_text"], c["benchmark_text"]]
            for c in components[:16]
        ]
        return [
            Paragraph("Scored indicators", self.styles["h2"]),
            self._table(
                ["Indicator", "Score", "Value", "Benchmark"],
                rows,
                [76 * mm, 22 * mm, 38 * mm, 38 * mm],
            ),
            Spacer(1, 5 * mm),
        ]

    def _forecast_section(self, payload: dict[str, Any]) -> list[Any]:
        forecast = payload.get("forecast")
        if not forecast:
            return [
                Paragraph("Demand forecast", self.styles["h1"]),
                Paragraph("No forecast has been generated for this business yet.", self.styles["body"]),
            ]
        rows = [
            ["Horizon", f"{forecast['horizon_days']} days", ""],
            ["Projected total", forecast["predicted_total_text"], forecast["change_text"]],
            ["Daily average", forecast["daily_average_text"], ""],
            ["Prediction interval",
             f"{forecast['lower_total_text']} – {forecast['upper_total_text']}",
             f"{forecast['confidence']:.0f}% confidence"],
            ["Peak day", forecast["peak_text"], ""],
            ["Model", forecast["kernel"].replace("_", " ").title(),
             f"{forecast['accuracy']:.0f}% validated accuracy"],
        ]
        return [
            Paragraph("Demand forecast", self.styles["h1"]),
            Paragraph(forecast["narrative"], self.styles["body"]),
            Spacer(1, 2 * mm),
            self._table(["Measure", "Value", "Note"], rows, [46 * mm, 68 * mm, 60 * mm]),
            Spacer(1, 5 * mm),
        ]

    def _seasonality_section(self, payload: dict[str, Any]) -> list[Any]:
        factors = payload.get("seasonal_factors") or []
        if not factors:
            return []
        rows = [
            [f["name"], f"{f['uplift_pct']:+.0f}%", f"{f['start']} – {f['end']}", f["region"].title()]
            for f in factors[:10]
        ]
        return [
            Paragraph("Localised seasonal factors", self.styles["h2"]),
            Paragraph(
                "These are the Zambian ceremonies, public holidays and agricultural events that the "
                "forecasting model applied to this business's region and sector over the projection "
                "window.",
                self.styles["body"],
            ),
            self._table(
                ["Event", "Demand impact", "Window", "Region"],
                rows,
                [64 * mm, 30 * mm, 48 * mm, 32 * mm],
            ),
            Spacer(1, 5 * mm),
        ]

    def _risk_section(self, payload: dict[str, Any]) -> list[Any]:
        alerts = payload.get("alerts") or []
        if not alerts:
            return [
                Paragraph("Risk register", self.styles["h1"]),
                Paragraph("No open risks were flagged for this business.", self.styles["body"]),
            ]
        rows = [
            [a["title"], a["severity"].title(), a["category"].replace("_", " ").title()]
            for a in alerts[:12]
        ]
        story = [
            Paragraph("Risk register", self.styles["h1"]),
            self._table(["Finding", "Severity", "Category"], rows, [104 * mm, 34 * mm, 36 * mm]),
            Spacer(1, 3 * mm),
        ]
        for alert in alerts[:5]:
            story.append(Paragraph(f"<b>{alert['title']}</b>", self.styles["h2"]))
            story.append(Paragraph(alert["message"], self.styles["body"]))
            if alert.get("recommendation"):
                story.append(
                    Paragraph(f"<b>Recommended action:</b> {alert['recommendation']}", self.styles["body"])
                )
        story.append(Spacer(1, 4 * mm))
        return story

    def _recommendations(self, payload: dict[str, Any]) -> list[Any]:
        recommendations = payload.get("recommendations") or []
        if not recommendations:
            return []
        story = [Paragraph("Prioritised recommendations", self.styles["h1"])]
        rows = [
            [
                str(r["priority"]),
                r["action"],
                r["impact"].title(),
                r["effort"].title(),
            ]
            for r in recommendations
        ]
        story.append(
            self._table(["#", "Action", "Impact", "Effort"], rows, [12 * mm, 108 * mm, 27 * mm, 27 * mm])
        )
        story.append(Spacer(1, 3 * mm))
        for item in recommendations:
            story.append(Paragraph(f"<b>{item['priority']}. {item['action']}</b>", self.styles["h2"]))
            story.append(Paragraph(item["detail"], self.styles["body"]))
            story.append(Paragraph(f"<i>Evidence:</i> {item['evidence']}", self.styles["small"]))
            story.append(Spacer(1, 2.5 * mm))
        return story

    def _methodology(self, payload: dict[str, Any]) -> list[Any]:
        return [
            PageBreak(),
            Paragraph("Methodology and data provenance", self.styles["h1"]),
            Paragraph(payload["methodology"], self.styles["body"]),
            Spacer(1, 3 * mm),
            self._table(
                ["Component", "Detail"],
                payload["methodology_rows"],
                [56 * mm, 118 * mm],
            ),
            Spacer(1, 4 * mm),
            Paragraph(
                "This report was produced automatically by ZamPredict from the transactional records "
                "held for this business. Figures are stated in Zambian kwacha unless otherwise "
                "indicated. Forecast intervals express statistical uncertainty in the model and do "
                "not account for structural shocks outside the observed history.",
                self.styles["small"],
            ),
        ]
