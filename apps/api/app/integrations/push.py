"""Sending a Kanban card to another tool (FR-INT-02, FR-INT-03). One way and once: a card goes to
a provider one time, and asking again finds the link that was stored and reports it instead of
making a second card there. Nothing is read back from the provider.

What the card says: its title, its description (which already names the cards it comes after), its
priority as "P1" and a line that leads back to the board. Assignee, comments and status are not
sent. The caller owns the transaction and should hold the card's row lock, so two pushes of the
same card cannot both make one."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.integrations import trello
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
    due: str | None  # an ISO time, at noon UTC so the day holds in most time zones


def card_text(task: Task) -> CardText:
    board = f"{settings.web_base_url.rstrip('/')}/board?client_id={task.client_id}"
    parts = [task.priority.upper(), task.description.strip(), f"Open in MarketPilot: {board}"]
    return CardText(
        name=task.title,
        description="\n\n".join(p for p in parts if p),
        due=f"{task.due_date.isoformat()}T12:00:00.000Z" if task.due_date else None,
    )


# (id, address) of the card the provider made, for a target the caller named.
Sender = Callable[[AsyncSession, Task, str, CardText], Awaitable[tuple[str, str]]]


async def _to_trello(db: AsyncSession, task: Task, target: str, text: CardText) -> tuple[str, str]:
    client = await trello.connected_client(db, task.tenant_id)
    card = await client.create_card(
        target, name=text.name, description=text.description, due=text.due
    )
    return card.id, card.url


SENDERS: dict[str, Sender] = {"trello": _to_trello}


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
