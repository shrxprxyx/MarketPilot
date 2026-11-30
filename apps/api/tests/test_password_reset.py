"""FR-AUTH-06: emailed single-use password reset."""
import secrets
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.config import settings
from app.core.redis import get_redis
from app.main import app

client = TestClient(app)
API = "/api/v1/auth"
OLD_PASSWORD = "old-password-123"
NEW_PASSWORD = "new-password-456"


@pytest.fixture
def account(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, object]]:
    """A registered user, plus `sent` collecting the emails the API would have sent."""
    tag = secrets.token_hex(4)
    email = f"reset-{tag}@example.com"
    r = client.post(
        f"{API}/register",
        json={"email": email, "password": OLD_PASSWORD, "tenant_name": f"Reset {tag}"},
    )
    assert r.status_code == 201
    sent: list[tuple[str, str, str]] = []

    async def fake_send(to: str, subject: str, body: str) -> None:
        sent.append((to, subject, body))

    monkeypatch.setattr("app.api.v1.auth.send_email", fake_send)
    yield {"email": email, "refresh": r.json()["refresh_token"], "sent": sent, "tag": tag}

    engine = create_engine(settings.database_url_direct)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM tenants WHERE name = :n"), {"n": f"Reset {tag}"})
        conn.execute(text("DELETE FROM users WHERE email = :e"), {"e": email})
    engine.dispose()


async def _forgot(email: str) -> int:
    await get_redis().delete(f"reset_requests:{email}:testclient")
    return client.post(f"{API}/forgot-password", json={"email": email}).status_code


def _reset(token: str, password: str = NEW_PASSWORD) -> int:
    body = {"token": token, "password": password}
    return client.post(f"{API}/reset-password", json=body).status_code


def _login(email: str, password: str) -> int:
    return client.post(f"{API}/login", json={"email": email, "password": password}).status_code


def _token(sent: list[tuple[str, str, str]]) -> str:
    return sent[-1][2].split("token=")[1].split()[0]


async def test_reset_changes_the_password_and_signs_out_everywhere(account) -> None:
    assert await _forgot(account["email"]) == 204
    to, _, _ = account["sent"][0]
    assert to == account["email"]

    assert _reset(_token(account["sent"])) == 204

    assert _login(account["email"], OLD_PASSWORD) == 401
    assert _login(account["email"], NEW_PASSWORD) == 200
    # Sessions that existed before the reset are dead.
    old = client.post(f"{API}/refresh", json={"refresh_token": account["refresh"]})
    assert old.status_code == 401


async def test_a_reset_link_works_once(account) -> None:
    await _forgot(account["email"])
    token = _token(account["sent"])
    assert _reset(token) == 204
    assert _reset(token, "another-password-789") == 400


async def test_a_newer_request_replaces_the_older_link(account) -> None:
    await _forgot(account["email"])
    first = _token(account["sent"])
    client.post(f"{API}/forgot-password", json={"email": account["email"]})
    second = _token(account["sent"])
    assert first != second
    assert _reset(first) == 400
    assert _reset(second) == 204


async def test_an_expired_link_is_refused(account) -> None:
    await _forgot(account["email"])
    engine = create_engine(settings.database_url_direct)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE password_reset_tokens SET expires_at = now() - interval '1 minute' "
                "WHERE user_id = (SELECT id FROM users WHERE email = :e)"
            ),
            {"e": account["email"]},
        )
    engine.dispose()
    assert _reset(_token(account["sent"])) == 400


async def test_unknown_email_gets_the_same_answer_and_no_email(account) -> None:
    assert await _forgot(f"nobody-{account['tag']}@example.com") == 204
    assert account["sent"] == []


def test_a_new_password_must_be_long_enough(account) -> None:
    r = client.post(f"{API}/reset-password", json={"token": "whatever", "password": "short"})
    assert r.status_code == 422


async def test_reset_requests_are_rate_limited(account) -> None:
    await get_redis().delete(f"reset_requests:{account['email']}:testclient")
    codes = [
        client.post(f"{API}/forgot-password", json={"email": account["email"]}).status_code
        for _ in range(4)
    ]
    assert codes == [204, 204, 204, 429]
