"""Tenant Tool Provider protocol + Tenant #1 SwimBuddz HTTP/MCP read-only adapter.

Strict detachment rule (`ADR-027`):
- ZERO imports from `services.academy_service`, `services.members_service`, or
  `services.sessions_service`.
- Live pricing, cohort availability, Club overview, and tracked deep links are
  fetched strictly over HTTP from `tenant.tool_base_url` (e.g. `http://gateway:8000`
  today, `https://api.swimbuddz.com` after detachment).
- Read-only catalog tools + tracked deep links only (NO `create_booking` or payment mutations).
"""

from __future__ import annotations

import re
from typing import Any, Optional, Protocol
from urllib.parse import urlencode

import httpx
from libs.common.config import get_settings
from libs.common.logging import get_logger

logger = get_logger(__name__)


class TenantToolProvider(Protocol):
    """Contract every tenant connector (HTTP or MCP) implements."""

    async def get_live_academy_cohorts(
        self, *, location: Optional[str] = None, level: Optional[str] = None
    ) -> dict[str, Any]: ...

    async def get_club_overview(
        self, *, location: Optional[str] = None
    ) -> dict[str, Any]: ...

    async def generate_tracked_link(
        self,
        *,
        destination: str,
        utm_campaign: str = "ig_sales_copilot",
        prospect_ref: Optional[str] = None,
    ) -> dict[str, Any]: ...


_SWIMBUDDZ_FALLBACK_CLUB = {
    "readiness_gate_required": True,
    "readiness_requirements": "25m continuous swim + 30 seconds treading water (verified by short video upload or short in-pool assessment before Club checkout unlocks).",
    "annual_community_membership_ngn": 20000,
    "club_quarterly_fee_ngn": 42500,
    "locations": ["Yaba", "Victoria Island", "Ago"],
    "readiness_path": "/upgrade/club/readiness",
}

_DESTINATION_PATHS = {
    "academy_programs": "/academy/programs",
    "club_readiness": "/upgrade/club/readiness",
    "register": "/register",
    "billing": "/account/billing",
    "store": "/store",
    "sessions": "/account/swims",
    "pools": "/pools",
}


_ACADEMY_AREA_ALIASES = {
    "vi": ("victoria island", "vi"),
    "victoria island": ("victoria island", "vi"),
    "mainland": ("mainland", "yaba", "ikeja", "festac", "ago"),
    "island": ("island", "vi", "ikoyi", "lekki", "oniru"),
}


def _normalize_filter(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", value.lower()))


def matches_academy_location(location: str, requested: str | None) -> bool:
    area = _normalize_filter(requested or "")
    if not area:
        return True
    normalized = f" {_normalize_filter(location)} "
    return any(
        f" {alias} " in normalized for alias in _ACADEMY_AREA_ALIASES.get(area, (area,))
    )


class SwimBuddzHttpToolProvider:
    """Tenant #1 read-only HTTP tool adapter targeting SwimBuddz's public API."""

    def __init__(
        self,
        *,
        tool_base_url: str,
        public_web_url: str = "https://swimbuddz.com",
        timeout: float = 8.0,
    ) -> None:
        self.tool_base_url = (tool_base_url or "").rstrip("/")
        self.public_web_url = (public_web_url or "https://swimbuddz.com").rstrip("/")
        self.timeout = timeout

    async def _get_json(self, path: str) -> Optional[Any]:
        if not self.tool_base_url:
            return None
        url = f"{self.tool_base_url}{path}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    return resp.json()
                logger.warning("Tenant tool HTTP %s returned %s", url, resp.status_code)
        except Exception as exc:
            logger.warning("Tenant tool HTTP %s unavailable: %s", url, exc)
        return None

    async def get_live_academy_cohorts(
        self, *, location: Optional[str] = None, level: Optional[str] = None
    ) -> dict[str, Any]:
        """Project Academy-owned commercial facts for matching public cohorts."""
        rows = await self._get_json("/api/v1/academy/cohorts/enrollable")
        if not isinstance(rows, list):
            return {"source": "unavailable", "cohorts": [], "allowed_prices_ngn": []}

        items: list[dict[str, Any]] = []
        requested_level = _normalize_filter(level or "")
        for cohort in rows:
            program = cohort.get("program") or {}
            location_name = cohort.get("location_name") or ""
            location_address = cohort.get("location_address") or ""
            if not matches_academy_location(
                f"{location_name} {location_address}", location
            ):
                continue
            program_level = program.get("level") or ""
            normalized_level = _normalize_filter(program_level)
            if requested_level and not f"{normalized_level} ".startswith(
                f"{requested_level} "
            ):
                continue

            policy = cohort.get("effective_membership_policy")
            bridge_months = cohort.get("post_graduation_club_bridge_months") or 0
            items.append(
                {
                    "cohort_id": cohort.get("id"),
                    "name": cohort.get("name"),
                    "location": location_name or None,
                    "location_address": location_address or None,
                    "start_date": cohort.get("start_date"),
                    "end_date": cohort.get("end_date"),
                    "status": cohort.get("status"),
                    "is_full": cohort.get("is_full"),
                    "format": cohort.get("type"),
                    "level": program_level or None,
                    "tuition_ngn": cohort.get("effective_tuition_ngn"),
                    "membership_policy": policy,
                    "annual_community_membership_included": (
                        policy == "included" if policy is not None else None
                    ),
                    "post_graduation_club_bridge_months": bridge_months,
                }
            )
            if len(items) == 10:
                break

        return {
            "source": "live_api",
            "cohorts": items,
            "club_bridge_terms": (
                "Eligibility for paid Club sessions after graduation when configured."
            ),
            "allowed_prices_ngn": sorted(
                {
                    i["tuition_ngn"]
                    for i in items
                    if isinstance(i["tuition_ngn"], int) and i["tuition_ngn"] >= 0
                }
            ),
        }

    async def get_club_overview(
        self, *, location: Optional[str] = None
    ) -> dict[str, Any]:
        """Fetch live Club locations and plans from SwimBuddz API."""
        clubs_raw = await self._get_json("/api/v1/clubs/")
        plans_raw = await self._get_json("/api/v1/clubs/plans")

        live_source = isinstance(clubs_raw, list) and len(clubs_raw) > 0
        locations = (
            [str(c.get("name") or c.get("area") or "") for c in clubs_raw if c]
            if live_source
            else list(_SWIMBUDDZ_FALLBACK_CLUB["locations"])
        )
        plans = (
            [
                {
                    "name": p.get("name"),
                    "price_ngn": p.get("price_ngn") or p.get("amount_ngn"),
                    "billing_cycle": p.get("billing_cycle"),
                }
                for p in (plans_raw or [])
            ]
            if isinstance(plans_raw, list) and plans_raw
            else [{"name": "Quarterly Club Plan", "price_ngn": 42500}]
        )

        allowed_prices = {20000, 42500, 80000, 150000}
        for p in plans:
            if isinstance(p.get("price_ngn"), (int, float)) and p["price_ngn"] > 0:
                allowed_prices.add(int(p["price_ngn"]))

        return {
            "source": "live_api" if live_source else "canonical_fallback",
            "readiness_gate_required": True,
            "readiness_requirements": _SWIMBUDDZ_FALLBACK_CLUB[
                "readiness_requirements"
            ],
            "annual_community_membership_ngn": 20000,
            "locations": locations,
            "plans": plans,
            "allowed_prices_ngn": sorted(allowed_prices),
            "readiness_url": f"{self.public_web_url}/upgrade/club/readiness",
        }

    async def generate_tracked_link(
        self,
        *,
        destination: str,
        utm_campaign: str = "ig_sales_copilot",
        prospect_ref: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return a tracked deep link straight to the safe SwimBuddz onboarding path."""
        key = destination.strip().lower()
        path = _DESTINATION_PATHS.get(key, "/academy/programs")
        params: dict[str, str] = {
            "utm_source": "instagram_dm",
            "utm_medium": "sales_copilot",
            "utm_campaign": utm_campaign,
        }
        if prospect_ref:
            params["ref"] = prospect_ref[:40]
        url = f"{self.public_web_url}{path}?{urlencode(params)}"
        return {"destination": key, "url": url}


def get_tool_provider_for_tenant(
    *, tenant_slug: str, tool_adapter: str, tool_base_url: str, public_web_url: str
) -> TenantToolProvider:
    """Factory resolving the tenant's read-only tool connector."""
    if (
        tenant_slug == "swimbuddz"
        and tool_adapter == "swimbuddz_http"
        and tool_base_url.strip().rstrip("/")
        in {"", "http://localhost:8000", "http://gateway-service:8000"}
    ):
        settings = get_settings()
        tool_base_url = (
            settings.SALES_AGENT_SWIMBUDDZ_TOOL_BASE_URL or settings.GATEWAY_URL
        )
    return SwimBuddzHttpToolProvider(
        tool_base_url=tool_base_url,
        public_web_url=public_web_url,
    )
