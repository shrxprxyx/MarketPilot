"""The white-label report PDF and its logo (Part 5c). No database: the PDF is built from a snapshot
dict, and the logo is fetched through a mock transport."""

import io
from typing import Any

import httpx
import pytest
from PIL import Image
from pypdf import PdfReader

from app.audit.fetcher import UnsafeDestination
from app.reports import pdf as pdf_module
from app.reports.logo import LOGO_WARNING, fetch_logo
from app.reports.pdf import MAX_BYTES, Branding, PdfTooLarge, build_pdf

PRODUCT = b"MarketPilot"


def _delta(cur: float | None, prev: float | None) -> dict[str, float | None]:
    both = cur is not None and prev is not None
    return {
        "current": cur, "previous": prev,
        "delta": cur - prev if cur is not None and prev is not None else None,
        "delta_pct": round((cur - prev) / prev * 100, 1) if both and prev else None,  # type: ignore[operator]
    }


def _snapshot(client: str = "Acme Shoes") -> dict[str, Any]:
    return {
        "client": {"name": client, "website": "https://acme.example"},
        "period": {"start": "2026-11-01", "end": "2026-11-30",
                   "previous_start": "2026-10-01", "previous_end": "2026-10-31"},
        "summary": {"sentences": ["Sessions up 12.3% to 1,820 (was 1,620)."]},
        "audit": {"trend": [{"month": f"2026-{m:02d}", "score": 60 + m} for m in range(6, 12)],
                  "latest": 71, "previous": 70, "delta": _delta(71, 70)},
        "traffic": {"deltas": {"sessions": _delta(1820, 1620), "users": _delta(900, 950),
                               "conversions": _delta(None, 3)},
                    "channels": [{"channel": "Organic", "sessions": 900}],
                    "top_pages": [], "partial": False},
        "search": {"deltas": {"clicks": _delta(100, 80), "ctr": _delta(2.0, 2.1)},
                   "top_queries": [{"query": "shoes", "clicks": 10, "impressions": 100}],
                   "partial": False},
        "social": {"by_platform": [{"platform": "instagram", "handle": "@acme",
                                    "metrics": {"followers": _delta(100, 90)}}]},
        "content": {"counts": {"created": _delta(5, 3), "published": _delta(2, 0)},
                    "by_type": {}, "top_pieces": [{"title": "Spring post", "type": "blog",
                                                    "status": "published", "seo_score": 80,
                                                    "voice_score": None}]},
        "tasks": {"completed": _delta(2, 1), "on_time_rate": _delta(0.8, 0.6),
                  "median_cycle_hours": _delta(30, 40), "by_priority": {}},
        "next_month": {"month": "2026-12", "strategy_status": "approved", "summary": "Push video.",
                       "objectives": ["Grow followers"],
                       "upcoming_calendar_items": [{"date": "2026-12-02", "channel": "blog",
                                                    "topic": "Winter boots"}]},
        "warnings": ["Search was omitted."],
    }


def _insights(**over: Any) -> dict[str, Any]:
    return {
        "summary": "A strong month.", "summary_warnings": [],
        "wins": [{"text": "Sessions rose.", "metric": "traffic.sessions", "warnings": []}],
        "concerns": [], "next_steps": [], **over,
    }


def _png(size: tuple[int, int] = (200, 60)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(out, "PNG")
    return out.getvalue()


def _text(data: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)


# ---------- the PDF ----------


def test_a_report_is_a_pdf_under_the_cap_with_the_tenants_footer_and_no_product_name() -> None:
    branding = Branding("Pixel Agency", "#c2410c", "Pixel Agency, hello@pixel.example", _png())
    data = build_pdf(_snapshot(), _insights(), branding)
    assert data.startswith(b"%PDF") and len(data) < MAX_BYTES
    reader = PdfReader(io.BytesIO(data))
    assert "Pixel Agency, hello@pixel.example" in _text(data)
    assert PRODUCT not in data and PRODUCT.lower() not in data.lower()
    meta = reader.metadata
    assert meta is not None
    assert (meta.author, meta.creator, meta.producer) == ("Pixel Agency",) * 3
    assert PRODUCT.decode().lower() not in str(dict(meta)).lower()
    page_text = _text(data)
    assert "Page 1" in page_text and "Acme Shoes" in page_text


def test_the_on_time_share_is_written_as_a_percent_with_the_change_in_points() -> None:
    """The report page shows 66.7% and +16.7 pts for a share of 0.667 and a change of 0.167; the PDF
    must say the same, not 0.7 and +0.2."""
    snapshot = _snapshot()
    snapshot["tasks"]["on_time_rate"] = _delta(0.667, 0.5)
    text = _text(build_pdf(snapshot, _insights(), Branding("Pixel Agency")))
    line = " ".join(text[text.index("Completed on time"):].split("Median")[0].split())
    assert "66.7%" in line and "50%" in line and "+16.7 pts" in line
    assert " 0.7 " not in line and "+0.2 pts" not in line


def test_no_logo_or_colour_still_gives_a_valid_pdf_with_the_agency_name() -> None:
    data = build_pdf(_snapshot(), None, Branding("Pixel Agency"))
    assert data.startswith(b"%PDF")
    assert "Pixel Agency" in _text(data)  # the name stands in for the logo


@pytest.mark.parametrize("color", ["red", "#12345", "#gggggg", "javascript:1", ""])
def test_a_bad_colour_falls_back_to_the_default(color: str) -> None:
    assert build_pdf(_snapshot(), None, Branding("A", color)).startswith(b"%PDF")


def test_only_unflagged_insights_are_printed() -> None:
    flagged = {"text": "Revenue grew 47%.", "metric": "x", "warnings": ["The figure 47%"]}
    insights = _insights(wins=_insights()["wins"] + [flagged])
    text = _text(build_pdf(_snapshot(), insights, Branding("A")))
    assert "Sessions rose." in text and "Revenue grew 47%." not in text
    assert "A strong month." in text


def test_a_flagged_written_summary_falls_back_to_the_plain_sentences() -> None:
    insights = _insights(summary="Revenue doubled to 9,999.", summary_warnings=["flag"])
    text = _text(build_pdf(_snapshot(), insights, Branding("A")))
    assert "Revenue doubled" not in text
    assert "Sessions up 12.3% to 1,820" in text


def test_a_month_with_no_data_is_not_drawn_as_zero() -> None:
    text = _text(build_pdf(_snapshot(), None, Branding("A")))
    assert "No data" in text  # key events: no current month
    assert "+12.3%" in text and "-5.3%" in text  # the change always carries its sign
    assert "-0.1 pts" in text  # a rate moves in points


def test_hostile_text_is_printed_literally_and_cannot_break_the_layout() -> None:
    evil = "<b>Acme</b> </para> <font color='red'>& <img src='x'/>"
    snapshot = _snapshot(evil)
    snapshot["content"]["top_pieces"][0]["title"] = "</para><b>x"
    snapshot["warnings"] = ["<unterminated"]  # agency-only: never printed, whatever it holds
    insights = _insights(wins=[{"text": "<i>Up</i> </para>", "metric": "m", "warnings": []}])
    text = _text(build_pdf(snapshot, insights, Branding("<b>Pixel</b> </para>", None, "</para>")))
    assert evil in text and "<i>Up</i> </para>" in text


def test_the_agencys_warnings_are_never_printed() -> None:
    snapshot = _snapshot()
    snapshot["warnings"] = ["Search was omitted.", "Google rejected the request (403): internal"]
    text = _text(build_pdf(snapshot, None, Branding("A")))
    assert "omitted" not in text and "internal" not in text and "Left out" not in text


def test_a_pdf_over_the_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf_module, "MAX_BYTES", 100)
    with pytest.raises(PdfTooLarge):
        build_pdf(_snapshot(), None, Branding("A"))


def test_a_long_report_with_every_section_and_many_rows_builds() -> None:
    snapshot = _snapshot()
    snapshot["social"]["by_platform"] *= 4
    snapshot["search"]["top_queries"] *= 30
    snapshot["next_month"]["upcoming_calendar_items"] *= 30
    data = build_pdf(snapshot, _insights(), Branding("A", None, None, _png((1600, 400))))
    assert len(PdfReader(io.BytesIO(data)).pages) > 3


# ---------- the logo ----------


def _serve(body: bytes, content_type: str = "image/png", status: int = 200) -> dict[str, Any]:
    async def no_check(url: str) -> None:
        return None

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body, headers={"content-type": content_type})

    return {"transport": httpx.MockTransport(handler), "check": no_check}


async def test_a_png_logo_is_fetched() -> None:
    png = _png()
    assert await fetch_logo("https://agency.example/logo.png", **_serve(png)) == (png, None)


async def test_no_logo_set_is_not_a_warning() -> None:
    assert await fetch_logo(None) == (None, None)
    assert await fetch_logo("") == (None, None)


@pytest.mark.parametrize(
    ("body", "content_type", "status"),
    [
        (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml", 200),  # not supported
        (b"<html>not an image</html>", "image/png", 200),  # the bytes decide, not the header
        (b"\x89PNG garbage", "image/png", 200),
        (b"", "image/png", 200),
        (_png(), "image/png", 404),
        (b"x" * (2 * 1024 * 1024 + 1), "image/png", 200),  # over the 2 MB cap
        (_png((5000, 5000)), "image/png", 200),  # small file, huge bitmap
    ],
)
async def test_an_unusable_logo_gives_the_name_and_a_warning(
    body: bytes, content_type: str, status: int
) -> None:
    result = await fetch_logo("https://agency.example/logo", **_serve(body, content_type, status))
    assert result == (None, LOGO_WARNING)


async def test_a_logo_on_a_blocked_address_is_never_fetched() -> None:
    called = False

    async def refuse(url: str) -> None:
        raise UnsafeDestination("private")

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, content=_png(), headers={"content-type": "image/png"})

    result = await fetch_logo(
        "http://169.254.169.254/logo.png", transport=httpx.MockTransport(handler), check=refuse
    )
    assert result == (None, LOGO_WARNING) and not called
