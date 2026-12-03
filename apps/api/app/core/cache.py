"""24-hour response cache in Redis (SRS §10.4): identical audit prompts and PageSpeed results
are paid for once a day. Like the rate limits it fails open: an unreachable Redis means a
miss, never an error."""
import hashlib
import logging

from redis.exceptions import RedisError

from app.core.redis import get_redis

logger = logging.getLogger(__name__)

TTL_SECONDS = 24 * 60 * 60


def key_for(namespace: str, *parts: str) -> str:
    digest = hashlib.sha256("\x1f".join(parts).encode()).hexdigest()
    return f"cache:{namespace}:{digest}"


async def get(key: str) -> str | None:
    try:
        value: str | None = await get_redis().get(key)
        return value
    except RedisError:
        logger.warning("cache read failed", exc_info=True)
        return None


async def put(key: str, value: str) -> None:
    try:
        await get_redis().set(key, value, ex=TTL_SECONDS)
    except RedisError:
        logger.warning("cache write failed", exc_info=True)
