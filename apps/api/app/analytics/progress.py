"""FR-COL-05: how far a client's strategy for a month has got, and the burndown. Same
approach as `metrics.py`: plain rows in, numbers out, definitions from decision D6."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.analytics.metrics import TENANT_TZ


@dataclass(frozen=True)
class StrategyCard:
    status: str
    effort_hours: Decimal | None
    created_at: datetime
    completed_at: datetime | None


@dataclass(frozen=True)
class BurndownPoint:
    day: date
    remaining_cards: int
    remaining_hours: float
    ideal_cards: float


@dataclass(frozen=True)
class Completion:
    percent: float | None
    hours_percent: float | None


def _hours(card: StrategyCard) -> Decimal:
    return card.effort_hours or Decimal(0)


def completion(cards: list[StrategyCard]) -> Completion:
    """Done cards over all linked cards; the same on hours where hours exist.
    None, never 0, when there is nothing to divide."""
    if not cards:
        return Completion(None, None)
    done = [c for c in cards if c.status == "done"]
    total_hours = sum((_hours(c) for c in cards), Decimal(0))
    done_hours = sum((_hours(c) for c in done), Decimal(0))
    return Completion(
        percent=len(done) / len(cards),
        hours_percent=float(done_hours / total_hours) if total_hours else None,
    )


def month_days(month: str) -> list[date]:
    year, mon = int(month[:4]), int(month[5:7])
    return [date(year, mon, d) for d in range(1, monthrange(year, mon)[1] + 1)]


def burndown(cards: list[StrategyCard], month: str) -> list[BurndownPoint]:
    """One point per day of the month: cards (and hours) created on or before that day minus
    those completed on or before it. The ideal line runs from everything on day 1 to nothing
    on the last day. A card reopened after completion has no completion date, so it counts
    as remaining throughout (the known limit written in Part 3)."""
    days = month_days(month)
    created = [(c.created_at.astimezone(TENANT_TZ).date(), c) for c in cards]
    finished = [
        (c.completed_at.astimezone(TENANT_TZ).date(), c) for c in cards if c.completed_at
    ]
    total = sum(1 for d, _ in created if d <= days[-1])
    points = []
    for i, day in enumerate(days):
        made = [c for d, c in created if d <= day]
        gone = [c for d, c in finished if d <= day]
        points.append(BurndownPoint(
            day=day,
            remaining_cards=len(made) - len(gone),
            remaining_hours=float(
                sum((_hours(c) for c in made), Decimal(0))
                - sum((_hours(c) for c in gone), Decimal(0))
            ),
            ideal_cards=round(total * (1 - i / (len(days) - 1)), 2),
        ))
    return points
