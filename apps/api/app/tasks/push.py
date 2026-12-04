"""FR-STR-05: one click turns a strategy's generated tasks into cards on the board."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.strategy import Strategy
from app.models.strategy_task import StrategyTask
from app.models.task import Task
from app.tasks import service


@dataclass
class Pushed:
    created: int
    skipped: int


def _description(task: StrategyTask, titles: dict[int, str]) -> str:
    """The suggested role and the dependencies go into the text: the board has no assignee
    to give them to and no dependency graph (decision D3)."""
    lines = [task.description.strip(), f"Suggested role: {task.suggested_role}"]
    after = [titles[p] for p in task.depends_on if p in titles]
    if after:
        lines.append("Do after: " + "; ".join(after))
    return "\n\n".join(lines)


async def push_strategy_tasks(db: AsyncSession, strategy: Strategy, actor_id: UUID) -> Pushed:
    """Create a To do card for every task that has none. The tasks are row-locked, so two
    clicks at once make one set of cards: the second waits, then finds `task_id` set."""
    rows = list(
        await db.scalars(
            select(StrategyTask)
            .where(StrategyTask.strategy_id == strategy.id)
            .order_by(StrategyTask.position)
            .with_for_update()
        )
    )
    titles = {t.position: t.title for t in rows}
    todo = [t for t in rows if t.task_id is None]
    position = await service.bottom_of(db, strategy.tenant_id, "todo", None)
    for source in todo:
        card = Task(
            tenant_id=strategy.tenant_id,
            client_id=strategy.client_id,
            strategy_id=strategy.id,
            strategy_task_id=source.id,
            title=source.title,
            description=_description(source, titles),
            status="todo",
            priority=source.priority,
            due_date=source.due_date,
            effort_hours=source.effort_hours,
            position=position,
            created_by=actor_id,
        )
        db.add(card)
        await db.flush()
        source.task_id = card.id
        position += service.STEP
    return Pushed(created=len(todo), skipped=len(rows) - len(todo))
