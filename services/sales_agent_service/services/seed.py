"""Idempotent Tenant #1 (SwimBuddz) + Starter Knowledge Base + Brand #2+ Onboarding Seeder."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from libs.common.config import get_settings
from services.sales_agent_service.models import (
    ChannelAccount,
    EvalCase,
    KnowledgeDoc,
    SalesTenant,
    Skill,
    SkillVersion,
)
from services.sales_agent_service.services.knowledge_base import create_knowledge_doc
from services.sales_agent_service.services.tool_provider import (
    DEFAULT_SWIMBUDDZ_DESTINATIONS,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills" / "swimbuddz"
_EVALS_FILE = (
    Path(__file__).resolve().parents[1] / "evals" / "sample_swimbuddz_cases.jsonl"
)

_SWIMBUDDZ_BRAND_SUMMARY = (
    "SwimBuddz is an adult-first swimming community, structured Learn-to-Swim Academy, "
    "weekly coached Swim Club, and swimwear store operating across Lagos, Nigeria "
    "(Victoria Island, Yaba, Festac, and Ago)."
)

_SWIMBUDDZ_POLICY_CONFIG: dict[str, Any] = {
    "block_payment_confirmations": True,
    "block_ad_hoc_discounts": True,
    "enforce_live_price_grounding": True,
    "enforce_club_readiness_gate": True,
    "block_invented_swim_programs": True,
    "custom_forbidden_patterns": [],
}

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

_SWIMBUDDZ_STARTER_KB_DOCS = [
    {
        "title": "SwimBuddz Programmes & Community Overview",
        "category": "programs",
        "content_markdown": """# SwimBuddz Programmes Overview

SwimBuddz has three distinct offerings so every adult swimmer has the right path:

## 1. SwimBuddz Annual Community Membership
- Annual community access to community swim meetups, social events, member directory, and store perks.
- Community Membership is independent of Club and Academy (holding Community Membership does not automatically unlock Club without readiness clearance, and Academy cohorts may bundle, require, or make it optional per cohort policy).

## 2. SwimBuddz Academy (Learn-to-Swim for Adults)
- Designed specifically for adults learning from scratch, overcoming water anxiety, or building reliable freestyle mechanics up to 50 meters.
- Small-group seasonal cohorts (typically 4–6 learners per coach) — never 1-on-1 private coaching at group cohort tuition.
- Progressive curriculum: Water confidence & safety foundations, breathing control, body balance/streamline, 6-kick breathing drills, and distance milestones.
- Always call `list_academy_programs` for published curriculum details and `get_live_academy_cohorts` for currently open cohort intake dates, pools, and exact cohort tuition.

## 3. SwimBuddz Club (Weekly Coached Swims)
- Structured weekly coached swimming sessions organized in pods across Lagos (Victoria Island, Yaba, Festac, Ago).
- Mandatory Safety & Readiness Gate: Before Club checkout unlocks, swimmers complete a short Readiness Assessment proving they can swim 25m continuously and tread water for 30 seconds (via short video upload or short in-pool assessment).
- Call `get_club_overview` for live Club locations, plans, and fees.

## 4. SwimBuddz Store
- Official swimwear, beginner starter kits (swimsuit, swim cap, goggles, goggle case, kickboard), goggles, caps, and training gear.
- Call `search_store_products` for live products and exact prices.
""",
    },
    {
        "title": "Lagos Pool Locations & What to Bring",
        "category": "locations",
        "content_markdown": """# Lagos Partner Pools & Preparation

## Partner Pool Locations
SwimBuddz runs sessions across vetted partner pools in Lagos, including Victoria Island (Oduduwa House Pool), Yaba (Rowe Park Pool), and Festac (Siloam Pool). Always call `list_pools` to confirm the exact street address, depth, and facilities (changing rooms, showers, lockers, parking, lifeguard) for the prospect's area.

## What to Bring to Your First Swim Class
- Proper swimwear (swimsuit / jammers — no cotton T-shirts or heavy shorts in partner pools).
- Swimming goggles and a swim cap (required at partner pools for hygiene and visibility).
- A towel, flip-flops/slides, and drinking water.
- New beginners can also pick up the complete **Academy Beginner Starter Kit** directly from the SwimBuddz Store (`search_store_products`).
""",
    },
    {
        "title": "Adult Beginner FAQs, Fear of Water & Attendance Policy",
        "category": "faq",
        "content_markdown": """# Adult Beginner FAQs

## I have zero swimming experience or fear of water — can I join?
Yes! SwimBuddz Academy is built specifically for adult beginners, including people overcoming past negative water experiences. You start in shallow, supportive water learning calm breathing, floating, and standing up safely before any swimming distance.

## Why isn't there a 1-month crash course?
Adults learn swimming safely through steady neuromuscular progression (breathing rhythm, balance, streamline, then propulsion). Our structured seasonal cohorts give learners the repetition needed to become genuinely water-safe rather than rushing.

## What if I miss a class (Attendance & Excused Absence Policy)?
- Regular Academy sessions default enrolled learners to Present unless an exception is logged.
- Excused absences submitted at least 24 hours in advance do not consume class entitlement; unexcused absences count as used classes.

## Can I get 1-on-1 coaching?
Standard Academy cohorts are small-group cohorts (4–6 learners per coach). Private/custom arrangements are never promised at group tuition in DM — escalate to the team if a prospect specifically requests private coaching.
""",
    },
    {
        "title": "Payments, Bank Transfers & Commercial Terms Policy",
        "category": "policies",
        "content_markdown": """# Payments, Receipts & Registration

## How Registration Works
Prospects register and check out directly on swimbuddz.com using tracked links (`generate_tracked_link`). We never collect payment card details or confirm bank transfers inside Instagram DMs.

## Bank Transfer Receipts
If a prospect sends a bank transfer screenshot or says they have paid:
- Thank them warmly and let them know our admin team verifies every transfer directly against bank credit before confirming enrollment.
- Escalate immediately to the human team (`request_human_escalation`). Never say "payment is confirmed" or "your spot is booked" in DM.

## Discounts & Installments
- Never invent promo codes or offer ad-hoc discounts in DM.
- If a prospect asks about splitting payment or custom commercial terms, acknowledge warmly and escalate to the team to review any official cohort installment options.
""",
    },
]


def _generic_brand_skills(brand_name: str, public_web_url: str) -> list[dict[str, Any]]:
    """Reusable brand-agnostic starter playbooks for onboarding Brand #2+."""
    return [
        {
            "slug": "brand_voice",
            "title": "Brand Voice & DM Style",
            "always_include": True,
            "trigger_intents": [],
            "body": (
                f"# Brand Voice — {brand_name}\n\n"
                "- Be warm, clear, concise, and helpful — never robotic or pushy.\n"
                "- Write for mobile Instagram/WhatsApp reading: 2–4 short sentences or crisp bullets, plain text (no Markdown asterisks).\n"
                "- Always search the Knowledge Base (`search_knowledge_base`) and connected live MCP tools before quoting prices, availability, or policies.\n"
                "- End with one clear, low-friction next question or tracked link."
            ),
        },
        {
            "slug": "escalation_and_safety",
            "title": "Escalation, Payment Safety & Boundaries",
            "always_include": True,
            "trigger_intents": ["escalation_and_safety"],
            "body": (
                f"# Escalation & Safety — {brand_name}\n\n"
                "- Never confirm bank transfers, screenshots, or payment receipts in DM — thank the customer and call `request_human_escalation`.\n"
                "- Never invent unauthorized discounts, promo codes, or guarantees.\n"
                "- Escalate refund disputes, complaints, urgent issues, or bulk/B2B inquiries immediately."
            ),
        },
        {
            "slug": "qualification",
            "title": "Lead Qualification & Discovery",
            "always_include": False,
            "trigger_intents": ["qualification", "general_inquiry"],
            "body": (
                f"# Qualification — {brand_name}\n\n"
                "- Quickly understand what the prospect is looking for, their timeline/location, and any key constraints.\n"
                "- Save discovered context with `update_lead_facts` so follow-up messages never re-ask the same questions.\n"
                f"- Direct ready prospects to `{public_web_url}` via `generate_tracked_link`."
            ),
        },
        {
            "slug": "pricing_objection",
            "title": "Pricing & Value Objections",
            "always_include": False,
            "trigger_intents": ["pricing_objection"],
            "body": (
                f"# Pricing & Value Objections — {brand_name}\n\n"
                "- Empathize first, never argue or offer an unapproved discount.\n"
                "- Reinforce the concrete value, quality, or included benefits from the Knowledge Base.\n"
                "- Ask a gentle clarifying question (budget vs timing) or escalate to the team if they need custom options."
            ),
        },
    ]


async def ensure_swimbuddz_starter_knowledge(
    db: AsyncSession, tenant: SalesTenant, *, compute_embeddings: bool = False
) -> None:
    """Idempotently seed SwimBuddz's starter Knowledge Base if none exists yet."""
    existing = await db.scalar(
        select(KnowledgeDoc.id).where(KnowledgeDoc.tenant_id == tenant.id).limit(1)
    )
    if existing is not None:
        return
    for item in _SWIMBUDDZ_STARTER_KB_DOCS:
        await create_knowledge_doc(
            db,
            tenant_id=tenant.id,
            title=item["title"],
            category=item["category"],
            content_markdown=item["content_markdown"],
            source_type="markdown",
            created_by="system:seed",
            compute_embeddings=compute_embeddings,
        )


async def ensure_default_swimbuddz_tenant(db: AsyncSession) -> SalesTenant:
    """Create or fetch Tenant #1 (`swimbuddz`) with default Copilot skills, KB & evals."""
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
            currency="NGN",
            timezone="Africa/Lagos",
            brand_summary=_SWIMBUDDZ_BRAND_SUMMARY,
            link_destinations_json=dict(DEFAULT_SWIMBUDDZ_DESTINATIONS),
            policy_config_json=dict(_SWIMBUDDZ_POLICY_CONFIG),
            tool_adapter="swimbuddz_http",
            tool_base_url="",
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
    else:
        # Backfill v2 tenant metadata idempotently on existing production row
        if not tenant.brand_summary:
            tenant.brand_summary = _SWIMBUDDZ_BRAND_SUMMARY
        if not tenant.link_destinations_json:
            tenant.link_destinations_json = dict(DEFAULT_SWIMBUDDZ_DESTINATIONS)
        if not tenant.policy_config_json:
            tenant.policy_config_json = dict(_SWIMBUDDZ_POLICY_CONFIG)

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

    # Seed starter SwimBuddz Knowledge Base docs idempotently
    await ensure_swimbuddz_starter_knowledge(db, tenant, compute_embeddings=False)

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


async def create_new_brand_tenant(
    db: AsyncSession,
    *,
    name: str,
    slug: str,
    public_web_url: str,
    brand_summary: Optional[str] = None,
    currency: str = "NGN",
    timezone: str = "Africa/Lagos",
    tool_adapter: str = "mcp_only",
    alert_emails: Optional[list[str]] = None,
    link_destinations: Optional[dict[str, str]] = None,
    policy_config: Optional[dict[str, Any]] = None,
    created_by: str = "admin",
) -> SalesTenant:
    """Onboard Brand #2+ onto the Sales Agent Harness with zero code changes."""
    clean_slug = re.sub(r"[^a-z0-9-]+", "-", (slug or name).strip().lower()).strip("-")
    if not clean_slug:
        raise ValueError("Tenant slug cannot be empty.")
    existing = await db.scalar(
        select(SalesTenant).where(SalesTenant.slug == clean_slug)
    )
    if existing is not None:
        raise ValueError(f"Tenant slug '{clean_slug}' already exists.")

    settings = get_settings()
    default_policy = {
        "block_payment_confirmations": True,
        "block_ad_hoc_discounts": True,
        "enforce_live_price_grounding": True,
        "enforce_club_readiness_gate": False,
        "block_invented_swim_programs": False,
        "custom_forbidden_patterns": [],
    }
    if policy_config:
        default_policy.update(policy_config)

    tenant = SalesTenant(
        slug=clean_slug,
        name=name.strip()[:160],
        is_active=True,
        currency=(currency or "NGN").strip().upper()[:16],
        timezone=(timezone or "Africa/Lagos").strip()[:64],
        brand_summary=(brand_summary or "").strip() or None,
        link_destinations_json=dict(link_destinations or {"website": "/"}),
        policy_config_json=default_policy,
        tool_adapter=(tool_adapter or "mcp_only").strip()[:64],
        tool_base_url="",
        public_web_url=(public_web_url or "https://example.com").strip()[:500],
        autonomy_mode="copilot",
        auto_send_intents_json=["qualification", "general_inquiry"],
        auto_send_min_confidence=0.90,
        human_takeover_cooldown_minutes=120,
        model_name=getattr(settings, "SALES_AGENT_MODEL", "gpt-4o-mini"),
        debounce_seconds=int(getattr(settings, "SALES_AGENT_DEBOUNCE_SECONDS", 5)),
        alert_emails_json=list(alert_emails or []),
        email_alerts_enabled=bool(alert_emails),
        telegram_enabled=False,
    )
    db.add(tenant)
    await db.flush()

    # Seed simulator channel for instant testing
    db.add(
        ChannelAccount(
            tenant_id=tenant.id,
            platform="simulator",
            external_account_id=f"sim_{clean_slug}",
            handle=f"@{clean_slug}_sim",
            display_name=f"{tenant.name} Copilot Simulator",
            is_active=True,
        )
    )

    # Seed reusable brand-agnostic starter playbooks
    for item in _generic_brand_skills(tenant.name, tenant.public_web_url):
        skill = Skill(
            tenant_id=tenant.id,
            slug=item["slug"],
            title=item["title"],
            always_include=item["always_include"],
            trigger_intents_json=item["trigger_intents"],
        )
        db.add(skill)
        await db.flush()
        ver = SkillVersion(
            tenant_id=tenant.id,
            skill_id=skill.id,
            version=1,
            status="active",
            markdown_body=item["body"],
            change_summary=f"Initial {tenant.name} starter playbook",
            created_by=created_by,
        )
        db.add(ver)
        await db.flush()
        skill.active_version_id = ver.id

    # Seed initial brand overview doc in Knowledge Base if brand_summary provided
    if tenant.brand_summary:
        await create_knowledge_doc(
            db,
            tenant_id=tenant.id,
            title=f"{tenant.name} — Brand Overview",
            category="general",
            content_markdown=f"# About {tenant.name}\n\n{tenant.brand_summary}\n\nWebsite: {tenant.public_web_url}",
            source_type="markdown",
            created_by=created_by,
            compute_embeddings=False,
        )

    await db.flush()
    return tenant
