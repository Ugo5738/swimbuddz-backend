"""Operator Alerts (Brevo Email active + Telegram Bot wired & dormant) & n8n Event Emitter.

Strict detachment rule (`ADR-027`):
- Uses standalone Brevo v3 HTTPS transport (`libs.common.emails.core.send_email`),
  never touching `communications_service` DB tables.
- Telegram Bot notifier is completely wired and remains dormant until BOTH
  `SALES_AGENT_TELEGRAM_ENABLED=true` (or `tenant.telegram_enabled=True`) AND
  `TELEGRAM_BOT_TOKEN` + `chat_id` are configured.
- Signed outbound webhooks notify self-hosted n8n Community Edition on domain
  events (`draft.created`, `draft.approved`, `lead.qualified`, `escalation.triggered`).
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
from typing import Any, Optional

import httpx
from libs.common.config import get_settings
from libs.common.emails.core import send_email
from libs.common.logging import get_logger

logger = get_logger(__name__)


def _build_draft_alert_html(
    *,
    tenant_name: str,
    prospect_label: str,
    inbound_preview: str,
    proposed_text: str,
    intent: str,
    confidence: float,
    policy_flags: list[str],
    review_url: str,
) -> str:
    flags_html = ""
    if policy_flags:
        badges = "".join(
            f'<span style="display:inline-block;background:#fef3c7;color:#92400e;'
            f'padding:2px 8px;border-radius:999px;font-size:12px;margin-right:6px;">'
            f"{html.escape(f)}</span>"
            for f in policy_flags
        )
        flags_html = f'<div style="margin:12px 0;"><strong>Policy Flags:</strong><br/>{badges}</div>'

    return f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;max-width:600px;margin:0 auto;color:#0f172a;">
      <div style="background:linear-gradient(135deg,#0891b2,#0284c7);color:#fff;padding:18px 22px;border-radius:10px 10px 0 0;">
        <div style="font-size:12px;opacity:0.9;letter-spacing:0.04em;text-transform:uppercase;">{html.escape(tenant_name)} · Sales Copilot</div>
        <h2 style="margin:6px 0 0;font-size:18px;">New IG Draft Ready for Review</h2>
      </div>
      <div style="border:1px solid #e2e8f0;border-top:none;padding:20px 22px;border-radius:0 0 10px 10px;background:#ffffff;">
        <p style="margin:0 0 10px;font-size:14px;"><strong>Prospect:</strong> {html.escape(prospect_label)} &nbsp;·&nbsp; <strong>Intent:</strong> {html.escape(intent)} ({int(confidence * 100)}%)</p>
        <div style="background:#f8fafc;border-left:3px solid #94a3b8;padding:10px 14px;margin:12px 0;font-size:14px;">
          <div style="font-size:11px;color:#64748b;text-transform:uppercase;margin-bottom:4px;">Prospect said</div>
          {html.escape(inbound_preview)}
        </div>
        <div style="background:#ecfeff;border-left:3px solid #0891b2;padding:10px 14px;margin:12px 0;font-size:14px;">
          <div style="font-size:11px;color:#0e7490;text-transform:uppercase;margin-bottom:4px;">Proposed Reply</div>
          {html.escape(proposed_text).replace(chr(10), '<br/>')}
        </div>
        {flags_html}
        <div style="margin-top:18px;">
          <a href="{html.escape(review_url)}" style="display:inline-block;background:#0891b2;color:#ffffff;text-decoration:none;padding:10px 18px;border-radius:8px;font-weight:600;font-size:14px;">
            Review, Edit &amp; Approve →
          </a>
        </div>
      </div>
    </div>
    """


async def send_email_draft_alert(
    *,
    recipients: list[str],
    tenant_name: str,
    prospect_label: str,
    inbound_preview: str,
    proposed_text: str,
    intent: str,
    confidence: float,
    policy_flags: list[str],
    review_url: str,
) -> bool:
    """Send operator draft review email via Brevo HTTPS API (active in v1)."""
    if not recipients:
        return False

    prefix = "[ACTION NEEDED] " if policy_flags else ""
    subject = f"{prefix}{tenant_name} Sales Copilot: Draft for {prospect_label}"
    plain_body = (
        f"{tenant_name} Sales Copilot — Draft Ready for Review\n\n"
        f"Prospect: {prospect_label}\n"
        f"Intent: {intent} ({int(confidence * 100)}%)\n"
        f"Policy Flags: {', '.join(policy_flags) if policy_flags else 'None'}\n\n"
        f"Prospect said:\n{inbound_preview}\n\n"
        f"Proposed Reply:\n{proposed_text}\n\n"
        f"Review & Approve: {review_url}\n"
    )
    html_body = _build_draft_alert_html(
        tenant_name=tenant_name,
        prospect_label=prospect_label,
        inbound_preview=inbound_preview,
        proposed_text=proposed_text,
        intent=intent,
        confidence=confidence,
        policy_flags=policy_flags,
        review_url=review_url,
    )

    any_sent = False
    for email in recipients:
        cleaned = (email or "").strip()
        if not cleaned:
            continue
        try:
            ok = await send_email(
                to_email=cleaned,
                subject=subject,
                body=plain_body,
                html_body=html_body,
                from_email=getattr(get_settings(), "EMAIL_FROM_SALES", "") or None,
                from_name=f"{tenant_name} Sales Copilot",
            )
            any_sent = any_sent or ok
        except Exception as exc:
            logger.warning("Sales Copilot email alert failed for %s: %s", cleaned, exc)
    return any_sent


async def send_telegram_draft_alert(
    *,
    tenant_telegram_enabled: bool,
    chat_id: Optional[str],
    tenant_name: str,
    prospect_label: str,
    inbound_preview: str,
    proposed_text: str,
    intent: str,
    policy_flags: list[str],
    review_url: str,
) -> bool:
    """Wired & dormant Telegram Bot alert (activates once enabled + token set)."""
    settings = get_settings()
    global_enabled = bool(getattr(settings, "SALES_AGENT_TELEGRAM_ENABLED", False))
    if not (global_enabled or tenant_telegram_enabled):
        return False

    token = (getattr(settings, "TELEGRAM_BOT_TOKEN", "") or "").strip()
    target_chat = (chat_id or getattr(settings, "TELEGRAM_CHAT_ID", "") or "").strip()
    if not token or not target_chat:
        logger.info(
            "Telegram alert enabled but TELEGRAM_BOT_TOKEN or chat_id missing; skipping"
        )
        return False

    flags_line = f"\n⚠️ Flags: {', '.join(policy_flags)}" if policy_flags else ""
    message_text = (
        f"🏊 *{tenant_name} Sales Copilot*\n"
        f"*Prospect:* {prospect_label} (`{intent}`){flags_line}\n\n"
        f"*Inbound:* {inbound_preview[:300]}\n\n"
        f"*Proposed Reply:*\n{proposed_text[:800]}\n\n"
        f"Review & Approve: {review_url}"
    )

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(
                url,
                json={
                    "chat_id": target_chat,
                    "text": message_text,
                    "parse_mode": "Markdown",
                    "disable_web_page_preview": True,
                },
            )
            if resp.status_code == 200:
                return True
            logger.warning(
                "Telegram sendMessage failed (%s): %s",
                resp.status_code,
                resp.text[:200],
            )
            return False
    except Exception as exc:
        logger.warning("Telegram alert error: %s", exc)
        return False


async def emit_n8n_event(
    *,
    webhook_url: Optional[str],
    event_type: str,
    tenant_slug: str,
    payload: dict[str, Any],
) -> bool:
    """Emit a signed JSON domain event to self-hosted n8n Community Edition."""
    settings = get_settings()
    target = (webhook_url or "").strip() or (
        getattr(settings, "SALES_AGENT_N8N_WEBHOOK_URL", "") or ""
    ).strip()
    if not target:
        return False

    envelope = {
        "event_type": event_type,
        "tenant_slug": tenant_slug,
        "data": payload,
    }
    raw_body = json.dumps(envelope, default=str, separators=(",", ":")).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-Sales-Agent-Event": event_type,
        "X-Sales-Agent-Tenant": tenant_slug,
    }
    secret = (getattr(settings, "SALES_AGENT_N8N_WEBHOOK_SECRET", "") or "").strip()
    if secret:
        sig = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        headers["X-Sales-Agent-Signature-256"] = f"sha256={sig}"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(target, content=raw_body, headers=headers)
            if resp.status_code < 400:
                return True
            logger.warning(
                "n8n webhook %s failed (%s): %s",
                target,
                resp.status_code,
                resp.text[:200],
            )
            return False
    except Exception as exc:
        logger.warning("n8n webhook %s unreachable: %s", target, exc)
        return False
