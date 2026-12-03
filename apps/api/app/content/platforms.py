"""What each social platform accepts (FR-CON-01), in one table so a changed rule is a one-line
fix. The limits are enforced in code: an over-long reply is asked again with the measured length
(`problems`), and `fit` is the last resort so a request never fails on length alone.

Limits checked in December 2026 against platform guidance and vendor references:
X 280 characters (the free-account limit; Premium accounts can write longer), LinkedIn 3,000,
Instagram captions 2,200, Facebook posts 63,206. Instagram began capping a post at five hashtags
on 19 December 2025 (reports differ on whether it is enforced or advised), so five is used:
valid under either rule.
"""
import re
from dataclasses import dataclass

# X counts every link as 23 characters, whatever its length.
X_LINK_LENGTH = 23
_LINK = re.compile(r"https?://\S+")
_HASHTAG = re.compile(r"(?<![\w&])#\w+")
ELLIPSIS = "…"


@dataclass(frozen=True)
class Platform:
    name: str
    label: str
    limit: int  # the most characters a post may have; enforced
    aim: int | None  # what to aim for, when the limit is far above a good post; only prompted
    max_hashtags: int | None  # enforced when set
    notes: str  # format guidance for the prompt


PLATFORMS: dict[str, Platform] = {
    p.name: p
    for p in (
        Platform(
            "x", "X", 280, None, None,
            "One short, punchy post. At most two short hashtags, no long list of them.",
        ),
        Platform(
            "linkedin", "LinkedIn", 3000, None, None,
            "A strong first line that makes people open the post, then short paragraphs "
            "separated by blank lines. Professional but human. At most five hashtags, at the end.",
        ),
        Platform(
            "facebook", "Facebook", 63206, 500, None,
            "Conversational and friendly. Aim for under 500 characters; ask a question or "
            "invite a comment. At most three hashtags.",
        ),
        Platform(
            "instagram", "Instagram", 2200, None, 5,
            "A caption that works with a photo or video: a hook in the first line, then the "
            "message, then the hashtags together at the end.",
        ),
    )
}


def platform_for(name: str) -> Platform:
    try:
        return PLATFORMS[name]
    except KeyError:
        known = ", ".join(PLATFORMS)
        raise ValueError(f"Unknown platform '{name}'. Use one of: {known}.") from None


def measure(platform: Platform, text: str) -> int:
    """The length the platform counts: characters, with each link on X counted as 23."""
    if platform.name == "x":
        text = _LINK.sub("x" * X_LINK_LENGTH, text)
    return len(text)


def count_hashtags(text: str) -> int:
    return len(_HASHTAG.findall(text))


def problems(platform: Platform, text: str) -> list[str]:
    """What is wrong with a post, worded for the model that wrote it. Empty means it fits."""
    found = []
    length = measure(platform, text)
    if length > platform.limit:
        found.append(
            f"The {platform.label} post is {length} characters; {platform.label} allows "
            f"{platform.limit}. Shorten it by at least {length - platform.limit} characters"
        )
    tags = count_hashtags(text)
    if platform.max_hashtags is not None and tags > platform.max_hashtags:
        found.append(
            f"The {platform.label} post has {tags} hashtags; use at most {platform.max_hashtags}"
        )
    return found


def _drop_extra_hashtags(text: str, keep: int) -> str:
    """Remove hashtags beyond the first `keep`, from the end, and tidy the spaces left behind."""
    spans = [m.span() for m in _HASHTAG.finditer(text)][keep:]
    for start, end in reversed(spans):
        text = text[:start] + text[end:]
    return re.sub(r"[ \t]+(\n|$)", r"\1", re.sub(r"[ \t]{2,}", " ", text)).rstrip()


def _cut(platform: Platform, text: str) -> str:
    """The longest start of `text`, ended on a word and marked with an ellipsis, that fits."""
    cut = text
    while measure(platform, cut + ELLIPSIS) > platform.limit and cut:
        over = measure(platform, cut + ELLIPSIS) - platform.limit
        cut = cut[: max(0, len(cut) - over)]
    # End on a word when there is one close by, not halfway through it.
    space = cut.rfind(" ")
    if space > len(cut) * 0.8:
        cut = cut[:space]
    return cut.rstrip() + ELLIPSIS


def fit(platform: Platform, text: str) -> tuple[str, list[str]]:
    """The post made to fit, and a warning for everything that was cut. The last resort after
    the model has been asked again: a post that is still too long is shortened, not refused."""
    warnings = []
    if platform.max_hashtags is not None and count_hashtags(text) > platform.max_hashtags:
        warnings.append(
            f"Removed hashtags over {platform.label}'s limit of {platform.max_hashtags}."
        )
        text = _drop_extra_hashtags(text, platform.max_hashtags)
    if measure(platform, text) > platform.limit:
        warnings.append(
            f"The post was longer than {platform.label}'s {platform.limit} character limit "
            "and was shortened. Check the ending before using it."
        )
        text = _cut(platform, text)
    return text, warnings


def prompt_rules(platform: Platform) -> str:
    """The platform's rules as one block for the generation prompt."""
    lines = [
        f"Write a {platform.label} post of at most {platform.limit} characters.",
        platform.notes,
    ]
    if platform.aim:
        lines.append(f"Aim for under {platform.aim} characters.")
    if platform.max_hashtags is not None:
        lines.append(f"Use at most {platform.max_hashtags} hashtags.")
    return " ".join(lines)
