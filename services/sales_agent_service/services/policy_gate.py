"""Deterministic Post-LLM Policy Gate & Autonomy Dial (`ADR-027`).

Hard Python assertions run on EVERY candidate agent reply BEFORE it can be
auto-sent (or to attach prominent warning badges in Draft-and-Approve Copilot UI):
- ADR-002: Blocks unauthorized ad-hoc discounts / custom promo codes.
- ADR-003: Blocks payment confirmation language & flags transfer screenshots.
- ADR-005: Enforces Club Readiness Assessment gate before Club checkout.
- ADR-007 / ADR-018: Cross-checks quoted Naira amounts against live tool outputs
  and location rules (Mainland ₦165k vs VI ₦240k vs Ikoyi ₦300k).
- ADR-010: Blocks inventing a 1-month cohort or promising 1-on-1 at group tuition.
- Meta 24h Window: Flags expired reply windows so operators aren't surprised.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from libs.common.datetime_utils import utc_now
from services.sales_agent_service.services.tool_provider import matches_academy_location

_NAIRA_REGEX = re.compile(
    r"(?:₦|ngn\s*|naira\s*)([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{4,7})|\b([0-9]{2,3})k\b",
    re.IGNORECASE,
)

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
    re.compile(
        r"\bwe\s+can\s+do\s+(?:₦|ngn\s*)?(?:100|110|120|130|140)[,0-9k]*\b",
        re.IGNORECASE,
    ),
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
    """Parse Naira amounts like `₦165,000`, `NGN 240000`, or `165k` into integer NGN."""
    amounts: set[int] = set()
    for m in _NAIRA_REGEX.finditer(text or ""):
        if m.group(1):
            val = int(m.group(1).replace(",", ""))
            if val >= 1000:
                amounts.add(val)
        elif m.group(2):
            amounts.add(int(m.group(2)) * 1000)
    return amounts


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
) -> PolicyEvaluationResult:
    """Run deterministic guardrails over a candidate reply and determine dispatch action."""
    flags: list[str] = []

    # 1. Payment proof / receipt screenshot trap (ADR-003)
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
    if any(p.search(proposed_text or "") for p in _AD_HOC_DISCOUNT_PATTERNS):
        flags.append("forbidden_ad_hoc_discount")

    # 3. Invented 1-month programme or 1-on-1 at group pricing (ADR-010)
    if any(p.search(proposed_text or "") for p in _INVENTED_PROGRAM_PATTERNS):
        flags.append("forbidden_invented_program_or_private_promise")

    # 4. Club Readiness Assessment gate (ADR-005)
    if intent == "club_sales" or "club" in (prospect_facts.get("goal") or "").lower():
        if any(p.search(proposed_text or "") for p in _CLUB_DIRECT_PAY_PATTERNS):
            flags.append("club_readiness_gate_bypassed")

    # 5. Live price & location cross-check (ADR-007 / ADR-018)
    quoted_amounts = extract_naira_amounts(proposed_text)
    if quoted_amounts:
        allowed_from_tools: set[int] = set()
        loc = str(prospect_facts.get("location") or "").lower()
        academy_calls = [
            call
            for call in tools_called
            if call.get("name") == "get_live_academy_cohorts"
        ]
        if academy_calls or intent == "academy_sales":
            for call in academy_calls:
                result = call.get("result") or {}
                if result.get("source") != "live_api":
                    continue
                for cohort in result.get("cohorts") or []:
                    location = f"{cohort.get('location') or ''} {cohort.get('location_address') or ''}"
                    if matches_academy_location(location, loc):
                        price = cohort.get("tuition_ngn")
                        if isinstance(price, int) and price >= 0:
                            allowed_from_tools.add(price)
        else:
            for call in tools_called:
                result = call.get("result") or {}
                allowed_from_tools.update(
                    price
                    for price in result.get("allowed_prices_ngn") or []
                    if isinstance(price, int)
                )

        unverified = quoted_amounts - allowed_from_tools
        if not allowed_from_tools:
            flags.append("price_quoted_without_live_tool_lookup")
        if unverified:
            flags.append(
                f"unverified_price_quoted:{','.join(str(v) for v in sorted(unverified))}"
            )

        # Keep location diagnostics for unsupported quotes. Academy may publish different
        # live prices for different cohorts at the same location.
        if loc.replace("_", " ") in {"victoria island", "vi"} and 165000 in unverified:
            flags.append("wrong_location_price_mainland_quoted_for_vi")
        if "ikoyi" in loc and ({165000, 240000} & unverified):
            flags.append("wrong_location_price_non_ikoyi_quoted_for_ikoyi")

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
