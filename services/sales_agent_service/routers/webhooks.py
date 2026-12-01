"""Meta Instagram / WhatsApp webhook verification & ingestion endpoints.

Public endpoint (proxied by gateway at `/api/v1/sales-agent/webhooks/meta` with
raw bytes + `X-Hub-Signature-256` preserved). Never trusts unverified payloads.
"""

from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from libs.common.config import get_settings
from libs.common.logging import get_logger
from services.sales_agent_service.app.db import get_sales_agent_db
from services.sales_agent_service.services.harness import ingest_normalized_event
from services.sales_agent_service.services.meta_client import (
    parse_meta_webhook_payload,
    verify_meta_signature,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

router = APIRouter(prefix="/webhooks", tags=["sales-agent-webhooks"])


@router.get("/meta", response_class=PlainTextResponse)
async def verify_meta_webhook(
    hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    """Meta Developer App webhook verification handshake (`GET`)."""
    expected_token = (
        getattr(get_settings(), "META_WEBHOOK_VERIFY_TOKEN", "") or ""
    ).strip()
    if not expected_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="META_WEBHOOK_VERIFY_TOKEN is not configured.",
        )
    if (
        hub_mode == "subscribe"
        and hub_verify_token
        and hub_challenge is not None
        and hmac.compare_digest(hub_verify_token.strip(), expected_token)
    ):
        logger.info("Meta webhook challenge verified successfully")
        return PlainTextResponse(content=str(hub_challenge), status_code=200)

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Meta webhook verification failed.",
    )


@router.post("/meta")
async def receive_meta_webhook(
    request: Request,
    db: AsyncSession = Depends(get_sales_agent_db),
) -> dict:
    """Receive real-time Meta Instagram/WhatsApp webhook notifications (`POST`)."""
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256") or request.headers.get(
        "x-hub-signature-256"
    )
    if not verify_meta_signature(raw_body, signature):
        logger.warning("Rejected Meta webhook with invalid/missing X-Hub-Signature-256")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid X-Hub-Signature-256 signature.",
        )

    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

    events = parse_meta_webhook_payload(payload)
    entries = payload.get("entry") or []
    results = []
    for event in events:
        outcome = await ingest_normalized_event(db, event)
        results.append(outcome)

    logger.info(
        "Meta webhook processed: object=%s entries=%d parsed_events=%d statuses=%s",
        payload.get("object"),
        len(entries),
        len(events),
        [r.get("status") for r in results],
    )

    return {
        "received": True,
        "events_count": len(events),
        "results": results,
    }
