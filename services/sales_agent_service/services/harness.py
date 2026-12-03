"""Core Sales Agent Harness orchestrator (`ADR-027`).

Owns the end-to-end turn lifecycle:
1. `ingest_normalized_event` — idempotent message capture, echo human-takeover pause,
   Meta 24h window tracking, and 5s debounced ARQ enqueue.
2. `process_conversation_turn` — loads unprocessed inbound burst + context + active
   `SKILL.md` versions, calls the swappable `AgentRunner`, runs deterministic `PolicyGate`,
   emits Langfuse trace + n8n webhook, and either queues a Draft + sends Email/Telegram
   alert (Copilot default) or auto-sends (Selective Auto when clean).
3. `approve_and_send_draft` & `reject_draft` — owner Copilot review actions that record
   owner edits, update Langfuse feedback scores, optionally promote an edit into a golden
   `EvalCase`, and dispatch via Meta Graph API (or record cleanly for simulator threads).
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Optional

from libs.common.config import get_settings
from libs.common.datetime_utils import utc_now
from libs.common.logging import get_logger
from services.sales_agent_service.models import (
    ChannelAccount,
    Conversation,
    DraftReply,
    EvalCase,
    Message,
    Prospect,
    SalesTenant,
    Skill,
    SkillVersion,
    TurnTrace,
)
from services.sales_agent_service.schemas.webhook import NormalizedInboundEvent
from services.sales_agent_service.services.debouncer import (
    acquire_conversation_lock,
    enqueue_debounced_turn,
    is_latest_burst_generation,
    release_conversation_lock,
)
from services.sales_agent_service.services.few_shot import (
    retrieve_dynamic_few_shot_examples,
)
from services.sales_agent_service.services.meta_client import (
    extract_meta_message_fingerprint,
    fetch_instagram_user_profile,
    plain_instagram_text,
    send_instagram_dm,
)
from services.sales_agent_service.services.notifications import (
    emit_n8n_event,
    send_email_draft_alert,
    send_telegram_draft_alert,
)
from services.sales_agent_service.services.observability import (
    record_owner_feedback_score,
    record_turn_trace,
)
from services.sales_agent_service.services.policy_gate import evaluate_policy_gate
from services.sales_agent_service.services.runner import (
    ActiveSkillSnippet,
    AgentRunner,
    LiteLLMAgentRunner,
    TurnContext,
    infer_candidate_intents,
)
from services.sales_agent_service.services.tool_provider import (
    build_tool_registry_for_tenant,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

_OWN_ECHO_MATCH_WINDOW_SECONDS = 120


def _resolve_channel_access_token(channel: ChannelAccount) -> str:
    settings = get_settings()
    return (channel.access_token or "").strip() or (
        getattr(settings, "SWIMBUDDZ_IG_ACCESS_TOKEN", "") or ""
    ).strip()


def _format_prospect_label(prospect: Prospect) -> str:
    if prospect.display_name and prospect.handle:
        return f"{prospect.display_name} ({prospect.handle})"
    return prospect.handle or prospect.display_name or prospect.external_user_id


def _normalize_echo_text(text: Optional[str]) -> str:
    return " ".join((text or "").split())


async def _hydrate_prospect_profile_if_missing(
    channel: ChannelAccount, prospect: Prospect
) -> bool:
    """Best-effort Meta Graph profile lookup so IG DMs display real name & @handle."""
    if channel.platform != "instagram":
        return False
    if prospect.handle and prospect.display_name:
        return False
    token = _resolve_channel_access_token(channel)
    if not token:
        return False
    profile = await fetch_instagram_user_profile(
        igsid=prospect.external_user_id,
        access_token=token,
        account_id=channel.external_account_id or "",
        api_host=channel.api_host or "graph.facebook.com",
    )
    updated = False
    if profile.get("handle") and not prospect.handle:
        prospect.handle = profile["handle"]
        updated = True
    if profile.get("name") and not prospect.display_name:
        prospect.display_name = profile["name"]
        updated = True
    return updated


async def _is_own_bot_echo(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    conversation_id: uuid.UUID,
    external_message_id: str,
    echo_text: Optional[str],
    now: datetime,
) -> bool:
    """Return True if an `is_echo=True` webhook came from our own harness dispatch.

    Defends against two real-world Meta Instagram API quirks:
    1. Send API returns a `new_ig_dm_item:1:IGMessageID:...` base64 `mid`, while
       the echo webhook returns `ig_dm_item:1:IGMessageID:...` for the same DM.
    2. Meta often fires the echo webhook before `approve_and_send_draft` finishes
       persisting `outbound_message_id`, so matching recently-dispatched
       `DraftReply.final_sent_text` catches in-flight sends deterministically.
    """
    # 1. Exact `outbound_message_id` match
    exact = await db.scalar(
        select(DraftReply.id).where(
            DraftReply.tenant_id == tenant_id,
            DraftReply.outbound_message_id == external_message_id,
        )
    )
    if exact is not None:
        return True

    # 2. Canonical Meta `IGMessageID:...` fingerprint match + recent in-flight text match
    recent_drafts = list(
        (
            await db.scalars(
                select(DraftReply)
                .where(
                    DraftReply.tenant_id == tenant_id,
                    DraftReply.conversation_id == conversation_id,
                    DraftReply.approval_status.in_(
                        ("pending", "approved", "edited_and_approved", "auto_sent")
                    ),
                )
                .order_by(DraftReply.created_at.desc())
                .limit(20)
            )
        ).all()
    )

    echo_fp = extract_meta_message_fingerprint(external_message_id)
    if echo_fp:
        for d in recent_drafts:
            if d.outbound_message_id and (
                extract_meta_message_fingerprint(d.outbound_message_id) == echo_fp
            ):
                return True

    norm_echo = _normalize_echo_text(echo_text)
    if norm_echo:
        for d in recent_drafts:
            if not d.final_sent_text or d.reviewed_at is None:
                continue
            norm_final = _normalize_echo_text(d.final_sent_text)
            text_matches = norm_final == norm_echo or (
                len(norm_echo) >= 12 and norm_echo in norm_final
            )
            if not text_matches:
                continue
            reviewed_at = d.reviewed_at
            compare_now = (
                now.replace(tzinfo=None)
                if reviewed_at.tzinfo is None and now.tzinfo is not None
                else (
                    now.replace(tzinfo=reviewed_at.tzinfo)
                    if reviewed_at.tzinfo is not None and now.tzinfo is None
                    else now
                )
            )
            delta_s = abs((compare_now - reviewed_at).total_seconds())
            if delta_s <= _OWN_ECHO_MATCH_WINDOW_SECONDS:
                return True

    return False


async def _load_selected_skills(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    candidate_intents: list[str],
    inbound_text: str = "",
) -> list[ActiveSkillSnippet]:
    """Progressive brand-agnostic skill disclosure: `always_include` + intent/token matches."""
    skills = list(
        (await db.scalars(select(Skill).where(Skill.tenant_id == tenant_id))).all()
    )
    selected_ids: list[tuple[Skill, uuid.UUID]] = []
    intent_set = set(candidate_intents)
    msg_tokens = {
        t for t in re.findall(r"[a-z0-9]+", (inbound_text or "").lower()) if len(t) > 2
    }
    for skill in skills:
        if not skill.active_version_id:
            continue
        triggers = set(skill.trigger_intents_json or [])
        skill_meta_tokens = {
            t
            for t in re.findall(
                r"[a-z0-9]+",
                f"{skill.slug} {skill.title} {skill.description or ''}".lower(),
            )
            if len(t) > 2
        }
        token_hit = bool(msg_tokens and (msg_tokens & skill_meta_tokens))
        if skill.always_include or bool(triggers & intent_set) or token_hit:
            selected_ids.append((skill, skill.active_version_id))

    if not selected_ids:
        return []

    ver_ids = [vid for _, vid in selected_ids]
    versions = {
        v.id: v
        for v in (
            await db.scalars(select(SkillVersion).where(SkillVersion.id.in_(ver_ids)))
        ).all()
    }
    snippets: list[ActiveSkillSnippet] = []
    for skill, vid in selected_ids:
        ver = versions.get(vid)
        if ver:
            snippets.append(
                ActiveSkillSnippet(
                    slug=skill.slug,
                    version=ver.version,
                    title=skill.title,
                    markdown_body=ver.markdown_body,
                )
            )
    return snippets


async def _resolve_channel_and_tenant(
    db: AsyncSession, event: NormalizedInboundEvent
) -> Optional[tuple[ChannelAccount, SalesTenant]]:
    channel = await db.scalar(
        select(ChannelAccount).where(
            ChannelAccount.platform == event.platform,
            ChannelAccount.external_account_id == event.external_account_id,
            ChannelAccount.is_active.is_(True),
        )
    )
    if channel is None:
        # Fallback: match sole active tenant & auto-register channel on first webhook
        tenants = list(
            (
                await db.scalars(
                    select(SalesTenant).where(SalesTenant.is_active.is_(True)).limit(2)
                )
            ).all()
        )
        if len(tenants) != 1:
            logger.warning(
                "Unrecognized Meta channel %s/%s and cannot disambiguate tenant",
                event.platform,
                event.external_account_id,
            )
            return None
        tenant = tenants[0]
        channel = ChannelAccount(
            tenant_id=tenant.id,
            platform=event.platform,
            external_account_id=event.external_account_id,
            display_name=f"{tenant.name} {event.platform.title()}",
            is_active=True,
        )
        db.add(channel)
        await db.flush()
        return channel, tenant

    tenant = await db.scalar(
        select(SalesTenant).where(
            SalesTenant.id == channel.tenant_id, SalesTenant.is_active.is_(True)
        )
    )
    if tenant is None:
        return None
    return channel, tenant


async def ingest_normalized_event(
    db: AsyncSession,
    event: NormalizedInboundEvent,
    *,
    process_immediately_if_no_worker: bool = False,
    runner: Optional[AgentRunner] = None,
) -> dict[str, Any]:
    """Ingest one Meta/simulator event idempotently and trigger debounced turn or takeover pause."""
    resolved = await _resolve_channel_and_tenant(db, event)
    if resolved is None:
        return {"status": "ignored", "reason": "unknown_channel_account"}
    channel, tenant = resolved

    # Idempotency check on external_message_id
    existing_msg = await db.scalar(
        select(Message).where(
            Message.tenant_id == tenant.id,
            Message.external_message_id == event.external_message_id,
        )
    )
    if existing_msg is not None:
        return {"status": "duplicate", "message_id": str(existing_msg.id)}

    # Upsert Prospect
    prospect = await db.scalar(
        select(Prospect).where(
            Prospect.tenant_id == tenant.id,
            Prospect.platform == event.platform,
            Prospect.external_user_id == event.external_user_id,
        )
    )
    if prospect is None:
        prospect = Prospect(
            tenant_id=tenant.id,
            platform=event.platform,
            external_user_id=event.external_user_id,
            handle=event.sender_handle,
            display_name=event.sender_name,
            stage="new",
            facts_json={},
        )
        db.add(prospect)
        await db.flush()
    else:
        if event.sender_handle and not prospect.handle:
            prospect.handle = event.sender_handle
        if event.sender_name and not prospect.display_name:
            prospect.display_name = event.sender_name

    # Hydrate prospect name & @handle from Meta Graph API if missing
    if not event.is_echo:
        await _hydrate_prospect_profile_if_missing(channel, prospect)

    # Upsert Conversation
    conv = await db.scalar(
        select(Conversation).where(
            Conversation.tenant_id == tenant.id,
            Conversation.channel_account_id == channel.id,
            Conversation.external_thread_id == event.external_thread_id,
        )
    )
    if conv is None:
        conv = Conversation(
            tenant_id=tenant.id,
            channel_account_id=channel.id,
            prospect_id=prospect.id,
            external_thread_id=event.external_thread_id,
            status="open",
        )
        db.add(conv)
        await db.flush()

    now = event.timestamp or utc_now()

    # Handle Echo (human manually replied in Instagram mobile/desktop app!)
    if event.is_echo:
        # Check if this echo corresponds to an outbound message our own bot just sent
        if await _is_own_bot_echo(
            db,
            tenant_id=tenant.id,
            conversation_id=conv.id,
            external_message_id=event.external_message_id,
            echo_text=event.text,
            now=now,
        ):
            return {"status": "ignored", "reason": "own_bot_echo"}

        msg = Message(
            tenant_id=tenant.id,
            conversation_id=conv.id,
            external_message_id=event.external_message_id,
            direction="outbound",
            sender_type="human_owner",
            text=event.text,
            media_type=event.media_type,
            media_url=event.media_url,
            is_processed=True,
            raw_payload_json=event.raw_payload,
        )
        db.add(msg)
        conv.status = "human_takeover"
        conv.human_takeover_until = now + timedelta(
            minutes=tenant.human_takeover_cooldown_minutes
        )
        conv.last_message_preview = (event.text or f"[{event.media_type or 'media'}]")[
            :280
        ]
        await db.commit()
        return {
            "status": "human_takeover_recorded",
            "conversation_id": str(conv.id),
            "paused_until": conv.human_takeover_until.isoformat(),
        }

    # Standard inbound prospect message
    msg = Message(
        tenant_id=tenant.id,
        conversation_id=conv.id,
        external_message_id=event.external_message_id,
        direction="inbound",
        sender_type="prospect",
        text=event.text,
        media_type=event.media_type,
        media_url=event.media_url,
        is_processed=False,
        raw_payload_json=event.raw_payload,
    )
    db.add(msg)
    conv.last_inbound_at = now
    conv.window_expires_at = now + timedelta(hours=24)
    conv.last_message_preview = (event.text or f"[{event.media_type or 'media'}]")[:280]
    await db.commit()

    # Respect active human takeover cooldown
    if conv.human_takeover_until is not None:
        pause_until = conv.human_takeover_until
        compare_now = now.replace(tzinfo=None) if pause_until.tzinfo is None else now
        if compare_now < pause_until:
            return {
                "status": "paused_human_takeover",
                "conversation_id": str(conv.id),
                "message_id": str(msg.id),
            }

    if process_immediately_if_no_worker:
        draft = await process_conversation_turn(
            db, conv.id, expected_generation=None, runner=runner
        )
        return {
            "status": "processed_inline",
            "conversation_id": str(conv.id),
            "draft_id": str(draft.id) if draft else None,
        }

    token, enqueued = await enqueue_debounced_turn(
        str(conv.id), debounce_seconds=tenant.debounce_seconds
    )
    if not enqueued:
        draft = await process_conversation_turn(
            db, conv.id, expected_generation=token, runner=runner
        )
        return {
            "status": "processed_inline_fallback",
            "conversation_id": str(conv.id),
            "draft_id": str(draft.id) if draft else None,
        }

    return {
        "status": "enqueued",
        "conversation_id": str(conv.id),
        "message_id": str(msg.id),
        "debounce_token": token,
    }


async def _dispatch_outbound_reply(
    *,
    tenant: SalesTenant,
    channel: ChannelAccount,
    prospect: Prospect,
    text: str,
) -> tuple[Optional[str], Optional[str]]:
    """Send text via Meta Graph API (or simulate cleanly on simulator channel)."""
    if channel.platform == "simulator":
        return f"sim_out_{uuid.uuid4().hex[:12]}", None

    if channel.platform == "instagram":
        token = _resolve_channel_access_token(channel)
        if not token:
            return None, "Instagram access token is not configured for this channel."
        try:
            res = await send_instagram_dm(
                recipient_id=prospect.external_user_id,
                text=text,
                access_token=token,
                account_id=channel.external_account_id or "me",
                api_host=channel.api_host or "graph.facebook.com",
            )
            return str(res.get("message_id") or f"ig_{uuid.uuid4().hex[:12]}"), None
        except Exception as exc:
            return None, str(exc)

    return None, f"Unsupported channel platform: {channel.platform}"


async def process_conversation_turn(
    db: AsyncSession,
    conversation_id: uuid.UUID,
    *,
    expected_generation: Optional[str] = None,
    runner: Optional[AgentRunner] = None,
) -> Optional[DraftReply]:
    """Coalesce unprocessed inbound messages, run the harness + policy gate, and draft or send."""
    if expected_generation is not None:
        if not await is_latest_burst_generation(
            str(conversation_id), expected_generation
        ):
            logger.info(
                "Skipping stale debounced turn for conversation %s", conversation_id
            )
            return None

    lock_token = await acquire_conversation_lock(str(conversation_id))
    if lock_token is None:
        logger.info(
            "Conversation %s locked by another worker; skipping", conversation_id
        )
        return None

    try:
        conv = await db.scalar(
            select(Conversation).where(Conversation.id == conversation_id)
        )
        if conv is None:
            return None
        tenant = await db.scalar(
            select(SalesTenant).where(SalesTenant.id == conv.tenant_id)
        )
        if tenant is None or not tenant.is_active:
            return None

        unprocessed = list(
            (
                await db.scalars(
                    select(Message)
                    .where(
                        Message.conversation_id == conv.id,
                        Message.direction == "inbound",
                        Message.is_processed.is_(False),
                    )
                    .order_by(Message.created_at.asc())
                )
            ).all()
        )
        if not unprocessed:
            return None

        combined_text = "\n".join(
            (m.transcript_text or m.text or f"[Sent {m.media_type}]").strip()
            for m in unprocessed
            if (m.transcript_text or m.text or m.media_type)
        )
        last_media_type = next(
            (m.media_type for m in reversed(unprocessed) if m.media_type), None
        )

        # Load prior conversation history (excluding current unprocessed burst)
        unprocessed_ids = {m.id for m in unprocessed}
        all_msgs = list(
            (
                await db.scalars(
                    select(Message)
                    .where(Message.conversation_id == conv.id)
                    .order_by(Message.created_at.asc())
                )
            ).all()
        )
        history: list[dict[str, str]] = []
        for m in all_msgs:
            if m.id in unprocessed_ids:
                continue
            content = (m.transcript_text or m.text or "").strip()
            if not content:
                continue
            role = "user" if m.direction == "inbound" else "assistant"
            history.append({"role": role, "content": content})

        prospect = conv.prospect
        await _hydrate_prospect_profile_if_missing(conv.channel_account, prospect)
        facts = dict(prospect.facts_json or {})
        candidate_intents = infer_candidate_intents(combined_text, facts)
        active_skills = await _load_selected_skills(
            db, tenant.id, candidate_intents, inbound_text=combined_text
        )
        few_shot_examples = await retrieve_dynamic_few_shot_examples(
            db,
            tenant_id=tenant.id,
            inbound_text=combined_text,
            candidate_intents=candidate_intents,
            limit=3,
        )

        ctx = TurnContext(
            tenant_slug=tenant.slug,
            tenant_name=tenant.name,
            model_name=tenant.model_name,
            prospect_handle=prospect.handle,
            prospect_name=prospect.display_name,
            prospect_facts=facts,
            conversation_history=history,
            inbound_text=combined_text,
            inbound_media_type=last_media_type,
            skills=active_skills,
            brand_summary=tenant.brand_summary,
            currency=tenant.currency or "NGN",
            timezone=tenant.timezone or "Africa/Lagos",
            few_shot_examples=few_shot_examples,
        )

        tool_provider = await build_tool_registry_for_tenant(db, tenant)
        active_runner = runner or LiteLLMAgentRunner()
        proposal = await active_runner.run_turn(ctx, tool_provider)
        if conv.channel_account.platform in {"instagram", "simulator"}:
            proposal.proposed_text = plain_instagram_text(proposal.proposed_text)

        # Merge newly extracted lead facts onto Prospect
        merged_facts = dict(facts)
        for k, v in (proposal.extracted_facts or {}).items():
            if v:
                merged_facts[k] = v
        if merged_facts != facts:
            prospect.facts_json = merged_facts
            if merged_facts.get("stage"):
                prospect.stage = str(merged_facts["stage"])
            elif prospect.stage == "new":
                prospect.stage = "qualifying"

        # Deterministic Policy Gate (tenant-configurable)
        policy = evaluate_policy_gate(
            proposed_text=proposal.proposed_text,
            inbound_text=combined_text,
            inbound_media_type=last_media_type,
            intent=proposal.intent,
            confidence=proposal.confidence,
            prospect_facts=merged_facts,
            tools_called=proposal.tools_called,
            autonomy_mode=tenant.autonomy_mode,
            auto_send_intents=list(tenant.auto_send_intents_json or []),
            auto_send_min_confidence=float(tenant.auto_send_min_confidence),
            escalation_requested=proposal.escalation_requested,
            window_expires_at=conv.window_expires_at,
            policy_config=dict(tenant.policy_config_json or {}),
            currency=tenant.currency or "NGN",
        )

        skills_used_meta = [
            {"slug": s.slug, "version": s.version, "title": s.title}
            for s in active_skills
        ]

        # Emit Langfuse Cloud trace (safe no-op if unconfigured)
        langfuse_trace_id = record_turn_trace(
            tenant_slug=tenant.slug,
            conversation_id=str(conv.id),
            prospect_handle=prospect.handle or prospect.external_user_id,
            inbound_text=combined_text,
            proposed_text=proposal.proposed_text,
            model_name=proposal.model_name or tenant.model_name,
            intent=proposal.intent,
            confidence=proposal.confidence,
            skills_used=skills_used_meta,
            tools_called=proposal.tools_called,
            policy_flags=policy.flags,
            prompt_tokens=proposal.prompt_tokens,
            completion_tokens=proposal.completion_tokens,
            latency_ms=proposal.latency_ms,
        )

        draft = DraftReply(
            tenant_id=tenant.id,
            conversation_id=conv.id,
            trigger_message_ids_json=[str(m.id) for m in unprocessed],
            proposed_text=proposal.proposed_text,
            intent=proposal.intent,
            confidence=proposal.confidence,
            reasoning_summary=f"{proposal.reasoning_summary} ({policy.decision_reason})".strip(),
            skills_used_json=skills_used_meta,
            tools_called_json=proposal.tools_called,
            extracted_facts_json=proposal.extracted_facts,
            policy_flags_json=policy.flags,
            approval_status="pending",
            langfuse_trace_id=langfuse_trace_id,
        )
        db.add(draft)
        await db.flush()

        # Mark inbound burst processed
        for m in unprocessed:
            m.is_processed = True

        # Local trace mirror in Postgres
        db.add(
            TurnTrace(
                tenant_id=tenant.id,
                draft_id=draft.id,
                model_name=proposal.model_name or tenant.model_name,
                prompt_tokens=proposal.prompt_tokens,
                completion_tokens=proposal.completion_tokens,
                latency_ms=proposal.latency_ms,
                langfuse_trace_id=langfuse_trace_id,
                skill_versions_json=skills_used_meta,
                trace_payload_json={
                    "intent": proposal.intent,
                    "confidence": proposal.confidence,
                    "policy_flags": policy.flags,
                    "decision_reason": policy.decision_reason,
                },
            )
        )

        if policy.should_auto_send:
            # Persist intended outbound text BEFORE hitting Meta so an immediate
            # echo webhook cannot race ahead and trigger a false human takeover.
            draft.final_sent_text = proposal.proposed_text
            draft.reviewed_by = "system:selective_auto"
            draft.reviewed_at = utc_now()
            await db.commit()

            ext_id, err = await _dispatch_outbound_reply(
                tenant=tenant,
                channel=conv.channel_account,
                prospect=prospect,
                text=proposal.proposed_text,
            )
            if err:
                draft.approval_status = "send_failed"
                draft.send_error = err
                conv.status = "waiting_approval"
            else:
                draft.approval_status = "auto_sent"
                draft.outbound_message_id = ext_id
                conv.status = "open"
                db.add(
                    Message(
                        tenant_id=tenant.id,
                        conversation_id=conv.id,
                        external_message_id=ext_id,
                        direction="outbound",
                        sender_type="agent",
                        text=proposal.proposed_text,
                        is_processed=True,
                    )
                )
                record_owner_feedback_score(
                    trace_id=langfuse_trace_id, approval_status="auto_sent"
                )
        else:
            conv.status = "waiting_approval"

        await db.commit()

        # Post-commit side effects: operator alerts & self-hosted n8n event webhook
        prospect_label = _format_prospect_label(prospect)
        review_url = (
            f"{tenant.public_web_url.rstrip('/')}/admin/sales-agent?draft={draft.id}"
        )

        if draft.approval_status == "pending":
            sent_any = False
            if tenant.email_alerts_enabled and tenant.alert_emails_json:
                ok_email = await send_email_draft_alert(
                    recipients=list(tenant.alert_emails_json),
                    tenant_name=tenant.name,
                    prospect_label=prospect_label,
                    inbound_preview=combined_text,
                    proposed_text=draft.proposed_text,
                    intent=draft.intent,
                    confidence=draft.confidence,
                    policy_flags=list(draft.policy_flags_json or []),
                    review_url=review_url,
                )
                sent_any = sent_any or ok_email
            ok_tg = await send_telegram_draft_alert(
                tenant_telegram_enabled=tenant.telegram_enabled,
                chat_id=tenant.telegram_chat_id,
                tenant_name=tenant.name,
                prospect_label=prospect_label,
                inbound_preview=combined_text,
                proposed_text=draft.proposed_text,
                intent=draft.intent,
                policy_flags=list(draft.policy_flags_json or []),
                review_url=review_url,
            )
            sent_any = sent_any or ok_tg
            if sent_any:
                draft.alert_sent_at = utc_now()
                await db.commit()

        event_name = (
            "escalation.triggered"
            if proposal.escalation_requested or policy.flags
            else (
                "draft.auto_sent"
                if draft.approval_status == "auto_sent"
                else "draft.created"
            )
        )
        await emit_n8n_event(
            webhook_url=tenant.n8n_webhook_url,
            event_type=event_name,
            tenant_slug=tenant.slug,
            payload={
                "draft_id": str(draft.id),
                "conversation_id": str(conv.id),
                "prospect": prospect_label,
                "intent": draft.intent,
                "confidence": draft.confidence,
                "approval_status": draft.approval_status,
                "policy_flags": draft.policy_flags_json,
                "facts": merged_facts,
                "review_url": review_url,
            },
        )
        return draft
    finally:
        await release_conversation_lock(str(conversation_id), lock_token)


async def approve_and_send_draft(
    db: AsyncSession,
    *,
    tenant: SalesTenant,
    draft_id: uuid.UUID,
    operator_email: str,
    edited_text: Optional[str] = None,
    owner_edit_reason: Optional[str] = None,
    promote_to_eval: bool = False,
    eval_title: Optional[str] = None,
) -> DraftReply:
    """Approve (optionally with owner edits), dispatch via channel API, and score Langfuse."""
    draft = await db.scalar(
        select(DraftReply).where(
            DraftReply.id == draft_id, DraftReply.tenant_id == tenant.id
        )
    )
    if draft is None:
        raise ValueError("Draft not found")
    if draft.approval_status not in {"pending", "send_failed"}:
        raise ValueError(
            f"Draft cannot be approved from status '{draft.approval_status}'"
        )

    conv = await db.scalar(
        select(Conversation).where(Conversation.id == draft.conversation_id)
    )
    if conv is None:
        raise ValueError("Conversation not found")

    final_text = (
        edited_text if edited_text is not None else draft.proposed_text
    ).strip()
    if not final_text:
        raise ValueError("Reply text cannot be empty")
    if conv.channel_account.platform in {"instagram", "simulator"}:
        final_text = plain_instagram_text(final_text)
        original_text = plain_instagram_text(draft.proposed_text.strip())
    else:
        original_text = draft.proposed_text.strip()
    was_edited = final_text != original_text

    # Persist outbound intent BEFORE calling Meta Send API so an immediate
    # `is_echo=True` webhook cannot race ahead of DB commit and pause AI.
    draft.final_sent_text = final_text
    draft.reviewed_by = operator_email
    draft.reviewed_at = utc_now()
    draft.owner_edit_reason = owner_edit_reason
    await db.commit()

    ext_id, err = await _dispatch_outbound_reply(
        tenant=tenant,
        channel=conv.channel_account,
        prospect=conv.prospect,
        text=final_text,
    )

    if err:
        draft.approval_status = "send_failed"
        draft.send_error = err
        await db.commit()
        return draft

    draft.approval_status = "edited_and_approved" if was_edited else "approved"
    draft.outbound_message_id = ext_id
    draft.send_error = None
    conv.status = "open"
    conv.human_takeover_until = None
    conv.last_message_preview = final_text[:280]

    db.add(
        Message(
            tenant_id=tenant.id,
            conversation_id=conv.id,
            external_message_id=ext_id,
            direction="outbound",
            sender_type="human_owner" if was_edited else "agent",
            text=final_text,
            is_processed=True,
        )
    )

    if promote_to_eval:
        trigger_msgs = list(
            (
                await db.scalars(
                    select(Message)
                    .where(
                        Message.conversation_id == conv.id,
                        Message.direction == "inbound",
                    )
                    .order_by(Message.created_at.desc())
                    .limit(1)
                )
            ).all()
        )
        prospect_msg = trigger_msgs[0].text if trigger_msgs else "(inbound message)"
        db.add(
            EvalCase(
                tenant_id=tenant.id,
                source_draft_id=draft.id,
                title=eval_title or f"Owner edit ({draft.intent})",
                category=draft.intent,
                prospect_message=prospect_msg or "",
                context_facts_json=dict(conv.prospect.facts_json or {}),
                expected_behaviors_json=[owner_edit_reason]
                if owner_edit_reason
                else [],
                forbidden_behaviors_json=[],
                reference_reply=final_text,
            )
        )

    await db.commit()

    record_owner_feedback_score(
        trace_id=draft.langfuse_trace_id,
        approval_status=draft.approval_status,
        owner_edit_reason=owner_edit_reason,
    )
    await emit_n8n_event(
        webhook_url=tenant.n8n_webhook_url,
        event_type="draft.approved",
        tenant_slug=tenant.slug,
        payload={
            "draft_id": str(draft.id),
            "conversation_id": str(conv.id),
            "was_edited": was_edited,
            "reviewed_by": operator_email,
            "intent": draft.intent,
        },
    )
    return draft


async def reject_draft(
    db: AsyncSession,
    *,
    tenant: SalesTenant,
    draft_id: uuid.UUID,
    operator_email: str,
    reason: Optional[str] = None,
    pause_ai_minutes: Optional[int] = None,
) -> DraftReply:
    """Reject a draft without sending anything to the prospect."""
    draft = await db.scalar(
        select(DraftReply).where(
            DraftReply.id == draft_id, DraftReply.tenant_id == tenant.id
        )
    )
    if draft is None:
        raise ValueError("Draft not found")

    draft.approval_status = "rejected"
    draft.reviewed_by = operator_email
    draft.reviewed_at = utc_now()
    draft.owner_edit_reason = reason

    conv = await db.scalar(
        select(Conversation).where(Conversation.id == draft.conversation_id)
    )
    if conv is not None:
        if pause_ai_minutes and pause_ai_minutes > 0:
            conv.status = "human_takeover"
            conv.human_takeover_until = utc_now() + timedelta(minutes=pause_ai_minutes)
        else:
            conv.status = "open"

    await db.commit()
    record_owner_feedback_score(
        trace_id=draft.langfuse_trace_id,
        approval_status="rejected",
        owner_edit_reason=reason,
    )
    return draft


async def resume_conversation_ai(
    db: AsyncSession,
    *,
    tenant: SalesTenant,
    conversation_id: uuid.UUID,
    reprocess_pending_inbound: bool = True,
) -> Conversation:
    """Clear an active human-takeover pause on a conversation and resume AI drafting."""
    conv = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.tenant_id == tenant.id
        )
    )
    if conv is None:
        raise ValueError("Conversation not found")

    conv.human_takeover_until = None
    conv.status = "open"
    await db.commit()

    if reprocess_pending_inbound:
        has_unprocessed = await db.scalar(
            select(Message.id)
            .where(
                Message.conversation_id == conv.id,
                Message.direction == "inbound",
                Message.is_processed.is_(False),
            )
            .limit(1)
        )
        if has_unprocessed is not None:
            await enqueue_debounced_turn(str(conv.id), debounce_seconds=0)

    await db.refresh(conv)
    return conv
