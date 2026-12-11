"""The shared integration service (Part 6a): credentials are checked before they are stored, kept
only as ciphertext, and never reach a log line or the audit trail. The provider is a fake whose
`check()` answers as a real one would."""

import json
import logging
from typing import Any, ClassVar
from uuid import UUID

import pytest
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

import app.db.base_imports  # noqa: F401  (registers every model so the relationships resolve)
import app.db.engine as db_engine
from app.core.crypto import decrypt_secret
from app.db.rls import set_rls_context
from app.integrations import service
from app.integrations.service import IntegrationError, ProviderError
from app.models.audit_log import AuditLog
from app.models.google import CONNECTED, NEEDS_RECONNECT, Integration
from app.models.tenant import Tenant
from app.models.user import User

SLUG, EMAIL = "int-svc-co", "int-svc@example.com"
SECRET = "xxxx yyyy zzzz-app-password"


class FakeCredentials(BaseModel):
    site: str = Field(min_length=3)
    password: str = Field(min_length=1)


class FakeProvider:
    name: ClassVar[str] = "fake"
    credentials: ClassVar[type[BaseModel]] = FakeCredentials
    outcome: ProviderError | None = None
    calls = 0

    async def check(self, credentials: Any) -> str:
        FakeProvider.calls += 1
        if FakeProvider.outcome is not None:
            raise FakeProvider.outcome
        return str(credentials.site)


@pytest.fixture(autouse=True)
def _provider(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeProvider.outcome, FakeProvider.calls = None, 0
    monkeypatch.setitem(service.PROVIDERS, "fake", FakeProvider())


async def _cleanup() -> None:
    async with db_engine.AsyncSessionLocal() as s:
        await s.execute(text("DELETE FROM tenants WHERE slug = :s"), {"s": SLUG})
        await s.execute(text("DELETE FROM users WHERE email = :e"), {"e": EMAIL})
        await s.commit()


@pytest.fixture
async def who() -> Any:
    await _cleanup()
    async with db_engine.AsyncSessionLocal() as s:
        tenant = Tenant(name="Int Svc Co", slug=SLUG)
        user = User(email=EMAIL, hashed_password="x")
        s.add_all([tenant, user])
        await s.commit()
        ids = (tenant.id, user.id)
    yield ids
    await _cleanup()


async def _session(tenant_id: UUID) -> Any:
    s = db_engine.AsyncSessionLocal()
    await set_rls_context(s, tenant_id=tenant_id)
    return s


GOOD = {"site": "example.com", "password": SECRET}


async def _connect(
    s: Any, who: Any, *, provider: str = "fake", raw: dict[str, Any] | None = None
) -> Any:
    return await service.connect(
        s, tenant_id=who[0], user_id=who[1], provider=provider, raw=GOOD if raw is None else raw
    )


async def test_a_good_connection_is_stored_as_ciphertext_and_audited(who: Any) -> None:
    tenant_id, user_id = who
    async with await _session(tenant_id) as s:
        row = await service.connect(
            s, tenant_id=tenant_id, user_id=user_id, provider="fake", raw=GOOD, ip="203.0.113.9"
        )
        await s.commit()
        await set_rls_context(s, tenant_id=tenant_id)  # the commit ended the transaction
        assert (row.label, row.status, row.last_error, row.connected_by) == (
            "example.com", CONNECTED, None, user_id,
        )
        assert SECRET not in row.config_enc and "example.com" not in row.config_enc
        assert json.loads(decrypt_secret(row.config_enc)) == GOOD
        assert service.credentials_of(row) == GOOD
        audit = (
            await s.scalars(select(AuditLog).where(AuditLog.action == "integration.connected"))
        ).one()
        assert audit.meta == {"provider": "fake", "label": "example.com"}
        assert audit.actor_id == user_id and audit.ip == "203.0.113.9"
        assert SECRET not in json.dumps(audit.meta)


async def test_bad_credentials_store_nothing_and_say_why(who: Any) -> None:
    tenant_id, user_id = who
    FakeProvider.outcome = ProviderError("The site said 401: wrong username or password.")
    async with await _session(tenant_id) as s:
        with pytest.raises(IntegrationError, match="401"):
            await _connect(s, who)
        await s.commit()
        assert await s.scalar(select(func.count()).select_from(Integration)) == 0
        assert await s.scalar(select(func.count()).select_from(AuditLog)) == 0


async def test_the_wrong_shape_is_refused_without_echoing_what_was_typed(who: Any) -> None:
    tenant_id, user_id = who
    async with await _session(tenant_id) as s:
        with pytest.raises(IntegrationError) as caught:
            await service.connect(
                s, tenant_id=tenant_id, user_id=user_id, provider="fake",
                raw={"site": "x", "password": SECRET, "extra": 1},
            )
        assert "site" in caught.value.message and SECRET not in caught.value.message
        assert FakeProvider.calls == 0  # the provider is never asked about a malformed request


@pytest.mark.parametrize("provider", ["nope", "google", ""])
async def test_an_unknown_provider_is_refused_and_google_keeps_its_own_flow(
    who: Any, provider: str
) -> None:
    tenant_id, user_id = who
    async with await _session(tenant_id) as s:
        with pytest.raises(IntegrationError, match="Unknown integration"):
            await _connect(s, who, provider=provider)


async def test_connecting_again_replaces_the_credentials_in_the_same_row(who: Any) -> None:
    tenant_id, user_id = who
    async with await _session(tenant_id) as s:
        first = await _connect(s, who)
        second = await _connect(s, who, raw={"site": "other.com", "password": "new-secret"})
        await s.commit()
        await set_rls_context(s, tenant_id=tenant_id)
        assert first.id == second.id
        assert await s.scalar(select(func.count()).select_from(Integration)) == 1
        assert service.credentials_of(second)["password"] == "new-secret"
        assert second.label == "other.com"


async def test_a_refusal_marks_the_connection_for_renewal_and_a_good_check_clears_it(
    who: Any,
) -> None:
    tenant_id, user_id = who
    async with await _session(tenant_id) as s:
        row = await _connect(s, who)
        FakeProvider.outcome = ProviderError("401 unauthorised", rejected=True)
        await service.recheck(s, row)
        assert (row.status, row.last_error) == (NEEDS_RECONNECT, "401 unauthorised")
        FakeProvider.outcome = None
        await service.recheck(s, row)
        assert (row.status, row.last_error) == (CONNECTED, None)


async def test_an_outage_records_the_reason_but_does_not_break_a_working_connection(
    who: Any,
) -> None:
    tenant_id, user_id = who
    async with await _session(tenant_id) as s:
        row = await _connect(s, who)
        FakeProvider.outcome = ProviderError("The site did not answer.", rejected=False)
        await service.recheck(s, row)
        assert (row.status, row.last_error) == (CONNECTED, "The site did not answer.")


async def test_a_long_reason_is_cut_short() -> None:
    assert len(ProviderError("x" * 5000).reason) == service.MAX_ERROR


async def test_disconnecting_deletes_the_row_and_is_audited(who: Any) -> None:
    tenant_id, user_id = who
    async with await _session(tenant_id) as s:
        row = await _connect(s, who)
        await service.disconnect(s, row, user_id=user_id)
        await s.commit()
        await set_rls_context(s, tenant_id=tenant_id)
        assert await service.get(s, tenant_id, "fake") is None
        assert await s.scalar(select(func.count()).select_from(Integration)) == 0
        gone = (
            await s.scalars(select(AuditLog).where(AuditLog.action == "integration.disconnected"))
        ).one()
        assert gone.meta == {"provider": "fake", "label": "example.com"}


async def test_no_secret_reaches_a_log_line(who: Any, caplog: pytest.LogCaptureFixture) -> None:
    tenant_id, user_id = who
    caplog.set_level(logging.DEBUG)
    async with await _session(tenant_id) as s:
        row = await _connect(s, who)
        FakeProvider.outcome = ProviderError("401 unauthorised")
        await service.recheck(s, row)
        with pytest.raises(IntegrationError):
            await _connect(s, who)
        await service.disconnect(s, row, user_id=user_id)
        await s.commit()
    assert SECRET not in caplog.text and "password" not in caplog.text.lower()


async def test_wordpress_connects_through_the_service_with_a_normalised_address(
    who: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    from app.integrations.wordpress import WordPress

    async def allow(url: str) -> None:
        return None

    def site(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": 1, "capabilities": {"edit_posts": True}})

    monkeypatch.setitem(
        service.PROVIDERS, "wordpress", WordPress(transport=httpx.MockTransport(site), check=allow)
    )
    tenant_id, user_id = who
    raw = {
        "site_url": "https://Blog.Example.com/wp-admin/", "username": "editor",
        "application_password": SECRET,
    }
    async with await _session(tenant_id) as s:
        row = await _connect(s, who, provider="wordpress", raw=raw)
        await s.commit()
        assert row.label == "blog.example.com"
        assert SECRET not in row.config_enc and "blog.example.com" not in row.config_enc
        assert service.credentials_of(row) == {
            "site_url": "https://blog.example.com", "username": "editor",
            "application_password": SECRET,
        }
        with pytest.raises(IntegrationError, match="site_url"):
            await _connect(s, who, provider="wordpress", raw={**raw, "site_url": "http://x.com"})
