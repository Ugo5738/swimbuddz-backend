"""Langfuse Cloud (Free Hobby Tier) observability wrapper for `sales_agent_service`.

Uses the `langfuse` SDK already installed in `swimbuddz-backend` together with
`LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, and `LANGFUSE_SECRET_KEY`.
Degrades gracefully to a silent no-op when credentials are unset so local/CI runs
never break.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from libs.common.config import get_settings
from libs.common.logging import get_logger

logger = get_logger(__name__)

_LANGFUSE_CLIENT: Any = None
_LANGFUSE_INIT_TRIED = False


def is_langfuse_configured() -> bool:
    settings = get_settings()
    return bool(
        (getattr(settings, "LANGFUSE_PUBLIC_KEY", "") or "").strip()
        and (getattr(settings, "LANGFUSE_SECRET_KEY", "") or "").strip()
    )


def resolve_langfuse_host() -> str:
    """Resolve Langfuse base URL (`LANGFUSE_BASE_URL` preferred, fallback `LANGFUSE_HOST`)."""
    settings = get_settings()
    return (
        (getattr(settings, "LANGFUSE_BASE_URL", "") or "").strip()
        or (getattr(settings, "LANGFUSE_HOST", "") or "").strip()
        or "https://cloud.langfuse.com"
    )


def get_langfuse_client() -> Any:
    """Lazily initialize the Langfuse SDK client when keys are present."""
    global _LANGFUSE_CLIENT, _LANGFUSE_INIT_TRIED
    if _LANGFUSE_INIT_TRIED:
        return _LANGFUSE_CLIENT
    _LANGFUSE_INIT_TRIED = True

    if not is_langfuse_configured():
        return None

    settings = get_settings()
    try:
        from langfuse import Langfuse

        host = resolve_langfuse_host()
        _LANGFUSE_CLIENT = Langfuse(
            public_key=settings.LANGFUSE_PUBLIC_KEY.strip(),
            secret_key=settings.LANGFUSE_SECRET_KEY.strip(),
            host=host,
        )
        logger.info("Langfuse observability initialized (host=%s)", host)
    except Exception as exc:
        logger.warning(
            "Langfuse init failed; continuing without remote traces: %s", exc
        )
        _LANGFUSE_CLIENT = None
    return _LANGFUSE_CLIENT


def record_turn_trace(
    *,
    tenant_slug: str,
    conversation_id: str,
    prospect_handle: Optional[str],
    inbound_text: str,
    proposed_text: str,
    model_name: str,
    intent: str,
    confidence: float,
    skills_used: list[dict[str, Any]],
    tools_called: list[dict[str, Any]],
    policy_flags: list[str],
    prompt_tokens: int,
    completion_tokens: int,
    latency_ms: int,
) -> Optional[str]:
    """Emit a rich turn trace + generation + tool spans to Langfuse Cloud."""
    client = get_langfuse_client()
    if client is None:
        return None

    trace_id = f"sa-{uuid.uuid4().hex}"
    try:
        trace = client.trace(
            id=trace_id,
            name="sales_agent.turn",
            session_id=conversation_id,
            user_id=prospect_handle or conversation_id,
            input={"inbound_text": inbound_text},
            output={
                "proposed_text": proposed_text,
                "intent": intent,
                "confidence": confidence,
                "policy_flags": policy_flags,
            },
            metadata={
                "tenant": tenant_slug,
                "skills_used": skills_used,
                "policy_flags": policy_flags,
                "latency_ms": latency_ms,
            },
            tags=[f"tenant:{tenant_slug}", f"intent:{intent}"]
            + (
                [f"flag:{f}" for f in policy_flags[:4]]
                if policy_flags
                else ["policy:clean"]
            ),
        )
        for tool in tools_called:
            trace.span(
                name=f"tool:{tool.get('name', 'unknown')}",
                input=tool.get("arguments"),
                output=tool.get("result"),
            )
        trace.generation(
            name="sales_agent.llm",
            model=model_name,
            input=inbound_text,
            output=proposed_text,
            usage={
                "input": prompt_tokens,
                "output": completion_tokens,
                "total": prompt_tokens + completion_tokens,
            },
        )
        client.flush()
        return trace_id
    except Exception as exc:
        logger.warning("Langfuse trace emission failed: %s", exc)
        return None


def record_owner_feedback_score(
    *,
    trace_id: Optional[str],
    approval_status: str,
    owner_edit_reason: Optional[str] = None,
) -> None:
    """Attach owner approval/edit quality score to an existing Langfuse trace."""
    if not trace_id:
        return
    client = get_langfuse_client()
    if client is None:
        return

    score_map = {
        "approved": 1.0,
        "auto_sent": 1.0,
        "edited_and_approved": 0.6,
        "rejected": 0.0,
    }
    value = score_map.get(approval_status, 0.5)
    try:
        client.score(
            trace_id=trace_id,
            name="owner_approval_quality",
            value=value,
            comment=owner_edit_reason or approval_status,
        )
        client.flush()
    except Exception as exc:
        logger.warning("Langfuse feedback score emission failed: %s", exc)
