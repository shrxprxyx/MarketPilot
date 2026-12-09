"""The report endpoints (Part 4f): who may do what, what is refused, idempotent retries, that
regenerating keeps history, and that another tenant sees nothing. The build itself is
test_report_runner; here the queue is a recorder."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.api.v1.reports as reports_api
import app.db.engine as db_engine
from app.auth.jwt import create_access_token
from app.auth.password import hash_password
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.user import User

client = TestClient(app, raise_server_exceptions=False)

_ADMIN = {"email": "rp-admin@example.com", "password": "rppass123456789", "tenant_name": "Rp Co"}
_OTHER = {"email": "rp-other@example.com", "password": "rpother12345678", "tenant_name": "Rp B"}
_EMAILS = ("rp-admin@example.com", "rp-other@example.com", "rp-member@example.com")
THIS_MONTH = datetime.now(UTC).strftime("%Y-%m")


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
        async with db_engine.AsyncSessionLocal() as s:
            await s.execute(text("DELETE FROM tenants WHERE slug IN ('rp-co', 'rp-b')"))
            await s.execute(text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)})
            await s.commit()

    asyncio.run(_delete())


@pytest.fixture(scope="module")
def admin() -> str:
    return _register(_ADMIN)


@pytest.fixture(scope="module")
def other() -> str:
    return _register(_OTHER)


@pytest.fixture(scope="module")
def tenant_id(admin: str) -> UUID:
    return UUID(client.get("/api/v1/me", headers=_auth(admin)).json()["tenant_id"])


@pytest.fixture(scope="module")
def member(tenant_id: UUID) -> str:
    async def _make() -> str:
        async with db_engine.AsyncSessionLocal() as s:
            user = User(email="rp-member@example.com", hashed_password=hash_password("x-pass-1234"))
            s.add(user)
            await s.flush()
            await set_rls_context(s, tenant_id=tenant_id, user_id=user.id)
            s.add(Membership(user_id=user.id, tenant_id=tenant_id, role="member", status="active"))
            await s.commit()
            return create_access_token(user.id, tenant_id, "member")

    return asyncio.run(_make())


@pytest.fixture(scope="module")
def cid(admin: str) -> str:
    r = client.post("/api/v1/clients", json={"name": "Rp Client"}, headers=_auth(admin))
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[UUID, UUID]]:
    seen: list[tuple[UUID, UUID]] = []
    monkeypatch.setattr(reports_api, "enqueue_report", lambda t, j: seen.append((t, j)))
    return seen


def _create(token: str, client_id: str, **body: Any) -> Any:
    extra = body.pop("headers", {})
    return client.post(
        f"/api/v1/clients/{client_id}/reports",
        json={"month": THIS_MONTH, **body},
        headers={**_auth(token), **extra},
    )


def _audits(tenant_id: UUID, action: str) -> int:
    async def _count() -> int:
        async with db_engine.AsyncSessionLocal() as s:
            await set_rls_context(s, tenant_id=tenant_id, user_id=None)
            row = await s.execute(
                text("SELECT count(*) FROM audit_log WHERE action = :a"), {"a": action}
            )
            return int(row.scalar_one())

    return asyncio.run(_count())


class TestCreate:
    def test_a_manager_queues_a_report_and_it_is_audited(
        self, admin: str, tenant_id: UUID, cid: str, queued: list[Any]
    ) -> None:
        before = _audits(tenant_id, "report.generated")
        r = _create(admin, cid, sections=["tasks", "audit"])
        assert r.status_code == 202, r.text
        body = r.json()
        assert queued == [(queued[0][0], UUID(body["job_id"]))]
        detail = client.get(f"/api/v1/reports/{body['report_id']}", headers=_auth(admin)).json()
        assert detail["status"] == "queued" and detail["data"] == {}
        assert detail["sections"] == ["audit", "tasks"]  # snapshot order, not request order
        assert detail["job_id"] == body["job_id"]
        assert (detail["period_start"][-2:], detail["period_end"][:7]) == ("01", THIS_MONTH)
        assert _audits(tenant_id, "report.generated") == before + 1

    def test_the_default_is_every_section(self, admin: str, cid: str, queued: list[Any]) -> None:
        r = client.post(
            f"/api/v1/clients/{cid}/reports", json={"month": THIS_MONTH}, headers=_auth(admin)
        )
        detail = client.get(f"/api/v1/reports/{r.json()['report_id']}", headers=_auth(admin))
        assert detail.json()["sections"] == [
            "summary", "audit", "traffic", "search", "social", "content", "tasks", "next_month",
        ]

    def test_a_member_cannot_generate(self, member: str, cid: str, queued: list[Any]) -> None:
        assert _create(member, cid).status_code == 403
        assert queued == []

    @pytest.mark.parametrize(
        "body",
        [
            {"sections": ["audit", "nonsense"]},
            {"sections": []},
            {"month": "2026-13"},
            {"month": "2999-01"},
        ],
    )
    def test_bad_requests_are_422_and_queue_nothing(
        self, admin: str, cid: str, queued: list[Any], body: dict[str, Any]
    ) -> None:
        assert _create(admin, cid, **body).status_code == 422
        assert queued == []

    def test_an_unknown_client_is_404_and_an_archived_one_409(
        self, admin: str, tenant_id: UUID, cid: str, queued: list[Any]
    ) -> None:
        assert _create(admin, "00000000-0000-0000-0000-000000000000").status_code == 404
        made = client.post("/api/v1/clients", json={"name": "Gone"}, headers=_auth(admin))
        gone = made.json()["id"]

        async def _archive() -> None:
            async with db_engine.AsyncSessionLocal() as s:
                await set_rls_context(s, tenant_id=tenant_id, user_id=None)
                await s.execute(
                    text("UPDATE clients SET status = 'archived' WHERE id = :i"), {"i": gone}
                )
                await s.commit()

        asyncio.run(_archive())
        assert _create(admin, gone).status_code == 409

    def test_regenerating_makes_a_new_report_and_keeps_the_old_one(
        self, admin: str, queued: list[Any]
    ) -> None:
        made = client.post("/api/v1/clients", json={"name": "Twice"}, headers=_auth(admin))
        twice = made.json()["id"]
        first = _create(admin, twice, sections=["audit"]).json()
        second = _create(admin, twice, sections=["tasks"]).json()
        assert first["report_id"] != second["report_id"]
        listed = client.get(f"/api/v1/clients/{twice}/reports", headers=_auth(admin)).json()
        assert [i["id"] for i in listed["items"]] == [second["report_id"], first["report_id"]]
        assert listed["items"][1]["sections"] == ["audit"]  # the first is unchanged

    def test_a_broken_queue_is_still_202_and_the_report_shows_failed(
        self, admin: str, cid: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def down(t: UUID, j: UUID) -> None:
            raise OSError("redis is down")

        monkeypatch.setattr(reports_api, "enqueue_report", down)
        r = _create(admin, cid)
        assert r.status_code == 202
        job = client.get(f"/api/v1/jobs/{r.json()['job_id']}", headers=_auth(admin)).json()
        assert job["status"] == "failed"
        detail = client.get(f"/api/v1/reports/{r.json()['report_id']}", headers=_auth(admin))
        assert detail.json()["status"] == "failed"


class TestIdempotency:
    def test_a_retry_with_the_same_key_returns_the_first_job_once(
        self, admin: str, cid: str, queued: list[Any]
    ) -> None:
        key = {"Idempotency-Key": "report-retry-0001"}
        first = _create(admin, cid, headers=key).json()
        again = _create(admin, cid, headers=key).json()
        assert again == first
        assert len(queued) == 1

    def test_the_same_key_for_a_different_request_is_refused(
        self, admin: str, cid: str, queued: list[Any]
    ) -> None:
        key = {"Idempotency-Key": "report-retry-0002"}
        assert _create(admin, cid, headers=key).status_code == 202
        assert _create(admin, cid, sections=["audit"], headers=key).status_code == 422


class TestReadAndDelete:
    def test_every_role_reads_and_the_list_has_no_snapshot(
        self, admin: str, member: str, cid: str, queued: list[Any]
    ) -> None:
        report_id = _create(admin, cid).json()["report_id"]
        listed = client.get(f"/api/v1/clients/{cid}/reports", headers=_auth(member))
        assert listed.status_code == 200
        assert all("data" not in i for i in listed.json()["items"])
        assert client.get(f"/api/v1/reports/{report_id}", headers=_auth(member)).status_code == 200

    def test_the_list_pages_newest_first(self, admin: str, queued: list[Any]) -> None:
        made = client.post("/api/v1/clients", json={"name": "Pages"}, headers=_auth(admin))
        pages = made.json()["id"]
        ids = [_create(admin, pages).json()["report_id"] for _ in range(3)]
        first = client.get(f"/api/v1/clients/{pages}/reports?limit=2", headers=_auth(admin)).json()
        assert [i["id"] for i in first["items"]] == [ids[2], ids[1]]
        rest = client.get(
            f"/api/v1/clients/{pages}/reports?limit=2&cursor={first['next_cursor']}",
            headers=_auth(admin),
        ).json()
        assert [i["id"] for i in rest["items"]] == [ids[0]] and rest["next_cursor"] is None
        assert client.get(
            f"/api/v1/clients/{pages}/reports?cursor=junk", headers=_auth(admin)
        ).status_code == 400

    def test_delete_is_for_managers_and_is_audited(
        self, admin: str, member: str, tenant_id: UUID, cid: str, queued: list[Any]
    ) -> None:
        report_id = _create(admin, cid).json()["report_id"]
        before = _audits(tenant_id, "report.deleted")
        denied = client.delete(f"/api/v1/reports/{report_id}", headers=_auth(member))
        assert denied.status_code == 403
        deleted = client.delete(f"/api/v1/reports/{report_id}", headers=_auth(admin))
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/reports/{report_id}", headers=_auth(admin)).status_code == 404
        assert _audits(tenant_id, "report.deleted") == before + 1

    def test_it_needs_a_login(self, cid: str) -> None:
        assert client.get(f"/api/v1/clients/{cid}/reports").status_code == 401


def test_another_tenant_cannot_read_list_create_or_delete(
    admin: str, other: str, cid: str, queued: list[Any]
) -> None:
    report_id = _create(admin, cid).json()["report_id"]
    assert client.get(f"/api/v1/reports/{report_id}", headers=_auth(other)).status_code == 404
    assert client.get(f"/api/v1/clients/{cid}/reports", headers=_auth(other)).status_code == 404
    assert _create(other, cid).status_code == 404
    assert client.delete(f"/api/v1/reports/{report_id}", headers=_auth(other)).status_code == 404
    assert client.get(f"/api/v1/reports/{report_id}", headers=_auth(admin)).status_code == 200


class TestPdfDownload:
    """GET /reports/{id}/pdf (Part 5c). The PDF is made by the job; here a stored one is served."""

    @staticmethod
    def _store_pdf(tenant_id: UUID, report_id: str, data: bytes) -> None:
        async def _go() -> None:
            async with db_engine.AsyncSessionLocal() as s:
                await set_rls_context(s, tenant_id=tenant_id, user_id=None)
                await s.execute(
                    text("UPDATE reports SET pdf = :p, pdf_size = :n WHERE id = :id"),
                    {"p": data, "n": len(data), "id": report_id},
                )
                await s.commit()

        asyncio.run(_go())

    def test_a_report_without_a_pdf_is_404(self, admin: str, cid: str, queued: list[Any]) -> None:
        report_id = _create(admin, cid).json()["report_id"]
        r = client.get(f"/api/v1/reports/{report_id}/pdf", headers=_auth(admin))
        assert r.status_code == 404
        assert client.get(f"/api/v1/reports/{report_id}", headers=_auth(admin)).json()[
            "pdf_size"
        ] is None

    def test_every_role_downloads_it_as_a_private_attachment(
        self, admin: str, member: str, tenant_id: UUID, cid: str, queued: list[Any]
    ) -> None:
        report_id = _create(admin, cid).json()["report_id"]
        self._store_pdf(tenant_id, report_id, b"%PDF-1.4 fake")
        r = client.get(f"/api/v1/reports/{report_id}/pdf", headers=_auth(member))
        assert r.status_code == 200 and r.content == b"%PDF-1.4 fake"
        assert r.headers["content-type"] == "application/pdf"
        assert r.headers["content-disposition"] == (
            f'attachment; filename="report-{THIS_MONTH}.pdf"'
        )
        assert r.headers["cache-control"] == "private, no-store"
        assert r.headers["x-content-type-options"] == "nosniff"
        detail = client.get(f"/api/v1/reports/{report_id}", headers=_auth(member)).json()
        assert detail["pdf_size"] == len(b"%PDF-1.4 fake")
        assert "pdf" not in detail  # the bytes are never part of the JSON

    def test_it_needs_a_login_and_another_tenant_gets_404(
        self, admin: str, other: str, tenant_id: UUID, cid: str, queued: list[Any]
    ) -> None:
        report_id = _create(admin, cid).json()["report_id"]
        self._store_pdf(tenant_id, report_id, b"%PDF-1.4 fake")
        assert client.get(f"/api/v1/reports/{report_id}/pdf").status_code == 401
        theirs = client.get(f"/api/v1/reports/{report_id}/pdf", headers=_auth(other))
        assert theirs.status_code == 404
