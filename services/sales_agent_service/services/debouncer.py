"""Redis-backed 5-second burst debouncer & per-conversation lock.

Instagram prospects commonly fire 3-4 rapid messages in a row ("Hi", "how much",
"in VI?"). Instead of replying 4 times, each inbound message bumps a turn
generation token in Redis and schedules a delayed ARQ job `debounce_seconds` later.
Only the latest generation executes; stale jobs exit cleanly.
"""

from __future__ import annotations

import time
from typing import Optional

from libs.common.config import get_settings
from libs.common.logging import get_logger

logger = get_logger(__name__)

_LOCAL_GENERATIONS: dict[str, str] = {}


def _debounce_key(conversation_id: str) -> str:
    return f"sales_agent:debounce:{conversation_id}"


def _lock_key(conversation_id: str) -> str:
    return f"sales_agent:turn_lock:{conversation_id}"


async def _get_redis():
    try:
        from libs.common.redis import get_redis_client

        return await get_redis_client()
    except Exception:
        return None


async def register_burst_generation(
    conversation_id: str, ttl_seconds: int = 120
) -> str:
    """Record a new burst generation token for `conversation_id` and return it."""
    token = f"{time.time_ns()}"
    _LOCAL_GENERATIONS[conversation_id] = token
    redis = await _get_redis()
    if redis is not None:
        try:
            await redis.set(_debounce_key(conversation_id), token, ex=ttl_seconds)
        except Exception as exc:
            logger.warning("Redis debounce set failed (using local fallback): %s", exc)
    return token


async def is_latest_burst_generation(conversation_id: str, token: str) -> bool:
    """Return True only if `token` is still the latest inbound burst generation."""
    redis = await _get_redis()
    if redis is not None:
        try:
            current = await redis.get(_debounce_key(conversation_id))
            if current is not None:
                if isinstance(current, bytes):
                    current = current.decode("utf-8")
                return current == token
        except Exception as exc:
            logger.warning("Redis debounce get failed (using local fallback): %s", exc)
    return _LOCAL_GENERATIONS.get(conversation_id, token) == token


async def acquire_conversation_lock(
    conversation_id: str, ttl_seconds: int = 45
) -> Optional[str]:
    """Acquire a short per-conversation mutex so concurrent workers never double-draft."""
    lock_token = f"lock:{time.time_ns()}"
    redis = await _get_redis()
    if redis is None:
        return lock_token
    try:
        acquired = await redis.set(
            _lock_key(conversation_id), lock_token, nx=True, ex=ttl_seconds
        )
        return lock_token if acquired else None
    except Exception as exc:
        logger.warning("Redis lock acquire failed (proceeding unlocked): %s", exc)
        return lock_token


async def release_conversation_lock(conversation_id: str, lock_token: str) -> None:
    """Release the per-conversation mutex if still held by `lock_token`."""
    redis = await _get_redis()
    if redis is None:
        return
    try:
        current = await redis.get(_lock_key(conversation_id))
        if isinstance(current, bytes):
            current = current.decode("utf-8")
        if current == lock_token:
            await redis.delete(_lock_key(conversation_id))
    except Exception:
        pass


async def enqueue_debounced_turn(
    conversation_id: str,
    *,
    debounce_seconds: int = 5,
) -> tuple[str, bool]:
    """Register burst generation and schedule a delayed ARQ job on `arq:sales_agent`.

    Returns `(generation_token, enqueued_via_arq)`. If ARQ/Redis is unavailable
    (e.g., local test without worker), returns `enqueued_via_arq=False`.
    """
    token = await register_burst_generation(conversation_id)
    settings = get_settings()
    try:
        from arq import create_pool
        from libs.common.arq_config import get_redis_settings

        pool = await create_pool(get_redis_settings())
        try:
            await pool.enqueue_job(
                "task_process_debounced_turn",
                conversation_id,
                token,
                _queue_name="arq:sales_agent",
                _defer_by=max(0, int(debounce_seconds)),
            )
            return token, True
        finally:
            await pool.close()
    except Exception as exc:
        logger.info(
            "ARQ enqueue unavailable for sales_agent (%s, env=%s); caller may process inline",
            exc,
            settings.ENVIRONMENT,
        )
        return token, False
