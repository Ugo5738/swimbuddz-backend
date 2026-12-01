"""Layer 4 — Continuous Learning Loop: Dynamic Few-Shot Memory Retrieval.

Retrieves the top relevant owner-approved/edited replies for a tenant from:
1. Golden `EvalCase` rows (highest priority — explicitly promoted by owner)
2. Past owner-edited & approved `DraftReply` rows (`final_sent_text`)

Injecting 2–3 real winning examples per turn makes the agent immediately adapt
to the owner's voice, phrasing, and objection handling without autonomous prompt
self-modification or model fine-tuning (`ADR-027` v2).
"""

from __future__ import annotations

import re
import uuid

from services.sales_agent_service.models import DraftReply, EvalCase, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) > 2}


async def retrieve_dynamic_few_shot_examples(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    inbound_text: str,
    candidate_intents: list[str],
    limit: int = 3,
) -> list[dict[str, str]]:
    """Return top `limit` owner-approved reply examples similar to `inbound_text`."""
    q_tokens = _tokens(inbound_text)
    intent_set = set(candidate_intents or [])
    scored: list[tuple[float, dict[str, str]]] = []
    seen_replies: set[str] = set()

    # 1. Promoted Golden Eval Cases with reference replies
    eval_cases = list(
        (
            await db.scalars(
                select(EvalCase)
                .where(
                    EvalCase.tenant_id == tenant_id,
                    EvalCase.is_active.is_(True),
                    EvalCase.reference_reply.is_not(None),
                )
                .order_by(EvalCase.created_at.desc())
                .limit(40)
            )
        ).all()
    )
    for ec in eval_cases:
        ref = (ec.reference_reply or "").strip()
        if not ref or ref in seen_replies:
            continue
        p_tokens = _tokens(ec.prospect_message)
        overlap = (
            len(q_tokens & p_tokens) / max(1, len(q_tokens | p_tokens))
            if q_tokens
            else 0.0
        )
        intent_boost = 0.35 if ec.category in intent_set else 0.0
        score = overlap + intent_boost + 0.10  # slight preference for golden cases
        if score >= 0.25:
            seen_replies.add(ref)
            scored.append(
                (
                    score,
                    {
                        "source": "golden_eval",
                        "intent": ec.category,
                        "prospect_message": ec.prospect_message[:300],
                        "approved_reply": ref[:500],
                        "owner_note": "; ".join(ec.expected_behaviors_json or [])[:180],
                    },
                )
            )

    # 2. Recent owner-edited/approved live drafts
    drafts = list(
        (
            await db.scalars(
                select(DraftReply)
                .where(
                    DraftReply.tenant_id == tenant_id,
                    DraftReply.approval_status.in_(("edited_and_approved", "approved")),
                    DraftReply.final_sent_text.is_not(None),
                )
                .order_by(DraftReply.reviewed_at.desc())
                .limit(30)
            )
        ).all()
    )
    for dr in drafts:
        reply = (dr.final_sent_text or "").strip()
        if not reply or reply in seen_replies:
            continue
        # Resolve triggering prospect message cleanly
        trigger_text = ""
        for raw_mid in dr.trigger_message_ids_json or []:
            try:
                mid_uuid = uuid.UUID(str(raw_mid))
            except ValueError:
                continue
            msg = await db.scalar(select(Message).where(Message.id == mid_uuid))
            if msg and (msg.transcript_text or msg.text):
                trigger_text = (msg.transcript_text or msg.text or "").strip()
                break
        if not trigger_text:
            continue
        p_tokens = _tokens(trigger_text)
        overlap = (
            len(q_tokens & p_tokens) / max(1, len(q_tokens | p_tokens))
            if q_tokens
            else 0.0
        )
        intent_boost = 0.30 if dr.intent in intent_set else 0.0
        edit_boost = 0.12 if dr.approval_status == "edited_and_approved" else 0.0
        score = overlap + intent_boost + edit_boost
        if score >= 0.28:
            seen_replies.add(reply)
            scored.append(
                (
                    score,
                    {
                        "source": dr.approval_status,
                        "intent": dr.intent,
                        "prospect_message": trigger_text[:300],
                        "approved_reply": reply[:500],
                        "owner_note": (dr.owner_edit_reason or "")[:180],
                    },
                )
            )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[: max(0, limit)]]
