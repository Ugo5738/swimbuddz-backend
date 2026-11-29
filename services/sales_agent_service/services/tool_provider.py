"""Tenant Tool Provider protocol + Tenant #1 SwimBuddz HTTP/MCP read-only adapter.

Strict detachment rule (`ADR-027`):
- ZERO imports from `services.academy_service`, `services.members_service`, or
  `services.sessions_service`.
- Live pricing, cohort availability, Club overview, and tracked deep links are
  fetched strictly over HTTP from `tenant.tool_base_url` (e.g. `http://gateway-service:8000`
  today, `https://api.swimbuddz.com` after detachment).
- Read-only catalog tools + tracked deep links only (NO `create_booking` or payment mutations).
"""

from __future__ import annotations

from typing import Any, Optional, Protocol
from urllib.parse import urlencode

import httpx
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


# Canonical baseline facts used ONLY as a clearly tagged fallback if the live
# HTTP catalog endpoint is unreachable during local dev / tests.
_SWIMBUDDZ_FALLBACK_COHORTS = [
    {
        "location": "Mainland (Festac / Ikeja / Yaba)",
        "program": "Beginner Freestyle Academy (12-session small-group cohort, 4-6 learners/coach)",
        "tuition_ngn": 165000,
        "membership_policy": "included",
        "format": "small_group_cohort",
    },
    {
        "location": "Victoria Island",
        "program": "Beginner Freestyle Academy (12-session small-group cohort, 4-6 learners/coach)",
        "tuition_ngn": 240000,
        "membership_policy": "included",
        "format": "small_group_cohort",
    },
    {
        "location": "Ikoyi",
        "program": "Beginner Freestyle Academy (12-session small-group cohort, 4-6 learners/coach)",
        "tuition_ngn": 300000,
        "membership_policy": "included",
        "format": "small_group_cohort",
    },
]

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
        """Fetch live enrollable Academy cohorts + published programs from SwimBuddz API."""
        cohorts_raw = await self._get_json("/api/v1/academy/cohorts/enrollable")
        if cohorts_raw is None:
            cohorts_raw = await self._get_json("/api/v1/academy/cohorts/open")

        live_source = isinstance(cohorts_raw, list) and len(cohorts_raw) > 0
        items: list[dict[str, Any]] = []

        if live_source:
            for c in cohorts_raw:
                loc_str = str(
                    c.get("location_name")
                    or c.get("location")
                    or c.get("pool_name")
                    or ""
                )
                if location and location.lower() not in loc_str.lower():
                    # Keep unfiltered if nothing matches later
                    pass
                price_override = c.get("price_override")
                price_ngn = (
                    int(price_override)
                    if isinstance(price_override, (int, float)) and price_override > 0
                    else None
                )
                items.append(
                    {
                        "cohort_id": str(c.get("id") or ""),
                        "name": c.get("name"),
                        "location": loc_str or "Lagos",
                        "start_date": c.get("start_date"),
                        "end_date": c.get("end_date"),
                        "capacity": c.get("capacity"),
                        "enrolled_count": c.get("enrolled_count"),
                        "tuition_ngn": price_ngn,
                        "status": c.get("status"),
                        "format": "small_group_cohort",
                    }
                )
        else:
            items = list(_SWIMBUDDZ_FALLBACK_COHORTS)

        if location:
            loc_low = location.lower().replace("_", " ")
            matched = [
                i
                for i in items
                if loc_low in str(i.get("location", "")).lower()
                or (
                    loc_low in {"vi", "victoria island"}
                    and "victoria island" in str(i.get("location", "")).lower()
                )
                or (
                    loc_low in {"mainland", "yaba", "ikeja", "festac", "ago"}
                    and any(
                        m in str(i.get("location", "")).lower()
                        for m in ("mainland", "yaba", "ikeja", "festac", "ago")
                    )
                )
            ]
            if matched:
                items = matched

        return {
            "source": "live_api" if live_source else "canonical_fallback",
            "group_format_policy": "All standard Academy seasonal intakes are small-group cohorts (4-6 learners per coach), not 1-on-1 private coaching.",
            "cohorts": items[:10],
            "allowed_prices_ngn": sorted(
                {
                    int(i["tuition_ngn"])
                    for i in items
                    if isinstance(i.get("tuition_ngn"), (int, float))
                    and i["tuition_ngn"] > 0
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
    *, tool_adapter: str, tool_base_url: str, public_web_url: str
) -> TenantToolProvider:
    """Factory resolving the tenant's read-only tool connector."""
    # All v1 tenants default to HTTP adapter; future adapters (e.g. `mcp_sse`, `shopify_http`)
    # plug cleanly here without modifying the harness loop.
    return SwimBuddzHttpToolProvider(
        tool_base_url=tool_base_url,
        public_web_url=public_web_url,
    )
