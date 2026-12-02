"""Meta Instagram Messaging API client & webhook signature verification.

Supports both Unified / Facebook Login (`graph.facebook.com`) and Instagram Login
(`graph.instagram.com`) setups cleanly.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
from libs.common.config import get_settings
from libs.common.logging import get_logger
from services.sales_agent_service.schemas.webhook import NormalizedInboundEvent

logger = get_logger(__name__)

# In-memory TTL cache: (api_host, ig_account_id, token_hash) -> (expires_monotonic, page_access_token)
_PAGE_TOKEN_CACHE: dict[tuple[str, str, str], tuple[float, str]] = {}
_PAGE_TOKEN_TTL_SECONDS = 3600.0


def clear_page_token_cache() -> None:
    """Clear the cached Meta Page Access Tokens (primarily for tests)."""
    _PAGE_TOKEN_CACHE.clear()


def extract_meta_message_fingerprint(mid: Optional[str]) -> Optional[str]:
    """Decode Meta's Z-escaped base64 `mid` into a canonical message identifier.

    Meta's Instagram Send API returns a `mid` whose decoded payload starts with
    ``new_ig_dm_item:1:IGMessageID:...``, whereas the echo webhook sent seconds
    later encodes the exact same Instagram message with prefix
    ``ig_dm_item:1:IGMessageID:...``. Extracting from ``IGMessageID:`` onward
    lets own-bot echo detection match both reliably.
    """
    raw = (mid or "").strip()
    if not raw:
        return None
    # Facebook's Z-escape encoding inside IG message IDs:
    # ZA -> Z, ZB -> +, ZC -> /, ZD -> =
    unescaped: list[str] = []
    i = 0
    length = len(raw)
    while i < length:
        if raw[i] == "Z" and i + 1 < length:
            nxt = raw[i + 1]
            if nxt == "A":
                unescaped.append("Z")
                i += 2
                continue
            if nxt == "B":
                unescaped.append("+")
                i += 2
                continue
            if nxt == "C":
                unescaped.append("/")
                i += 2
                continue
            if nxt == "D":
                unescaped.append("=")
                i += 2
                continue
        unescaped.append(raw[i])
        i += 1
    b64 = "".join(unescaped)
    pad = (4 - (len(b64) % 4)) % 4
    try:
        decoded = base64.b64decode(b64 + ("=" * pad), validate=False).decode(
            "utf-8", errors="ignore"
        )
    except Exception:
        return None
    marker = "IGMessageID:"
    idx = decoded.find(marker)
    if idx != -1:
        canonical = decoded[idx:].strip()
        if len(canonical) > len(marker):
            return canonical
    return None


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


def split_instagram_messages(text: str, *, max_len: int = 950) -> list[str]:
    """Split plain-text Instagram replies cleanly under Meta's 1,000-character DM limit."""
    cleaned = plain_instagram_text(text or "").strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_len:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > max_len:
        window = remaining[:max_len]
        split_at = -1
        # Prefer paragraph break -> newline -> sentence end -> space
        for sep in ("\n\n", "\n", ". ", "? ", "! ", " "):
            idx = window.rfind(sep)
            if idx >= max_len // 3:
                split_at = idx + (len(sep) if sep in {". ", "? ", "! "} else 0)
                break
        if split_at <= 0:
            split_at = max_len
        part = remaining[:split_at].strip()
        if part:
            chunks.append(part)
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


async def send_instagram_dm(
    *,
    recipient_id: str,
    text: str,
    access_token: str,
    account_id: str = "me",
    api_host: str = "graph.facebook.com",
    api_version: Optional[str] = None,
) -> dict[str, Any]:
    """Send an Instagram DM reply via Meta's Graph API Send endpoint.

    Automatically splits messages exceeding Meta's 1,000-character hard limit
    into consecutive bubbles (<= 950 chars each) and surfaces Meta's exact
    error message if dispatch fails.
    """
    settings = get_settings()
    version = api_version or getattr(settings, "META_GRAPH_API_VERSION", "v21.0")
    host = (api_host or "graph.facebook.com").strip().rstrip("/")
    url = f"https://{host}/{version}/{account_id}/messages"
    parts = split_instagram_messages(text, max_len=950)
    if not parts:
        raise ValueError("Instagram DM text cannot be empty.")

    sent_ids: list[str] = []
    last_body: dict[str, Any] = {}
    async with httpx.AsyncClient(timeout=20.0) as client:
        for part in parts:
            payload = {
                "recipient": {"id": recipient_id},
                "message": {"text": part},
            }
            resp = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            if resp.status_code >= 400:
                meta_msg = resp.text[:400]
                try:
                    err_obj = (resp.json() or {}).get("error") or {}
                    if isinstance(err_obj, dict) and err_obj.get("message"):
                        meta_msg = str(err_obj["message"])
                except Exception:
                    pass
                logger.error("Meta IG send failed (%s): %s", resp.status_code, meta_msg)
                raise RuntimeError(
                    f"Meta IG send failed ({resp.status_code}): {meta_msg}"
                )
            body = resp.json() if resp.content else {}
            if isinstance(body, dict):
                last_body = body
                if body.get("message_id"):
                    sent_ids.append(str(body["message_id"]))

    if sent_ids:
        last_body["message_id"] = sent_ids[-1]
        last_body["message_ids"] = sent_ids
    return last_body


async def resolve_page_access_token_for_ig_account(
    *,
    access_token: str,
    ig_account_id: str,
    api_host: str = "graph.facebook.com",
    api_version: Optional[str] = None,
) -> Optional[str]:
    """Resolve the Page Access Token linked to an IG Business Account (cached 1h).

    On `graph.facebook.com`, Meta's IGSID user-profile lookup
    (`GET /{igsid}?fields=name,username,profile_pic`) requires a Page Access
    Token rather than a System User Token. On `graph.instagram.com`, the
    Instagram token works directly.
    """
    tok = (access_token or "").strip()
    if not tok:
        return None
    host = (api_host or "graph.facebook.com").strip().rstrip("/")
    if host == "graph.instagram.com":
        return tok

    settings = get_settings()
    version = api_version or getattr(settings, "META_GRAPH_API_VERSION", "v21.0")
    tok_hash = hashlib.sha256(tok.encode("utf-8")).hexdigest()[:16]
    cache_key = (host, (ig_account_id or "").strip(), tok_hash)
    cached = _PAGE_TOKEN_CACHE.get(cache_key)
    now_mono = time.monotonic()
    if cached and cached[0] > now_mono:
        return cached[1]

    url = f"https://{host}/{version}/me/accounts"
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(
                url,
                params={
                    "fields": "id,access_token,instagram_business_account{id}",
                    "access_token": tok,
                },
            )
            if resp.status_code >= 400:
                logger.warning(
                    "Meta /me/accounts page token lookup failed (%s): %s",
                    resp.status_code,
                    resp.text[:240],
                )
                return None
            pages = (resp.json() or {}).get("data") or []
    except Exception as exc:
        logger.warning("Meta /me/accounts page token lookup error: %s", exc)
        return None

    matched_token: Optional[str] = None
    for page in pages:
        if not isinstance(page, dict):
            continue
        ig_obj = page.get("instagram_business_account") or {}
        if ig_account_id and str(ig_obj.get("id") or "") == str(ig_account_id):
            matched_token = (page.get("access_token") or "").strip() or None
            break
    if not matched_token and len(pages) == 1 and isinstance(pages[0], dict):
        matched_token = (pages[0].get("access_token") or "").strip() or None

    if matched_token:
        _PAGE_TOKEN_CACHE[cache_key] = (
            now_mono + _PAGE_TOKEN_TTL_SECONDS,
            matched_token,
        )
    return matched_token


async def fetch_instagram_user_profile(
    *,
    igsid: str,
    access_token: str,
    account_id: str = "",
    api_host: str = "graph.facebook.com",
    api_version: Optional[str] = None,
) -> dict[str, Optional[str]]:
    """Fetch a prospect's Instagram name and @username via Meta Graph API.

    Best-effort only: returns an empty dict on failure so webhook ingestion
    and draft generation are never blocked.
    """
    uid = (igsid or "").strip()
    tok = (access_token or "").strip()
    if not uid or not tok:
        return {}
    # Skip non-numeric or synthetic dashboard test IDs (e.g. "12334").
    if not uid.isdigit() or len(uid) < 8:
        return {}

    settings = get_settings()
    version = api_version or getattr(settings, "META_GRAPH_API_VERSION", "v21.0")
    host = (api_host or "graph.facebook.com").strip().rstrip("/")
    profile_tok = (
        await resolve_page_access_token_for_ig_account(
            access_token=tok,
            ig_account_id=account_id,
            api_host=host,
            api_version=version,
        )
        or tok
    )

    url = f"https://{host}/{version}/{uid}"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                url,
                params={
                    "fields": "name,username,profile_pic",
                    "access_token": profile_tok,
                },
            )
            if resp.status_code >= 400:
                logger.warning(
                    "Meta IG profile lookup failed for %s (%s): %s",
                    uid,
                    resp.status_code,
                    resp.text[:240],
                )
                return {}
            data = resp.json() or {}
    except Exception as exc:
        logger.warning("Meta IG profile lookup error for %s: %s", uid, exc)
        return {}

    raw_name = (data.get("name") or "").strip() or None
    raw_username = (data.get("username") or "").strip().lstrip("@")
    handle = f"@{raw_username}" if raw_username else None
    profile_pic = (data.get("profile_pic") or "").strip() or None
    return {
        "name": raw_name,
        "handle": handle,
        "profile_pic": profile_pic,
    }
