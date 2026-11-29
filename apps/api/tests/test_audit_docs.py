"""The client's audit results as an auto-managed RAG document (FR-AUD-14)."""
import asyncio
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import app.db.engine as db_engine
import app.rag.audit_docs as audit_docs
from app.db.rls import set_rls_context
from app.main import app
from app.models.audit import Audit, AuditFinding
from app.models.competitor import Competitor, CompetitorAnalysis
from app.models.document import Document
from app.models.google import GoogleLink
from app.models.insight import AiInsight
from app.rag.audit_docs import refresh_audit_document, render_audit_document
from app.rag.auto_docs import AUDIT_SUMMARY_TYPE

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "doc-admin@example.com", "password": "docadmin12345", "tenant_name": "Doc Co"}
CSV = (
    "Post ID,Publish time,Post type,Post message,Impressions,Reach,Reactions,Comments,Shares,"
    "Link clicks\n"
    "p1,2026-11-02 09:00:00,Photo,Launch day,1000,800,50,5,5,10\n"
    "p2,2026-11-03 18:00:00,Video,Behind the scenes,2000,1500,100,20,10,20\n"
)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(text("DELETE FROM tenants WHERE slug = 'doc-co'"))
            await session.execute(text("DELETE FROM users WHERE email = 'doc-admin@example.com'"))
            await session.commit()

    asyncio.run(_delete())
    yield  # type: ignore[misc]
    asyncio.run(_delete())


@pytest.fixture(scope="module")
def admin_token() -> str:
    client.post("/api/v1/auth/register", json=_ADMIN)
    r = client.post(
        "/api/v1/auth/login", json={"email": _ADMIN["email"], "password": _ADMIN["password"]}
    )
    return str(r.json()["access_token"])


@pytest.fixture(scope="module")
def tenant_id(admin_token: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin_token)).json()["tenant_id"])


@pytest.fixture
def cid(admin_token: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "Acme"}, headers=_auth(admin_token))
    return str(r.json()["id"])


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _documents(tenant_id: UUID, client_id: str) -> list[Document]:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        rows = await session.scalars(
            select(Document).where(
                Document.client_id == UUID(client_id), Document.source_type == AUDIT_SUMMARY_TYPE
            )
        )
        return list(rows)


async def _render(tenant_id: UUID, client_id: str) -> str:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        return await render_audit_document(session, tenant_id, UUID(client_id))


async def _refresh(tenant_id: UUID, client_id: str) -> None:
    async with db_engine.AsyncSessionLocal() as session:
        await refresh_audit_document(session, tenant_id, UUID(client_id))


async def _seed_audit(tenant_id: UUID, client_id: str) -> UUID:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        audit = Audit(
            tenant_id=tenant_id, client_id=UUID(client_id), type="website",
            url="https://acme.test", status="succeeded", score=80,
            finished_at=datetime(2026, 11, 27, 10, tzinfo=timezone.utc),
            summary={
                "categories": {"technical": 90, "on_page": 60},
                "severity_counts": {"high": 1, "low": 2},
                "pages_crawled": 14,
                "pagespeed": {"status": "done", "results": [
                    {"url": "https://acme.test/", "strategy": "mobile", "score": 61},
                    {"url": "https://acme.test/about", "strategy": "mobile", "score": 40},
                ]},
            },
            raw={"pages": [{"title": "Solar panels", "description": None, "headings": []}]},
        )
        session.add(audit)
        await session.flush()
        for code, severity, title in (
            ("title_missing", "high", "Page has no title"),
            ("title_missing", "high", "Page has no title"),
            ("img_alt", "low", "Image has no alt text"),
        ):
            session.add(AuditFinding(
                tenant_id=tenant_id, audit_id=audit.id, code=code, category="on_page",
                severity=severity, title=title, detail="d", url=None,
                recommendation="Add a title." if code == "title_missing" else "Add alt text.",
                metric={},
            ))
        await session.commit()
        return audit.id


async def _seed_competitor_and_insight(tenant_id: UUID, client_id: str, account_id: str) -> None:
    summary = {
        "pages_crawled": 3, "sitemap": {"present": True, "urls": 40},
        "cadence": {"per_month": 4.0, "last_30d": 3},
        "keywords": [{"term": "heat", "score": 3.0}, {"term": "pumps", "score": 2.0}],
        "topics": [{"term": "heat pumps", "score": 2.0}],
        "pagespeed": {"status": "done", "results": [
            {"url": "https://r.test/", "strategy": "mobile", "score": 61},
        ]},
    }
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        rival = Competitor(
            tenant_id=tenant_id, client_id=UUID(client_id), name="Rival", url="https://r.test"
        )
        session.add(rival)
        await session.flush()
        session.add(CompetitorAnalysis(
            tenant_id=tenant_id, competitor_id=rival.id, url=rival.url,
            status="succeeded", summary=summary,
        ))
        session.add(AiInsight(
            tenant_id=tenant_id, client_id=UUID(client_id), kind="social",
            subject_id=UUID(account_id), model="m",
            content={"summary": "Video outperforms photos.", "insights": []},
        ))
        await session.commit()


def _social(token: str, client_id: str) -> str:
    r = client.post(
        f"/api/v1/clients/{client_id}/social-accounts",
        json={"platform": "facebook", "handle": "acme"}, headers=_auth(token),
    )
    account = str(r.json()["id"])
    done = client.post(
        f"/api/v1/social-accounts/{account}/import",
        json={"kind": "posts", "format": "csv", "content": CSV, "commit": True},
        headers=_auth(token),
    )
    assert done.status_code == 200, done.text
    return account


def test_the_document_summarises_the_audit_social_competitors_gap_and_insights(
    admin_token: str, cid: str, tenant_id: UUID
) -> None:
    assert _run(_render(tenant_id, cid)) == ""  # nothing yet
    _run(_seed_audit(tenant_id, cid))
    account = _social(admin_token, cid)
    _run(_seed_competitor_and_insight(tenant_id, cid, account))

    text_out = _run(_render(tenant_id, cid))
    assert text_out.startswith("Audit summary\n")
    for line in (
        "Website audit of https://acme.test (2026-11-27): score 80/100.",
        "Category scores: on-page 60, technical 90.",
        "Issues: 1 high, 2 low. 14 pages crawled.",
        "Home page speed: mobile 61/100.",
        "- [high] Page has no title (2 pages). Fix: Add a title.",
        "- [low] Image has no alt text. Fix: Add alt text.",
        "- facebook @acme: 2 posts imported, engagement rate 7.33%",
        "- Rival: 40 sitemap URLs; 4.0 page changes per month; home page speed mobile 61;"
        " keywords: heat, pumps; topics: heat pumps.",
        "Keywords competitors use that the client's site does not: heat, pumps.",
        "Topics competitors cover that the client's site does not: heat pumps.",
        "- social: Video outperforms photos.",
    ):
        assert line in text_out, line
    assert "about" not in text_out  # only the home page's speed is quoted


def test_refresh_creates_one_document_and_only_requeues_when_needed(
    cid: str, tenant_id: UUID, index_queue: list[Any]
) -> None:
    _run(_seed_audit(tenant_id, cid))
    _run(_refresh(tenant_id, cid))
    docs = _run(_documents(tenant_id, cid))
    assert len(docs) == 1 and docs[0].title == "Audit summary" and docs[0].status == "pending"
    assert index_queue == [(tenant_id, docs[0].id)]

    _run(_refresh(tenant_id, cid))  # indexing never finished: it is queued again
    assert len(index_queue) == 2

    async def finish() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=tenant_id)
            await session.execute(
                text("UPDATE documents SET status = 'ready' WHERE id = :d"), {"d": docs[0].id}
            )
            await session.commit()

    _run(finish())
    _run(_refresh(tenant_id, cid))  # indexed and unchanged: not re-embedded
    assert len(index_queue) == 2
    assert len(_run(_documents(tenant_id, cid))) == 1


def test_refresh_without_results_removes_the_document(cid: str, tenant_id: UUID) -> None:
    _run(_seed_audit(tenant_id, cid))
    _run(_refresh(tenant_id, cid))
    assert len(_run(_documents(tenant_id, cid))) == 1

    async def clear() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=tenant_id)
            await session.execute(text("DELETE FROM audits WHERE client_id = :c"), {"c": cid})
            await session.commit()

    _run(clear())
    _run(_refresh(tenant_id, cid))
    assert _run(_documents(tenant_id, cid)) == []


def test_a_broken_queue_never_fails_the_caller_and_the_document_stays_pending(
    cid: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_: Any) -> None:
        raise RuntimeError("no broker")

    monkeypatch.setattr(audit_docs, "enqueue_ingest", boom)
    _run(_seed_audit(tenant_id, cid))
    _run(_refresh(tenant_id, cid))  # does not raise
    docs = _run(_documents(tenant_id, cid))
    assert len(docs) == 1 and docs[0].status == "pending"


def test_importing_social_data_updates_the_document_and_it_cannot_be_deleted(
    admin_token: str, cid: str, tenant_id: UUID, index_queue: list[Any]
) -> None:
    _social(admin_token, cid)  # the import is the trigger
    docs = _run(_documents(tenant_id, cid))
    assert len(docs) == 1 and (tenant_id, docs[0].id) in index_queue
    assert "facebook @acme" in docs[0].content

    gone = client.delete(f"/api/v1/documents/{docs[0].id}", headers=_auth(admin_token))
    assert gone.status_code == 409 and "audits" in gone.json()["detail"]
    assert len(_run(_documents(tenant_id, cid))) == 1


def test_issue_counts_are_not_cut_off_by_a_large_number_of_findings(
    cid: str, tenant_id: UUID
) -> None:
    async def seed() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=tenant_id)
            audit = Audit(
                tenant_id=tenant_id, client_id=UUID(cid), type="website",
                url="https://acme.test", status="succeeded", score=40, summary={},
            )
            session.add(audit)
            await session.flush()
            session.add_all(
                AuditFinding(
                    tenant_id=tenant_id, audit_id=audit.id, code=code, category="on_page",
                    severity=severity, title=title, detail="d", url=f"https://acme.test/{n}",
                    recommendation="Fix it.", metric={},
                )
                for code, severity, title, count in (
                    ("title_missing", "high", "Page has no title", 350),
                    ("img_alt", "low", "Image has no alt text", 3),
                )
                for n in range(count)
            )
            await session.commit()

    _run(seed())
    out = _run(_render(tenant_id, cid))
    assert "- [high] Page has no title (350 pages). Fix: Fix it." in out
    assert "- [low] Image has no alt text (3 pages). Fix: Fix it." in out  # was cut off


def test_refreshes_at_the_same_moment_leave_one_document_with_the_latest_text(
    cid: str, tenant_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two audits finishing together each render from what they can see. Without a lock both
    insert (two documents); with it the second waits and then updates the first."""
    versions = iter(range(1, 10))

    async def slow_render(*_: Any) -> str:
        version = next(versions)
        await asyncio.sleep(0.3)  # long enough for the other refresh to start meanwhile
        return f"Audit summary\nversion {version}"

    monkeypatch.setattr(audit_docs, "render_audit_document", slow_render)

    async def both() -> None:
        await asyncio.gather(_refresh(tenant_id, cid), _refresh(tenant_id, cid))

    _run(both())
    docs = _run(_documents(tenant_id, cid))
    assert len(docs) == 1
    assert docs[0].content.endswith("version 2")  # the refresh that ran last wins


GOOGLE_METRICS = {
    "ga4": {
        "totals": {"sessions": 1200, "users": 900, "conversions": 30},
        "channels": [{"channel": "Organic Search", "sessions": 700}],
        "top_pages": [{"path": "/pricing", "views": 500}],
    },
    "gsc": {
        "totals": {"clicks": 120, "impressions": 4000, "ctr": 3.0, "position": 8.5},
        "queries": [{"query": "solar panels", "clicks": 120, "impressions": 4000,
                     "ctr": 3.0, "position": 8.5}],
        "pages": [{"page": "https://acme.test/", "clicks": 120, "impressions": 4000,
                   "ctr": 3.0, "position": 8.5}],
    },
}


async def _seed_google(tenant_id: UUID, client_id: str, metrics: dict[str, Any] | None) -> None:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        session.add(GoogleLink(
            tenant_id=tenant_id, client_id=UUID(client_id), ga4_property="properties/1",
            metrics=metrics,
            fetched_at=datetime(2026, 11, 29, 9, tzinfo=timezone.utc) if metrics else None,
        ))
        await session.commit()


def test_the_saved_google_numbers_are_part_of_the_document(cid: str, tenant_id: UUID) -> None:
    _run(_seed_google(tenant_id, cid, GOOGLE_METRICS))
    out = _run(_render(tenant_id, cid))
    assert "Google data, last 28 days (saved 2026-11-29):" in out
    assert (
        "- Analytics: 1,200 sessions, 900 users, 30 conversions; channels: Organic Search 700; "
        "top pages: /pricing (500 views)."
    ) in out
    assert (
        "- Search Console: 120 clicks, 4,000 impressions, CTR 3.0%, average position 8.5; "
        "top queries: solar panels (120 clicks); top pages: https://acme.test/ (120 clicks)."
    ) in out


def test_a_link_without_any_pulled_numbers_adds_nothing(cid: str, tenant_id: UUID) -> None:
    _run(_seed_google(tenant_id, cid, None))
    assert _run(_render(tenant_id, cid)) == ""
