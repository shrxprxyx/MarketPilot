"""The tenant's logo for the report PDF (FR-REP-04). Fetched once, while the PDF is built, never
when it is downloaded. The fetch goes through the SSRF-safe fetcher with a 2 MB cap and a 5 second
timeout. Only PNG and JPEG are accepted, judged by what the bytes are and not by what the server
says; an SVG can carry scripts and links, so it is refused. Anything else leaves the report to use
the agency name as text and a warning in the snapshot."""

import io
from typing import Any

from PIL import Image, UnidentifiedImageError

from app.audit.fetcher import SafeFetcher

MAX_BYTES = 2 * 1024 * 1024
TIMEOUT_SECONDS = 5.0
MAX_PIXELS = 16_000_000  # refuses a small file that expands into a huge bitmap
IMAGE_TYPES = ("image/png", "image/jpeg")
LOGO_WARNING = "The logo could not be used, so the agency name is shown instead."


def _is_usable(data: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            return image.format in ("PNG", "JPEG") and 0 < width * height <= MAX_PIXELS
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return False


async def fetch_logo(url: str | None, **fetcher_options: Any) -> tuple[bytes | None, str | None]:
    """The logo bytes and no warning, no logo and no warning when none is set, or no logo and
    LOGO_WARNING when one is set but cannot be used."""
    if not url:
        return None, None
    async with SafeFetcher(
        min_interval=0, timeout=TIMEOUT_SECONDS, max_bytes=MAX_BYTES, **fetcher_options
    ) as fetcher:
        result = await fetcher.fetch(url, types=IMAGE_TYPES)
    if result.error or result.status != 200 or not result.data or not _is_usable(result.data):
        return None, LOGO_WARNING
    return result.data, None
