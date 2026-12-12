"""DB-level tenant isolation for the Phase 5 tables (FR-TEN-05, SRS §11): tasks,
task_comments, notifications, reports and task_external_links. Later parts of the phase add
their tables to `_row`.
Like the Phase 2 file, these run as the non-owner app_user with FORCE RLS, so only the database
policy can be what refuses a row."""
import uuid
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text

import app.db.base_imports  # noqa: F401  (registers every model so the relationships resolve)
import app.db.engine as db_engine
from app.db.base import Base
from app.db.rls import set_rls_context
from app.models.client import Client
from app.models.notification import Notification
from app.models.report import Report
from app.models.task import Task
from app.models.task_comment import TaskComment
from app.models.task_external_link import TaskExternalLink
from app.models.tenant import Tenant
from app.models.user import User

_SLUGS = ("iso-p5-alice-co", "iso-p5-bob-co")
_EMAILS = ("iso-p5-alice@example.com", "iso-p5-bob@example.com")


@dataclass
class Parents:
    tenant_id: UUID
    client_id: UUID
    user_id: UUID
    task_id: UUID


def _row(tenant_id: UUID, p: Parents) -> dict[str, Callable[[], Base]]:
    """One row per table."""
    return {
        "tasks": lambda: Task(
            tenant_id=tenant_id, client_id=p.client_id, title="Card", position=1.0
        ),
        "task_comments": lambda: TaskComment(
            tenant_id=tenant_id, task_id=p.task_id, author_id=p.user_id, body="Hello"
        ),
        "notifications": lambda: Notification(
            tenant_id=tenant_id,
            user_id=p.user_id,
            type="task_assigned",
            body="Hi",
            task_id=p.task_id,
        ),
        "task_external_links": lambda: TaskExternalLink(
            tenant_id=tenant_id, task_id=p.task_id, provider="trello", external_id="c1",
            external_url="https://trello.com/c/c1", target="list1",
        ),
        "reports": lambda: Report(
            tenant_id=tenant_id,
            client_id=p.client_id,
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
            sections=["audit"],
        ),
    }


TABLES = list(_row(uuid.uuid4(), Parents(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4())))


async def _cleanup() -> None:
    async with db_engine.AsyncSessionLocal() as session:
        await session.execute(text("DELETE FROM tenants WHERE slug = ANY(:s)"), {"s": list(_SLUGS)})
        await session.execute(text("DELETE FROM users WHERE email = ANY(:e)"), {"e": list(_EMAILS)})
        await session.commit()


async def _seed(name: str, slug: str, email: str) -> tuple[Parents, dict[str, UUID]]:
    async with db_engine.AsyncSessionLocal() as session:
        tenant = Tenant(name=name, slug=slug)
        session.add(tenant)
        await session.flush()
        await set_rls_context(session, tenant_id=tenant.id)
        client = Client(tenant_id=tenant.id, name="C")
        session.add(client)
        await session.flush()
        user = User(email=email, hashed_password="x")
        session.add(user)
        card = Task(tenant_id=tenant.id, client_id=client.id, title="Parent", position=1.0)
        session.add(card)
        await session.flush()
        parents = Parents(tenant.id, client.id, user.id, card.id)
        ids: dict[str, UUID] = {}
        for table, make in _row(tenant.id, parents).items():
            obj: Any = make()
            session.add(obj)
            await session.flush()
            ids[table] = obj.id
        await session.commit()
        return parents, ids


@dataclass
class World:
    alice: Parents
    bob: Parents
    alice_ids: dict[str, UUID]
    bob_ids: dict[str, UUID]


@pytest.fixture
async def world() -> AsyncGenerator[World, None]:
    await _cleanup()
    alice, alice_ids = await _seed("Iso P5 Alice Co", _SLUGS[0], _EMAILS[0])
    bob, bob_ids = await _seed("Iso P5 Bob Co", _SLUGS[1], _EMAILS[1])
    yield World(alice, bob, alice_ids, bob_ids)
    await _cleanup()


async def _count(tenant_id: UUID | None, table: str, row_id: UUID) -> int:
    async with db_engine.AsyncSessionLocal() as session:
        if tenant_id is not None:
            await set_rls_context(session, tenant_id=tenant_id)
        result = await session.execute(
            text(f"SELECT count(*) FROM {table} WHERE id = :id"), {"id": row_id}
        )
        return int(result.scalar_one())


@pytest.mark.parametrize("table", TABLES)
async def test_tenant_sees_own_row_but_not_the_others(world: World, table: str) -> None:
    assert await _count(world.alice.tenant_id, table, world.alice_ids[table]) == 1
    assert await _count(world.alice.tenant_id, table, world.bob_ids[table]) == 0
    assert await _count(world.bob.tenant_id, table, world.alice_ids[table]) == 0


@pytest.mark.parametrize("table", TABLES)
async def test_no_tenant_context_sees_nothing(world: World, table: str) -> None:
    assert await _count(None, table, world.alice_ids[table]) == 0
    assert await _count(None, table, world.bob_ids[table]) == 0


@pytest.mark.parametrize("table", TABLES)
async def test_cross_tenant_insert_is_rejected(world: World, table: str) -> None:
    # Alice's context, Bob's tenant_id and Bob's own parent rows: only RLS can refuse it.
    rogue: Any = _row(world.bob.tenant_id, world.bob)[table]()
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=world.alice.tenant_id)
        session.add(rogue)
        with pytest.raises(Exception, match="row-level security"):
            await session.flush()
        await session.rollback()


@pytest.mark.parametrize("table", TABLES)
async def test_cross_tenant_update_and_delete_touch_nothing(world: World, table: str) -> None:
    target = world.bob_ids[table]
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=world.alice.tenant_id)
        updated = await session.execute(
            text(f"UPDATE {table} SET updated_at = now() WHERE id = :id"), {"id": target}
        )
        deleted = await session.execute(text(f"DELETE FROM {table} WHERE id = :id"), {"id": target})
        assert updated.rowcount == 0  # type: ignore[attr-defined]
        assert deleted.rowcount == 0  # type: ignore[attr-defined]
        await session.commit()
    assert await _count(world.bob.tenant_id, table, target) == 1  # Bob's row survived


# --- Part 5: the report share-token branch (SELECT only, one row) ---------------------------------


async def _set_share_hash(tenant_id: UUID, report_id: UUID, token_hash: str | None) -> None:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, tenant_id=tenant_id)
        await session.execute(
            text("UPDATE reports SET share_token_hash = :h WHERE id = :id"),
            {"h": token_hash, "id": report_id},
        )
        await session.commit()


async def _count_by_token(token_hash: str | None, table: str, row_id: UUID) -> int:
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, report_token_hash=token_hash)
        result = await session.execute(
            text(f"SELECT count(*) FROM {table} WHERE id = :id"), {"id": row_id}
        )
        return int(result.scalar_one())


async def test_share_token_reads_exactly_one_report(world: World) -> None:
    alice_report, bob_report = world.alice_ids["reports"], world.bob_ids["reports"]
    await _set_share_hash(world.alice.tenant_id, alice_report, "hash-alice")
    await _set_share_hash(world.bob.tenant_id, bob_report, "hash-bob")
    assert await _count_by_token("hash-alice", "reports", alice_report) == 1
    assert await _count_by_token("hash-alice", "reports", bob_report) == 0
    assert await _count_by_token("hash-bob", "reports", alice_report) == 0


async def test_share_token_reads_nothing_else(world: World) -> None:
    await _set_share_hash(world.alice.tenant_id, world.alice_ids["reports"], "hash-alice")
    for table in ("tasks", "task_comments", "notifications"):
        assert await _count_by_token("hash-alice", table, world.alice_ids[table]) == 0
    assert await _count_by_token("hash-alice", "clients", world.alice.client_id) == 0


async def test_no_link_or_empty_token_reads_nothing(world: World) -> None:
    report = world.alice_ids["reports"]
    assert await _count_by_token("", "reports", report) == 0  # a pooled connection leaves ''
    assert await _count_by_token("anything", "reports", report) == 0  # report has no link yet
    await _set_share_hash(world.alice.tenant_id, report, "hash-alice")
    assert await _count_by_token("hash-alice", "reports", report) == 1
    await _set_share_hash(world.alice.tenant_id, report, None)  # revoke
    assert await _count_by_token("hash-alice", "reports", report) == 0


async def test_share_token_cannot_write(world: World) -> None:
    report = world.alice_ids["reports"]
    await _set_share_hash(world.alice.tenant_id, report, "hash-alice")
    async with db_engine.AsyncSessionLocal() as session:
        await set_rls_context(session, report_token_hash="hash-alice")
        updated = await session.execute(
            text("UPDATE reports SET status = 'failed' WHERE id = :id"), {"id": report}
        )
        deleted = await session.execute(text("DELETE FROM reports WHERE id = :id"), {"id": report})
        assert updated.rowcount == 0  # type: ignore[attr-defined]
        assert deleted.rowcount == 0  # type: ignore[attr-defined]
        await session.commit()
    assert await _count(world.alice.tenant_id, "reports", report) == 1
