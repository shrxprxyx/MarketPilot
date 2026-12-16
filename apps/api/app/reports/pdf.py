"""The white-label report PDF (FR-REP-04, decision D7). Built from the stored snapshot and insights
with ReportLab, in memory, in the worker, so the PDF can never disagree with the page. The look
comes only from the tenant: logo, colour and footer. Nothing in the file names this product,
including the metadata, whose Creator and Producer are the tenant's name. Each chart is followed by
a table of its numbers, so the PDF reads in grayscale and with a screen reader. The snapshot's
warnings are notes for the agency and may quote internal errors, so they are never printed.

Text in the snapshot and insights came from outside (client names, page titles, queries, model
output), and Paragraph reads a tag syntax, so every string is escaped before it is used. The fonts
are the built-in Helvetica; text outside Latin scripts would need an embedded font (a known gap)."""

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from xml.sax.saxutils import escape

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable,
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

MAX_BYTES = 5 * 1024 * 1024
DEFAULT_COLOR = "#1f3a5f"
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
CONTENT_WIDTH = A4[0] - 40 * mm
GREY = colors.HexColor("#9ca3af")

# Metrics in the order the page shows them: (key, label, kind). "rate" values are already percents;
# "share" values are a fraction of 1 (0.667 is 66.7%), as the report page treats them.
TRAFFIC = (("sessions", "Sessions", ""), ("users", "Users", ""), ("conversions", "Key events", ""))
SEARCH = (
    ("clicks", "Clicks", ""), ("impressions", "Impressions", ""),
    ("ctr", "Click-through rate", "rate"), ("position", "Average position", ""),
)
SOCIAL = (
    ("followers", "Followers", ""), ("posts", "Posts", ""), ("impressions", "Impressions", ""),
    ("reach", "Reach", ""), ("engagements", "Engagements", ""),
    ("engagement_rate", "Engagement rate", "rate"),
)
CONTENT = (("created", "Created", ""), ("approved", "Approved", ""), ("published", "Published", ""))
TASKS = (
    ("completed", "Tasks completed", ""), ("on_time_rate", "Completed on time", "share"),
    ("median_cycle_hours", "Median hours to complete", ""),
)
INSIGHT_GROUPS = (("wins", "Wins"), ("concerns", "Concerns"), ("next_steps", "Next steps"))


class PdfTooLarge(Exception):
    pass


@dataclass(frozen=True)
class Branding:
    """What the tenant sets: its name (also the PDF's author), colour, footer and logo bytes."""

    name: str
    color: str | None = None
    footer: str | None = None
    logo: bytes | None = None


def _text(value: Any) -> str:
    return escape(_CONTROL.sub(" ", str(value)))


def _num(value: float | None) -> str:
    if value is None:
        return "No data"
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.1f}"


def _value(value: float | None, kind: str) -> str:
    """A metric's number as the page writes it: a share is shown as a percent."""
    if kind == "share" and value is not None:
        return f"{_num(value * 100)}%"
    return _num(value)


def _change(delta: dict[str, Any], kind: str) -> str:
    """The change with its sign, so colour is never the only signal."""
    if delta["current"] is None or delta["previous"] is None:
        return "No data"
    if delta["delta"] == 0:
        return "No change"
    if kind == "share":
        return f"{delta['delta'] * 100:+,.1f} pts"
    if kind == "rate" or delta["delta_pct"] is None:
        unit = " pts" if kind == "rate" else ""
        return f"{delta['delta']:+,.1f}{unit}"
    return f"{delta['delta_pct']:+,.1f}%"


class _Styles:
    def __init__(self, color: colors.Color) -> None:
        base = getSampleStyleSheet()["BodyText"]
        self.color = color
        self.body = ParagraphStyle("body", parent=base, fontSize=9.5, leading=13)
        self.small = ParagraphStyle("small", parent=self.body, fontSize=8, leading=10)
        self.title = ParagraphStyle(
            "title", parent=base, fontName="Helvetica-Bold", fontSize=22, leading=26,
            textColor=color,
        )
        self.h2 = ParagraphStyle(
            "h2", parent=base, fontName="Helvetica-Bold", fontSize=13, leading=16,
            textColor=color, spaceBefore=14, spaceAfter=6, keepWithNext=1,
        )
        self.h3 = ParagraphStyle(
            "h3", parent=base, fontName="Helvetica-Bold", fontSize=10, leading=13,
            spaceBefore=8, spaceAfter=3, keepWithNext=1,
        )


def _table(rows: Sequence[Sequence[str]], styles: _Styles, widths: Sequence[float]) -> Table:
    """A header row and body rows of plain strings, wrapped so long text stays on the page."""
    cells = [
        [Paragraph(_text(c), styles.small) for c in row] for row in rows
    ]
    table = Table(cells, colWidths=list(widths), repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")),
        ("LINEBELOW", (0, 0), (-1, 0), 0.75, styles.color),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, GREY),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return table


def _compare_chart(rows: list[tuple[str, float, float]], styles: _Styles) -> Drawing | None:
    """This month against last month, grouped bars. A metric with a month missing is left out of
    the chart (it would draw as zero) and stays in the table beside it."""
    if not rows:
        return None
    drawing = Drawing(CONTENT_WIDTH, 150)
    chart = VerticalBarChart()
    chart.x, chart.y, chart.width, chart.height = 40, 25, CONTENT_WIDTH - 60, 110
    chart.data = [[r[1] for r in rows], [r[2] for r in rows]]
    chart.categoryAxis.categoryNames = [r[0] for r in rows]
    chart.categoryAxis.labels.fontSize = 7
    chart.valueAxis.labels.fontSize = 7
    chart.valueAxis.valueMin = 0
    chart.bars[0].fillColor, chart.bars[1].fillColor = styles.color, GREY
    drawing.add(chart)
    # A legend, so a month at zero (an invisible bar) is still told apart from the other.
    for x, fill, label in (
        (CONTENT_WIDTH - 150, styles.color, "This month"),
        (CONTENT_WIDTH - 75, GREY, "Last month"),
    ):
        drawing.add(Rect(x, 140, 7, 7, fillColor=fill, strokeColor=None))
        drawing.add(String(x + 10, 140, label, fontSize=7))
    return drawing


def _line_chart(points: list[tuple[str, float]], styles: _Styles) -> Drawing:
    drawing = Drawing(CONTENT_WIDTH, 150)
    chart = HorizontalLineChart()
    chart.x, chart.y, chart.width, chart.height = 40, 25, CONTENT_WIDTH - 60, 110
    chart.data = [[p[1] for p in points]]
    chart.categoryAxis.categoryNames = [p[0] for p in points]
    chart.categoryAxis.labels.fontSize = 7
    chart.valueAxis.labels.fontSize = 7
    chart.valueAxis.valueMin, chart.valueAxis.valueMax = 0, 100
    chart.lines[0].strokeColor = styles.color
    chart.lines[0].strokeWidth = 2
    drawing.add(chart)
    return drawing


def _comparison(
    title: str, metrics: Sequence[tuple[str, str, str]], deltas: dict[str, Any],
    chart_keys: Sequence[str], styles: _Styles,
) -> list[Flowable]:
    """A chart of this month against last, then every metric in a table with its change."""
    shown = [m for m in metrics if m[0] in deltas]
    chart = _compare_chart(
        [
            (label, deltas[key]["current"], deltas[key]["previous"])
            for key, label, _ in shown
            if key in chart_keys
            and deltas[key]["current"] is not None and deltas[key]["previous"] is not None
        ],
        styles,
    )
    rows = [["Metric", "This month", "Last month", "Change"]] + [
        [label, _value(deltas[key]["current"], kind), _value(deltas[key]["previous"], kind),
         _change(deltas[key], kind)]
        for key, label, kind in shown
    ]
    out: list[Flowable] = [Paragraph(_text(title), styles.h3)]
    if chart is not None:
        out.append(chart)
    out.append(_table(rows, styles, [CONTENT_WIDTH * f for f in (0.4, 0.2, 0.2, 0.2)]))
    return out


def _bullets(items: Sequence[str], styles: _Styles) -> list[Flowable]:
    return [Paragraph(f"&bull; {_text(i)}", styles.body) for i in items]


def _insight_flowables(insights: dict[str, Any] | None, styles: _Styles) -> list[Flowable]:
    """Only insights with no flagged figure are printed; the page shows all, with the flag."""
    if not insights:
        return []
    out: list[Flowable] = []
    for key, heading in INSIGHT_GROUPS:
        texts = [i["text"] for i in insights.get(key, []) if not i.get("warnings")]
        if texts:
            out += [Paragraph(heading, styles.h3), *_bullets(texts, styles)]
    return out


def _sections(
    snapshot: dict[str, Any], insights: dict[str, Any] | None, s: _Styles
) -> list[Flowable]:
    out: list[Flowable] = []

    def section(title: str, *parts: Sequence[Flowable]) -> None:
        out.append(Paragraph(_text(title), s.h2))
        for part in parts:
            out.extend(part)

    if "summary" in snapshot or insights:
        if insights and not insights.get("summary_warnings"):
            sentences = [insights["summary"]]
        else:  # no insights, or the written summary quotes a figure that is not in the data
            sentences = snapshot.get("summary", {}).get("sentences", [])
        section(
            "Executive summary",
            _bullets(sentences, s) or [Paragraph("Nothing to compare with last month.", s.body)],
            _insight_flowables(insights, s),
        )
    if audit := snapshot.get("audit"):
        trend = [(p["month"], p["score"]) for p in audit["trend"]]
        section(
            "Audit score trend",
            [_line_chart(trend, s)] if len(trend) > 1 else [],
            [_table([["Month", "Score"], *[[m, str(v)] for m, v in trend]], s,
                    [CONTENT_WIDTH * 0.5, CONTENT_WIDTH * 0.5])],
        )
    if traffic := snapshot.get("traffic"):
        parts = [_comparison("This month against last month", TRAFFIC, traffic["deltas"],
                             ["sessions", "users", "conversions"], s)]
        if traffic["channels"]:
            rows = [["Channel", "Sessions"]] + [[c["channel"], _num(c["sessions"])]
                                                  for c in traffic["channels"]]
            parts.append([Paragraph("Sessions by channel", s.h3),
                          _table(rows, s, [CONTENT_WIDTH * 0.7, CONTENT_WIDTH * 0.3])])
        section("Traffic", *parts)
    if search := snapshot.get("search"):
        parts = [_comparison("This month against last month", SEARCH, search["deltas"],
                             ["clicks", "impressions"], s)]
        if search["top_queries"]:
            rows = [["Query", "Clicks", "Impressions"]] + [
                [q["query"], _num(q["clicks"]), _num(q["impressions"])]
                for q in search["top_queries"]
            ]
            parts.append([Paragraph("Top queries", s.h3),
                          _table(rows, s, [CONTENT_WIDTH * f for f in (0.6, 0.2, 0.2)])])
        section("Search performance", *parts)
    if social := snapshot.get("social"):
        section("Social", *[
            _comparison(f"{a['platform'].title()} · {a['handle']}", SOCIAL, a["metrics"],
                        ["followers", "posts", "engagements"], s)
            for a in social["by_platform"]
        ])
    if content := snapshot.get("content"):
        parts = [_comparison("This month against last month", CONTENT, content["counts"],
                             ["created", "approved", "published"], s)]
        if content["top_pieces"]:
            rows = [["Title", "Type", "Status", "SEO score"]] + [
                [p["title"], p["type"], p["status"], _num(p["seo_score"])]
                for p in content["top_pieces"]
            ]
            parts.append([Paragraph("Top pieces", s.h3),
                          _table(rows, s, [CONTENT_WIDTH * f for f in (0.5, 0.15, 0.2, 0.15)])])
        section("Content", *parts)
    if tasks := snapshot.get("tasks"):
        section("Tasks", _comparison("This month against last month", TASKS, tasks, [], s))
    if upcoming := snapshot.get("next_month"):
        parts = [_bullets(upcoming["objectives"], s)]
        if upcoming["upcoming_calendar_items"]:
            rows = [["Date", "Channel", "Topic"]] + [
                [i["date"], i["channel"], i["topic"]] for i in upcoming["upcoming_calendar_items"]
            ]
            parts.append([Spacer(1, 4),
                          _table(rows, s, [CONTENT_WIDTH * f for f in (0.2, 0.2, 0.6)])])
        section(f"Next month: {upcoming['month']}", [Paragraph(_text(upcoming["summary"]), s.body)],
                *parts)
    return out


def _header(snapshot: dict[str, Any], branding: Branding, s: _Styles) -> list[Flowable]:
    period = snapshot["period"]
    out: list[Flowable] = []
    if branding.logo:
        logo = Image(io.BytesIO(branding.logo))
        scale = min(1.0, 18 * mm / logo.imageHeight, 60 * mm / logo.imageWidth)
        logo.drawWidth, logo.drawHeight = logo.imageWidth * scale, logo.imageHeight * scale
        logo.hAlign = "LEFT"
        out.append(logo)
    else:
        out.append(Paragraph(_text(branding.name), s.h3))
    out += [
        Spacer(1, 8),
        Paragraph("Monthly marketing report", s.title),
        Paragraph(_text(snapshot["client"]["name"]), s.h3),
        Paragraph(f"{_text(period['start'])} to {_text(period['end'])}", s.body),
    ]
    return out


def build_pdf(
    snapshot: dict[str, Any], insights: dict[str, Any] | None, branding: Branding
) -> bytes:
    """Raises PdfTooLarge past the 5 MB cap."""
    color = colors.HexColor(branding.color if branding.color and _HEX.match(branding.color)
                            else DEFAULT_COLOR)
    styles = _Styles(color)
    footer = _CONTROL.sub(" ", branding.footer or "")[:300]

    def on_page(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setStrokeColor(color)
        canvas.setLineWidth(0.75)
        canvas.line(20 * mm, 16 * mm, A4[0] - 20 * mm, 16 * mm)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#374151"))
        canvas.drawString(20 * mm, 11 * mm, footer[:110])
        canvas.drawRightString(A4[0] - 20 * mm, 11 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buffer = io.BytesIO()
    name = _CONTROL.sub(" ", branding.name)
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
        bottomMargin=24 * mm, title=f"Monthly report: {snapshot['client']['name']}"[:200],
        author=name, creator=name, producer=name, subject="Monthly marketing report",
    )
    doc.build(
        [KeepTogether(_header(snapshot, branding, styles)), *_sections(snapshot, insights, styles)],
        onFirstPage=on_page, onLaterPages=on_page,
    )
    data = buffer.getvalue()
    buffer.close()
    if len(data) > MAX_BYTES:
        raise PdfTooLarge
    return data
