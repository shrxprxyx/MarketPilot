"""Who is told about what (FR-COL-02): assigning a card, and a comment with mentions."""

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

import app.db.engine as db_engine
from app.core.errors import ProblemException
from app.db.rls import set_rls_context
from app.main import app
from app.models.membership import Membership
from app.models.notification import Notification
from app.models.task import Task
from app.models.tenant import Tenant
from app.models.user import User
from app.notifications import service

client = TestClient(app, raise_server_exceptions=False)

_CREDS = {
    "email": "notif-admin@example.com",
    "password": "notifpass12345",
    "tenant_name": "Notif Co",
}
_OTHER = {
    "email": "notif-other@example.com",
    "password": "notifother12345",
    "tenant_name": "Notif B",
}
_EMAILS = (
    "notif-admin@example.com",
    "notif-other@example.com",
    "notif-sam@example.com",
    "notif-kim@example.com",
    "notif-gone@example.com",
)


def _register(creds: dict[str, str]) -> str:
    client.post("/api/v1/auth/register", json=creds)
    r = client.post(
        "/api/v1/auth/login", json={"email": creds["email"], "password": creds["password"]}
    )
    assert r.status_code == 200, r.text
    return str(r.json()["access_token"])


def _run(work: Callable[[], Coroutine[Any, Any, Any]]) -> Any:
    return asyncio.run(work())


@pytest.fixture(scope="module", autouse=True)
def _cleanup() -> None:
    async def _delete() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await session.execute(
                text("DELETE FROM tenants WHERE slug IN ('notif-co', 'notif-b')")
            )
            await session.execute(
                text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)}
            )
            await session.commit()

    _run(_delete)


class World:
    def __init__(self) -> None:
        self.token = _register(_CREDS)
        _register(_OTHER)
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.client_id = client.post(
            "/api/v1/clients", json={"name": "Acme"}, headers=self.headers
        ).json()["id"]

        async def _setup() -> None:
            async with db_engine.AsyncSessionLocal() as session:
                admin = await session.scalar(select(User).where(User.email == _CREDS["email"]))
                other = await session.scalar(select(User).where(User.email == _OTHER["email"]))
                assert admin and other
                tenants = {
                    slug: tid
                    for slug, tid in (
                        await session.execute(
                            select(Tenant.slug, Tenant.id).where(
                                Tenant.slug.in_(("notif-co", "notif-b"))
                            )
                        )
                    ).all()
                }
                self.tenant_id: UUID = tenants["notif-co"]
                self.other_tenant_id: UUID = tenants["notif-b"]
                self.admin_id: UUID = admin.id
                self.other_user_id: UUID = other.id
                await set_rls_context(session, tenant_id=self.tenant_id)
                ids = {}
                for name, status in (("sam", "active"), ("kim", "active"), ("gone", "inactive")):
                    user = User(email=f"notif-{name}@example.com", hashed_password="x")
                    session.add(user)
                    await session.flush()
                    session.add(
                        Membership(
                            tenant_id=self.tenant_id, user_id=user.id, role="member", status=status
                        )
                    )
                    ids[name] = user.id
                await session.commit()
                self.sam, self.kim, self.gone = ids["sam"], ids["kim"], ids["gone"]

        _run(_setup)

    def card(self, **body: Any) -> dict[str, Any]:
        r = client.post(
            "/api/v1/tasks",
            json={"client_id": self.client_id, "title": "Write the launch post"} | body,
            headers=self.headers,
        )
        assert r.status_code == 201, r.text
        return dict(r.json())

    def notices(self, user_id: UUID) -> list[Notification]:
        async def _read() -> list[Notification]:
            async with db_engine.AsyncSessionLocal() as session:
                await set_rls_context(session, tenant_id=self.tenant_id)
                rows = await session.scalars(
                    select(Notification)
                    .where(Notification.user_id == user_id)
                    .order_by(Notification.created_at)
                )
                return list(rows)

        return list(_run(_read))

    def comment(self, task_id: str, author: UUID, mentions: list[UUID]) -> None:
        async def _post() -> None:
            async with db_engine.AsyncSessionLocal() as session:
                await set_rls_context(session, tenant_id=self.tenant_id)
                task = await session.get(Task, UUID(task_id))
                assert task
                await service.on_comment(
                    session, task, author_id=author, body="Looks good", mentions=mentions
                )
                await session.commit()

        _run(_post)


@pytest.fixture(scope="module")
def world() -> World:
    return World()


def test_assigning_a_card_notifies_the_assignee_once(world: World) -> None:
    card = world.card(assignee_id=str(world.sam))
    notices = [n for n in world.notices(world.sam) if str(n.task_id) == card["id"]]
    assert [n.type for n in notices] == ["task_assigned"]
    assert "notif-admin@example.com assigned you" in notices[0].body
    assert notices[0].read_at is None

    # Changing something else on the card does not tell them again.
    client.patch(
        f"/api/v1/tasks/{card['id']}",
        json={"version": card["version"], "priority": "p1"},
        headers=world.headers,
    )
    assert len([n for n in world.notices(world.sam) if str(n.task_id) == card["id"]]) == 1


def test_reassigning_tells_only_the_new_assignee(world: World) -> None:
    card = world.card(assignee_id=str(world.sam))
    client.patch(
        f"/api/v1/tasks/{card['id']}",
        json={"version": card["version"], "assignee_id": str(world.kim)},
        headers=world.headers,
    )
    kim = [n for n in world.notices(world.kim) if str(n.task_id) == card["id"]]
    assert [n.type for n in kim] == ["task_assigned"]


def test_assigning_to_yourself_tells_nobody(world: World) -> None:
    card = world.card(assignee_id=str(world.admin_id))
    assert [n for n in world.notices(world.admin_id) if str(n.task_id) == card["id"]] == []


def test_a_mention_notifies_each_person_once_and_never_the_author(world: World) -> None:
    card = world.card()
    world.comment(card["id"], world.admin_id, [world.sam, world.sam, world.admin_id])
    sam = [n for n in world.notices(world.sam) if str(n.task_id) == card["id"]]
    assert [n.type for n in sam] == ["mentioned"]
    assert world.notices(world.admin_id) == []


def test_a_comment_notifies_the_assignee_but_not_someone_a_mention_already_told(
    world: World,
) -> None:
    card = world.card(assignee_id=str(world.sam))

    def mine(who: UUID) -> list[str]:
        return [n.type for n in world.notices(who) if str(n.task_id) == card["id"]]

    world.comment(card["id"], world.admin_id, [world.kim])
    assert mine(world.sam) == ["task_assigned", "comment_on_my_task"]
    assert mine(world.kim) == ["mentioned"]

    world.comment(card["id"], world.admin_id, [world.sam])  # the assignee is mentioned
    assert mine(world.sam) == ["task_assigned", "comment_on_my_task", "mentioned"]


def test_the_assignee_commenting_on_their_own_card_tells_nobody_else(world: World) -> None:
    card = world.card(assignee_id=str(world.kim))
    world.comment(card["id"], world.kim, [])
    assert [n.type for n in world.notices(world.kim) if str(n.task_id) == card["id"]] == [
        "task_assigned"
    ]


def test_a_comment_with_markup_is_text_and_tells_nobody(world: World) -> None:
    card = world.card()
    before = len(world.notices(world.sam))
    world.comment(card["id"], world.admin_id, [])  # `@everyone` is only text: no ids picked
    assert len(world.notices(world.sam)) == before


@pytest.mark.parametrize("who", ["other_user_id", "gone"])
def test_mentions_must_be_active_members_of_this_workspace(world: World, who: str) -> None:
    async def _check() -> None:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=world.tenant_id)
            await service.check_mentions(session, world.tenant_id, [world.sam, getattr(world, who)])

    with pytest.raises(ProblemException) as caught:
        _run(_check)
    assert caught.value.status == 422


def test_valid_mentions_pass_and_duplicates_collapse(world: World) -> None:
    async def _check() -> list[UUID]:
        async with db_engine.AsyncSessionLocal() as session:
            await set_rls_context(session, tenant_id=world.tenant_id)
            return await service.check_mentions(
                session, world.tenant_id, [world.sam, world.kim, world.sam]
            )

    assert _run(_check) == [world.sam, world.kim]
