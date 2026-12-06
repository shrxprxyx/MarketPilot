"""FR-COL-04: the team numbers, as plain functions over plain rows so the definitions
(decision D6) are written once and tested without a database. Nothing here calls a model."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from statistics import quantiles
from uuid import UUID
from zoneinfo import ZoneInfo

# Until a tenant time zone exists, "on time" is judged in UTC (stated in the UI).
TENANT_TZ = ZoneInfo("UTC")
OPEN_STATUSES = ("todo", "doing", "review")


@dataclass(frozen=True)
class DoneCard:
    assignee_id: UUID | None
    client_id: UUID
    started_at: datetime | None
    completed_at: datetime
    due_date: date | None
    priority: str | None = None


@dataclass(frozen=True)
class OpenCard:
    assignee_id: UUID | None
    client_id: UUID
    status: str
    effort_hours: Decimal | None


@dataclass(frozen=True)
class Performance:
    completed: int
    on_time_rate: float | None
    median_cycle_hours: float | None
    p90_cycle_hours: float | None


@dataclass(frozen=True)
class Workload:
    cards: int
    hours: float
    by_status: dict[str, int]


def cycle_hours(card: DoneCard) -> float:
    """Hours from first leaving todo to done. A card dragged straight to done has
    started_at == completed_at, so it counts as 0 rather than being dropped."""
    started = card.started_at or card.completed_at
    return max((card.completed_at - started).total_seconds(), 0.0) / 3600


def on_time_rate(cards: Iterable[DoneCard]) -> float | None:
    """Share of completed cards with a due date that finished on or before it.
    None, never 0, when no completed card has a due date."""
    dated = [c for c in cards if c.due_date is not None]
    if not dated:
        return None
    on_time = sum(
        1 for c in dated if c.due_date and c.completed_at.astimezone(TENANT_TZ).date() <= c.due_date
    )
    return on_time / len(dated)


def _percentile(values: list[float], pct: int) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    # "inclusive" interpolates between the observed values, so the median of 1 and 3 is 2.
    return quantiles(values, n=100, method="inclusive")[pct - 1]


def performance(cards: list[DoneCard]) -> Performance:
    hours = [cycle_hours(c) for c in cards]
    return Performance(
        completed=len(cards),
        on_time_rate=on_time_rate(cards),
        median_cycle_hours=_percentile(hours, 50),
        p90_cycle_hours=_percentile(hours, 90),
    )


def _group(cards: Iterable[DoneCard], key: str) -> dict[UUID | None, list[DoneCard]]:
    groups: dict[UUID | None, list[DoneCard]] = defaultdict(list)
    for card in cards:
        groups[getattr(card, key)].append(card)
    return groups


def performance_by_assignee(cards: list[DoneCard]) -> dict[UUID | None, Performance]:
    return {k: performance(v) for k, v in _group(cards, "assignee_id").items()}


def completed_by_client(cards: list[DoneCard]) -> dict[UUID | None, int]:
    return {k: len(v) for k, v in _group(cards, "client_id").items()}


def _workload(cards: list[OpenCard]) -> Workload:
    by_status = {s: 0 for s in OPEN_STATUSES}
    for card in cards:
        by_status[card.status] += 1
    hours = sum((c.effort_hours or Decimal(0) for c in cards), Decimal(0))
    return Workload(cards=len(cards), hours=float(hours), by_status=by_status)


def workload_by(cards: list[OpenCard], key: str) -> dict[UUID | None, Workload]:
    groups: dict[UUID | None, list[OpenCard]] = defaultdict(list)
    for card in cards:
        if card.status in OPEN_STATUSES:
            groups[getattr(card, key)].append(card)
    return {k: _workload(v) for k, v in groups.items()}
