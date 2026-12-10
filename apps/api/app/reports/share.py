"""The report share link (FR-REP-05, SRS §11). The token is 256 random bits shown once; only its
SHA-256 is stored, so a database leak does not leak working links. What a link shows to someone
outside the agency is built here, in one place: the figures and the insights that passed the
grounding check, the tenant's branding, and nothing about the agency's members, usage, costs or
internal warnings."""

import hashlib
import secrets
from datetime import datetime
from typing import Any

from app.models.report import Report

INSIGHT_GROUPS = ("wins", "concerns", "next_steps")
NOT_PUBLIC = {"warnings"}  # plain-language notes for the agency, which may quote internal errors


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> tuple[str, str]:
    """The token for the link and the hash to store."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def is_live(report: Report, now: datetime) -> bool:
    return report.share_token_hash is not None and (
        report.share_expires_at is not None and report.share_expires_at > now
    )


def public_data(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k not in NOT_PUBLIC}


def public_insights(insights: dict[str, Any] | None) -> dict[str, Any] | None:
    """Only what passed the grounding check, as in the PDF; the model's name and the flags stay
    inside the agency."""
    if not insights:
        return None
    out: dict[str, Any] = {
        "summary": None if insights.get("summary_warnings") else insights.get("summary")
    }
    for group in INSIGHT_GROUPS:
        out[group] = [
            {"text": i["text"], "metric": i["metric"]}
            for i in insights.get(group, [])
            if not i.get("warnings")
        ]
    return out
