"""Admin Copilot Inbox, Tenant Settings, Skills Versioning, Simulator & Evals API.

Proxied by gateway at `/api/v1/sales-agent/admin/*` -> `/admin/*`.
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from libs.auth.dependencies import require_admin
from libs.auth.models import AuthUser
from libs.common.config import get_settings
from libs.common.datetime_utils import utc_now
from services.sales_agent_service.app.db import get_sales_agent_db
from services.sales_agent_service.app.deps import require_sales_operator
from services.sales_agent_service.evals.runner import run_tenant_eval_suite
from services.sales_agent_service.models import (
    ChannelAccount,
    Conversation,
    DraftReply,
    EvalCase,
    EvalRun,
    KnowledgeDoc,
    McpToolServer,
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
    KnowledgeDocCreate,
    KnowledgeDocOut,
    KnowledgeDocUpdate,
    KnowledgeSearchHitOut,
    KnowledgeSearchRequest,
    KnowledgeUrlImportRequest,
    McpServerCreate,
    McpServerOut,
    MessageOut,
    NormalizedInboundEvent,
    ProspectOut,
    RejectDraftRequest,
    ResolvedToolOut,
    SimulateTurnRequest,
    SkillOut,
    SkillVersionCreate,
    SkillVersionOut,
    TenantCreate,
    TenantOut,
    TenantSettingsUpdate,
)
from services.sales_agent_service.services.harness import (
    approve_and_send_draft,
    ingest_normalized_event,
    reject_draft,
    resume_conversation_ai,
)
from services.sales_agent_service.services.knowledge_base import (
    create_knowledge_doc,
    delete_knowledge_doc,
    ingest_url_into_kb,
    search_knowledge_base,
    update_knowledge_doc,
)
from services.sales_agent_service.services.mcp_client import (
    mcp_discover_tools,
    validate_mcp_server_url,
)
from services.sales_agent_service.services.observability import is_langfuse_configured
from services.sales_agent_service.services.seed import (
    create_new_brand_tenant,
    ensure_default_swimbuddz_tenant,
    ensure_swimbuddz_starter_knowledge,
)
from services.sales_agent_service.services.tool_provider import (
    build_tool_registry_for_tenant,
)
from sqlalchemy import delete, select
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


# ── Multi-Tenant Switcher & Brand Onboarding ─────────────────────────────────


@router.get("/tenants", response_model=list[TenantOut])
async def list_tenants(
    _: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[TenantOut]:
    rows = list(
        (
            await db.scalars(
                select(SalesTenant)
                .where(SalesTenant.is_active.is_(True))
                .order_by(SalesTenant.created_at.asc())
            )
        ).all()
    )
    if not rows:
        t = await ensure_default_swimbuddz_tenant(db)
        await db.commit()
        rows = [t]
    return [_tenant_to_out(r) for r in rows]


@router.post("/tenants", response_model=TenantOut)
async def create_tenant(
    payload: TenantCreate,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> TenantOut:
    """Onboard a new company/brand onto the Sales Agent Harness with starter playbooks."""
    try:
        tenant = await create_new_brand_tenant(
            db,
            name=payload.name,
            slug=payload.slug,
            public_web_url=payload.public_web_url,
            brand_summary=payload.brand_summary,
            currency=payload.currency,
            timezone=payload.timezone,
            tool_adapter=payload.tool_adapter,
            alert_emails=payload.alert_emails_json or [current_user.email or ""],
            link_destinations=payload.link_destinations_json or None,
            policy_config=payload.policy_config_json or None,
            created_by=current_user.email or "admin",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(tenant)
    return _tenant_to_out(tenant)


# ── Tenant Settings & Autonomy Dial ──────────────────────────────────────────


@router.get("/tenant", response_model=TenantOut)
async def get_tenant_settings(
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> TenantOut:
    _, tenant = ctx
    if tenant.slug == "swimbuddz" and (
        not tenant.brand_summary
        or not tenant.policy_config_json
        or not tenant.link_destinations_json
    ):
        await ensure_default_swimbuddz_tenant(db)
        await db.commit()
        await db.refresh(tenant)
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


# ── Layer 1: Per-Tenant Knowledge Base (Markdown + URL RAG) ──────────────────


@router.get("/knowledge", response_model=list[KnowledgeDocOut])
async def list_knowledge_docs(
    category: Optional[str] = Query(default=None),
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[KnowledgeDocOut]:
    _, tenant = ctx
    if tenant.slug == "swimbuddz":
        await ensure_swimbuddz_starter_knowledge(db, tenant, compute_embeddings=False)
        await db.commit()
    stmt = select(KnowledgeDoc).where(KnowledgeDoc.tenant_id == tenant.id)
    if category and category.strip() and category != "all":
        stmt = stmt.where(KnowledgeDoc.category == category.strip().lower())
    stmt = stmt.order_by(KnowledgeDoc.updated_at.desc())
    rows = list((await db.scalars(stmt)).all())
    return [KnowledgeDocOut.model_validate(r) for r in rows]


@router.post("/knowledge", response_model=KnowledgeDocOut)
async def create_knowledge_doc_endpoint(
    payload: KnowledgeDocCreate,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> KnowledgeDocOut:
    operator, tenant = ctx
    doc = await create_knowledge_doc(
        db,
        tenant_id=tenant.id,
        title=payload.title,
        category=payload.category,
        content_markdown=payload.content_markdown,
        source_type="markdown",
        created_by=operator.email,
    )
    await db.commit()
    await db.refresh(doc)
    return KnowledgeDocOut.model_validate(doc)


@router.post("/knowledge/import-url", response_model=KnowledgeDocOut)
async def import_knowledge_url_endpoint(
    payload: KnowledgeUrlImportRequest,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> KnowledgeDocOut:
    operator, tenant = ctx
    try:
        doc = await ingest_url_into_kb(
            db,
            tenant_id=tenant.id,
            url=payload.url,
            title=payload.title,
            category=payload.category,
            created_by=operator.email,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(doc)
    return KnowledgeDocOut.model_validate(doc)


@router.patch("/knowledge/{doc_id}", response_model=KnowledgeDocOut)
async def update_knowledge_doc_endpoint(
    doc_id: uuid.UUID,
    payload: KnowledgeDocUpdate,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> KnowledgeDocOut:
    _, tenant = ctx
    try:
        doc = await update_knowledge_doc(
            db,
            tenant_id=tenant.id,
            doc_id=doc_id,
            title=payload.title,
            category=payload.category,
            content_markdown=payload.content_markdown,
            is_active=payload.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(doc)
    return KnowledgeDocOut.model_validate(doc)


@router.delete("/knowledge/{doc_id}")
async def delete_knowledge_doc_endpoint(
    doc_id: uuid.UUID,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> dict[str, bool]:
    _, tenant = ctx
    deleted = await delete_knowledge_doc(db, tenant_id=tenant.id, doc_id=doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Knowledge document not found.")
    await db.commit()
    return {"deleted": True}


@router.post("/knowledge/search", response_model=list[KnowledgeSearchHitOut])
async def search_knowledge_endpoint(
    payload: KnowledgeSearchRequest,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[KnowledgeSearchHitOut]:
    _, tenant = ctx
    hits = await search_knowledge_base(
        db,
        tenant_id=tenant.id,
        query=payload.query,
        category=payload.category,
        limit=payload.limit,
    )
    return [KnowledgeSearchHitOut(**h) for h in hits]


# ── Layer 2: Universal MCP Tool Servers & Active Toolbox Inspector ───────────


def _mcp_to_out(srv: McpToolServer) -> McpServerOut:
    return McpServerOut(
        id=srv.id,
        tenant_id=srv.tenant_id,
        name=srv.name,
        server_url=srv.server_url,
        auth_header_name=srv.auth_header_name,
        has_auth_token=bool(srv.auth_token),
        allowed_tools_json=list(srv.allowed_tools_json or []),
        cached_tools_json=list(srv.cached_tools_json or []),
        last_synced_at=srv.last_synced_at,
        last_error=srv.last_error,
        is_active=srv.is_active,
        created_at=srv.created_at,
        updated_at=srv.updated_at,
    )


@router.get("/tools", response_model=list[ResolvedToolOut])
async def list_resolved_tools(
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[ResolvedToolOut]:
    """Inspect all tools currently active for this tenant (Built-in + Adapter + MCP)."""
    _, tenant = ctx
    registry = await build_tool_registry_for_tenant(db, tenant)
    await db.commit()
    return [ResolvedToolOut(**item) for item in registry.list_tool_descriptors()]


@router.get("/mcp-servers", response_model=list[McpServerOut])
async def list_mcp_servers(
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> list[McpServerOut]:
    _, tenant = ctx
    rows = list(
        (
            await db.scalars(
                select(McpToolServer)
                .where(McpToolServer.tenant_id == tenant.id)
                .order_by(McpToolServer.created_at.asc())
            )
        ).all()
    )
    return [_mcp_to_out(r) for r in rows]


@router.post("/mcp-servers", response_model=McpServerOut)
async def upsert_mcp_server(
    payload: McpServerCreate,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> McpServerOut:
    """Register (or update) a Streamable-HTTP MCP server and discover its tools."""
    _, tenant = ctx
    try:
        clean_url = validate_mcp_server_url(payload.server_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing = await db.scalar(
        select(McpToolServer).where(
            McpToolServer.tenant_id == tenant.id,
            McpToolServer.name == payload.name.strip(),
        )
    )
    if existing is None:
        srv = McpToolServer(
            tenant_id=tenant.id,
            name=payload.name.strip(),
            server_url=clean_url,
            auth_header_name=(payload.auth_header_name or "Authorization").strip(),
            auth_token=payload.auth_token,
            allowed_tools_json=list(payload.allowed_tools_json or []),
            is_active=payload.is_active,
        )
        db.add(srv)
    else:
        srv = existing
        srv.server_url = clean_url
        srv.auth_header_name = (payload.auth_header_name or "Authorization").strip()
        if payload.auth_token:
            srv.auth_token = payload.auth_token
        srv.allowed_tools_json = list(payload.allowed_tools_json or [])
        srv.is_active = payload.is_active

    try:
        discovered = await mcp_discover_tools(
            server_url=srv.server_url,
            auth_header_name=srv.auth_header_name,
            auth_token=srv.auth_token,
            allowed_tools=list(srv.allowed_tools_json or []),
        )
        srv.cached_tools_json = discovered
        srv.last_synced_at = utc_now()
        srv.last_error = None
    except Exception as exc:
        srv.last_error = str(exc)[:500]

    await db.commit()
    await db.refresh(srv)
    return _mcp_to_out(srv)


@router.post("/mcp-servers/{server_id}/sync", response_model=McpServerOut)
async def sync_mcp_server_tools(
    server_id: uuid.UUID,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> McpServerOut:
    """Re-run MCP `tools/list` discovery against a connected server."""
    _, tenant = ctx
    srv = await db.scalar(
        select(McpToolServer).where(
            McpToolServer.id == server_id, McpToolServer.tenant_id == tenant.id
        )
    )
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found.")
    try:
        discovered = await mcp_discover_tools(
            server_url=srv.server_url,
            auth_header_name=srv.auth_header_name,
            auth_token=srv.auth_token,
            allowed_tools=list(srv.allowed_tools_json or []),
        )
        srv.cached_tools_json = discovered
        srv.last_synced_at = utc_now()
        srv.last_error = None
    except Exception as exc:
        srv.last_error = str(exc)[:500]
    await db.commit()
    await db.refresh(srv)
    return _mcp_to_out(srv)


@router.delete("/mcp-servers/{server_id}")
async def delete_mcp_server(
    server_id: uuid.UUID,
    ctx: tuple[SalesOperator, SalesTenant] = Depends(require_sales_operator),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> dict[str, bool]:
    _, tenant = ctx
    srv = await db.scalar(
        select(McpToolServer).where(
            McpToolServer.id == server_id, McpToolServer.tenant_id == tenant.id
        )
    )
    if srv is None:
        raise HTTPException(status_code=404, detail="MCP server not found.")
    await db.execute(delete(McpToolServer).where(McpToolServer.id == srv.id))
    await db.commit()
    return {"deleted": True}
