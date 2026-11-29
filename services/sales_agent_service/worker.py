"""ARQ background worker for `sales_agent_service` (`arq:sales_agent`).

    arq services.sales_agent_service.worker.WorkerSettings

Processes debounced inbound message bursts so rapid-fire Instagram DMs coalesce
into one coherent agent turn without blocking Meta webhook `200 OK` responses.
"""

from __future__ import annotations

import uuid

from libs.common.arq_config import get_redis_settings
from libs.common.logging import get_logger

logger = get_logger(__name__)


async def task_process_debounced_turn(
    ctx: dict, conversation_id: str, generation_token: str
) -> dict:
    """Process coalesced inbound messages for `conversation_id` if still latest burst."""
    from services.sales_agent_service.app.db import get_sales_agent_sessionmaker
    from services.sales_agent_service.services.harness import process_conversation_turn

    factory = get_sales_agent_sessionmaker()
    async with factory() as db:
        draft = await process_conversation_turn(
            db,
            uuid.UUID(conversation_id),
            expected_generation=generation_token,
        )
        if draft is None:
            return {"status": "skipped_or_noop", "conversation_id": conversation_id}
        return {
            "status": draft.approval_status,
            "draft_id": str(draft.id),
            "conversation_id": conversation_id,
        }


class WorkerSettings:
    """ARQ worker settings for the Sales Agent Harness."""

    redis_settings = get_redis_settings()
    queue_name = "arq:sales_agent"

    functions = [task_process_debounced_turn]
