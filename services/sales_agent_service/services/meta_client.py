"""Meta Instagram Messaging API client & webhook signature verification.

Supports both Unified / Facebook Login (`graph.facebook.com`) and Instagram Login
(`graph.instagram.com`) setups cleanly.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
from libs.common.config import get_settings
from libs.common.logging import get_logger
from services.sales_agent_service.schemas.webhook import NormalizedInboundEvent

logger = get_logger(__name__)


_DM_EMPHASIS = re.compile(
    r"""(?<![^\s("'\[]) (?P<marker>\*{1,2}|_{1,2}) (?![\s*_])"""
    r"""(?P<text>[^\r\n]+?) (?<!\s) (?P=marker) (?![\w*_])""",
    re.VERBOSE,
)


def plain_instagram_text(text: str) -> str:
    """Remove paired Markdown emphasis while retaining plain text and list bullets."""
    return _DM_EMPHASIS.sub(r"\g<text>", text)


def verify_meta_signature(
    raw_body: bytes,
    signature_header: Optional[str],
    app_secret: Optional[str] = None,
) -> bool:
    """Verify Meta's `X-Hub-Signature-256: sha256=<hex>` header in constant time."""
    secret = (
        app_secret
        if app_secret is not None
        else (getattr(get_settings(), "META_APP_SECRET", "") or "")
    ).strip()
    if not secret or not signature_header:
        return False
    if not signature_header.startswith("sha256="):
        return False
    received_sig = signature_header.split("=", 1)[1].strip()
    expected_sig = hmac.new(
        secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(received_sig, expected_sig)


def _parse_meta_timestamp(raw_ts: Any) -> Optional[datetime]:
    """Parse Meta webhook timestamp (int, float, or numeric string in s/ms)."""
    if isinstance(raw_ts, str):
        raw_ts = raw_ts.strip()
        if not raw_ts:
            return None
        try:
            raw_ts = float(raw_ts)
        except ValueError:
            return None
    if isinstance(raw_ts, (int, float)):
        seconds = raw_ts / 1000.0 if raw_ts > 10_000_000_000 else float(raw_ts)
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    return None


def _normalize_messaging_item(
    *,
    platform: str,
    entry_account_id: str,
    msg_event: dict[str, Any],
) -> Optional[NormalizedInboundEvent]:
    sender_id = str((msg_event.get("sender") or {}).get("id") or "")
    recipient_id = str((msg_event.get("recipient") or {}).get("id") or "")
    event_ts = _parse_meta_timestamp(msg_event.get("timestamp"))
    # Meta's dashboard test payloads use entry.id == "0"; prefer recipient/sender ID then.
    clean_entry_id = "" if entry_account_id in {"", "0"} else entry_account_id

    message_obj = msg_event.get("message")
    postback_obj = msg_event.get("postback")

    if message_obj:
        if message_obj.get("is_deleted"):
            return None
        is_echo = bool(message_obj.get("is_echo", False))
        mid = str(message_obj.get("mid") or "")
        if not mid:
            return None

        text = message_obj.get("text")
        attachments = message_obj.get("attachments") or []
        media_type: Optional[str] = None
        media_url: Optional[str] = None
        if attachments and isinstance(attachments, list):
            first = attachments[0] or {}
            media_type = first.get("type")
            media_url = (first.get("payload") or {}).get("url")

        account_id = clean_entry_id or (sender_id if is_echo else recipient_id)
        prospect_id = recipient_id if is_echo else sender_id
        if not account_id or not prospect_id:
            return None

        return NormalizedInboundEvent(
            platform=platform,
            external_account_id=account_id,
            external_user_id=prospect_id,
            external_thread_id=f"{account_id}:{prospect_id}",
            external_message_id=mid,
            text=text,
            media_type=media_type,
            media_url=media_url,
            is_echo=is_echo,
            timestamp=event_ts,
            raw_payload=msg_event,
        )

    if postback_obj:
        mid = str(
            postback_obj.get("mid") or f"pb_{sender_id}_{msg_event.get('timestamp')}"
        )
        account_id = clean_entry_id or recipient_id
        if not account_id or not sender_id:
            return None
        text = postback_obj.get("title") or postback_obj.get("payload") or ""
        return NormalizedInboundEvent(
            platform=platform,
            external_account_id=account_id,
            external_user_id=sender_id,
            external_thread_id=f"{account_id}:{sender_id}",
            external_message_id=mid,
            text=text,
            is_echo=False,
            timestamp=event_ts,
            raw_payload=msg_event,
        )

    return None


def parse_meta_webhook_payload(payload: dict[str, Any]) -> list[NormalizedInboundEvent]:
    """Normalize Meta Instagram / Messenger webhook payloads into canonical events.

    Handles:
    - Standard `entry[].messaging[]` DM events (text, image, audio/voice note, video)
    - `entry[].changes[]` DM events (`field == "messages"` / `"messaging_postbacks"`,
      used by Meta's Dashboard "Send to server" test button and newer IG webhooks)
    - Echo messages (`message.is_echo == True`) used to detect manual human replies
    - Postbacks (`postback`)
    """
    events: list[NormalizedInboundEvent] = []
    obj_type = str(payload.get("object") or "").lower()
    platform = "whatsapp" if obj_type == "whatsapp_business_account" else "instagram"

    for entry in payload.get("entry") or []:
        entry_account_id = str(entry.get("id") or "")
        for msg_event in entry.get("messaging") or []:
            if isinstance(msg_event, dict):
                ev = _normalize_messaging_item(
                    platform=platform,
                    entry_account_id=entry_account_id,
                    msg_event=msg_event,
                )
                if ev is not None:
                    events.append(ev)

        for change in entry.get("changes") or []:
            if not isinstance(change, dict):
                continue
            field = str(change.get("field") or "").lower()
            value = change.get("value")
            if field in {"messages", "messaging_postbacks"} and isinstance(value, dict):
                ev = _normalize_messaging_item(
                    platform=platform,
                    entry_account_id=entry_account_id,
                    msg_event=value,
                )
                if ev is not None:
                    events.append(ev)

    return events


async def send_instagram_dm(
    *,
    recipient_id: str,
    text: str,
    access_token: str,
    account_id: str = "me",
    api_host: str = "graph.facebook.com",
    api_version: Optional[str] = None,
) -> dict[str, Any]:
    """Send an Instagram DM reply via Meta's Graph API Send endpoint."""
    settings = get_settings()
    version = api_version or getattr(settings, "META_GRAPH_API_VERSION", "v21.0")
    host = (api_host or "graph.facebook.com").strip().rstrip("/")
    url = f"https://{host}/{version}/{account_id}/messages"
    payload = {
        "recipient": {"id": recipient_id},
        "message": {"text": plain_instagram_text(text)},
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if resp.status_code >= 400:
            logger.error(
                "Meta IG send failed (%s): %s", resp.status_code, resp.text[:400]
            )
            resp.raise_for_status()
        return resp.json()
