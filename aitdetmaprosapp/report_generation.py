from io import BytesIO

from django.utils import timezone
from django.utils.html import escape
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    KeepInFrame,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


BACKGROUND = colors.HexColor("#0B0A10")
PANEL = colors.HexColor("#17141D")
PINK = colors.HexColor("#FF79B8")
TEXT = colors.HexColor("#FFF7ED")
MUTED = colors.HexColor("#C4B9C8")
GREEN = colors.HexColor("#83EDAF")
ALERT = colors.HexColor("#FF9CAE")


def _paragraph(value, style):
    content = escape(str(value if value not in (None, "") else "Not provided"))
    return Paragraph(content.replace("\n", "<br/>"), style)


def build_machine_analysis_pdf(
    analysis,
    technician_name,
    company_name,
    tester_details,
):
    output = BytesIO()
    tested_at = timezone.localtime(analysis.created_at)
    trained_at = timezone.localtime(analysis.model.trained_at)
    generated_at = timezone.localtime()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=22 * mm,
        bottomMargin=18 * mm,
        title=f"AITDETMAPROS - {analysis.machine.name} sound test",
        author="AITDETMAPROS",
    )

    base = getSampleStyleSheet()
    brand_style = ParagraphStyle(
        "ReportBrand",
        parent=base["Normal"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        textColor=PINK,
        alignment=TA_CENTER,
        spaceAfter=4,
    )
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=base["Title"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=21,
        textColor=TEXT,
        alignment=TA_CENTER,
        spaceAfter=5,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=base["Normal"],
        fontSize=8,
        leading=10,
        textColor=MUTED,
        alignment=TA_CENTER,
        spaceAfter=16,
    )
    heading_style = ParagraphStyle(
        "ReportSection",
        parent=base["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=11,
        textColor=PINK,
        alignment=TA_LEFT,
        spaceBefore=9,
        spaceAfter=7,
    )
    key_style = ParagraphStyle(
        "ReportKey",
        parent=base["Normal"],
        fontName="Helvetica-Bold",
        fontSize=7,
        leading=9,
        textColor=MUTED,
    )
    value_style = ParagraphStyle(
        "ReportValue",
        parent=base["Normal"],
        fontSize=7,
        leading=9,
        textColor=TEXT,
        wordWrap="CJK",
    )
    prediction_color = GREEN if analysis.prediction == "normal" else ALERT
    prediction_style = ParagraphStyle(
        "ReportPrediction",
        parent=base["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=15,
        leading=19,
        textColor=prediction_color,
        alignment=TA_CENTER,
    )

    def detail_table(rows):
        table = Table(
            [
                [_paragraph(label, key_style), _paragraph(value, value_style)]
                for label, value in rows
            ],
            colWidths=[43 * mm, 129 * mm],
            hAlign="LEFT",
        )
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), PANEL),
            ("ROWBACKGROUNDS", (0, 0), (-1, -1), [PANEL, colors.HexColor("#1D1923")]),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#493342")),
            ("INNERGRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#342A37")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        return table

    story = [
        _paragraph("AITDETMAPROS", brand_style),
        _paragraph("Machine Sound Test Report", title_style),
        _paragraph(
            f"Report #{analysis.pk} · Generated {generated_at:%d %b %Y, %H:%M %Z}",
            subtitle_style,
        ),
        _paragraph(analysis.get_prediction_display(), prediction_style),
        Spacer(1, 2 * mm),
        _paragraph("Machine Profile", heading_style),
        detail_table([
            ("Machine", analysis.machine.name),
            ("Description", analysis.machine.description),
            ("Maintenance Technician", technician_name),
            ("Company", company_name),
        ]),
        _paragraph("Test User Details", heading_style),
        detail_table(list(tester_details.items())),
        _paragraph("Test Result", heading_style),
        detail_table([
            ("Tested At", f"{tested_at:%d %b %Y, %H:%M %Z}"),
            ("Result", analysis.get_prediction_display()),
            ("Normal Score", f"{analysis.normal_percent}%"),
            ("Abnormal Score", f"{analysis.abnormal_percent}%"),
        ]),
        _paragraph("Model Details", heading_style),
        detail_table([
            ("Model Version", f"Version {analysis.model.version}"),
            ("Model Trained At", f"{trained_at:%d %b %Y, %H:%M %Z}"),
            ("Normal Training Recordings", analysis.model.normal_sample_count),
            ("Abnormal Training Recordings", analysis.model.abnormal_sample_count),
        ]),
        Spacer(1, 3 * mm),
        _paragraph(
            "AI-generated estimates are not calibrated probabilities, a safety certification, "
            "or a substitute for inspection by a qualified technician.",
            ParagraphStyle(
                "ReportDisclaimer",
                parent=value_style,
                fontSize=8,
                leading=12,
                textColor=MUTED,
                alignment=TA_CENTER,
            ),
        ),
    ]

    def draw_page(canvas, doc):
        canvas.saveState()
        width, height = A4
        canvas.setFillColor(BACKGROUND)
        canvas.rect(0, 0, width, height, fill=1, stroke=0)
        canvas.setFillColor(PINK)
        canvas.rect(0, height - 5 * mm, width, 5 * mm, fill=1, stroke=0)
        canvas.setStrokeColor(colors.HexColor("#493342"))
        canvas.line(18 * mm, 14 * mm, width - 18 * mm, 14 * mm)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, 9 * mm, "AITDETMAPROS · MACHINE SOUND ANALYSIS")
        canvas.drawRightString(width - 18 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    document.build(
        [KeepInFrame(document.width, document.height, story, mode="shrink")],
        onFirstPage=draw_page,
        onLaterPages=draw_page,
    )
    output.seek(0)
    return output
