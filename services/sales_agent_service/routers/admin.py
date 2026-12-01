"""Admin Copilot Inbox, Tenant Settings, Skills Versioning, Simulator & Evals API.

Proxied by gateway at `/api/v1/sales-agent/admin/*` -> `/admin/*`.
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from libs.common.config import get_settings
from services.sales_agent_service.app.db import get_sales_agent_db
from services.sales_agent_service.app.deps import require_sales_operator
from services.sales_agent_service.evals.runner import run_tenant_eval_suite
from services.sales_agent_service.models import (
    ChannelAccount,
    Conversation,
    DraftReply,
    EvalCase,
    EvalRun,
    Message,
    SalesOperator,
    SalesTenant,
    Skill,
    SkillVersion,
)
from services.sales_agent_service.schemas import (
    ApproveDraftRequest,
    ChannelAccountCreate,
    ChannelAccountOut,
    ConversationDetailOut,
    DraftOut,
    EvalCaseCreate,
    EvalCaseOut,
    EvalRunOut,
    MessageOut,
    NormalizedInboundEvent,
    ProspectOut,
    RejectDraftRequest,
    SimulateTurnRequest,
    SkillOut,
    SkillVersionCreate,
    SkillVersionOut,
    TenantOut,
    TenantSettingsUpdate,
)
from services.sales_agent_service.services.harness import (
    approve_and_send_draft,
    ingest_normalized_event,
    reject_draft,
    resume_conversation_ai,
)
from services.sales_agent_service.services.observability import is_langfuse_configured
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/admin", tags=["sales-agent-admin"])


def _tenant_to_out(tenant: SalesTenant) -> TenantOut:
    settings = get_settings()
    base = TenantOut.model_validate(tenant)
    base.langfuse_configured = is_langfuse_configured()
    base.meta_configured = bool(
        (getattr(settings, "META_APP_SECRET", "") or "").strip()
        and (getattr(settings, "META_WEBHOOK_VERIFY_TOKEN", "") or "").strip()
    )
    base.brevo_configured = bool(
        (getattr(settings, "BREVO_API_KEY", "") or "").strip()
        or (getattr(settings, "BREVO_KEY", "") or "").strip()
    )
    base.telegram_token_configured = bool(
        (getattr(settings, "TELEGRAM_BOT_TOKEN", "") or "").strip()
    )
    return base


async def _enrich_draft(db: AsyncSession, draft: DraftReply) -> DraftOut:
    out = DraftOut.model_validate(draft)
    conv = await db.scalar(
        select(Conversation).where(Conversation.id == draft.conversation_id)
    )
    if conv is not None:
        inbound_preview: Optional[str] = None
        trigger_ids: list[uuid.UUID] = []
        for raw_id in draft.trigger_message_ids_json or []:
            try:
                trigger_ids.append(uuid.UUID(str(raw_id)))
            except ValueError:
                continue
        if trigger_ids:
            trigger_msg = await db.scalar(
                select(Message)
                .where(Message.id.in_(trigger_ids))
                .order_by(Message.created_at.desc())
                .limit(1)
            )
            if trigger_msg is not None:
                inbound_preview = (
                    trigger_msg.transcript_text
                    or trigger_msg.text
                    or (
                        f"[{trigger_msg.media_type}]"
                        if trigger_msg.media_type
                        else None
                    )
                )
        if not inbound_preview:
            latest_inbound = await db.scalar(
                select(Message)
                .where(
                    Message.conversation_id == conv.id,
                    Message.direction == "inbound",
                )
                .order_by(Message.created_at.desc())
                .limit(1)
            )
            if latest_inbound is not None:
                inbound_preview = (
                    latest_inbound.transcript_text
                    or latest_inbound.text
                    or (
                        f"[{latest_inbound.media_type}]"
                        if latest_inbound.media_type
                        else None
                    )
                )

        out.last_inbound_preview = (
            inbound_preview[:280] if inbound_preview else conv.last_message_preview
        )
        out.window_expires_at = conv.window_expires_at
        out.human_takeover_until = conv.human_takeover_until
        if conv.prospect:
            out.prospect_external_user_id = conv.prospect.external_user_id
            out.prospect_handle = conv.prospect.handle
            out.prospect_name = conv.prospect.display_name
            out.prospect_stage = conv.prospect.stage
            out.prospect_facts = dict(conv.prospect.facts_json or {})
        if conv.channel_account:
            out.channel_platform = conv.channel_account.platform
    return out


# ── Tenant Settings & Autonomy Dial ──────────────────────────────────────────


@router.get("/tenant", response_model=TenantOut)
async def get_tenant_settings(
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
) -> TenantOut:
    _, tenant = ctx
    return _tenant_to_out(tenant)


@router.patch("/tenant", response_model=TenantOut)
async def update_tenant_settings(
    payload: TenantSettingsUpdate,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> TenantOut:
    _, tenant = ctx
    updates = payload.model_dump(exclude_unset=True)
    for field, val in updates.items():
        setattr(tenant, field, val)
    await db.commit()
    await db.refresh(tenant)
    return _tenant_to_out(tenant)


# ── Connected Channels (Instagram / WhatsApp / Simulator) ────────────────────


@router.get("/channels", response_model=list[ChannelAccountOut])
async def list_channels(
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[ChannelAccountOut]:
    _, tenant = ctx
    rows = list(
        (
            await db.scalars(
                select(ChannelAccount)
                .where(ChannelAccount.tenant_id == tenant.id)
                .order_by(ChannelAccount.created_at.asc())
            )
        ).all()
    )
    return [
        ChannelAccountOut(
            id=r.id,
            tenant_id=r.tenant_id,
            platform=r.platform,
            external_account_id=r.external_account_id,
            handle=r.handle,
            display_name=r.display_name,
            has_access_token=bool(r.access_token),
            api_host=r.api_host,
            is_active=r.is_active,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/channels", response_model=ChannelAccountOut)
async def upsert_channel(
    payload: ChannelAccountCreate,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> ChannelAccountOut:
    _, tenant = ctx
    existing = await db.scalar(
        select(ChannelAccount).where(
            ChannelAccount.platform == payload.platform,
            ChannelAccount.external_account_id == payload.external_account_id,
        )
    )
    if existing is not None and existing.tenant_id != tenant.id:
        raise HTTPException(
            status_code=409, detail="Channel account already belongs to another tenant."
        )
    if existing is None:
        existing = ChannelAccount(
            tenant_id=tenant.id,
            platform=payload.platform,
            external_account_id=payload.external_account_id,
            handle=payload.handle,
            display_name=payload.display_name,
            access_token=payload.access_token,
            api_host=payload.api_host,
            is_active=payload.is_active,
        )
        db.add(existing)
    else:
        existing.handle = payload.handle or existing.handle
        existing.display_name = payload.display_name or existing.display_name
        if payload.access_token:
            existing.access_token = payload.access_token
        existing.api_host = payload.api_host
        existing.is_active = payload.is_active

    await db.commit()
    await db.refresh(existing)
    return ChannelAccountOut(
        id=existing.id,
        tenant_id=existing.tenant_id,
        platform=existing.platform,
        external_account_id=existing.external_account_id,
        handle=existing.handle,
        display_name=existing.display_name,
        has_access_token=bool(existing.access_token),
        api_host=existing.api_host,
        is_active=existing.is_active,
        created_at=existing.created_at,
    )


# ── Copilot Inbox: Draft Queue, Thread Detail, Approve/Edit/Reject ───────────


@router.get("/drafts", response_model=list[DraftOut])
async def list_drafts(
    approval_status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[DraftOut]:
    _, tenant = ctx
    stmt = select(DraftReply).where(DraftReply.tenant_id == tenant.id)
    if approval_status and approval_status != "all":
        stmt = stmt.where(DraftReply.approval_status == approval_status)
    stmt = stmt.order_by(DraftReply.created_at.desc()).limit(limit)
    drafts = list((await db.scalars(stmt)).all())
    return [await _enrich_draft(db, d) for d in drafts]


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailOut)
async def get_conversation_detail(
    conversation_id: uuid.UUID,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> ConversationDetailOut:
    _, tenant = ctx
    conv = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.tenant_id == tenant.id
        )
    )
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    msgs = list(
        (
            await db.scalars(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.asc())
            )
        ).all()
    )
    drafts = list(
        (
            await db.scalars(
                select(DraftReply)
                .where(DraftReply.conversation_id == conv.id)
                .order_by(DraftReply.created_at.desc())
            )
        ).all()
    )
    return ConversationDetailOut(
        id=conv.id,
        status=conv.status,
        external_thread_id=conv.external_thread_id,
        last_inbound_at=conv.last_inbound_at,
        window_expires_at=conv.window_expires_at,
        human_takeover_until=conv.human_takeover_until,
        prospect=ProspectOut.model_validate(conv.prospect),
        messages=[MessageOut.model_validate(m) for m in msgs],
        drafts=[await _enrich_draft(db, d) for d in drafts],
    )


@router.post(
    "/conversations/{conversation_id}/resume", response_model=ConversationDetailOut
)
async def resume_conversation_ai_endpoint(
    conversation_id: uuid.UUID,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> ConversationDetailOut:
    _, tenant = ctx
    try:
        await resume_conversation_ai(db, tenant=tenant, conversation_id=conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return await get_conversation_detail(
        conversation_id=conversation_id, ctx=ctx, db=db
    )


@router.post("/drafts/{draft_id}/approve", response_model=DraftOut)
async def approve_draft_endpoint(
    draft_id: uuid.UUID,
    payload: ApproveDraftRequest,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> DraftOut:
    operator, tenant = ctx
    try:
        draft = await approve_and_send_draft(
            db,
            tenant=tenant,
            draft_id=draft_id,
            operator_email=operator.email,
            edited_text=payload.edited_text,
            owner_edit_reason=payload.owner_edit_reason,
            promote_to_eval=payload.promote_to_eval,
            eval_title=payload.eval_title,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _enrich_draft(db, draft)


@router.post("/drafts/{draft_id}/reject", response_model=DraftOut)
async def reject_draft_endpoint(
    draft_id: uuid.UUID,
    payload: RejectDraftRequest,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> DraftOut:
    operator, tenant = ctx
    try:
        draft = await reject_draft(
            db,
            tenant=tenant,
            draft_id=draft_id,
            operator_email=operator.email,
            reason=payload.reason,
            pause_ai_minutes=payload.pause_ai_minutes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await _enrich_draft(db, draft)


# ── Live Copilot Simulator (Test End-to-End Before Meta App Review!) ─────────


@router.post("/simulate", response_model=DraftOut)
async def simulate_inbound_turn(
    payload: SimulateTurnRequest,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> DraftOut:
    _, tenant = ctx
    sim_channel = await db.scalar(
        select(ChannelAccount).where(
            ChannelAccount.tenant_id == tenant.id,
            ChannelAccount.platform == "simulator",
        )
    )
    if sim_channel is None:
        sim_channel = ChannelAccount(
            tenant_id=tenant.id,
            platform="simulator",
            external_account_id=f"sim_{tenant.slug}",
            handle=f"@{tenant.slug}_sim",
            display_name=f"{tenant.name} Simulator",
            is_active=True,
        )
        db.add(sim_channel)
        await db.commit()
        await db.refresh(sim_channel)

    ext_user_id = f"sim_user_{payload.prospect_handle.lstrip('@').lower()}"
    thread_id = (
        payload.external_thread_id or f"{sim_channel.external_account_id}:{ext_user_id}"
    )
    event = NormalizedInboundEvent(
        platform="simulator",
        external_account_id=sim_channel.external_account_id,
        external_user_id=ext_user_id,
        external_thread_id=thread_id,
        external_message_id=f"sim_msg_{uuid.uuid4().hex[:16]}",
        sender_handle=payload.prospect_handle,
        sender_name=payload.prospect_name,
        text=payload.message_text,
        media_type=payload.media_type,
        is_echo=False,
    )
    outcome = await ingest_normalized_event(
        db, event, process_immediately_if_no_worker=True
    )
    draft_id_str = outcome.get("draft_id")
    if not draft_id_str:
        raise HTTPException(
            status_code=409,
            detail=f"Turn did not produce a draft (status={outcome.get('status')}).",
        )
    draft = await db.scalar(
        select(DraftReply).where(DraftReply.id == uuid.UUID(draft_id_str))
    )
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found.")
    return await _enrich_draft(db, draft)


# ── Modular Versioned Skills (`SKILL.md`) ────────────────────────────────────


@router.get("/skills", response_model=list[SkillOut])
async def list_skills(
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[SkillOut]:
    _, tenant = ctx
    skills = list(
        (
            await db.scalars(
                select(Skill)
                .where(Skill.tenant_id == tenant.id)
                .order_by(Skill.always_include.desc(), Skill.slug.asc())
            )
        ).all()
    )
    result: list[SkillOut] = []
    for skill in skills:
        versions = list(
            (
                await db.scalars(
                    select(SkillVersion)
                    .where(SkillVersion.skill_id == skill.id)
                    .order_by(SkillVersion.version.desc())
                )
            ).all()
        )
        ver_outs = [SkillVersionOut.model_validate(v) for v in versions]
        active = next((v for v in ver_outs if v.id == skill.active_version_id), None)
        result.append(
            SkillOut(
                id=skill.id,
                slug=skill.slug,
                title=skill.title,
                description=skill.description,
                always_include=skill.always_include,
                trigger_intents_json=list(skill.trigger_intents_json or []),
                active_version_id=skill.active_version_id,
                active_version=active,
                versions=ver_outs,
            )
        )
    return result


@router.post("/skills/{skill_id}/versions", response_model=SkillVersionOut)
async def create_skill_version(
    skill_id: uuid.UUID,
    payload: SkillVersionCreate,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> SkillVersionOut:
    operator, tenant = ctx
    skill = await db.scalar(
        select(Skill).where(Skill.id == skill_id, Skill.tenant_id == tenant.id)
    )
    if skill is None:
        raise HTTPException(status_code=404, detail="Skill not found.")

    latest = await db.scalar(
        select(SkillVersion)
        .where(SkillVersion.skill_id == skill.id)
        .order_by(SkillVersion.version.desc())
        .limit(1)
    )
    next_version = (latest.version + 1) if latest else 1
    new_ver = SkillVersion(
        tenant_id=tenant.id,
        skill_id=skill.id,
        version=next_version,
        status="active" if payload.activate_immediately else "draft",
        markdown_body=payload.markdown_body,
        change_summary=payload.change_summary,
        created_by=operator.email,
    )
    db.add(new_ver)
    await db.flush()

    if payload.activate_immediately:
        if skill.active_version_id:
            prev = await db.scalar(
                select(SkillVersion).where(SkillVersion.id == skill.active_version_id)
            )
            if prev:
                prev.status = "archived"
        skill.active_version_id = new_ver.id

    await db.commit()
    await db.refresh(new_ver)
    return SkillVersionOut.model_validate(new_ver)


@router.post(
    "/skills/{skill_id}/versions/{version_id}/activate", response_model=SkillVersionOut
)
async def activate_skill_version(
    skill_id: uuid.UUID,
    version_id: uuid.UUID,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> SkillVersionOut:
    """Explicitly promote or roll back a tested `SKILL.md` version."""
    _, tenant = ctx
    skill = await db.scalar(
        select(Skill).where(Skill.id == skill_id, Skill.tenant_id == tenant.id)
    )
    if skill is None:
        raise HTTPException(status_code=404, detail="Skill not found.")
    target = await db.scalar(
        select(SkillVersion).where(
            SkillVersion.id == version_id, SkillVersion.skill_id == skill.id
        )
    )
    if target is None:
        raise HTTPException(status_code=404, detail="Skill version not found.")

    if skill.active_version_id and skill.active_version_id != target.id:
        prev = await db.scalar(
            select(SkillVersion).where(SkillVersion.id == skill.active_version_id)
        )
        if prev:
            prev.status = "archived"
    target.status = "active"
    skill.active_version_id = target.id
    await db.commit()
    await db.refresh(target)
    return SkillVersionOut.model_validate(target)


# ── Offline Evaluation Bench ─────────────────────────────────────────────────


@router.get("/evals/cases", response_model=list[EvalCaseOut])
async def list_eval_cases(
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[EvalCaseOut]:
    _, tenant = ctx
    rows = list(
        (
            await db.scalars(
                select(EvalCase)
                .where(EvalCase.tenant_id == tenant.id, EvalCase.is_active.is_(True))
                .order_by(EvalCase.created_at.desc())
            )
        ).all()
    )
    return [EvalCaseOut.model_validate(r) for r in rows]


@router.post("/evals/cases", response_model=EvalCaseOut)
async def create_eval_case(
    payload: EvalCaseCreate,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> EvalCaseOut:
    _, tenant = ctx
    case = EvalCase(
        tenant_id=tenant.id,
        title=payload.title,
        category=payload.category,
        prospect_message=payload.prospect_message,
        context_facts_json=payload.context_facts_json,
        conversation_history_json=payload.conversation_history_json,
        expected_behaviors_json=payload.expected_behaviors_json,
        forbidden_behaviors_json=payload.forbidden_behaviors_json,
        reference_reply=payload.reference_reply,
    )
    db.add(case)
    await db.commit()
    await db.refresh(case)
    return EvalCaseOut.model_validate(case)


@router.get("/evals/runs", response_model=list[EvalRunOut])
async def list_eval_runs(
    limit: int = Query(default=20, ge=1, le=50),
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[EvalRunOut]:
    _, tenant = ctx
    rows = list(
        (
            await db.scalars(
                select(EvalRun)
                .where(EvalRun.tenant_id == tenant.id)
                .order_by(EvalRun.created_at.desc())
                .limit(limit)
            )
        ).all()
    )
    return [EvalRunOut.model_validate(r) for r in rows]


@router.post("/evals/run", response_model=EvalRunOut)
async def trigger_eval_run(
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> EvalRunOut:
    operator, tenant = ctx
    run = await run_tenant_eval_suite(db, tenant=tenant, created_by=operator.email)
    return EvalRunOut.model_validate(run)
