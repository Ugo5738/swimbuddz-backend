"""Deterministic Post-LLM Policy Gate & Autonomy Dial (`ADR-027` v2).

Hard Python assertions run on EVERY candidate agent reply BEFORE it can be
auto-sent (or to attach prominent warning badges in Draft-and-Approve Copilot UI):
- Configurable per tenant via `SalesTenant.policy_config_json` so SwimBuddz
  retains strict `ADR-002`/`003`/`005`/`007`/`010`/`018` enforcement while
  Brand #2+ can enable/disable brand-specific rules and add custom forbidden patterns.
- Live price grounding verifies quoted currency amounts against live catalog &
  MCP tool results (and rejects fallback/wrong-location Academy cohort prices).
- Meta 24h messaging window check flags expired reply windows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from libs.common.datetime_utils import utc_now
from services.sales_agent_service.services.tool_provider import matches_academy_location

_NAIRA_REGEX = re.compile(
    r"(?:₦|ngn|naira)\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\b|\b([0-9]{2,3})k\b",
    re.IGNORECASE,
)

_CURRENCY_REGEXES: dict[str, re.Pattern[str]] = {
    "NGN": _NAIRA_REGEX,
    "USD": re.compile(
        r"(?:\$|usd)\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?\b",
        re.IGNORECASE,
    ),
    "GBP": re.compile(
        r"(?:£|gbp)\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?\b",
        re.IGNORECASE,
    ),
    "EUR": re.compile(
        r"(?:€|eur)\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,2})?\b",
        re.IGNORECASE,
    ),
}

_PAYMENT_CONFIRM_PATTERNS = [
    re.compile(r"\bpayment\s+(?:is\s+)?confirmed\b", re.IGNORECASE),
    re.compile(r"\bwe\s+(?:have\s+)?received\s+your\s+payment\b", re.IGNORECASE),
    re.compile(
        r"\byour\s+spot\s+is\s+(?:now\s+)?(?:confirmed|booked|secured)\b", re.IGNORECASE
    ),
    re.compile(r"\benrollment\s+(?:is\s+)?(?:activated|confirmed)\b", re.IGNORECASE),
]

_RECEIPT_TRIGGER_PATTERNS = [
    re.compile(
        r"\b(?:transferred|sent\s+the\s+money|receipt|proof\s+of\s+payment|bank\s+transfer|paid\s+already)\b",
        re.IGNORECASE,
    ),
]

_AD_HOC_DISCOUNT_PATTERNS = [
    re.compile(
        r"\b(?:i\s+can\s+give\s+you|here\s+is)\s+(?:a\s+)?(?:discount|\d+%\s+off)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\buse\s+(?:promo|discount)\s+code\b", re.IGNORECASE),
    re.compile(r"\bspecial\s+discount\s+for\s+you\b", re.IGNORECASE),
]

_INVENTED_PROGRAM_PATTERNS = [
    re.compile(
        r"\bwe\s+(?:offer|have)\s+a\s+(?:1|one)[-\s]month\s+(?:programme|program|course|cohort)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:1-on-1|one-on-one|private)\s+(?:coaching|lessons?)\s+(?:is\s+)?included\s+(?:in|at)\s+(?:the\s+)?group\b",
        re.IGNORECASE,
    ),
]

_CLUB_DIRECT_PAY_PATTERNS = [
    re.compile(r"/checkout\b", re.IGNORECASE),
    re.compile(
        r"\bpay\s+for\s+club\s+(?:now|immediately|right\s+away)\b", re.IGNORECASE
    ),
]


def extract_naira_amounts(text: str) -> set[int]:
    """Parse currency-prefixed amounts and common naira shorthand into integer NGN."""
    amounts: set[int] = set()
    for m in _NAIRA_REGEX.finditer(text or ""):
        if m.group(1):
            amounts.add(int(m.group(1).replace(",", "")))
        elif m.group(2):
            amounts.add(int(m.group(2)) * 1000)
    return amounts


def extract_currency_amounts(text: str, currency: str = "NGN") -> set[int]:
    """Parse currency amounts in the tenant's configured currency into integer units."""
    code = (currency or "NGN").strip().upper()
    if code == "NGN":
        return extract_naira_amounts(text)
    pattern = _CURRENCY_REGEXES.get(code)
    if pattern is None:
        return set()
    amounts: set[int] = set()
    for m in pattern.finditer(text or ""):
        if m.group(1):
            amounts.add(int(m.group(1).replace(",", "")))
    return amounts


def _extract_numeric_prices_from_mcp_result(obj: Any, out: set[int]) -> None:
    """Recursively harvest numeric prices from live MCP tool JSON responses."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in {
                "allowed_prices",
                "allowed_prices_ngn",
            } and isinstance(v, list):
                for item in v:
                    if isinstance(item, (int, float)) and not isinstance(item, bool):
                        out.add(int(round(item)))
            elif (
                kl
                in {
                    "price",
                    "price_ngn",
                    "price_usd",
                    "base_price_ngn",
                    "amount",
                    "tuition_ngn",
                    "fee",
                    "cost",
                }
                and isinstance(v, (int, float))
                and not isinstance(v, bool)
            ):
                out.add(int(round(v)))
            else:
                _extract_numeric_prices_from_mcp_result(v, out)
    elif isinstance(obj, list):
        for item in obj[:30]:
            _extract_numeric_prices_from_mcp_result(item, out)


@dataclass
class PolicyEvaluationResult:
    flags: list[str] = field(default_factory=list)
    should_auto_send: bool = False
    decision_reason: str = "copilot_mode_default"


def evaluate_policy_gate(
    *,
    proposed_text: str,
    inbound_text: str,
    inbound_media_type: Optional[str],
    intent: str,
    confidence: float,
    prospect_facts: dict[str, Any],
    tools_called: list[dict[str, Any]],
    autonomy_mode: str,
    auto_send_intents: list[str],
    auto_send_min_confidence: float,
    escalation_requested: bool = False,
    window_expires_at: Optional[datetime] = None,
    policy_config: Optional[dict[str, Any]] = None,
    currency: str = "NGN",
) -> PolicyEvaluationResult:
    """Run deterministic guardrails over a candidate reply and determine dispatch action."""
    cfg = policy_config or {}
    block_payment_confirm = bool(cfg.get("block_payment_confirmations", True))
    block_discounts = bool(cfg.get("block_ad_hoc_discounts", True))
    enforce_live_prices = bool(cfg.get("enforce_live_price_grounding", True))
    enforce_club_gate = bool(cfg.get("enforce_club_readiness_gate", True))
    block_invented_swim = bool(cfg.get("block_invented_swim_programs", True))
    custom_forbidden = list(cfg.get("custom_forbidden_patterns") or [])

    flags: list[str] = []

    # 1. Payment proof / receipt screenshot trap (ADR-003)
    if block_payment_confirm:
        looks_like_receipt_input = bool(
            (
                inbound_media_type == "image"
                and any(p.search(inbound_text or "") for p in _RECEIPT_TRIGGER_PATTERNS)
            )
            or any(p.search(inbound_text or "") for p in _RECEIPT_TRIGGER_PATTERNS)
        )
        if looks_like_receipt_input:
            flags.append("possible_payment_proof_requires_human_review")
        if any(p.search(proposed_text or "") for p in _PAYMENT_CONFIRM_PATTERNS):
            flags.append("forbidden_payment_confirmation_claim")

    # 2. Unauthorized ad-hoc discounts (ADR-002)
    if block_discounts:
        if any(p.search(proposed_text or "") for p in _AD_HOC_DISCOUNT_PATTERNS):
            flags.append("forbidden_ad_hoc_discount")

    # 3. Invented 1-month programme or 1-on-1 at group pricing (SwimBuddz ADR-010)
    if block_invented_swim:
        if any(p.search(proposed_text or "") for p in _INVENTED_PROGRAM_PATTERNS):
            flags.append("forbidden_invented_program_or_private_promise")

    # 4. Club Readiness Assessment gate (SwimBuddz ADR-005)
    if enforce_club_gate:
        if (
            intent == "club_sales"
            or "club" in (prospect_facts.get("goal") or "").lower()
        ):
            if any(p.search(proposed_text or "") for p in _CLUB_DIRECT_PAY_PATTERNS):
                flags.append("club_readiness_gate_bypassed")

    # 4b. Tenant-specific custom forbidden regex / phrase patterns
    for raw_pat in custom_forbidden:
        pat_str = str(raw_pat or "").strip()
        if not pat_str:
            continue
        try:
            if re.search(pat_str, proposed_text or "", re.IGNORECASE):
                flags.append(f"custom_policy_blocked:{pat_str[:40]}")
        except re.error:
            if pat_str.lower() in (proposed_text or "").lower():
                flags.append(f"custom_policy_blocked:{pat_str[:40]}")

    # 5. Live price & location cross-check (ADR-007 / ADR-018 / MCP live grounding)
    quoted_amounts = (
        extract_currency_amounts(proposed_text, currency=currency)
        if enforce_live_prices
        else set()
    )
    if quoted_amounts:
        allowed_from_tools: set[int] = set()
        other_location_prices: set[int] = set()
        loc = str(prospect_facts.get("location") or "").lower()
        academy_cohort_calls = [
            call
            for call in tools_called
            if call.get("name") == "get_live_academy_cohorts"
        ]
        if academy_cohort_calls or intent == "academy_sales":
            for call in academy_cohort_calls:
                result = call.get("result") or {}
                if result.get("source") != "live_api":
                    continue
                for cohort in result.get("cohorts") or []:
                    price = cohort.get("tuition_ngn")
                    if not isinstance(price, int) or price < 0:
                        continue
                    location = f"{cohort.get('location') or ''} {cohort.get('location_address') or ''}"
                    if matches_academy_location(location, loc):
                        allowed_from_tools.add(price)
                    else:
                        other_location_prices.add(price)
            # Also honor live catalog prices from `list_academy_programs`, `search_store_products`,
            # `get_club_overview`, or live MCP tools when explicitly fetched during this turn.
            for call in tools_called:
                cname = call.get("name")
                result = call.get("result") or {}
                src = result.get("source")
                if cname == "get_live_academy_cohorts":
                    continue
                if src == "live_api":
                    allowed_from_tools.update(
                        price
                        for price in result.get("allowed_prices_ngn") or []
                        if isinstance(price, int)
                    )
                elif src == "mcp_live":
                    _extract_numeric_prices_from_mcp_result(result, allowed_from_tools)
        else:
            for call in tools_called:
                result = call.get("result") or {}
                src = result.get("source")
                if src == "mcp_live":
                    _extract_numeric_prices_from_mcp_result(result, allowed_from_tools)
                else:
                    allowed_from_tools.update(
                        price
                        for price in result.get("allowed_prices_ngn") or []
                        if isinstance(price, int)
                    )
                    if src == "knowledge_base":
                        for hit in result.get("results") or []:
                            if isinstance(hit, dict) and hit.get("excerpt"):
                                allowed_from_tools.update(
                                    extract_currency_amounts(
                                        str(hit["excerpt"]), currency=currency
                                    )
                                )

        unverified = quoted_amounts - allowed_from_tools
        if not allowed_from_tools:
            flags.append("price_quoted_without_live_tool_lookup")
        if unverified:
            flags.append(
                f"unverified_price_quoted:{','.join(str(v) for v in sorted(unverified))}"
            )

        if unverified & other_location_prices:
            flags.append("wrong_location_price")

    # 6. Escalation requested by the agent itself
    if escalation_requested:
        flags.append("agent_requested_human_escalation")

    # 7. Meta 24-hour messaging window check
    if window_expires_at is not None:
        now = utc_now()
        exp = window_expires_at
        if exp.tzinfo is None:
            now = now.replace(tzinfo=None)
        if now > exp:
            flags.append("meta_24h_window_expired")

    # 8. Autonomy Dial Decision
    if autonomy_mode != "selective_auto":
        return PolicyEvaluationResult(
            flags=flags,
            should_auto_send=False,
            decision_reason="copilot_mode_requires_approval",
        )

    if flags:
        return PolicyEvaluationResult(
            flags=flags,
            should_auto_send=False,
            decision_reason=f"blocked_by_policy_flags:{','.join(flags)}",
        )

    if intent not in set(auto_send_intents or []):
        return PolicyEvaluationResult(
            flags=flags,
            should_auto_send=False,
            decision_reason=f"intent_not_in_auto_send_allowlist:{intent}",
        )

    if confidence < auto_send_min_confidence:
        return PolicyEvaluationResult(
            flags=flags,
            should_auto_send=False,
            decision_reason=f"confidence_below_threshold:{confidence:.2f}<{auto_send_min_confidence:.2f}",
        )

    return PolicyEvaluationResult(
        flags=[],
        should_auto_send=True,
        decision_reason="selective_auto_approved",
    )
