"""Competitors and their analysis (FR-AUD-11). The competitor's site is a mock transport and the
Celery hand-off is captured, so the runner is executed explicitly and nothing touches the network.
"""
import asyncio
from datetime import date
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.api.v1.competitors as competitors_api
import app.competitors.runner as runner
import app.db.engine as db_engine
from app.audit.crawler import crawl
from app.audit.fetcher import SafeFetcher
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.competitors.analysis import (
    analyse_site,
    cadence,
    client_docs,
    gap_analysis,
    page_doc,
    rank_terms,
    tokens,
)
from app.competitors.runner import run_competitor_analysis
from app.db.rls import set_rls_context
from app.main import app
from app.models.audit import Audit
from app.models.membership import Membership
from app.models.user import User
from tests.test_audit_engine import allow_all, fetcher, page, site

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "cmp-admin@example.com", "password": "cmpadmin12345", "tenant_name": "Cmp Co"}
_OTHER = {"email": "cmp-other@example.com", "password": "cmpother12345", "tenant_name": "Cmp Two"}

LASTMOD = (
    "<urlset>"
    "<url><loc>https://rival.test/</loc><lastmod>2026-11-20</lastmod></url>"
    "<url><loc>https://rival.test/a</loc><lastmod>2026-11-01</lastmod></url>"
    "<url><loc>https://rival.test/b</loc><lastmod>2026-08-01T10:00:00+00:00</lastmod></url>"
    "<url><loc>https://rival.test/c</loc><lastmod>not a date</lastmod></url>"
    "</urlset>"
)


def _rival_pages() -> dict[str, httpx.Response | str]:
    def p(title: str, *headings: str) -> str:
        return page(title, desc=f"{title} guide", links=("/a", "/b"),
                    extra="".join(f"<h2>{h}</h2>" for h in headings))

    return {
        "/robots.txt": httpx.Response(200, text="User-agent: *\nAllow: /\n"),
        "/sitemap.xml": httpx.Response(
            200, text=LASTMOD, headers={"content-type": "text/xml"}
        ),
        "/": p("Solar panel installation", "Solar panel pricing", "Battery storage"),
        "/a": p("Solar panel maintenance", "Solar panel cleaning", "Battery storage"),
        "/b": p("Heat pump installation", "Heat pump pricing"),
    }


# ---------- the analysis, no database ----------


def test_tokens_drop_stopwords_short_words_and_possessives() -> None:
    assert tokens("The Best Solar Panel's Guide to 5G!") == ["solar", "panel", "guide"]


def test_words_keep_their_accents_and_scripts_without_spaces_stay_whole() -> None:
    assert tokens("Café München Überblick naïve") == ["café", "münchen", "überblick", "naïve"]
    # no spaces inside a script: a run of letters is one word; two-letter words are dropped
    assert tokens("太陽光 パネル、設置") == ["太陽光", "パネル"]
    assert tokens("snake_case 5G x1") == ["snake", "case"]


def test_terms_are_ranked_by_tf_idf_and_phrases_need_two_mentions() -> None:
    docs = [
        page_doc("Solar panels", None, ["Battery storage"]),
        page_doc("Solar panels", None, ["Heat pumps"]),
        page_doc("Solar panels", None, ["Heat pumps"]),
    ]
    # tf-idf summed over pages: panels and solar (3 pages) 3.0, heat and pumps (2 pages) 2.58,
    # battery and storage (1 page) 1.69; ties break alphabetically
    assert rank_terms(docs, 1) == [
        {"term": "panels", "score": 3.0}, {"term": "solar", "score": 3.0},
        {"term": "heat", "score": 2.58}, {"term": "pumps", "score": 2.58},
        {"term": "battery", "score": 1.69}, {"term": "storage", "score": 1.69},
    ]
    topics = [t["term"] for t in rank_terms(docs, 2)]
    assert "solar panels" in topics and "heat pumps" in topics
    assert "battery storage" not in topics  # said once on the whole site
    assert rank_terms([], 1) == []


def test_phrases_are_not_built_across_fields() -> None:
    docs = [page_doc("Solar", None, ["Panels"])] * 2
    assert rank_terms(docs, 2) == []  # "solar" and "panels" are separate headings


def test_cadence_counts_recent_dates_and_skips_bad_ones() -> None:
    dates = ["2026-11-20", "2026-11-01", "2026-08-01T10:00:00+00:00", "nope"]
    out = cadence(dates, date(2026, 11, 29))
    assert out["dated_urls"] == 3 and out["latest"] == "2026-11-20"
    assert out["last_30d"] == 2 and out["last_90d"] == 2
    assert out["per_month"] == 0.8  # 3 dates over 111 days
    assert cadence([], date(2026, 11, 29))["per_month"] is None


async def test_a_crawled_site_gets_signals_sitemap_cadence_keywords_and_topics() -> None:
    async with fetcher(_rival_pages()) as f:
        result = await crawl("https://rival.test", f)
    out = analyse_site(result, date(2026, 11, 29))
    assert out["pages_crawled"] == 3 and out["sitemap"] == {"present": True, "urls": 4}
    assert out["signals"]["title_pct"] == 100 and out["signals"]["https"] is True
    assert out["signals"]["structured_data_pct"] == 100
    assert out["cadence"]["latest"] == "2026-11-20"
    assert "solar" in [t["term"] for t in out["keywords"]]
    assert "solar panel" in [t["term"] for t in out["topics"]]


def test_the_gap_lists_what_competitors_cover_and_the_client_does_not() -> None:
    client_pages = client_docs({"pages": [
        {"title": "Solar panel installation", "description": None, "headings": ["Battery storage"]},
        {"title": None, "headings": None},  # nothing to read
    ]})
    a = {"keywords": [{"term": "solar"}, {"term": "pumps"}, {"term": "wind"}],
         "topics": [{"term": "heat pumps"}, {"term": "solar panel"}]}
    b = {"keywords": [{"term": "pumps"}, {"term": "wind"}], "topics": [{"term": "heat pumps"}]}
    out = gap_analysis(client_pages, [("A", a), ("B", b)])
    assert out["competitors"][0] == {
        "name": "A", "keywords": ["pumps", "wind"], "topics": ["heat pumps"],
    }
    assert out["shared_keywords"] == [{"term": "pumps", "competitors": 2},
                                      {"term": "wind", "competitors": 2}]
    assert out["shared_topics"] == [{"term": "heat pumps", "competitors": 2}]
    one = gap_analysis(client_pages, [("A", a)])  # a single competitor: its gaps all count
    assert [g["term"] for g in one["shared_keywords"]] == ["pumps", "wind"]


# ---------- the API ----------

_queued: list[tuple[UUID, UUID, UUID]] = []
_routes: dict[str, dict[str, httpx.Response | str]] = {}


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(creds: dict[str, str]) -> str:
    client.post("/api/v1/auth/register", json=creds)
    r = client.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


async def _member_token(tenant_id: UUID) -> str:
    async with db_engine.AsyncSessionLocal() as session:
        user = User(email="cmp-member@example.com", hashed_password=hash_password("x-irrelevant-1"))
        session.add(user)
        await session.flush()
        await set_rls_context(session, tenant_id=tenant_id, user_id=user.id)
        session.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member"))
        await session.commit()
        return create_access_token(user.id, tenant_id, "member")


def _run_queued() -> None:
    async def _go(tenant_id: UUID, analysis_id: UUID, job_id: UUID) -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await run_competitor_analysis(session, tenant_id, analysis_id, job_id)

    while _queued:
        asyncio.run(_go(*_queued.pop()))


@pytest.fixture(autouse=True)
def _fake_world(monkeypatch: pytest.MonkeyPatch) -> None:
    _queued.clear()
    _routes["site"] = _rival_pages()
    monkeypatch.setattr(runner.settings, "pagespeed_api_key", "")  # never call Google from tests
    monkeypatch.setattr(
        competitors_api, "enqueue_competitor_analysis", lambda t, a, j: _queued.append((t, a, j))
    )
    monkeypatch.setattr(
        runner, "SafeFetcher",
        lambda: SafeFetcher(check=allow_all, transport=site(_routes["site"]), min_interval=0),
    )


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(text("DELETE FROM tenants WHERE slug IN ('cmp-co', 'cmp-two')"))
            await session.execute(
                text(
                    "DELETE FROM users WHERE email IN ('cmp-admin@example.com', "
                    "'cmp-other@example.com', 'cmp-member@example.com')"
                )
            )
            await session.commit()

    asyncio.run(_delete())
    yield  # type: ignore[misc]
    asyncio.run(_delete())


@pytest.fixture(scope="module")
def admin_token() -> str:
    return _register(_ADMIN)


@pytest.fixture(scope="module")
def other_token() -> str:
    return _register(_OTHER)


@pytest.fixture(scope="module")
def tenant_id(admin_token: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin_token)).json()["tenant_id"])


@pytest.fixture
def cid(admin_token: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "Acme"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _add(token: str, client_id: str, url: str = "https://rival.test", name: str = "Rival") -> Any:
    return client.post(
        f"/api/v1/clients/{client_id}/competitors",
        json={"name": name, "url": url}, headers=_auth(token),
    )


def _analyse(token: str, competitor_id: str) -> Any:
    return client.post(f"/api/v1/competitors/{competitor_id}/analyses", headers=_auth(token))


def _listed(token: str, client_id: str) -> list[dict[str, Any]]:
    r = client.get(f"/api/v1/clients/{client_id}/competitors", headers=_auth(token))
    assert r.status_code == 200, r.text
    return list(r.json())


async def _audit_with_pages(tenant_id: UUID, client_id: str, pages: list[dict[str, Any]]) -> None:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        session.add(Audit(
            tenant_id=tenant_id, client_id=UUID(client_id), type="website",
            url="https://acme.test", status="succeeded", score=80, raw={"pages": pages},
        ))
        await session.commit()


def test_competitors_are_added_listed_limited_and_deleted(admin_token: str, cid: str) -> None:
    first = _add(admin_token, cid)
    assert first.status_code == 201 and first.json()["latest"] is None
    assert _add(admin_token, cid).status_code == 409  # same address twice
    assert _add(admin_token, cid, url="ftp://rival.test", name="x").status_code == 422
    for n in range(2, 6):
        assert _add(admin_token, cid, url=f"https://rival{n}.test", name=f"R{n}").status_code == 201
    over = _add(admin_token, cid, url="https://rival6.test", name="R6")
    assert over.status_code == 409 and "at most 5" in over.json()["detail"]
    assert len(_listed(admin_token, cid)) == 5
    gone = client.delete(f"/api/v1/competitors/{first.json()['id']}", headers=_auth(admin_token))
    assert gone.status_code == 204
    assert len(_listed(admin_token, cid)) == 4


def test_an_analysis_is_queued_run_and_stored(admin_token: str, cid: str) -> None:
    competitor = _add(admin_token, cid).json()["id"]
    started = _analyse(admin_token, competitor)
    assert started.status_code == 202 and started.json()["status"] == "queued"
    assert started.json()["job_id"]
    assert _analyse(admin_token, competitor).status_code == 409  # one at a time
    assert _listed(admin_token, cid)[0]["latest"]["job_id"] == started.json()["job_id"]

    _run_queued()
    latest = _listed(admin_token, cid)[0]["latest"]
    assert latest["status"] == "succeeded" and latest["job_id"] is None
    summary = latest["summary"]
    assert summary["pages_crawled"] == 3 and summary["sitemap"]["urls"] == 4
    assert summary["cadence"]["latest"] == "2026-11-20"
    assert summary["keywords"] and summary["topics"]
    assert summary["pagespeed"]["status"] == "skipped"  # no key configured
    assert _analyse(admin_token, competitor).status_code == 202  # finished: can run again


def test_an_unreachable_site_fails_the_analysis_with_a_reason(admin_token: str, cid: str) -> None:
    _routes["site"] = {}  # everything is a 404
    competitor = _add(admin_token, cid).json()["id"]
    _analyse(admin_token, competitor)
    _run_queued()
    latest = _listed(admin_token, cid)[0]["latest"]
    assert latest["status"] == "failed" and "Could not read" in latest["error"]


def test_a_broken_queue_marks_the_analysis_failed(
    admin_token: str, cid: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_: Any) -> None:
        raise RuntimeError("no broker")

    monkeypatch.setattr(competitors_api, "enqueue_competitor_analysis", boom)
    competitor = _add(admin_token, cid).json()["id"]
    r = _analyse(admin_token, competitor)
    assert r.status_code == 202
    assert _listed(admin_token, cid)[0]["latest"]["status"] == "failed"
    assert _analyse(admin_token, competitor).status_code == 202  # a failed run does not block


def test_an_analysis_cancelled_before_it_starts_is_cancelled(admin_token: str, cid: str) -> None:
    competitor = _add(admin_token, cid).json()["id"]
    job_id = _analyse(admin_token, competitor).json()["job_id"]
    assert client.delete(f"/api/v1/jobs/{job_id}", headers=_auth(admin_token)).status_code == 200
    _run_queued()
    assert _listed(admin_token, cid)[0]["latest"]["status"] == "cancelled"


def test_a_crash_fails_the_analysis_and_its_job(
    admin_token: str, cid: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("crawler exploded")

    monkeypatch.setattr(runner, "crawl", boom)
    competitor = _add(admin_token, cid).json()["id"]
    job_id = _analyse(admin_token, competitor).json()["job_id"]
    _run_queued()
    assert _listed(admin_token, cid)[0]["latest"]["status"] == "failed"
    job = client.get(f"/api/v1/jobs/{job_id}", headers=_auth(admin_token)).json()
    assert job["status"] == "failed"


def test_the_gap_needs_an_audit_and_an_analysed_competitor(
    admin_token: str, cid: str, tenant_id: UUID
) -> None:
    url = f"/api/v1/clients/{cid}/competitors/gap"
    no_audit = client.get(url, headers=_auth(admin_token))
    assert no_audit.status_code == 409 and "website audit" in no_audit.json()["detail"]

    asyncio.run(_audit_with_pages(tenant_id, cid, [
        {"title": "Solar panel installation", "description": None, "headings": ["Battery storage"]},
    ]))
    none_analysed = client.get(url, headers=_auth(admin_token))
    assert none_analysed.status_code == 409 and "Analyse" in none_analysed.json()["detail"]

    competitor = _add(admin_token, cid).json()["id"]
    _analyse(admin_token, competitor)
    _run_queued()
    out = client.get(url, headers=_auth(admin_token)).json()
    assert out["competitors"][0]["name"] == "Rival"
    missing = out["competitors"][0]["keywords"]
    assert "heat" in missing and "solar" not in missing  # the client already covers solar


def test_members_read_but_cannot_change_and_tenants_are_isolated(
    admin_token: str, other_token: str, cid: str, tenant_id: UUID
) -> None:
    competitor = _add(admin_token, cid).json()["id"]
    member = asyncio.run(_member_token(tenant_id))
    assert _add(member, cid, url="https://x.test").status_code == 403
    assert _analyse(member, competitor).status_code == 403
    one = f"/api/v1/competitors/{competitor}"
    assert client.delete(one, headers=_auth(member)).status_code == 403
    assert len(_listed(member, cid)) == 1

    base = f"/api/v1/clients/{cid}/competitors"
    assert client.get(base, headers=_auth(other_token)).status_code == 404
    assert client.get(f"{base}/gap", headers=_auth(other_token)).status_code == 404
    assert _add(other_token, cid).status_code == 404
    assert _analyse(other_token, competitor).status_code == 404
    assert client.delete(one, headers=_auth(other_token)).status_code == 404


def test_simultaneous_adds_cannot_exceed_the_limit(admin_token: str, cid: str) -> None:
    from concurrent.futures import ThreadPoolExecutor

    def add(n: int) -> int:
        with TestClient(app, raise_server_exceptions=False) as own:  # one client per thread
            return own.post(
                f"/api/v1/clients/{cid}/competitors",
                json={"name": f"R{n}", "url": f"https://rival{n}.test"},
                headers=_auth(admin_token),
            ).status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(add, range(10)))
    assert sorted(codes) == [201] * 5 + [409] * 5
    assert len(_listed(admin_token, cid)) == 5


def test_the_same_address_written_differently_is_one_competitor(
    admin_token: str, cid: str
) -> None:
    first = _add(admin_token, cid, url="https://Rival.test")
    assert first.status_code == 201 and first.json()["url"] == "https://rival.test/"
    for same in ("https://rival.test/", "HTTPS://RIVAL.TEST:443/", "https://rival.test/#team"):
        assert _add(admin_token, cid, url=same).status_code == 409, same
    other_page = _add(admin_token, cid, url="https://rival.test/blog", name="Blog")
    assert other_page.status_code == 201  # a different path is a different address


@pytest.mark.parametrize("url", ["https://", "http:///path", "https://:80"])
def test_an_address_without_a_host_is_refused(admin_token: str, cid: str, url: str) -> None:
    assert _add(admin_token, cid, url=url).status_code == 422
