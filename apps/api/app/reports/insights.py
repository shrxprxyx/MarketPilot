"""AI insights for a monthly report (FR-REP-03, SRS §10.4). The model only explains numbers the
snapshot already holds, through the `analysis` route. Every figure it writes is checked against
the snapshot afterwards: a figure that is not there is kept but flagged, so the page can show the
flag and the PDF can leave that insight out. The report never depends on this step."""

import json
import re
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import gateway
from app.ai.providers import Message
from app.insights.generate import SYSTEM_RULES
from app.strategy.grounding import ungrounded_in_texts

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
MAX_TEXT = 200  # one scraped string (a page title, a query, a task title) in the prompt
MAX_ITEMS = 20  # one list (top pages, top queries) in the prompt
GROUPS = ("wins", "concerns", "next_steps")


class Insight(BaseModel):
    text: str = Field(max_length=400)
    metric: str = Field(max_length=60)  # the snapshot key it is about, e.g. "traffic.sessions"


class ReportInsightPlan(BaseModel):
    """The `analysis` task's output for a report."""

    summary: str = Field(max_length=800)
    wins: list[Insight] = Field(default_factory=list, max_length=5)
    concerns: list[Insight] = Field(default_factory=list, max_length=5)
    next_steps: list[Insight] = Field(default_factory=list, max_length=5)


def _clean(value: Any) -> Any:
    """Snapshot text that came from outside (client name, page titles, queries, task titles) is
    untrusted (R-09): strip control characters and cap lengths before it reaches the prompt."""
    if isinstance(value, str):
        return _CONTROL.sub(" ", value)[:MAX_TEXT]
    if isinstance(value, dict):
        return {str(k)[:MAX_TEXT]: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value[:MAX_ITEMS]]
    return value


def facts_from(snapshot: dict[str, Any]) -> dict[str, Any]:
    """What the model may see: the figures, not the internal warnings or bookkeeping."""
    skip = {"warnings", "sections", "generated_at"}
    return {k: _clean(v) for k, v in snapshot.items() if k not in skip}


def build_messages(facts: dict[str, Any]) -> list[Message]:
    # json.dumps escapes quotes and control characters, so text in the data cannot break out of
    # the block, and "</data>" is neutralised for the same reason.
    data = json.dumps(facts, default=str, ensure_ascii=False).replace("</", "<\\/")
    user = (
        "Write the insights for this client's monthly marketing report: a short summary, then "
        "wins, concerns and next steps (at most 5 of each; leave a list empty if nothing fits). "
        "Each insight is one or two sentences, grounded in the numbers, and names the data key it "
        'is about in "metric" (for example "traffic.sessions" or "audit.delta").\n\n'
        f"<data>\n{data}\n</data>\n\n"
        'Output JSON: {"summary": str, "wins": [{"text": str, "metric": str}], '
        '"concerns": [...], "next_steps": [...]}'
    )
    return [{"role": "system", "content": SYSTEM_RULES}, {"role": "user", "content": user}]


def _flags(text: str, input_text: str) -> list[str]:
    return [
        f"The figure {fig} is not in this report's data."
        for fig in ungrounded_in_texts([text], input_text)
    ]


async def generate_report_insights(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    user_id: UUID | None,
    client_id: UUID,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    """Raises gateway.GatewayError when the model cannot be used; the caller keeps the report."""
    facts = facts_from(snapshot)
    result = await gateway.complete(
        db, tenant_id=tenant_id, user_id=user_id, task="analysis", client_id=client_id,
        messages=build_messages(facts), schema=ReportInsightPlan,
    )
    plan = result.parsed
    assert isinstance(plan, ReportInsightPlan)
    input_text = json.dumps(facts, default=str, ensure_ascii=False)
    out: dict[str, Any] = {
        "summary": plan.summary,
        "summary_warnings": _flags(plan.summary, input_text),
        "model": result.model,
    }
    for group in GROUPS:
        out[group] = [
            {"text": i.text, "metric": i.metric, "warnings": _flags(i.text, input_text)}
            for i in getattr(plan, group)
        ]
    return out
