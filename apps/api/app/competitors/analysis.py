"""Deterministic competitor analysis (FR-AUD-11): on-page signals, publishing cadence from the
sitemap's lastmod dates, TF-IDF keywords and topics, and the gap against the client. Pure
functions; the AI summary of opportunities is written later on top of these numbers."""
import math
import re
from collections import Counter
from datetime import date, timedelta
from typing import Any

from app.audit.crawler import CrawlResult
from app.audit.parse import PageData

TOP_TERMS = 15
TOP_GAPS = 15
STOPWORDS = frozenset(
    """a about above after again all also am an and any are as at be because been before being
    below between both but by can could did do does doing down during each few for from further
    get had has have having he her here hers him his how i if in into is it its just me more most
    my no nor not now of off on once only or other our out over own same she should so some such
    than that the their them then there these they this those through to too under until up us
    very was we were what when where which while who whom why will with would you your home page
    welcome contact menu skip content click read learn more new best top""".split()
)

# A document is one page: the token lists of its title, meta description and headings. Phrases
# are built inside each field so they never run across a boundary.
Doc = list[list[str]]


def tokens(text: str) -> list[str]:
    # A word starts with a letter of any script and has at least three letters or digits.
    words = re.findall(r"[^\W\d_][^\W_]{2,}", text.lower().replace("'s", ""))
    return [w for w in words if w not in STOPWORDS]


def page_doc(title: str | None, description: str | None, headings: list[str]) -> Doc:
    return [tokens(t) for t in (title or "", description or "", *headings) if t]


def _terms(doc: Doc, size: int) -> list[str]:
    return [
        " ".join(field[i : i + size])
        for field in doc
        for i in range(len(field) - size + 1)
    ]


def rank_terms(docs: list[Doc], size: int = 1, top: int = TOP_TERMS) -> list[dict[str, Any]]:
    """TF-IDF summed over pages. A phrase must appear at least twice on the site, so a single
    heading's wording is not mistaken for a topic."""
    counts = [Counter(_terms(doc, size)) for doc in docs]
    document_frequency: Counter[str] = Counter()
    total: Counter[str] = Counter()
    for c in counts:
        document_frequency.update(c.keys())
        total.update(c)
    n = len(docs)
    scores = {
        term: sum(c[term] for c in counts) * (math.log((1 + n) / (1 + df)) + 1)
        for term, df in document_frequency.items()
        if size == 1 or total[term] >= 2
    }
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
    return [{"term": term, "score": round(score, 2)} for term, score in ranked]


def vocabulary(docs: list[Doc]) -> tuple[set[str], set[str]]:
    """Every word and two-word phrase of a site, for the gap comparison."""
    words: set[str] = set()
    phrases: set[str] = set()
    for doc in docs:
        words.update(_terms(doc, 1))
        phrases.update(_terms(doc, 2))
    return words, phrases


def _pct(count: int, total: int) -> int:
    return round(count / total * 100) if total else 0


def onpage_signals(crawl: CrawlResult) -> dict[str, Any]:
    pages: list[PageData] = [r.data for r in crawl.pages.values() if r.data is not None]
    n = len(pages)
    return {
        "pages": n,
        "https": crawl.start_url.startswith("https://"),
        "title_pct": _pct(sum(1 for p in pages if p.title), n),
        "description_pct": _pct(sum(1 for p in pages if p.meta_description), n),
        "single_h1_pct": _pct(sum(1 for p in pages if p.h1_count == 1), n),
        "structured_data_pct": _pct(sum(1 for p in pages if p.has_structured_data), n),
        "open_graph_pct": _pct(sum(1 for p in pages if p.open_graph), n),
        "images_missing_alt": sum(p.images_missing_alt for p in pages),
    }


def cadence(lastmods: list[str], today: date) -> dict[str, Any]:
    """Publishing rhythm from the sitemap's lastmod dates. A lastmod is when a page last
    changed, so this is an estimate of activity rather than of new posts."""
    days: list[date] = []
    for value in lastmods:
        try:
            days.append(date.fromisoformat(value[:10]))
        except ValueError:
            continue
    if not days:
        return {"dated_urls": 0, "latest": None, "last_30d": 0, "last_90d": 0, "per_month": None}
    span_months = max((max(days) - min(days)).days / 30, 1.0)
    return {
        "dated_urls": len(days),
        "latest": max(days).isoformat(),
        "last_30d": sum(1 for d in days if d >= today - timedelta(days=30)),
        "last_90d": sum(1 for d in days if d >= today - timedelta(days=90)),
        "per_month": round(len(days) / span_months, 1),
    }


def analyse_site(crawl: CrawlResult, today: date) -> dict[str, Any]:
    docs = [
        page_doc(r.data.title, r.data.meta_description, r.data.headings)
        for r in crawl.pages.values()
        if r.data is not None
    ]
    return {
        "pages_crawled": len(crawl.pages),
        "truncated": crawl.truncated,
        "signals": onpage_signals(crawl),
        "sitemap": {"present": crawl.sitemap_present, "urls": crawl.sitemap_urls},
        "cadence": cadence(crawl.sitemap_lastmods, today),
        "keywords": rank_terms(docs, 1),
        "topics": rank_terms(docs, 2),
    }


def client_docs(raw: dict[str, Any] | None) -> list[Doc]:
    """The client's pages as documents, from the pages stored by its latest website audit."""
    return [
        page_doc(p.get("title"), p.get("description"), p.get("headings") or [])
        for p in (raw or {}).get("pages", [])
        if p.get("title") or p.get("headings")
    ]


def gap_analysis(
    client: list[Doc], competitors: list[tuple[str, dict[str, Any]]]
) -> dict[str, Any]:
    """Keywords and topics the competitors cover that the client's site does not. `shared` are
    gaps several competitors have in common, which are the strongest signals."""
    words, phrases = vocabulary(client)
    need = min(2, len(competitors))

    def missing(summary: dict[str, Any], key: str, known: set[str]) -> list[str]:
        return [t["term"] for t in summary.get(key, []) if t["term"] not in known]

    per_competitor = []
    shared_keywords: Counter[str] = Counter()
    shared_topics: Counter[str] = Counter()
    for name, summary in competitors:
        kw, tp = missing(summary, "keywords", words), missing(summary, "topics", phrases)
        shared_keywords.update(kw)
        shared_topics.update(tp)
        per_competitor.append({"name": name, "keywords": kw, "topics": tp})

    def common(counter: Counter[str]) -> list[dict[str, Any]]:
        rows = [(t, c) for t, c in counter.items() if c >= need]
        rows.sort(key=lambda r: (-r[1], r[0]))
        return [{"term": t, "competitors": c} for t, c in rows[:TOP_GAPS]]

    return {
        "competitors": per_competitor,
        "shared_keywords": common(shared_keywords),
        "shared_topics": common(shared_topics),
    }


def brief(name: str, summary: dict[str, Any], terms: int = 8) -> dict[str, Any]:
    """A competitor's analysis in a few lines, for the AI insights and the RAG summary."""
    results = (summary.get("pagespeed") or {}).get("results") or []
    speed = {r["strategy"]: r["score"] for r in results if r.get("score") is not None}
    cad = summary.get("cadence") or {}
    return {
        "name": name,
        "pages_sampled": summary.get("pages_crawled"),
        "sitemap_urls": (summary.get("sitemap") or {}).get("urls"),
        "changes_per_month": cad.get("per_month"),
        "changed_last_30d": cad.get("last_30d"),
        "page_speed": speed,
        "signals": summary.get("signals"),
        "keywords": [t["term"] for t in summary.get("keywords", [])[:terms]],
        "topics": [t["term"] for t in summary.get("topics", [])[:terms]],
    }
