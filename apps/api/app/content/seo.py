"""The SEO score (FR-CON-03): a weighted table of checks on a piece's title, meta description and
text, in code, so the same text always scores the same. Pure functions: no model, no database.

Each check earns between none and all of its weight, and carries a plain-words reason, because a
score is never shown without why. A blog post is scored on all nine checks; a social post on the
reduced set in `SOCIAL_WEIGHTS`. Weights in each table add up to 100, so a page that meets every
check scores exactly 100."""
import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

from app.content import platforms
from app.content.platforms import Platform

BLOG_WEIGHTS = {
    "keyword_in_title": 15,
    "keyword_in_intro": 10,
    "keyword_density": 10,
    "headings": 10,
    "meta_description": 10,
    "title_length": 10,
    "readability": 10,
    "length": 15,
    "internal_links": 10,
}
SOCIAL_WEIGHTS = {"keyword_in_text": 50, "readability": 30, "platform_fit": 20}

INTRO_WORDS = 100
DENSITY_MIN, DENSITY_MAX, DENSITY_ZERO = 0.5, 2.5, 5.0  # percent; above MAX the credit falls to 0
TITLE_CHARS = (30, 60)
META_CHARS = (120, 160)
BLOG_MIN_WORDS = 800
READABLE_FROM, READABLE_FULL = 30.0, 60.0  # Flesch reading ease: no credit at 30, full at 60
LINKS_FOR_FULL = 2

_WORD = re.compile(r"[A-Za-z0-9’']+")
_SENTENCE_END = re.compile(r"[.!?]+")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$", re.MULTILINE)
_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)[^)]*\)")
_MARKUP = re.compile(r"[#*_`>]|\[([^\]]*)\]\([^)]*\)")


@dataclass(frozen=True)
class SeoCheck:
    name: str
    weight: int
    earned: int
    reason: str


@dataclass
class SeoReport:
    score: int  # 0 to 100
    checks: list[SeoCheck]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _half_up(value: float) -> int:
    return int(value + 0.5)


def _words(text: str) -> list[str]:
    return _WORD.findall(text.replace("’", "'"))


def plain_text(text: str) -> str:
    return _MARKUP.sub(lambda m: m.group(1) or "", text)


def _count(keyword: str, text: str) -> int:
    pattern = r"(?<!\w)" + r"\s+".join(map(re.escape, keyword.lower().split())) + r"(?!\w)"
    return len(re.findall(pattern, text.lower().replace("’", "'")))


def _syllables(word: str) -> int:
    groups = re.findall(r"[aeiouy]+", word.lower())
    count = len(groups) - (1 if word.lower().endswith("e") and len(groups) > 1 else 0)
    return max(count, 1)


def _reading_ease(text: str) -> float | None:
    words = _words(text)
    sentences = [s for s in _SENTENCE_END.split(text) if _words(s)]
    if not words or not sentences:
        return None
    syllables = sum(_syllables(w) for w in words)
    return 206.835 - 1.015 * len(words) / len(sentences) - 84.6 * syllables / len(words)


def _in_range(value: int, low_high: tuple[int, int]) -> bool:
    return low_high[0] <= value <= low_high[1]


def _readability(text: str) -> tuple[float, str]:
    ease = _reading_ease(text)
    if ease is None:
        return 0.0, "There is no text to read."
    fraction = min(max((ease - READABLE_FROM) / (READABLE_FULL - READABLE_FROM), 0.0), 1.0)
    verdict = "easy to read" if fraction == 1.0 else "harder to read than it needs to be"
    return fraction, f"Reading ease is {ease:.0f} (60 or more is easy): {verdict}."


def _density(keyword: str, plain: str) -> tuple[float, str]:
    total = len(_words(plain))
    if total == 0:
        return 0.0, "There is no text."
    percent = _count(keyword, plain) * len(keyword.split()) / total * 100
    shown = f"The keyword makes up {percent:.1f}% of the words"
    if percent < DENSITY_MIN:
        return percent / DENSITY_MIN, f"{shown}; use it more, up to {DENSITY_MAX}%."
    if percent <= DENSITY_MAX:
        return 1.0, f"{shown}, within {DENSITY_MIN}% to {DENSITY_MAX}%."
    fraction = max((DENSITY_ZERO - percent) / (DENSITY_ZERO - DENSITY_MAX), 0.0)
    return fraction, f"{shown}, which reads as keyword stuffing; stay under {DENSITY_MAX}%."


def _headings(keyword: str, text: str) -> tuple[float, str]:
    subs = [t for level, t in _HEADING.findall(text) if len(level) >= 2]
    if not subs:
        return 0.0, "There are no subheadings."
    fraction = 0.5 if len(subs) >= 2 else 0.25
    if any(_count(keyword, t) for t in subs):
        return fraction + 0.5, f"{len(subs)} subheading(s), and one has the keyword."
    return fraction, f"{len(subs)} subheading(s), but none has the keyword."


def _meta(keyword: str, meta: str) -> tuple[float, str]:
    if not meta.strip():
        return 0.0, "There is no meta description."
    size = len(meta.strip())
    fraction = 0.5 if _in_range(size, META_CHARS) else 0.25
    fit = "within" if fraction == 0.5 else "outside"
    shown = f"{size} characters ({fit} {META_CHARS[0]} to {META_CHARS[1]})"
    if _count(keyword, meta):
        return fraction + 0.5, f"{shown}, with the keyword."
    return fraction, f"{shown}, without the keyword."


def _is_internal(url: str, site_host: str | None) -> bool:
    parsed = urlparse(url)
    if not parsed.scheme and not parsed.netloc:
        return url.startswith("/")
    if not site_host:
        return False
    return (parsed.hostname or "").removeprefix("www.") == site_host.removeprefix("www.")


def _links(text: str, site_host: str | None) -> tuple[float, str]:
    found = sum(1 for url in _LINK.findall(text) if _is_internal(url, site_host))
    reason = f"{found} link(s) to the client's own pages (aim for {LINKS_FOR_FULL})."
    return min(found / LINKS_FOR_FULL, 1.0), reason


def _blog_checks(
    title: str, meta: str, body: str, keyword: str, site_host: str | None
) -> dict[str, tuple[float, str]]:
    plain = plain_text(body)
    words = _words(plain)
    intro = " ".join(words[:INTRO_WORDS])
    title_size = len(title.strip())
    title_fit = 1.0 if _in_range(title_size, TITLE_CHARS) else (0.5 if title_size else 0.0)
    return {
        "keyword_in_title": (
            (1.0, "The keyword is in the title.")
            if _count(keyword, title)
            else (0.0, "The keyword is not in the title.")
        ),
        "keyword_in_intro": (
            (1.0, f"The keyword is in the first {INTRO_WORDS} words.")
            if _count(keyword, intro)
            else (0.0, f"The keyword is not in the first {INTRO_WORDS} words.")
        ),
        "keyword_density": _density(keyword, plain),
        "headings": _headings(keyword, body),
        "meta_description": _meta(keyword, meta),
        "title_length": (
            title_fit,
            f"The title is {title_size} characters ({TITLE_CHARS[0]} to {TITLE_CHARS[1]} is best).",
        ),
        "readability": _readability(plain),
        "length": (
            min(len(words) / BLOG_MIN_WORDS, 1.0),
            f"{len(words)} words (aim for {BLOG_MIN_WORDS} or more).",
        ),
        "internal_links": _links(body, site_host),
    }


def _social_checks(
    body: str, keyword: str, platform: Platform | None
) -> dict[str, tuple[float, str]]:
    issues = platforms.problems(platform, body) if platform else []
    return {
        "keyword_in_text": (
            (1.0, "The keyword is in the post.")
            if _count(keyword, body)
            else (0.0, "The keyword is not in the post.")
        ),
        "readability": _readability(plain_text(body)),
        "platform_fit": (
            (0.0, "; ".join(issues)) if issues else (1.0, "The post fits the platform's rules.")
        ),
    }


def score_seo(
    *,
    keyword: str,
    title: str,
    body: str,
    meta_description: str = "",
    platform: Platform | None = None,
    site_host: str | None = None,
) -> SeoReport:
    """Score a piece. Pass `platform` for a social post, leave it out for a blog post; `site_host`
    is the client's own domain, so a link to it counts as an internal link."""
    social = platform is not None
    weights = SOCIAL_WEIGHTS if social else BLOG_WEIGHTS
    results = (
        _social_checks(body, keyword, platform)
        if social
        else _blog_checks(title, meta_description, body, keyword, site_host)
    )
    checks = [
        SeoCheck(name, weight, _half_up(weight * results[name][0]), results[name][1])
        for name, weight in weights.items()
    ]
    return SeoReport(score=sum(c.earned for c in checks), checks=checks)
