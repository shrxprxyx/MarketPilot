"""The rule half of the voice score (FR-CON-02): the brand's banned and required terms checked in
code, so the same text always scores the same. The judging half, a model's view of the free-text
rules and the sample, is added to this score elsewhere.

A term is matched as a whole word or phrase, ignoring case: "cheap" does not flag "cheaper", and
"small batch" matches across a line break. Text and terms are compared with straight quotes and
single spaces, so "don't" matches "don’t". Where a profile has no terms there is nothing to
check, and the score is None, not a flattering 100."""
import re
from dataclasses import asdict, dataclass, field
from typing import Any

# How the checks are weighed, and how hard a banned term bites. Kept here, in one place, so
# they can be tuned. A required-term check and a banned-term check share the rule score by
# weight; a check that does not apply (no terms listed) is left out and the rest is rescaled.
BANNED_WEIGHT = 70
REQUIRED_WEIGHT = 30
POINTS_PER_BANNED_TERM = 25  # each distinct banned term found, however often it appears
CONTEXT_CHARS = 30  # text shown on each side of a banned term found

_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})


def _half_up(numerator: int, denominator: int) -> int:
    """numerator / denominator rounded to the nearest whole number, halves going up: 52.5 is 53,
    where Python's round() would give 52."""
    return (2 * numerator + denominator) // (2 * denominator)


def _normal(text: str) -> str:
    return text.translate(_QUOTES)


def _pattern(term: str) -> re.Pattern[str]:
    """The term as a whole word or phrase; spaces inside it match any run of whitespace."""
    words = [re.escape(w) for w in _normal(term).split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)


def _distinct(terms: list[str] | None) -> list[str]:
    """The terms without blanks or repeats (compared ignoring case and spacing), in order."""
    seen: set[str] = set()
    kept: list[str] = []
    for term in terms or []:
        key = " ".join(_normal(term).casefold().split())
        if key and key not in seen:
            seen.add(key)
            kept.append(term.strip())
    return kept


@dataclass(frozen=True)
class TermHit:
    """One place a banned term appears: where it is in the text, and the words around it."""

    term: str
    start: int
    end: int
    context: str


@dataclass
class RuleReport:
    score: int | None  # 0 to 100, or None when the profile gave nothing to check
    checked: list[str] = field(default_factory=list)  # "banned" and/or "required"
    banned_found: list[TermHit] = field(default_factory=list)  # every occurrence, in text order
    required_found: list[str] = field(default_factory=list)
    required_missing: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_rules(
    text: str, banned_terms: list[str] | None, required_terms: list[str] | None
) -> RuleReport:
    banned, required = _distinct(banned_terms), _distinct(required_terms)
    report = RuleReport(score=None)
    parts: list[tuple[int, int]] = []  # (weight, score) of each check that applies
    normal = _normal(text)

    if banned:
        report.checked.append("banned")
        for term in banned:
            for match in _pattern(term).finditer(normal):
                start, end = match.span()
                around = normal[max(0, start - CONTEXT_CHARS) : end + CONTEXT_CHARS]
                report.banned_found.append(TermHit(term, start, end, " ".join(around.split())))
        report.banned_found.sort(key=lambda hit: hit.start)
        distinct_found = {hit.term for hit in report.banned_found}
        parts.append((BANNED_WEIGHT, max(0, 100 - POINTS_PER_BANNED_TERM * len(distinct_found))))

    if required:
        report.checked.append("required")
        for term in required:
            present = _pattern(term).search(normal) is not None
            (report.required_found if present else report.required_missing).append(term)
        parts.append((REQUIRED_WEIGHT, _half_up(100 * len(report.required_found), len(required))))

    if parts:
        report.score = _half_up(sum(w * s for w, s in parts), sum(w for w, _ in parts))
    return report


# How the two halves make the voice score: the rules the brand set, and a model's judgement of
# its free-text rules and sample (FR-CON-02).
RULES_WEIGHT = 60
JUDGE_WEIGHT = 40


def combine(rule_score: int | None, judge_score: int | None) -> int | None:
    """The voice score from whichever halves exist: a half that does not apply (no terms on the
    profile) or could not be made (the judge failed) is left out and the other counts fully.
    None when neither exists."""
    halves = ((RULES_WEIGHT, rule_score), (JUDGE_WEIGHT, judge_score))
    parts = [(weight, score) for weight, score in halves if score is not None]
    if not parts:
        return None
    return _half_up(sum(w * s for w, s in parts), sum(w for w, _ in parts))
