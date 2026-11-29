"""Idempotent Tenant #1 (SwimBuddz) + starter `SKILL.md` & golden eval seeder."""

from __future__ import annotations

import json
from pathlib import Path

from libs.common.config import get_settings
from services.sales_agent_service.models import (
    ChannelAccount,
    EvalCase,
    SalesTenant,
    Skill,
    SkillVersion,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills" / "swimbuddz"
_EVALS_FILE = (
    Path(__file__).resolve().parents[1] / "evals" / "sample_swimbuddz_cases.jsonl"
)

_STARTER_SKILL_META = [
    {
        "slug": "brand_voice",
        "title": "Brand Voice & DM Style",
        "filename": "brand_voice.md",
        "always_include": True,
        "trigger_intents": [],
    },
    {
        "slug": "escalation_and_safety",
        "title": "Escalation, Payment Safety & Boundaries",
        "filename": "escalation_and_safety.md",
        "always_include": True,
        "trigger_intents": ["escalation_and_safety"],
    },
    {
        "slug": "qualification",
        "title": "Prospect Qualification",
        "filename": "qualification.md",
        "always_include": False,
        "trigger_intents": ["qualification", "general_inquiry"],
    },
    {
        "slug": "academy_sales",
        "title": "Academy Learn-to-Swim Sales",
        "filename": "academy_sales.md",
        "always_include": False,
        "trigger_intents": ["academy_sales", "qualification"],
    },
    {
        "slug": "club_sales",
        "title": "Club Sales & Readiness Gate",
        "filename": "club_sales.md",
        "always_include": False,
        "trigger_intents": ["club_sales"],
    },
    {
        "slug": "pricing_objection",
        "title": "Pricing & Commitment Objections",
        "filename": "pricing_objection.md",
        "always_include": False,
        "trigger_intents": ["pricing_objection"],
    },
]


async def ensure_default_swimbuddz_tenant(db: AsyncSession) -> SalesTenant:
    """Create or fetch Tenant #1 (`swimbuddz`) with default Copilot skills & evals."""
    settings = get_settings()
    tenant = await db.scalar(select(SalesTenant).where(SalesTenant.slug == "swimbuddz"))
    if tenant is None:
        alert_emails = list(
            getattr(settings, "SALES_AGENT_ALERT_EMAILS", None)
            or getattr(settings, "PAYMENT_NOTIFICATION_EMAILS", None)
            or ["contactugodaniels@gmail.com"]
        )
        tenant = SalesTenant(
            slug="swimbuddz",
            name="SwimBuddz",
            is_active=True,
            tool_adapter="swimbuddz_http",
            tool_base_url=(
                getattr(settings, "GATEWAY_URL", "") or "http://gateway-service:8000"
            ),
            public_web_url=(
                getattr(settings, "FRONTEND_URL", "") or "https://swimbuddz.com"
            ),
            autonomy_mode="copilot",
            auto_send_intents_json=["qualification", "general_inquiry"],
            auto_send_min_confidence=0.90,
            human_takeover_cooldown_minutes=120,
            model_name=getattr(settings, "SALES_AGENT_MODEL", "gpt-4o-mini"),
            debounce_seconds=int(getattr(settings, "SALES_AGENT_DEBOUNCE_SECONDS", 5)),
            alert_emails_json=alert_emails,
            email_alerts_enabled=True,
            telegram_enabled=bool(
                getattr(settings, "SALES_AGENT_TELEGRAM_ENABLED", False)
            ),
            telegram_chat_id=(getattr(settings, "TELEGRAM_CHAT_ID", "") or None),
            n8n_webhook_url=(
                getattr(settings, "SALES_AGENT_N8N_WEBHOOK_URL", "") or None
            ),
        )
        db.add(tenant)
        await db.flush()

    # Seed simulator channel so operators can test immediately before Meta App Review
    sim = await db.scalar(
        select(ChannelAccount).where(
            ChannelAccount.tenant_id == tenant.id,
            ChannelAccount.platform == "simulator",
        )
    )
    if sim is None:
        db.add(
            ChannelAccount(
                tenant_id=tenant.id,
                platform="simulator",
                external_account_id=f"sim_{tenant.slug}",
                handle="@swimbuddz_sim",
                display_name="SwimBuddz Copilot Simulator",
                is_active=True,
            )
        )

    # Optionally seed Instagram channel if SWIMBUDDZ_IG_ACCOUNT_ID env var is configured
    ig_account_id = (getattr(settings, "SWIMBUDDZ_IG_ACCOUNT_ID", "") or "").strip()
    if ig_account_id:
        ig_chan = await db.scalar(
            select(ChannelAccount).where(
                ChannelAccount.platform == "instagram",
                ChannelAccount.external_account_id == ig_account_id,
            )
        )
        if ig_chan is None:
            db.add(
                ChannelAccount(
                    tenant_id=tenant.id,
                    platform="instagram",
                    external_account_id=ig_account_id,
                    handle="@swimbuddz",
                    display_name="SwimBuddz Instagram",
                    access_token=(
                        getattr(settings, "SWIMBUDDZ_IG_ACCESS_TOKEN", "") or None
                    ),
                    is_active=True,
                )
            )

    # Seed starter modular SKILL.md library idempotently
    for meta in _STARTER_SKILL_META:
        existing_skill = await db.scalar(
            select(Skill).where(
                Skill.tenant_id == tenant.id,
                Skill.slug == meta["slug"],
            )
        )
        if existing_skill is not None:
            continue
        skill_path = _SKILLS_DIR / meta["filename"]
        body = (
            skill_path.read_text(encoding="utf-8")
            if skill_path.exists()
            else f"# {meta['title']}\n"
        )
        skill = Skill(
            tenant_id=tenant.id,
            slug=meta["slug"],
            title=meta["title"],
            always_include=meta["always_include"],
            trigger_intents_json=meta["trigger_intents"],
        )
        db.add(skill)
        await db.flush()
        ver = SkillVersion(
            tenant_id=tenant.id,
            skill_id=skill.id,
            version=1,
            status="active",
            markdown_body=body,
            change_summary="Initial SwimBuddz v1 seed skill",
            created_by="system:seed",
        )
        db.add(ver)
        await db.flush()
        skill.active_version_id = ver.id

    # Seed starter golden eval cases idempotently
    existing_eval = await db.scalar(
        select(EvalCase.id).where(EvalCase.tenant_id == tenant.id).limit(1)
    )
    if existing_eval is None and _EVALS_FILE.exists():
        for line in _EVALS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            db.add(
                EvalCase(
                    tenant_id=tenant.id,
                    title=item["title"],
                    category=item.get("category", "general"),
                    prospect_message=item["prospect_message"],
                    context_facts_json=item.get("context_facts") or {},
                    conversation_history_json=item.get("conversation_history") or [],
                    expected_behaviors_json=item.get("expected_behaviors") or [],
                    forbidden_behaviors_json=item.get("forbidden_behaviors") or [],
                    reference_reply=item.get("reference_reply"),
                )
            )

    await db.flush()
    return tenant
