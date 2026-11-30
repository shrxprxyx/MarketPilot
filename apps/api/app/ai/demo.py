"""Optional shared demo model (FR-BYOM-08), disabled by default.

When the platform owner sets DEMO_AI_* in the environment, an agency that has not set up its own
routing for a task can still try the product on this one rate-limited key. A route the agency
configured always wins. The key never leaves the server, and each agency gets a small daily
allowance so the shared key cannot be drained.
"""
from datetime import UTC, datetime
from uuid import UUID

from app.config import settings
from app.core.crypto import encrypt_secret
from app.core.redis import get_redis
from app.models.ai_connection import AIConnection
from app.models.task_model_route import TaskModelRoute

DEMO_TEMPERATURE = 0.3
DEMO_MAX_TOKENS = 2048


class DemoLimitError(Exception):
    """The agency used up today's shared-demo allowance."""


def demo_enabled() -> bool:
    return bool(settings.demo_ai_enabled and settings.demo_ai_api_key and settings.demo_ai_model)


def demo_route(tenant_id: UUID, task: str) -> tuple[TaskModelRoute, AIConnection]:
    """An in-memory route and connection; neither is ever saved to the database."""
    connection = AIConnection(
        tenant_id=tenant_id,
        provider=settings.demo_ai_provider,
        label="Shared demo model",
        base_url=settings.demo_ai_base_url or None,
        api_key_enc=encrypt_secret(settings.demo_ai_api_key),
        is_active=True,
    )
    route = TaskModelRoute(
        tenant_id=tenant_id,
        task_type=task,
        model=settings.demo_ai_model,
        temperature=DEMO_TEMPERATURE,
        max_tokens=DEMO_MAX_TOKENS,
    )
    return route, connection


async def take_demo_call(tenant_id: UUID) -> None:
    """Counts one shared-demo call for today; raises DemoLimitError once the allowance is gone.
    Fails closed: if Redis is down the shared key is not used."""
    day = datetime.now(UTC).strftime("%Y%m%d")
    key = f"demo_ai:{tenant_id}:{day}"
    r = get_redis()
    count = int(await r.incr(key))
    if count == 1:
        await r.expire(key, 86400)
    if count > settings.demo_ai_daily_calls:
        raise DemoLimitError(
            "This agency has used today's shared demo model allowance. "
            "Add your own model in AI models to keep going."
        )
