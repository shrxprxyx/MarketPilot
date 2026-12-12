"""Sending a Kanban card to another tool (FR-INT-02, FR-INT-03). One way and once: a card goes to
a provider one time, and asking again finds the link that was stored and reports it instead of
making a second card there. Nothing is read back from the provider.

What the card says: its title, its description (which already names the cards it comes after), its
priority as "P1" and a line that leads back to the board. Assignee, comments and status are not
sent. The caller owns the transaction and should hold the card's row lock, so two pushes of the
same card cannot both make one."""

from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.audit import log_audit
from app.db.rls import set_rls_context
from app.integrations import asana, trello
from app.integrations.service import NotConnected, ProviderError
from app.models.task import Task
from app.models.task_external_link import TaskExternalLink


@dataclass(frozen=True)
class Pushed:
    status: Literal["pushed", "already"]
    link: TaskExternalLink


@dataclass(frozen=True)
class CardText:
    name: str
    description: str
    due_date: date | None


def card_text(task: Task) -> CardText:
    board = f"{settings.web_base_url.rstrip('/')}/board?client_id={task.client_id}"
    parts = [task.priority.upper(), task.description.strip(), f"Open in MarketPilot: {board}"]
    return CardText(
        name=task.title,
        description="\n\n".join(p for p in parts if p),
        due_date=task.due_date,
    )


# (id, address) of the card the provider made, for a target the caller named.
Sender = Callable[[AsyncSession, Task, str, CardText], Awaitable[tuple[str, str]]]


async def _to_trello(db: AsyncSession, task: Task, target: str, text: CardText) -> tuple[str, str]:
    client = await trello.connected_client(db, task.tenant_id)
    # Trello takes a time; noon UTC keeps the day the same in most time zones.
    due = f"{text.due_date.isoformat()}T12:00:00.000Z" if text.due_date else None
    card = await client.create_card(target, name=text.name, description=text.description, due=due)
    return card.id, card.url


async def _to_asana(db: AsyncSession, task: Task, target: str, text: CardText) -> tuple[str, str]:
    client = await asana.connected_client(db, task.tenant_id)
    made = await client.create_task(
        target, name=text.name, notes=text.description, due_on=text.due_date
    )
    return made.id, made.url


SENDERS: dict[str, Sender] = {"trello": _to_trello, "asana": _to_asana}
# A batch is refused up front when the provider is not set up, instead of failing card by card.
CONNECTED = {"trello": trello.connected_client, "asana": asana.connected_client}
INLINE_MAX = 5  # a batch of more cards than this is sent by a job


async def push_task(
    db: AsyncSession, task: Task, provider: str, target: str, *, user_id: UUID
) -> Pushed:
    """Raises NotConnected when the provider is not set up, and ProviderError when it refuses."""
    existing = await db.scalar(
        select(TaskExternalLink).where(
            TaskExternalLink.task_id == task.id, TaskExternalLink.provider == provider
        )
    )
    if existing is not None:
        return Pushed("already", existing)
    external_id, url = await SENDERS[provider](db, task, target, card_text(task))
    link = TaskExternalLink(
        tenant_id=task.tenant_id, task_id=task.id, provider=provider, external_id=external_id,
        external_url=url, target=target, pushed_by=user_id,
    )
    db.add(link)
    await db.flush()
    return Pushed("pushed", link)


@dataclass(frozen=True)
class CardResult:
    task_id: UUID
    status: Literal["pushed", "already", "failed"]
    external_url: str | None = None
    error: str | None = None

    def as_json(self) -> dict[str, str | None]:
        return {**asdict(self), "task_id": str(self.task_id)}


# Called after each card with (cards done, cards in all), so a job can report and notice a cancel.
Step = Callable[[int, int], Awaitable[None]]


async def push_many(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, task_ids: list[UUID], provider: str,
    target: str, step: Step | None = None,
) -> list[CardResult]:
    """Sends the cards one at a time and in order. Each card is its own transaction, so what was
    sent stays sent whatever happens next, and one card Trello refuses does not stop the others.
    Cards that already have a link are reported as such, so sending the same batch again only
    sends what is left. When Trello refuses the sign-in, the rest are not tried."""
    results: list[CardResult] = []
    stopped: str | None = None
    for done, task_id in enumerate(task_ids, start=1):
        if stopped is not None:
            results.append(CardResult(task_id, "failed", error=stopped))
        else:
            await set_rls_context(db, tenant_id=tenant_id, user_id=user_id)
            task = await db.scalar(
                select(Task)
                .where(Task.id == task_id, Task.tenant_id == tenant_id)
                .with_for_update()
            )
            try:
                if task is None:
                    results.append(CardResult(task_id, "failed", error="Task not found."))
                else:
                    sent = await push_task(db, task, provider, target, user_id=user_id)
                    results.append(CardResult(task_id, sent.status, sent.link.external_url))
                await db.commit()
            except (NotConnected, ProviderError) as exc:
                await db.rollback()
                reason = exc.message if isinstance(exc, NotConnected) else exc.reason
                results.append(CardResult(task_id, "failed", error=reason))
                if isinstance(exc, NotConnected) or exc.rejected:
                    stopped = reason
        if step is not None:
            await step(done, len(task_ids))
    return results


def log_batch(
    db: AsyncSession, *, tenant_id: UUID, user_id: UUID, provider: str,
    results: list[CardResult], ip: str | None = None,
) -> None:
    """One audit row for the whole batch, with the provider and how many went each way."""
    counts = {s: sum(r.status == s for r in results) for s in ("pushed", "already", "failed")}
    log_audit(
        db, tenant_id=tenant_id, actor_id=user_id, action="task.pushed", entity="task",
        meta={"provider": provider, **counts, "cards": len(results)}, ip=ip,
    )
