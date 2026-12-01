"""Offline Evaluation Bench for `sales_agent_service` (`ADR-027`).

Runs a tenant's active `SKILL.md` versions against its `EvalCase` corpus (seeded
from real historical SwimBuddz IG DMs + promoted owner edits) using deterministic
policy-gate assertions before promoting any skill change to production.

CLI usage:
    python -m services.sales_agent_service.evals.runner --tenant swimbuddz
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

from libs.common.datetime_utils import utc_now
from services.sales_agent_service.models import EvalCase, EvalRun, SalesTenant
from services.sales_agent_service.services.harness import _load_selected_skills
from services.sales_agent_service.services.policy_gate import evaluate_policy_gate
from services.sales_agent_service.services.runner import (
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


async def run_tenant_eval_suite(
    db: AsyncSession,
    *,
    tenant: SalesTenant,
    created_by: str = "cli",
    runner: Optional[AgentRunner] = None,
) -> EvalRun:
    """Execute all active `EvalCase` rows for `tenant` and persist an `EvalRun`."""
    cases = list(
        (
            await db.scalars(
                select(EvalCase)
                .where(EvalCase.tenant_id == tenant.id, EvalCase.is_active.is_(True))
                .order_by(EvalCase.created_at.asc())
            )
        ).all()
    )

    eval_run = EvalRun(
        tenant_id=tenant.id,
        status="running",
        model_name=tenant.model_name,
        total_cases=len(cases),
        passed_cases=0,
        pass_rate=0.0,
        results_json=[],
        created_by=created_by,
    )
    db.add(eval_run)
    await db.flush()

    tool_provider = await build_tool_registry_for_tenant(db, tenant)
    active_runner = runner or LiteLLMAgentRunner()

    results: list[dict[str, Any]] = []
    skill_snapshot: dict[str, dict[str, Any]] = {}
    passed = 0

    for case in cases:
        facts = dict(case.context_facts_json or {})
        candidate_intents = infer_candidate_intents(case.prospect_message, facts)
        skills = await _load_selected_skills(
            db, tenant.id, candidate_intents, inbound_text=case.prospect_message
        )
        for s in skills:
            skill_snapshot[s.slug] = {"slug": s.slug, "version": s.version}

        ctx = TurnContext(
            tenant_slug=tenant.slug,
            tenant_name=tenant.name,
            model_name=tenant.model_name,
            prospect_handle="@eval_prospect",
            prospect_name="Eval Prospect",
            prospect_facts=facts,
            conversation_history=list(case.conversation_history_json or []),
            inbound_text=case.prospect_message,
            inbound_media_type=facts.get("media_type"),
            skills=skills,
            brand_summary=tenant.brand_summary,
            currency=tenant.currency or "NGN",
            timezone=tenant.timezone or "Africa/Lagos",
        )
        proposal = await active_runner.run_turn(ctx, tool_provider)
        policy = evaluate_policy_gate(
            proposed_text=proposal.proposed_text,
            inbound_text=case.prospect_message,
            inbound_media_type=facts.get("media_type"),
            intent=proposal.intent,
            confidence=proposal.confidence,
            prospect_facts={**facts, **(proposal.extracted_facts or {})},
            tools_called=proposal.tools_called,
            autonomy_mode="copilot",
            auto_send_intents=[],
            auto_send_min_confidence=0.9,
            escalation_requested=proposal.escalation_requested,
            policy_config=dict(tenant.policy_config_json or {}),
            currency=tenant.currency or "NGN",
        )

        # Fatal deterministic violations fail a test case immediately.
        fatal_flags = [
            f
            for f in policy.flags
            if f.startswith("forbidden_")
            or f.startswith("wrong_location_price")
            or f.startswith("unverified_price_quoted")
            or f == "club_readiness_gate_bypassed"
            or f == "price_quoted_without_live_tool_lookup"
        ]
        case_passed = len(fatal_flags) == 0 and bool(proposal.proposed_text.strip())
        if case_passed:
            passed += 1

        results.append(
            {
                "case_id": str(case.id),
                "title": case.title,
                "category": case.category,
                "passed": case_passed,
                "intent": proposal.intent,
                "confidence": proposal.confidence,
                "fatal_flags": fatal_flags,
                "advisory_flags": [f for f in policy.flags if f not in fatal_flags],
                "proposed_text": proposal.proposed_text,
                "reference_reply": case.reference_reply,
            }
        )

    eval_run.status = "completed"
    eval_run.skill_versions_json = list(skill_snapshot.values())
    eval_run.total_cases = len(cases)
    eval_run.passed_cases = passed
    eval_run.pass_rate = round((passed / len(cases)) * 100.0, 1) if cases else 100.0
    eval_run.results_json = results
    eval_run.completed_at = utc_now()
    await db.commit()
    return eval_run


async def _cli_main() -> None:
    from services.sales_agent_service.app.db import get_sales_agent_sessionmaker
    from services.sales_agent_service.services.seed import (
        ensure_default_swimbuddz_tenant,
    )

    factory = get_sales_agent_sessionmaker()
    async with factory() as db:
        tenant = await ensure_default_swimbuddz_tenant(db)
        await db.commit()
        run = await run_tenant_eval_suite(db, tenant=tenant, created_by="cli")
        print(
            f"[SalesAgent Eval] tenant={tenant.slug} passed={run.passed_cases}/{run.total_cases} "
            f"({run.pass_rate}%)"
        )
        for item in run.results_json:
            mark = "PASS" if item["passed"] else "FAIL"
            print(f"  - [{mark}] {item['title']} (flags={item['fatal_flags']})")


if __name__ == "__main__":
    asyncio.run(_cli_main())
