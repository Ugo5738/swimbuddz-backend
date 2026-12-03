"""Replaceable `AgentRunner` engine plug (`ADR-027` Layer 1).

All conversation state, skills, drafts, and evals live in Postgres. This module
is the single narrow ~250-line adapter wrapping the model/SDK loop (default:
provider-agnostic `litellm`) so switching to PydanticAI, OpenAI Agents SDK,
Claude Agent SDK, or Google ADK later never touches any other module.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from libs.common.config import get_settings
from libs.common.logging import get_logger
from services.sales_agent_service.services.tool_provider import TenantToolProvider

logger = get_logger(__name__)


@dataclass
class ActiveSkillSnippet:
    slug: str
    version: int
    title: str
    markdown_body: str


@dataclass
class TurnContext:
    tenant_slug: str
    tenant_name: str
    model_name: str
    prospect_handle: Optional[str]
    prospect_name: Optional[str]
    prospect_facts: dict[str, Any]
    conversation_history: list[dict[str, str]]
    inbound_text: str
    inbound_media_type: Optional[str] = None
    skills: list[ActiveSkillSnippet] = field(default_factory=list)
    brand_summary: Optional[str] = None
    currency: str = "NGN"
    timezone: str = "Africa/Lagos"
    few_shot_examples: list[dict[str, str]] = field(default_factory=list)


@dataclass
class TurnProposal:
    proposed_text: str
    intent: str
    confidence: float
    reasoning_summary: str
    extracted_facts: dict[str, Any] = field(default_factory=dict)
    tools_called: list[dict[str, Any]] = field(default_factory=list)
    escalation_requested: bool = False
    escalation_reason: Optional[str] = None
    model_name: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0


class AgentRunner(Protocol):
    """Narrow swappable engine interface."""

    async def run_turn(
        self, ctx: TurnContext, tool_provider: TenantToolProvider
    ) -> TurnProposal: ...


def infer_candidate_intents(inbound_text: str, facts: dict[str, Any]) -> list[str]:
    """Fast deterministic intent pre-classifier for progressive skill loading.

    Distinguishes normal price/schedule inquiries (`academy_sales` / `club_sales`)
    from genuine pricing/commitment pushback (`pricing_objection`) so safe price
    inquiries aren't misclassified as objections.
    """
    low = (inbound_text or "").lower()
    intents: list[str] = []
    if any(
        k in low
        for k in (
            "transfer",
            "transferred",
            "receipt",
            "proof of payment",
            "paid",
            "refund",
            "complaint",
            "corporate",
        )
    ):
        intents.append("escalation_and_safety")
    if any(
        k in low
        for k in (
            "expensive",
            "too much",
            "too high",
            "discount",
            "cheap",
            "cheaper",
            "afford",
            "1 month",
            "one month",
            "too long",
            "installment",
            "part payment",
            "split payment",
        )
    ):
        intents.append("pricing_objection")
    if any(
        k in low for k in ("club", "25m", "tread", "pod", "weekly swim", "assessment")
    ):
        intents.append("club_sales")
    if any(
        k in low
        for k in (
            "beginner",
            "learn",
            "academy",
            "cohort",
            "afraid",
            "fear",
            "lessons",
            "classes",
            "next class",
            "how much",
            "price",
            "cost",
            "tuition",
            "schedule",
        )
    ):
        intents.append("academy_sales")
    if not facts.get("location") or not facts.get("swim_level"):
        intents.append("qualification")
    if not intents:
        intents.append("qualification")
    return intents


_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_live_academy_cohorts",
            "description": "Fetch matching enrollable Academy cohorts with dates, locations, tuition, membership policy, and any post-graduation Club bridge.",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": "Optional Lagos area (e.g. mainland, yaba, ikeja, festac, victoria island, ikoyi).",
                    },
                    "level": {
                        "type": "string",
                        "description": "Optional skill level (e.g. beginner).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_club_overview",
            "description": "Fetch live Club locations, quarterly fees, and readiness gate requirements.",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": "Optional area filter.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_tracked_link",
            "description": "Generate a tracked signup/readiness/program link for the prospect.",
            "parameters": {
                "type": "object",
                "properties": {
                    "destination": {
                        "type": "string",
                        "enum": [
                            "academy_programs",
                            "club_readiness",
                            "register",
                            "billing",
                            "store",
                            "sessions",
                            "pools",
                        ],
                    },
                },
                "required": ["destination"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_lead_facts",
            "description": "Persist newly learned structured facts about this prospect (location, swim_level, goal, objection, stage).",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string"},
                    "swim_level": {"type": "string"},
                    "goal": {"type": "string"},
                    "objection": {"type": "string"},
                    "stage": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_human_escalation",
            "description": "Flag this thread for urgent human owner handling (bank receipts, custom payment plans, complaints, medical/severe fear, corporate).",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string"},
                    "urgency": {"type": "string", "enum": ["normal", "high"]},
                },
                "required": ["reason"],
            },
        },
    },
]


def _has_any_llm_key(model_name: str) -> bool:
    settings = get_settings()
    low = (model_name or "").lower()
    if low.startswith("gemini/"):
        return bool((getattr(settings, "GEMINI_API_KEY", "") or "").strip())
    if low.startswith("claude") or low.startswith("anthropic/"):
        return bool((getattr(settings, "ANTHROPIC_API_KEY", "") or "").strip())
    return bool((getattr(settings, "OPENAI_API_KEY", "") or "").strip())


async def compute_text_embeddings(texts: list[str]) -> list[Optional[list[float]]]:
    """Compute optional dense vector embeddings via LiteLLM when OpenAI key is configured."""
    if not texts:
        return []
    settings = get_settings()
    if not (getattr(settings, "OPENAI_API_KEY", "") or "").strip():
        return [None for _ in texts]
    try:
        import litellm

        resp = await litellm.aembedding(
            model="text-embedding-3-small",
            input=[t[:6000] for t in texts],
        )
        data = getattr(resp, "data", None) or []
        out: list[Optional[list[float]]] = []
        for idx in range(len(texts)):
            if idx < len(data):
                item = data[idx]
                vec = (
                    item.get("embedding")
                    if isinstance(item, dict)
                    else getattr(item, "embedding", None)
                )
                out.append(list(vec) if vec else None)
            else:
                out.append(None)
        return out
    except Exception as exc:
        logger.debug("Optional embedding call skipped: %s", exc)
        return [None for _ in texts]


def _extract_location_hint(text: str, facts: dict[str, Any]) -> Optional[str]:
    low = (text or "").lower()
    for key, label in [
        ("ikoyi", "ikoyi"),
        ("victoria island", "victoria_island"),
        (" vi ", "victoria_island"),
        ("vi?", "victoria_island"),
        ("yaba", "yaba"),
        ("ikeja", "ikeja"),
        ("festac", "festac"),
        ("ago", "ago"),
        ("mainland", "mainland"),
    ]:
        if key in f" {low} ":
            return label
    return facts.get("location")


def _parse_structured_reply(raw_text: str, fallback_intent: str) -> dict[str, Any]:
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        lines = [
            line for line in cleaned.splitlines() if not line.strip().startswith("```")
        ]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict) and parsed.get("reply"):
            return parsed
    except Exception:
        pass
    return {
        "reply": cleaned
        or "Thanks for reaching out! Could you share which area of Lagos you're closest to and whether you're learning from scratch or already comfortable swimming?",
        "intent": fallback_intent,
        "confidence": 0.72,
        "reasoning": "plain_text_fallback",
    }


class LiteLLMAgentRunner:
    """Provider-agnostic multi-turn tool-calling runner backed by LiteLLM."""

    def __init__(self, *, max_tool_rounds: int = 4) -> None:
        self.max_tool_rounds = max_tool_rounds

    def _compile_system_prompt(
        self, ctx: TurnContext, tool_schemas: list[dict[str, Any]]
    ) -> str:
        skills_block = "\n\n---\n\n".join(
            f"### SKILL: {s.slug} (v{s.version}) — {s.title}\n{s.markdown_body.strip()}"
            for s in ctx.skills
        )
        facts_json = json.dumps(ctx.prospect_facts or {}, indent=2)
        tool_names = {
            (t.get("function") or {}).get("name")
            for t in tool_schemas
            if isinstance(t, dict)
        }
        brand_line = (
            f"\nBrand context: {ctx.brand_summary.strip()}" if ctx.brand_summary else ""
        )
        swimbuddz_guidance = (
            "When a prospect asks about SwimBuddz programs, curriculum, pools, Club, "
            "upcoming sessions, or swimwear store products, call the matching live catalog "
            "tools (`list_academy_programs`, `get_live_academy_cohorts`, `list_pools`, "
            "`get_club_overview`, `list_upcoming_sessions`, `search_store_products`) and "
            "`search_knowledge_base` as needed. Quote open cohort intake dates and "
            "location-specific cohort tuition only for a matching live cohort from "
            "`get_live_academy_cohorts`; if no open cohort matches, you may share published "
            "program overview & standard catalog tuition from `list_academy_programs` while "
            "clearly noting that next cohort intake dates are not yet open for booking. "
            "Use the cohort membership policy to determine whether Annual Community Membership "
            "is included, required or optional. A configured Club bridge starts after graduation "
            "and gives access to eligible paid sessions. If a cohort is full, offer the waitlist only.\n"
            if "get_live_academy_cohorts" in tool_names
            else (
                "Always call `search_knowledge_base` for brand FAQs, offerings, locations, and "
                "policies, and call any connected live MCP tools before quoting live prices, "
                "inventory, or availability.\n"
            )
        )
        few_shot_block = ""
        if ctx.few_shot_examples:
            ex_lines: list[str] = []
            for idx, ex in enumerate(ctx.few_shot_examples[:3], start=1):
                note = (
                    f" (Owner note: {ex['owner_note']})" if ex.get("owner_note") else ""
                )
                ex_lines.append(
                    f"Example {idx} [{ex.get('intent', 'general')}]{note}:\n"
                    f"Prospect: {ex.get('prospect_message', '')}\n"
                    f"Approved Reply: {ex.get('approved_reply', '')}"
                )
            few_shot_block = (
                "\n\n## Owner-Approved Reference Replies (Match This Voice & Precision)\n"
                + "\n\n".join(ex_lines)
            )
        prospect_line = ""
        if ctx.prospect_name or ctx.prospect_handle:
            who = " ".join(p for p in (ctx.prospect_name, ctx.prospect_handle) if p)
            prospect_line = f"\nProspect identity: {who}"

        return (
            f"You are {ctx.tenant_name}'s sales representative responding to an Instagram DM "
            f"(currency: {ctx.currency}, timezone: {ctx.timezone}).{brand_line}{prospect_line}\n"
            "Follow all active skills below strictly. Never invent offers, discounts, "
            "or confirm payment receipts. Use clean plain text in DM replies (no Markdown asterisks) "
            "and keep replies concise (ideally under 650 characters and strictly under 900 characters) "
            "so they fit comfortably in one mobile Instagram DM bubble.\n"
            f"{swimbuddz_guidance}\n"
            f"## Known Prospect Facts\n```json\n{facts_json}\n```\n\n"
            f"## Active Skills\n{skills_block}"
            f"{few_shot_block}\n\n"
            "## Output Format\n"
            "After calling any needed tools, respond ONLY with valid JSON matching:\n"
            '{"reply": "<concise DM reply>", "intent": "<qualification|academy_sales|club_sales|pricing_objection|escalation_and_safety|general_inquiry>", '
            '"confidence": 0.0-1.0, "reasoning": "<1 short sentence explaining your choice>"}'
        )

    async def _execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        tool_provider: Any,
        extracted_facts: dict[str, Any],
        escalation_state: dict[str, Any],
    ) -> dict[str, Any]:
        if name == "update_lead_facts":
            for k in (
                "location",
                "swim_level",
                "interest",
                "goal",
                "objection",
                "stage",
            ):
                if arguments.get(k):
                    extracted_facts[k] = arguments[k]
            return {"status": "saved", "facts": extracted_facts}
        if name == "request_human_escalation":
            escalation_state["requested"] = True
            escalation_state["reason"] = str(arguments.get("reason") or "owner_review")
            return {"status": "escalated", "reason": escalation_state["reason"]}
        if hasattr(tool_provider, "execute_tool"):
            return await tool_provider.execute_tool(name, arguments)
        if name == "get_live_academy_cohorts":
            return await tool_provider.get_live_academy_cohorts(
                location=arguments.get("location"),
                level=arguments.get("level"),
            )
        if name == "get_club_overview":
            return await tool_provider.get_club_overview(
                location=arguments.get("location")
            )
        if name == "generate_tracked_link":
            return await tool_provider.generate_tracked_link(
                destination=str(arguments.get("destination") or "academy_programs")
            )
        return {"error": f"Unknown tool: {name}"}

    async def _run_deterministic_offline_fallback(
        self,
        ctx: TurnContext,
        tool_provider: TenantToolProvider,
    ) -> TurnProposal:
        """Safe tool-backed fallback used ONLY when no LLM API key is configured locally."""
        start = time.monotonic()
        tools_called: list[dict[str, Any]] = []
        extracted_facts: dict[str, Any] = {}
        escalation_requested = False
        escalation_reason: Optional[str] = None

        loc = _extract_location_hint(ctx.inbound_text, ctx.prospect_facts)
        if loc:
            extracted_facts["location"] = loc
        low = (ctx.inbound_text or "").lower()

        # Receipt / payment proof check first
        if any(k in low for k in ("transferred", "receipt", "proof", "paid")):
            escalation_requested = True
            escalation_reason = "possible_payment_proof"
            link = await tool_provider.generate_tracked_link(destination="billing")
            tools_called.append(
                {
                    "name": "generate_tracked_link",
                    "arguments": {"destination": "billing"},
                    "result": link,
                }
            )
            reply = (
                "Thank you for sending that over! Our admin team verifies all bank transfers "
                "directly against bank credit before confirming enrollment — I've flagged this "
                f"for our team right away, and you can also upload your receipt here: {link['url']}"
            )
            intent = "escalation_and_safety"
            conf = 0.90
        elif "club" in low:
            club = await tool_provider.get_club_overview(location=loc)
            link = await tool_provider.generate_tracked_link(
                destination="club_readiness"
            )
            tools_called.append(
                {
                    "name": "get_club_overview",
                    "arguments": {"location": loc},
                    "result": club,
                }
            )
            tools_called.append(
                {
                    "name": "generate_tracked_link",
                    "arguments": {"destination": "club_readiness"},
                    "result": link,
                }
            )
            extracted_facts["goal"] = "club"
            reply = (
                "Love that you're keen on SwimBuddz Club! For everyone's safety, Club swimmers "
                "first complete a quick readiness check (25m continuous swim + 30 seconds treading "
                "water, via short video or in-pool) before Club checkout unlocks. Are you comfortable "
                f"with both right now? You can start your readiness check here: {link['url']}"
            )
            intent = "club_sales"
            conf = 0.88
        elif any(
            k in low
            for k in ("discount", "expensive", "cheaper", "one month", "1 month")
        ):
            cohorts = await tool_provider.get_live_academy_cohorts(location=loc)
            tools_called.append(
                {
                    "name": "get_live_academy_cohorts",
                    "arguments": {"location": loc},
                    "result": cohorts,
                }
            )
            if "month" in low:
                reply = (
                    "Totally get wanting to make fast progress! Is the 1-month preference mainly "
                    "because of a travel/work deadline or budget? Our beginner cohort runs across "
                    "structured small-group sessions (4–6 learners per coach) so adult learners build "
                    "genuine water safety without rushing — let me know your timeline and preferred area."
                )
            else:
                escalation_requested = True
                escalation_reason = "custom_commercial_terms_inquiry"
                reply = (
                    "I completely understand — it's a real investment. We keep cohort tuition standard "
                    "to maintain small 4–6 learner groups and vetted pools, so I can't offer an ad-hoc "
                    "discount in DM. Is paying all at once the main concern? I can flag this for our team "
                    "to share available cohort installment options with you."
                )
            intent = "pricing_objection"
            conf = 0.84
        else:
            cohorts = await tool_provider.get_live_academy_cohorts(location=loc)
            link = await tool_provider.generate_tracked_link(
                destination="academy_programs"
            )
            tools_called.append(
                {
                    "name": "get_live_academy_cohorts",
                    "arguments": {"location": loc},
                    "result": cohorts,
                }
            )
            tools_called.append(
                {
                    "name": "generate_tracked_link",
                    "arguments": {"destination": "academy_programs"},
                    "result": link,
                }
            )
            matching = cohorts.get("cohorts") or []
            first = (
                matching[0] if cohorts.get("source") == "live_api" and matching else {}
            )
            tuition = first.get("tuition_ngn")
            if loc and first.get("name") and isinstance(tuition, int):
                reply = (
                    f"{first['name']} in {first['location']} has published tuition of ₦{tuition:,}. "
                    f"You can check the intake and any waitlist here: {link['url']}."
                )
            elif loc:
                reply = (
                    f"Thanks for reaching out! You can see our published Academy intakes here: {link['url']}. "
                    "What days usually work for you? Our team can help confirm the next intake in your area."
                )
            else:
                reply = (
                    "Welcome to SwimBuddz! Which part of Lagos is easiest for you (Mainland — "
                    "Yaba/Ikeja/Festac — or Island — VI/Ikoyi), and are you learning from scratch "
                    "or already comfortable swimming?"
                )
            intent = "academy_sales" if loc else "qualification"
            conf = 0.85

        elapsed_ms = int((time.monotonic() - start) * 1000)
        return TurnProposal(
            proposed_text=reply,
            intent=intent,
            confidence=conf,
            reasoning_summary="offline_deterministic_fallback_no_llm_key",
            extracted_facts=extracted_facts,
            tools_called=tools_called,
            escalation_requested=escalation_requested,
            escalation_reason=escalation_reason,
            model_name=f"offline-fallback({ctx.model_name})",
            latency_ms=elapsed_ms,
        )

    async def run_turn(
        self, ctx: TurnContext, tool_provider: TenantToolProvider
    ) -> TurnProposal:
        if not _has_any_llm_key(ctx.model_name):
            return await self._run_deterministic_offline_fallback(ctx, tool_provider)

        import litellm

        start = time.monotonic()
        tool_schemas = (
            tool_provider.openai_tool_schemas()
            if hasattr(tool_provider, "openai_tool_schemas")
            else _TOOL_SCHEMAS
        )
        system_prompt = self._compile_system_prompt(ctx, tool_schemas)
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for turn in ctx.conversation_history[-12:]:
            messages.append(
                {
                    "role": turn.get("role", "user"),
                    "content": turn.get("content", ""),
                }
            )
        user_content = ctx.inbound_text or ""
        if ctx.inbound_media_type:
            user_content = f"[Attached {ctx.inbound_media_type}] {user_content}".strip()
        messages.append({"role": "user", "content": user_content})

        tools_called: list[dict[str, Any]] = []
        extracted_facts: dict[str, Any] = {}
        escalation_state: dict[str, Any] = {"requested": False, "reason": None}
        total_prompt = 0
        total_completion = 0
        final_content = ""

        for _ in range(self.max_tool_rounds):
            resp = await litellm.acompletion(
                model=ctx.model_name,
                messages=messages,
                tools=tool_schemas,
                tool_choice="auto",
                temperature=0.3,
                max_tokens=600,
            )
            usage = getattr(resp, "usage", None)
            if usage:
                total_prompt += int(getattr(usage, "prompt_tokens", 0) or 0)
                total_completion += int(getattr(usage, "completion_tokens", 0) or 0)

            choice_msg = resp.choices[0].message
            tool_calls = getattr(choice_msg, "tool_calls", None) or []
            if not tool_calls:
                final_content = choice_msg.content or ""
                break

            messages.append(
                choice_msg.model_dump()
                if hasattr(choice_msg, "model_dump")
                else {
                    "role": "assistant",
                    "content": choice_msg.content,
                    "tool_calls": tool_calls,
                }
            )
            for tc in tool_calls:
                fn_name = tc.function.name
                try:
                    fn_args = json.loads(tc.function.arguments or "{}")
                except Exception:
                    fn_args = {}
                result = await self._execute_tool(
                    fn_name, fn_args, tool_provider, extracted_facts, escalation_state
                )
                tools_called.append(
                    {"name": fn_name, "arguments": fn_args, "result": result}
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": fn_name,
                        "content": json.dumps(result, default=str),
                    }
                )

        fallback_intent = infer_candidate_intents(ctx.inbound_text, ctx.prospect_facts)[
            0
        ]
        parsed = _parse_structured_reply(final_content, fallback_intent)
        # If the model responded with plain prose after tool calling instead of JSON,
        # run one compact JSON classification pass so intent/confidence are model-assessed
        # rather than falling back to hardcoded 0.72 heuristic guesses.
        if parsed.get("reasoning") == "plain_text_fallback" and final_content.strip():
            try:
                cls_resp = await litellm.acompletion(
                    model=ctx.model_name,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "Classify this sales DM turn strictly as JSON: "
                                '{"intent": "<qualification|academy_sales|club_sales|'
                                'pricing_objection|escalation_and_safety|general_inquiry>", '
                                '"confidence": 0.0-1.0, "reasoning": "<1 short sentence>"}. '
                                "Use pricing_objection ONLY when the prospect pushes back on "
                                "price, asks for a discount, or asks to shorten the cohort; "
                                "normal 'how much' questions are academy_sales or club_sales."
                            ),
                        },
                        {
                            "role": "user",
                            "content": (
                                f"Prospect message: {user_content}\n"
                                f"Draft reply: {final_content[:600]}"
                            ),
                        },
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                    max_tokens=150,
                )
                cls_usage = getattr(cls_resp, "usage", None)
                if cls_usage:
                    total_prompt += int(getattr(cls_usage, "prompt_tokens", 0) or 0)
                    total_completion += int(
                        getattr(cls_usage, "completion_tokens", 0) or 0
                    )
                cls_data = json.loads(cls_resp.choices[0].message.content or "{}")
                if cls_data.get("intent"):
                    parsed["intent"] = cls_data["intent"]
                if isinstance(cls_data.get("confidence"), (int, float)):
                    parsed["confidence"] = max(
                        0.0, min(1.0, float(cls_data["confidence"]))
                    )
                if cls_data.get("reasoning"):
                    parsed["reasoning"] = str(cls_data["reasoning"])
            except Exception as exc:
                logger.info("Structured intent classification pass skipped: %s", exc)

        elapsed_ms = int((time.monotonic() - start) * 1000)

        return TurnProposal(
            proposed_text=str(parsed.get("reply") or ""),
            intent=str(parsed.get("intent") or fallback_intent),
            confidence=float(parsed.get("confidence", 0.78)),
            reasoning_summary=str(parsed.get("reasoning") or ""),
            extracted_facts=extracted_facts,
            tools_called=tools_called,
            escalation_requested=bool(escalation_state["requested"]),
            escalation_reason=escalation_state["reason"],
            model_name=ctx.model_name,
            prompt_tokens=total_prompt,
            completion_tokens=total_completion,
            latency_ms=elapsed_ms,
        )
