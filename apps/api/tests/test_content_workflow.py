"""Editing and reviewing content (FR-CON-05, FR-RAG-02) and exporting it (FR-CON-07): who may do
what, the order of the workflow, approval in the knowledge index, the audit trail, and the
downloads. Pieces are inserted directly; generating them is covered in test_content.py."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.api.v1.content_workflow as workflow_api
import app.db.engine as db_engine
from app.ai import gateway
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.content import generator, seo_analysis
from app.content.schemas import ContentDraft, SeoSuggestions
from app.content.seo import SOCIAL_WEIGHTS
from app.db.rls import set_rls_context
from app.main import app
from app.models.brand_profile import BrandProfile
from app.models.content import ContentPiece, ContentVariation
from app.models.membership import Membership
from app.models.user import User
from app.rag.auto_docs import content_source_type
from app.rag.ingest import ingest_document
from app.rag.retrieval import search_chunks

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "wf-admin@example.com", "password": "wfpass12345678", "tenant_name": "WF Co"}
_OTHER = {"email": "wf-other@example.com", "password": "wfother12345678", "tenant_name": "WF B"}
EMAILS = ("wf-admin", "wf-other", "wf-manager", "wf-author", "wf-peer")
BODY = "Our cold brew steeps for twelve hours in the Brew Harbor roastery."


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(creds: dict[str, str]) -> str:
    client.post("/api/v1/auth/register", json=creds)
    r = client.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(text("DELETE FROM tenants WHERE slug IN ('wf-co', 'wf-b')"))
            emails = ", ".join(f"'{e}@example.com'" for e in EMAILS)
            await session.execute(text(f"DELETE FROM users WHERE email IN ({emails})"))
            await session.commit()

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


def _user(tenant_id: UUID, name: str, role: str) -> tuple[str, UUID]:
    async def _make() -> tuple[str, UUID]:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email=f"{name}@example.com", hashed_password=hash_password("x-pass-1234"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role=role))
            await s.commit()
            return create_access_token(user.id, tenant_id, role), user.id

    return asyncio.run(_make())


@pytest.fixture(scope="module")
def manager(tenant_id: UUID) -> str:
    return _user(tenant_id, "wf-manager", "manager")[0]


@pytest.fixture(scope="module")
def author(tenant_id: UUID) -> tuple[str, UUID]:
    return _user(tenant_id, "wf-author", "member")


@pytest.fixture(scope="module")
def peer(tenant_id: UUID) -> str:
    """Another member, who did not write the pieces."""
    return _user(tenant_id, "wf-peer", "member")[0]


@pytest.fixture(scope="module")
def client_id(admin_token: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "WF Client"}, headers=_auth(admin_token))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


@pytest.fixture(autouse=True)
def indexing(monkeypatch: pytest.MonkeyPatch) -> list[UUID]:
    """Indexing is queued after the commit; capture the document ids instead of a worker."""
    queued: list[UUID] = []
    monkeypatch.setattr(workflow_api, "enqueue_ingest", lambda t, d, job_id=None: queued.append(d))
    return queued


def _make(
    tenant_id: UUID,
    client_id: str,
    author_id: UUID | None,
    status: str = "draft",
    *,
    kind: str = "social",
    body: str = BODY,
    meta: dict[str, Any] | None = None,
) -> str:
    async def _go() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            piece = ContentPiece(
                tenant_id=tenant_id, client_id=UUID(client_id), type=kind,
                platform="x" if kind == "social" else None,
                title="Launch post" if kind == "social" else "Cold brew at home",
                status=status, target_keyword="coffee", sources=[],
                provider="openai", model_used="gpt-4o-mini", tokens_in=1, tokens_out=1,
                created_by=author_id,
            )
            s.add(piece)
            await s.flush()
            s.add(ContentVariation(
                tenant_id=tenant_id, content_piece_id=piece.id, label="A", body=body,
                meta=meta or {}, is_selected=True,
            ))
            await s.commit()
            return str(piece.id)

    return asyncio.run(_go())


def _call(token: str, method: str, piece: str, action: str = "", **body: Any) -> Any:
    url = f"/api/v1/content/{piece}" + (f"/{action}" if action else "")
    return client.request(method, url, json=body or None, headers=_auth(token))


def _post(token: str, piece: str, action: str, **body: Any) -> Any:
    return _call(token, "POST", piece, action, **body)


def _patch(token: str, piece: str, **body: Any) -> Any:
    return _call(token, "PATCH", piece, **body)


def _docs(tenant_id: UUID, piece: str) -> list[Any]:
    async def _go() -> list[Any]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            rows = await s.execute(
                text("SELECT id, title, content, status FROM documents WHERE source_type = :t"),
                {"t": content_source_type(UUID(piece))},
            )
            return list(rows.all())

    return asyncio.run(_go())


def _audit(tenant_id: UUID, piece: str) -> list[tuple[str, dict[str, Any]]]:
    async def _go() -> list[tuple[str, dict[str, Any]]]:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id)
            rows = await s.execute(
                text("SELECT action, metadata FROM audit_log WHERE entity_id = CAST(:e AS uuid) "
                     "ORDER BY created_at"),
                {"e": piece},
            )
            return [(a, m) for a, m in rows.all()]

    return asyncio.run(_go())


class TestTheWorkflow:
    def test_a_piece_goes_from_draft_to_published_with_every_step_audited(
        self, author: tuple[str, UUID], manager: str, tenant_id: UUID, client_id: str,
        indexing: list[UUID],
    ) -> None:
        author_token, author_id = author
        piece = _make(tenant_id, client_id, author_id)
        r = _post(author_token, piece, "submit")
        assert r.status_code == 200 and r.json()["status"] == "review"
        assert _docs(tenant_id, piece) == []  # not in the index while it is only in review
        r = _post(manager, piece, "approve")
        body = r.json()
        assert r.status_code == 200 and body["status"] == "approved"
        assert body["approved_by"] and body["approved_at"]
        [doc] = _docs(tenant_id, piece)
        assert doc.title == "Approved content: Launch post" and doc.status == "pending"
        assert "Launch post" in doc.content and BODY in doc.content
        assert indexing == [doc.id]
        r = _post(manager, piece, "publish", published_url="https://example.com/cold-brew")
        body = r.json()
        assert r.status_code == 200 and body["status"] == "published"
        assert body["published_url"] == "https://example.com/cold-brew" and body["published_at"]
        assert len(_docs(tenant_id, piece)) == 1  # a published piece stays in the index
        trail = _audit(tenant_id, piece)
        assert [a for a, _ in trail] == [
            "content.submitted", "content.approved", "content.published"
        ]
        assert [(m["from"], m["to"]) for _, m in trail] == [
            ("draft", "review"), ("review", "approved"), ("approved", "published")
        ]
        assert trail[2][1]["url"] == "https://example.com/cold-brew"

    def test_a_manager_can_send_a_piece_back_for_changes(
        self, author: tuple[str, UUID], manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, author[1], "review")
        r = _post(manager, piece, "request-changes")
        assert r.status_code == 200 and r.json()["status"] == "draft"
        assert _audit(tenant_id, piece)[0][0] == "content.changes_requested"
        # and the author can work on it and submit it again
        assert _patch(author[0], piece, body="Reworked").status_code == 200
        assert _post(author[0], piece, "submit").json()["status"] == "review"

    def test_publishing_needs_no_address(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "approved")
        r = _post(manager, piece, "publish")
        assert r.status_code == 200 and r.json()["published_url"] is None

    @pytest.mark.parametrize("url", ["javascript:alert(1)", "ftp://x.test/a", "not a url", " "])
    def test_only_a_web_address_can_be_recorded_as_where_it_was_published(
        self, manager: str, tenant_id: UUID, client_id: str, url: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "approved")
        assert _post(manager, piece, "publish", published_url=url).status_code == 422

    @pytest.mark.parametrize(
        ("status", "action"),
        [
            ("draft", "approve"), ("draft", "request-changes"), ("draft", "publish"),
            ("review", "submit"), ("review", "publish"),
            ("approved", "submit"), ("approved", "approve"), ("approved", "request-changes"),
            ("published", "submit"), ("published", "approve"), ("published", "publish"),
        ],
    )
    def test_a_step_out_of_order_is_a_conflict(
        self, manager: str, tenant_id: UUID, client_id: str, status: str, action: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, status)
        r = _post(manager, piece, action)
        assert r.status_code == 409 and status in r.json()["detail"]

    def test_two_approvals_at_once_leave_one_approval_and_one_conflict(
        self, manager: str, admin_token: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "review")
        with ThreadPoolExecutor(2) as pool:
            codes = sorted(
                f.result().status_code
                for f in [pool.submit(_post, t, piece, "approve") for t in (manager, admin_token)]
            )
        assert codes == [200, 409]
        assert len(_docs(tenant_id, piece)) == 1
        assert [a for a, _ in _audit(tenant_id, piece)] == ["content.approved"]


class TestWhoMayDoWhat:
    def test_a_member_can_submit_and_edit_their_own_draft_but_not_review_it(
        self, author: tuple[str, UUID], tenant_id: UUID, client_id: str
    ) -> None:
        token, user_id = author
        piece = _make(tenant_id, client_id, user_id)
        assert _patch(token, piece, title="My title").status_code == 200
        for action in ("approve", "request-changes", "publish"):
            assert _post(token, piece, action).status_code == 403
        assert _post(token, piece, "submit").status_code == 200

    def test_a_member_cannot_touch_someone_elses_piece(
        self, author: tuple[str, UUID], peer: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, author[1])
        assert _patch(peer, piece, title="Mine now").status_code == 403
        assert _post(peer, piece, "submit").status_code == 403
        assert _call(peer, "GET", piece).status_code == 200  # everyone can read it

    def test_a_member_cannot_edit_their_piece_once_it_is_submitted_but_a_manager_can(
        self, author: tuple[str, UUID], manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, author[1], "review")
        assert _patch(author[0], piece, title="Sneaky").status_code == 403
        r = _patch(manager, piece, title="Tightened")
        assert r.status_code == 200 and r.json()["title"] == "Tightened"
        assert r.json()["status"] == "review"  # a manager's edit does not change the stage

    def test_a_manager_can_submit_and_edit_any_draft(
        self, author: tuple[str, UUID], manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, author[1])
        assert _patch(manager, piece, title="Edited by a manager").status_code == 200
        assert _post(manager, piece, "submit").status_code == 200

    def test_the_admin_has_the_same_powers(
        self, admin_token: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "review")
        assert _post(admin_token, piece, "approve").status_code == 200
        assert _post(admin_token, piece, "publish").status_code == 200

    def test_another_tenant_finds_nothing_to_act_on(
        self, other_token: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "review")
        for action in ("submit", "request-changes", "approve", "publish"):
            assert _post(other_token, piece, action).status_code == 404
        assert _patch(other_token, piece, title="x").status_code == 404
        assert _post(other_token, str(uuid4()), "approve").status_code == 404


class TestEditing:
    def test_the_title_keyword_and_text_of_the_selected_variation_change(
        self, author: tuple[str, UUID], tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, author[1])
        r = _patch(
            author[0], piece, title="  New title ", body=" Better text. ", target_keyword="brew"
        )
        out = r.json()
        assert r.status_code == 200
        assert (out["title"], out["target_keyword"]) == ("New title", "brew")
        [variation] = out["variations"]
        assert variation["body"] == "Better text." and variation["is_selected"] is True
        assert _audit(tenant_id, piece)[0][1]["fields"] == ["body", "target_keyword", "title"]

    @pytest.mark.parametrize(
        "body", [{}, {"title": ""}, {"body": ""}, {"target_keyword": ""}, {"title": "x" * 301}]
    )
    def test_an_empty_or_invalid_edit_is_refused(
        self, author: tuple[str, UUID], tenant_id: UUID, client_id: str, body: dict[str, Any]
    ) -> None:
        piece = _make(tenant_id, client_id, author[1])
        assert _patch(author[0], piece, **body).status_code == 422

    def test_a_published_piece_cannot_be_edited_by_anyone(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "published")
        r = _patch(manager, piece, title="Too late")
        assert r.status_code == 409 and "published" in r.json()["detail"]

    def test_editing_an_approved_piece_sends_it_back_to_review_and_out_of_the_index(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "review")
        approved = _post(manager, piece, "approve").json()
        assert approved["approved_by"] and len(_docs(tenant_id, piece)) == 1
        r = _patch(manager, piece, body="A changed text the approval never covered.")
        out = r.json()
        assert out["status"] == "review"
        assert out["approved_by"] is None and out["approved_at"] is None
        assert _docs(tenant_id, piece) == []
        edits = [m for a, m in _audit(tenant_id, piece) if a == "content.edited"]
        assert [(m["from"], m["to"]) for m in edits] == [("approved", "review")]
        # approving it again indexes the new text
        _post(manager, piece, "approve")
        [doc] = _docs(tenant_id, piece)
        assert "A changed text" in doc.content and BODY not in doc.content

    def test_a_manager_editing_a_piece_in_review_leaves_the_index_alone(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "review")
        assert _patch(manager, piece, title="Still in review").json()["status"] == "review"
        assert _docs(tenant_id, piece) == []


class TestTheIndex:
    def test_approved_content_can_be_found_by_a_later_search_and_a_piece_in_review_cannot(
        self, manager: str, tenant_id: UUID, client_id: str, indexing: list[UUID]
    ) -> None:
        piece = _make(tenant_id, client_id, None, "review")
        _post(manager, piece, "approve")

        async def search() -> list[str]:
            async with db_engine.AsyncSessionLocal() as s:
                await set_rls_context(s, tenant_id=tenant_id)
                found = await search_chunks(
                    s, tenant_id=tenant_id, client_id=UUID(client_id),
                    query="cold brew steeps twelve hours Brew Harbor",
                )
                return [c.document_title for c in found]

        async def index() -> None:
            async with db_engine.AsyncSessionLocal() as s:
                await ingest_document(s, tenant_id, indexing[-1])

        asyncio.run(index())
        assert "Approved content: Launch post" in asyncio.run(search())
        _patch(manager, piece, title="Launch post v2")  # back to review: out of the index
        assert "Approved content: Launch post" not in asyncio.run(search())

    def test_the_index_document_of_a_piece_cannot_be_deleted_by_hand(
        self, manager: str, admin_token: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, "review")
        _post(manager, piece, "approve")
        [doc] = _docs(tenant_id, piece)
        r = client.delete(f"/api/v1/documents/{doc.id}", headers=_auth(admin_token))
        assert r.status_code == 409 and "approved content" in r.json()["detail"]



class TestExport:
    def test_markdown_downloads_with_a_front_matter_block(
        self, peer: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(
            tenant_id, client_id, None, kind="blog", body="## Intro\n\nSteep it slowly.",
            meta={"meta_description": "How to make cold brew."},
        )
        r = _call(peer, "GET", piece, "export")  # a member can export
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/markdown")
        assert r.headers["content-disposition"] == 'attachment; filename="cold-brew-at-home.md"'
        assert r.text == (
            '---\ntitle: "Cold brew at home"\ndescription: "How to make cold brew."\n'
            'keyword: "coffee"\n---\n\n## Intro\n\nSteep it slowly.\n'
        )

    def test_a_social_post_exports_with_its_platform_and_no_heading(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, body="Fresh beans\ntoday #coffee")
        md = _call(manager, "GET", piece, "export?format=md")
        assert 'platform: "x"' in md.text and "description" not in md.text
        html = _call(manager, "GET", piece, "export?format=html")
        assert "<h1>" not in html.text and "<br" in html.text and "#coffee" in html.text

    def test_a_blog_exports_as_a_complete_page_with_its_title(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, kind="blog", body="Hello **world**")
        r = _call(manager, "GET", piece, "export?format=html")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
        assert r.headers["content-disposition"] == 'attachment; filename="cold-brew-at-home.html"'
        assert r.text.startswith("<!doctype html>") and "<h1>Cold brew at home</h1>" in r.text
        assert "<strong>world</strong>" in r.text

    def test_the_download_can_never_run_script_in_the_apis_own_page(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None)
        for fmt in ("md", "html"):
            r = _call(manager, "GET", piece, f"export?format={fmt}")
            assert r.headers["x-content-type-options"] == "nosniff"
            assert r.headers["content-security-policy"] == "default-src 'none'; sandbox"
            assert r.headers["content-disposition"].startswith("attachment;")

    def test_hostile_text_stored_in_a_piece_comes_out_of_the_html_export_clean(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        hostile = (
            "Intro <script>alert(1)</script><img src=x onerror=alert(1)> "
            "[go](javascript:alert(2)) <a href='javascript:alert(3)' onclick='x()'>link</a>"
        )
        piece = _make(
            tenant_id, client_id, None, kind="blog", body=hostile,
            meta={"meta_description": '"><script>alert(4)</script>'},
        )
        out = _call(manager, "GET", piece, "export?format=html").text.lower()
        # The script, the handlers and the javascript: link are gone, with what they carried.
        for bad in ("<script", "onerror", "onclick", 'href="javascript', "alert(1)", "alert(3)"):
            assert bad not in out, bad
        # A Markdown link to javascript: is not a link at all: it stays as inert text.
        assert "<a href=\"javascript" not in out and "[go](javascript:alert(2))" in out
        assert "intro" in out

    def test_a_piece_of_any_status_can_be_exported(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        for status in ("draft", "review", "approved", "published"):
            piece = _make(tenant_id, client_id, None, status)
            assert _call(manager, "GET", piece, "export").status_code == 200

    def test_the_selected_variation_is_the_one_exported(
        self, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, body="The first text")
        edited = _patch(manager, piece, body="The edited text")
        assert edited.status_code == 200
        assert "The edited text" in _call(manager, "GET", piece, "export").text

    def test_other_tenants_unknown_pieces_and_unknown_formats_are_refused(
        self, other_token: str, manager: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None)
        assert _call(other_token, "GET", piece, "export").status_code == 404
        assert _call(manager, "GET", str(uuid4()), "export").status_code == 404
        assert _call(manager, "GET", piece, "export?format=pdf").status_code == 422


class TestSeoAnalysis:
    """FR-CON-03: the score is saved with the piece; the model's proposals are optional."""

    @staticmethod
    def _model(monkeypatch: pytest.MonkeyPatch, reply: Any) -> list[int]:
        calls: list[int] = []

        async def complete(*_: Any, **__: Any) -> Any:
            calls.append(1)
            if isinstance(reply, Exception):
                raise reply
            return SimpleNamespace(parsed=reply)

        monkeypatch.setattr(seo_analysis.gateway, "complete", complete)
        return calls

    def test_the_score_and_the_proposals_are_saved_with_the_piece(
        self, admin_token: str, tenant_id: UUID, client_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._model(monkeypatch, SeoSuggestions(titles=["A better title"], meta_descriptions=[]))
        piece = _make(tenant_id, client_id, None, kind="blog")
        r = _post(admin_token, piece, "seo-analysis")
        body = r.json()
        assert r.status_code == 200 and body["titles"] == ["A better title"]
        assert body["note"] is None and 0 <= body["score"] <= 100
        assert all(c["reason"] for c in body["checks"])
        saved = client.get(f"/api/v1/content/{piece}", headers=_auth(admin_token)).json()
        assert saved["seo_score"] == body["score"]
        assert saved["variations"][0]["meta"]["seo"]["score"] == body["score"]
        assert [a for a, _ in _audit(tenant_id, piece)] == ["content.seo_analysed"]

    def test_without_a_model_the_score_is_still_given_with_the_reason(
        self, admin_token: str, tenant_id: UUID, client_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._model(monkeypatch, gateway.NoRouteError("none"))
        piece = _make(tenant_id, client_id, None, kind="blog")
        body = _post(admin_token, piece, "seo-analysis").json()
        assert body["titles"] == [] and "analysis task" in body["note"]
        assert body["score"] >= 0 and body["checks"]

    def test_a_social_post_is_scored_without_asking_a_model(
        self, admin_token: str, tenant_id: UUID, client_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = self._model(monkeypatch, SeoSuggestions())
        piece = _make(tenant_id, client_id, None)
        r = _post(admin_token, piece, "seo-analysis")
        assert r.status_code == 200 and calls == []
        assert {c["name"] for c in r.json()["checks"]} == set(SOCIAL_WEIGHTS)

    def test_another_tenant_cannot_analyse_it(
        self, other_token: str, admin_token: str, tenant_id: UUID, client_id: str
    ) -> None:
        piece = _make(tenant_id, client_id, None, kind="blog")
        assert _post(other_token, piece, "seo-analysis").status_code == 404


class TestVariations:
    """FR-CON-04: more versions of the text, one winner, results typed in by hand."""

    @staticmethod
    def _model(monkeypatch: pytest.MonkeyPatch, fail_from: int | None = None) -> list[int]:
        calls: list[int] = []

        async def complete(*_: Any, **__: Any) -> Any:
            if fail_from is not None and len(calls) >= fail_from:
                raise gateway.NoRouteError("none")
            calls.append(1)
            n = len(calls)
            return SimpleNamespace(
                parsed=ContentDraft(title=f"Title {n}", body=f"Version {n} of our coffee."),
                text="",
            )

        monkeypatch.setattr(generator.gateway, "complete", complete)
        return calls

    @staticmethod
    def _state(token: str, piece: str) -> dict[str, Any]:
        return client.get(f"/api/v1/content/{piece}", headers=_auth(token)).json()

    def test_the_next_labels_are_filled_each_with_its_own_angle(
        self, admin_token: str, tenant_id: UUID, client_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._model(monkeypatch)
        piece = _make(tenant_id, client_id, None)
        r = _post(admin_token, piece, "variations", count=2)
        assert r.status_code == 200 and r.json()["note"] is None
        made = r.json()["content"]["variations"]
        assert [v["label"] for v in made] == ["A", "B", "C"]
        assert [v["meta"].get("angle") for v in made] == [None, "hook", "tone"]
        assert [v["is_selected"] for v in made] == [True, False, False]
        assert [a for a, _ in _audit(tenant_id, piece)] == ["content.variations_created"]

    def test_a_model_that_stops_part_way_keeps_what_it_made(
        self, admin_token: str, tenant_id: UUID, client_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._model(monkeypatch, fail_from=1)
        piece = _make(tenant_id, client_id, None)
        r = _post(admin_token, piece, "variations", count=3)
        body = r.json()
        assert r.status_code == 200 and "Stopped after 1" in body["note"]
        assert [v["label"] for v in body["content"]["variations"]] == ["A", "B"]

    def test_a_piece_holds_at_most_five(
        self, admin_token: str, tenant_id: UUID, client_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._model(monkeypatch)
        piece = _make(tenant_id, client_id, None)
        assert _post(admin_token, piece, "variations", count=4).status_code == 200
        assert _post(admin_token, piece, "variations", count=1).status_code == 409
        assert _post(admin_token, piece, "variations", count=5).status_code == 422

    def test_choosing_a_winner_unmarks_the_old_one_and_scores_the_new_text(
        self, admin_token: str, tenant_id: UUID, client_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._model(monkeypatch)
        piece = _make(tenant_id, client_id, None)
        _post(admin_token, piece, "variations", count=2)
        r = _post(admin_token, piece, "variations/C/select")
        assert r.status_code == 200
        shown = {v["label"]: v["is_selected"] for v in r.json()["variations"]}
        assert shown == {"A": False, "B": False, "C": True}
        assert r.json()["voice_score"] is None  # the client has no brand profile to score with
        assert r.json()["seo_score"] is not None  # scored when chosen: it is the text's own
        assert _post(admin_token, piece, "variations/E/select").status_code == 404

    def test_two_people_choosing_at_once_leave_exactly_one_winner(
        self, manager: str, admin_token: str, tenant_id: UUID, client_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._model(monkeypatch)
        piece = _make(tenant_id, client_id, None)
        _post(admin_token, piece, "variations", count=2)
        with ThreadPoolExecutor(2) as pool:
            jobs = [
                pool.submit(_post, t, piece, f"variations/{label}/select")
                for t, label in ((manager, "B"), (admin_token, "C"))
            ]
            assert [j.result().status_code for j in jobs] == [200, 200]
        shown = self._state(admin_token, piece)["variations"]
        picked = [v["label"] for v in shown if v["is_selected"]]
        assert len(picked) == 1 and picked[0] in ("B", "C")

    def test_a_new_winner_sends_an_approved_piece_back_to_review(
        self, manager: str, admin_token: str, tenant_id: UUID, client_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._model(monkeypatch)
        piece = _make(tenant_id, client_id, None, "approved")
        _post(admin_token, piece, "variations", count=1)
        assert _post(manager, piece, "variations/B/select").json()["status"] == "review"

    def test_results_can_be_typed_in_after_publishing_by_the_author_or_a_manager_only(
        self, author: tuple[str, UUID], peer: str, manager: str, tenant_id: UUID, client_id: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._model(monkeypatch)
        token, user_id = author
        piece = _make(tenant_id, client_id, user_id)
        _post(token, piece, "variations", count=1)
        published = _make(tenant_id, client_id, user_id, "published")
        assert _call(peer, "PATCH", piece, "variations/A", result_notes="x").status_code == 403
        r = _call(token, "PATCH", piece, "variations/A", result_notes="  12 clicks  ")
        a = r.json()["variations"][0]
        assert r.status_code == 200 and a["result_notes"] == "12 clicks"
        r = _call(manager, "PATCH", published, "variations/A", result_notes=None)
        assert r.status_code == 200 and r.json()["variations"][0]["result_notes"] is None


class TestRescoringOnEdit:
    """FR-CON-02, FR-CON-03: a piece's scores are those of the text it has now."""

    @pytest.fixture
    def banned(self, tenant_id: UUID, client_id: str) -> Any:
        async def _set(on: bool) -> None:
            async with db_engine.AsyncSessionLocal() as s:
                await set_rls_context(s, tenant_id=tenant_id)
                await s.execute(
                    text("DELETE FROM brand_profiles WHERE client_id = :c"), {"c": client_id}
                )
                if on:
                    s.add(BrandProfile(
                        tenant_id=tenant_id, client_id=UUID(client_id), banned_terms=["stale"]
                    ))
                await s.commit()

        asyncio.run(_set(True))
        yield
        asyncio.run(_set(False))

    @staticmethod
    def _judge(monkeypatch: pytest.MonkeyPatch) -> list[int]:
        calls: list[int] = []

        async def complete(*_: Any, **__: Any) -> Any:
            calls.append(1)
            raise gateway.NoRouteError("none")  # the rules alone score the voice

        monkeypatch.setattr(gateway, "complete", complete)
        return calls

    def test_editing_the_text_scores_voice_and_seo_again(
        self, admin_token: str, tenant_id: UUID, client_id: str, banned: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._judge(monkeypatch)
        piece = _make(tenant_id, client_id, None)
        r = _patch(admin_token, piece, body="Stale coffee, poured fresh.")
        body = r.json()
        assert r.status_code == 200 and body["seo_score"] is not None
        assert body["voice_score"] == 75  # one banned term, 25 points
        meta = body["variations"][0]["meta"]
        assert meta["voice"]["rules"]["banned_found"] and meta["seo"]["score"] == body["seo_score"]
        fixed = _patch(admin_token, piece, body="Fresh coffee, poured fresh.").json()
        assert fixed["voice_score"] == 100

    def test_editing_only_the_title_scores_seo_without_asking_the_judge(
        self, admin_token: str, tenant_id: UUID, client_id: str, banned: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = self._judge(monkeypatch)
        piece = _make(tenant_id, client_id, None, kind="blog")
        before = _patch(admin_token, piece, body="Plain words.").json()["seo_score"]
        asked = len(calls)
        after = _patch(admin_token, piece, title="Coffee: a guide for new fans of the roast").json()
        assert len(calls) == asked
        assert after["seo_score"] != before

    def test_a_meta_description_is_saved_with_the_text_and_scored(
        self, admin_token: str, tenant_id: UUID, client_id: str, banned: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = self._judge(monkeypatch)
        piece = _make(tenant_id, client_id, None, kind="blog")
        meta = "Learn how coffee is roasted and brewed, with simple steps for a great cup at home."
        r = _patch(admin_token, piece, meta_description=meta)
        saved = r.json()["variations"][0]["meta"]
        assert r.status_code == 200 and saved["meta_description"] == meta
        checks = {c["name"]: c["earned"] for c in saved["seo"]["checks"]}
        assert checks["meta_description"] > 0 and calls == []  # the text did not change
