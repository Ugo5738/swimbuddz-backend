"""Tenant Tool Provider, Expanded SwimBuddz Live Catalog & Universal MCP Registry (`ADR-027` v2).

Strict detachment invariant:
- ZERO Python imports from `services.academy_service`, `services.members_service`,
  `services.sessions_service`, `services.pools_service`, or `services.store_service`.
- Live pricing, programs, cohorts, pools, Club plans, sessions, events, and store
  products are queried strictly over HTTP or MCP — never directly from other
  services' database tables.
- Multi-tenant growth uses **Model Context Protocol (MCP)** over Streamable HTTP
  (`sa_mcp_servers`) so Brand #2+ can connect Shopify, Cal.com, self-hosted n8n
  MCP Server Triggers, or custom FastMCP servers with zero code changes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional, Protocol
from urllib.parse import urlencode

import httpx
from libs.common.config import get_settings
from libs.common.logging import get_logger
from services.sales_agent_service.models import McpToolServer, SalesTenant
from services.sales_agent_service.services.knowledge_base import search_knowledge_base
from services.sales_agent_service.services.mcp_client import (
    mcp_call_tool,
    mcp_discover_tools,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


class TenantToolProvider(Protocol):
    """Narrow protocol implemented by built-in tenant catalog adapters."""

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


@dataclass
class ToolDescriptor:
    name: str
    description: str
    parameters: dict[str, Any]
    source: str  # "builtin" | "swimbuddz_http" | "mcp"
    server_name: Optional[str] = None

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


_SWIMBUDDZ_FALLBACK_CLUB = {
    "readiness_gate_required": True,
    "readiness_requirements": (
        "25m continuous swim + 30 seconds treading water (verified by short video "
        "upload or short in-pool assessment before Club checkout unlocks)."
    ),
    "annual_community_membership_ngn": 20000,
    "locations": ["Yaba", "Victoria Island", "Festac", "Ago"],
    "readiness_path": "/upgrade/club/readiness",
}

DEFAULT_SWIMBUDDZ_DESTINATIONS: dict[str, str] = {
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
    return " ".join(re.findall(r"[a-z0-9]+", (value or "").lower()))


def matches_academy_location(location: str, requested: str | None) -> bool:
    area = _normalize_filter(requested or "")
    if not area:
        return True
    normalized = f" {_normalize_filter(location)} "
    return any(
        f" {alias} " in normalized for alias in _ACADEMY_AREA_ALIASES.get(area, (area,))
    )


def _to_int_ngn(value: Any, *, from_kobo: bool = False) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num < 0:
        return None
    return int(round(num / 100.0)) if from_kobo else int(round(num))


class SwimBuddzHttpToolProvider:
    """Tenant #1 read-only HTTP catalog adapter targeting SwimBuddz's public API."""

    def __init__(
        self,
        *,
        tool_base_url: str,
        public_web_url: str = "https://swimbuddz.com",
        link_destinations: Optional[dict[str, str]] = None,
        timeout: float = 8.0,
    ) -> None:
        self.tool_base_url = (tool_base_url or "").rstrip("/")
        self.public_web_url = (public_web_url or "https://swimbuddz.com").rstrip("/")
        self.link_destinations = dict(
            link_destinations or DEFAULT_SWIMBUDDZ_DESTINATIONS
        )
        self.timeout = timeout

    async def _get_json(self, path: str) -> Optional[Any]:
        if not self.tool_base_url:
            return None
        url = f"{self.tool_base_url}{path}"
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, follow_redirects=True
            ) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    return resp.json()
                logger.warning("Tenant tool HTTP %s returned %s", url, resp.status_code)
        except Exception as exc:
            logger.warning("Tenant tool HTTP %s unavailable: %s", url, exc)
        return None

    def tool_descriptors(self) -> list[ToolDescriptor]:
        """Dynamic tool definitions exposed for SwimBuddz live catalog reads."""
        return [
            ToolDescriptor(
                name="list_academy_programs",
                description=(
                    "Fetch published SwimBuddz Academy programs (name, description, "
                    "duration in weeks, curriculum overview, level, and standard program "
                    "tuition). Use this when a prospect asks what SwimBuddz lessons/programs "
                    "are about or what programs typically cost. Always pair with "
                    "`get_live_academy_cohorts` for live open cohort intake dates and "
                    "location-specific cohort tuition."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "level": {
                            "type": "string",
                            "description": "Optional skill level filter (e.g. beginner, intermediate).",
                        },
                    },
                },
                source="swimbuddz_http",
            ),
            ToolDescriptor(
                name="get_live_academy_cohorts",
                description=(
                    "Fetch currently open/enrollable Academy cohorts with live start/end "
                    "dates, pool locations, cohort tuition, Community Membership policy, "
                    "and post-graduation Club bridge."
                ),
                parameters={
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
                source="swimbuddz_http",
            ),
            ToolDescriptor(
                name="list_pools",
                description=(
                    "Fetch active SwimBuddz Lagos partner pools with exact names, "
                    "areas (Victoria Island, Yaba, Festac, etc.), street addresses, "
                    "pool dimensions, and amenities (changing rooms, showers, lockers, "
                    "parking, lifeguard)."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "area": {
                            "type": "string",
                            "description": "Optional Lagos area filter (e.g. yaba, victoria island, festac, mainland, island).",
                        },
                    },
                },
                source="swimbuddz_http",
            ),
            ToolDescriptor(
                name="get_club_overview",
                description=(
                    "Fetch live SwimBuddz Club locations, quarterly Club plans & real fees, "
                    "annual Community Membership fee, and Club Readiness Assessment requirements."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "location": {
                            "type": "string",
                            "description": "Optional area filter (e.g. victoria island, festac, yaba).",
                        },
                    },
                },
                source="swimbuddz_http",
            ),
            ToolDescriptor(
                name="list_upcoming_sessions",
                description=(
                    "Fetch upcoming scheduled SwimBuddz sessions and community events "
                    "(dates, pools, session types, fees when applicable)."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "location": {
                            "type": "string",
                            "description": "Optional pool or area filter.",
                        },
                        "session_type": {
                            "type": "string",
                            "description": "Optional filter (e.g. community, club, cohort_class, event).",
                        },
                    },
                },
                source="swimbuddz_http",
            ),
            ToolDescriptor(
                name="search_store_products",
                description=(
                    "Search the live SwimBuddz Store catalog (beginner starter kits, "
                    "swimsuits, swim caps, goggles, kickboards) with exact Naira prices "
                    "and direct product links."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Optional keyword (e.g. starter kit, goggles, cap, swimsuit).",
                        },
                    },
                },
                source="swimbuddz_http",
            ),
        ]

    async def list_academy_programs(
        self, *, level: Optional[str] = None
    ) -> dict[str, Any]:
        """Fetch live published Academy programs & curriculum overview."""
        rows = await self._get_json("/api/v1/academy/programs")
        if not isinstance(rows, list):
            return {"source": "unavailable", "programs": [], "allowed_prices_ngn": []}

        req_level = _normalize_filter(level or "")
        programs: list[dict[str, Any]] = []
        allowed: set[int] = set()
        for prog in rows:
            if not isinstance(prog, dict):
                continue
            if prog.get("is_published") is False:
                continue
            prog_level = str(prog.get("level") or "")
            norm_level = _normalize_filter(prog_level)
            if req_level and not f"{norm_level} ".startswith(f"{req_level} "):
                continue

            std_price = _to_int_ngn(prog.get("price_amount"))
            if std_price is not None:
                allowed.add(std_price)
            weeks_raw = (prog.get("curriculum_json") or {}).get("weeks") or []
            week_themes = [
                f"Week {w.get('week')}: {w.get('theme')}"
                for w in weeks_raw[:12]
                if isinstance(w, dict) and w.get("theme")
            ]
            slug = prog.get("slug") or ""
            programs.append(
                {
                    "name": prog.get("name"),
                    "slug": slug,
                    "description": (prog.get("description") or "")[:600],
                    "level": prog_level or None,
                    "duration_weeks": prog.get("duration_weeks"),
                    "standard_program_tuition_ngn": std_price,
                    "currency": prog.get("currency") or "NGN",
                    "membership_policy": prog.get("membership_policy"),
                    "curriculum_highlights": week_themes,
                    "program_url": (
                        f"{self.public_web_url}/academy/programs/{slug}"
                        if slug
                        else f"{self.public_web_url}/academy/programs"
                    ),
                }
            )
            if len(programs) == 10:
                break

        return {
            "source": "live_api",
            "programs": programs,
            "note": (
                "Standard program tuition is catalog baseline; cohort-specific "
                "dates and location pricing are confirmed only when an open cohort "
                "exists in `get_live_academy_cohorts`."
            ),
            "allowed_prices_ngn": sorted(allowed),
        }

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

    async def list_pools(self, *, area: Optional[str] = None) -> dict[str, Any]:
        """Fetch live active SwimBuddz partner pools and addresses."""
        raw = await self._get_json("/api/v1/pools")
        rows = raw.get("items") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return {"source": "unavailable", "pools": []}

        pools: list[dict[str, Any]] = []
        for pool in rows:
            if not isinstance(pool, dict) or pool.get("is_active") is False:
                continue
            searchable = f"{pool.get('name') or ''} {pool.get('location_area') or ''} {pool.get('address') or ''}"
            if not matches_academy_location(searchable, area):
                continue
            amenities = [
                label
                for key, label in (
                    ("has_changing_rooms", "changing rooms"),
                    ("has_showers", "showers"),
                    ("has_lockers", "lockers"),
                    ("has_parking", "parking"),
                    ("has_lifeguard", "lifeguard"),
                )
                if pool.get(key)
            ]
            pools.append(
                {
                    "name": pool.get("name"),
                    "area": pool.get("location_area"),
                    "address": pool.get("address"),
                    "indoor_outdoor": pool.get("indoor_outdoor"),
                    "pool_length_m": pool.get("pool_length_m"),
                    "depth_min_m": pool.get("depth_min_m"),
                    "depth_max_m": pool.get("depth_max_m"),
                    "amenities": amenities,
                }
            )
            if len(pools) == 12:
                break

        return {
            "source": "live_api",
            "pools": pools,
            "pools_url": f"{self.public_web_url}/pools",
        }

    async def get_club_overview(
        self, *, location: Optional[str] = None
    ) -> dict[str, Any]:
        """Fetch live Club locations and quarterly plans (kobo -> NGN) from SwimBuddz API."""
        clubs_raw = await self._get_json("/api/v1/clubs/")
        plans_raw = await self._get_json("/api/v1/clubs/plans")

        live_source = isinstance(clubs_raw, list) and len(clubs_raw) > 0
        clubs: list[dict[str, Any]] = []
        if live_source:
            for c in clubs_raw:
                if not isinstance(c, dict) or c.get("is_active") is False:
                    continue
                searchable = f"{c.get('name') or ''} {c.get('location') or ''}"
                if not matches_academy_location(searchable, location):
                    continue
                clubs.append(
                    {
                        "name": c.get("name"),
                        "location": c.get("location"),
                        "default_session_day": c.get("default_session_day"),
                        "default_session_time": c.get("default_session_time"),
                        "description": (c.get("description") or "")[:240],
                    }
                )
        locations = (
            [str(c.get("name") or c.get("location") or "") for c in clubs]
            if clubs
            else list(_SWIMBUDDZ_FALLBACK_CLUB["locations"])
        )

        plans: list[dict[str, Any]] = []
        allowed_prices: set[int] = {20000}
        if isinstance(plans_raw, list) and plans_raw:
            for p in plans_raw:
                if not isinstance(p, dict):
                    continue
                if location and not matches_academy_location(
                    str(p.get("name") or ""), location
                ):
                    continue
                club_ngn = _to_int_ngn(p.get("club_fee_kobo"), from_kobo=True)
                if club_ngn is None:
                    club_ngn = _to_int_ngn(p.get("price_ngn") or p.get("amount_ngn"))
                exp_ngn = _to_int_ngn(
                    p.get("community_experience_fee_kobo"), from_kobo=True
                )
                if club_ngn is not None:
                    allowed_prices.add(club_ngn)
                if exp_ngn is not None:
                    allowed_prices.add(exp_ngn)
                    if club_ngn is not None:
                        allowed_prices.add(club_ngn + exp_ngn)
                plans.append(
                    {
                        "name": p.get("name"),
                        "billing_cycle": p.get("billing_cycle"),
                        "club_fee_ngn": club_ngn,
                        "community_experience_fee_ngn": exp_ngn,
                        "sessions_included": p.get("sessions_included"),
                        "currency": p.get("currency") or "NGN",
                    }
                )
        else:
            allowed_prices.update({42500, 80000, 150000})

        return {
            "source": "live_api" if live_source else "canonical_fallback",
            "readiness_gate_required": True,
            "readiness_requirements": _SWIMBUDDZ_FALLBACK_CLUB[
                "readiness_requirements"
            ],
            "annual_community_membership_ngn": 20000,
            "clubs": clubs,
            "locations": locations,
            "plans": plans,
            "allowed_prices_ngn": sorted(allowed_prices),
            "readiness_url": f"{self.public_web_url}/upgrade/club/readiness",
        }

    async def list_upcoming_sessions(
        self,
        *,
        location: Optional[str] = None,
        session_type: Optional[str] = None,
    ) -> dict[str, Any]:
        """Fetch upcoming SwimBuddz sessions and community events."""
        sessions_raw = await self._get_json("/api/v1/sessions")
        events_raw = await self._get_json("/api/v1/events")

        req_type = _normalize_filter(session_type or "")
        sessions_out: list[dict[str, Any]] = []
        allowed_prices: set[int] = set()
        if isinstance(sessions_raw, list):
            for s in sessions_raw:
                if not isinstance(s, dict):
                    continue
                if str(s.get("status") or "").lower() not in {"scheduled", "published"}:
                    continue
                loc_str = f"{s.get('location_name') or ''} {s.get('location_address') or ''} {s.get('location') or ''}"
                if not matches_academy_location(loc_str, location):
                    continue
                stype = str(s.get("session_type") or "")
                if req_type and req_type not in _normalize_filter(stype):
                    continue
                for fee_key in ("pool_fee", "guest_fee", "community_dropin_fee"):
                    val = _to_int_ngn(s.get(fee_key))
                    if val is not None:
                        allowed_prices.add(val)
                sessions_out.append(
                    {
                        "title": s.get("title"),
                        "session_type": stype,
                        "location_name": s.get("location_name") or s.get("location"),
                        "starts_at": s.get("starts_at"),
                        "ends_at": s.get("ends_at"),
                        "pool_fee_ngn": _to_int_ngn(s.get("pool_fee")),
                        "allows_community_dropins": s.get("allows_community_dropins"),
                    }
                )
                if len(sessions_out) == 8:
                    break

        events_out: list[dict[str, Any]] = []
        if isinstance(events_raw, list):
            for ev in events_raw[:6]:
                if not isinstance(ev, dict):
                    continue
                events_out.append(
                    {
                        "title": ev.get("title"),
                        "description": (ev.get("description") or "")[:240],
                        "start_time": ev.get("start_time"),
                        "location": ev.get("location"),
                    }
                )

        return {
            "source": (
                "live_api"
                if (isinstance(sessions_raw, list) or isinstance(events_raw, list))
                else "unavailable"
            ),
            "sessions": sessions_out,
            "events": events_out,
            "allowed_prices_ngn": sorted(allowed_prices),
            "sessions_url": f"{self.public_web_url}/account/swims",
        }

    async def search_store_products(
        self, *, query: Optional[str] = None
    ) -> dict[str, Any]:
        """Search live SwimBuddz Store products with exact Naira prices."""
        raw = await self._get_json("/api/v1/store/products")
        rows = raw.get("items") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            return {"source": "unavailable", "products": [], "allowed_prices_ngn": []}

        q_tokens = set(re.findall(r"[a-z0-9]+", (query or "").lower()))
        scored: list[tuple[int, dict[str, Any]]] = []
        for prod in rows:
            if not isinstance(prod, dict):
                continue
            text = f"{prod.get('name') or ''} {prod.get('description') or ''} {prod.get('slug') or ''}".lower()
            if q_tokens:
                hits = sum(1 for t in q_tokens if t in text)
                if hits == 0:
                    continue
            else:
                hits = 1
            scored.append((hits, prod))

        scored.sort(key=lambda item: item[0], reverse=True)
        products: list[dict[str, Any]] = []
        allowed: set[int] = set()
        for _, prod in scored[:8]:
            price_ngn = _to_int_ngn(prod.get("base_price_ngn"))
            compare_ngn = _to_int_ngn(prod.get("compare_at_price_ngn"))
            if price_ngn is not None:
                allowed.add(price_ngn)
            if compare_ngn is not None:
                allowed.add(compare_ngn)
            slug = prod.get("slug") or ""
            products.append(
                {
                    "name": prod.get("name"),
                    "slug": slug,
                    "price_ngn": price_ngn,
                    "compare_at_price_ngn": compare_ngn,
                    "description": (prod.get("description") or "")[:300],
                    "product_url": (
                        f"{self.public_web_url}/store/products/{slug}"
                        if slug
                        else f"{self.public_web_url}/store"
                    ),
                }
            )

        return {
            "source": "live_api",
            "products": products,
            "allowed_prices_ngn": sorted(allowed),
            "store_url": f"{self.public_web_url}/store",
        }

    async def generate_tracked_link(
        self,
        *,
        destination: str,
        utm_campaign: str = "ig_sales_copilot",
        prospect_ref: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return a tracked deep link straight to the safe onboarding path."""
        key = (destination or "").strip().lower()
        path = self.link_destinations.get(key) or (
            key
            if key.startswith("/")
            else next(iter(self.link_destinations.values()), "/")
        )
        params: dict[str, str] = {
            "utm_source": "instagram_dm",
            "utm_medium": "sales_copilot",
            "utm_campaign": utm_campaign,
        }
        if prospect_ref:
            params["ref"] = prospect_ref[:40]
        url = (
            path
            if path.startswith(("http://", "https://"))
            else f"{self.public_web_url}{path}"
        )
        sep = "&" if "?" in url else "?"
        return {"destination": key, "url": f"{url}{sep}{urlencode(params)}"}

    async def execute_adapter_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> Optional[dict[str, Any]]:
        if name == "list_academy_programs":
            return await self.list_academy_programs(level=arguments.get("level"))
        if name == "get_live_academy_cohorts":
            return await self.get_live_academy_cohorts(
                location=arguments.get("location"),
                level=arguments.get("level"),
            )
        if name == "list_pools":
            return await self.list_pools(area=arguments.get("area"))
        if name == "get_club_overview":
            return await self.get_club_overview(location=arguments.get("location"))
        if name == "list_upcoming_sessions":
            return await self.list_upcoming_sessions(
                location=arguments.get("location"),
                session_type=arguments.get("session_type"),
            )
        if name == "search_store_products":
            return await self.search_store_products(query=arguments.get("query"))
        if name == "generate_tracked_link":
            return await self.generate_tracked_link(
                destination=str(arguments.get("destination") or "register"),
                utm_campaign=str(arguments.get("utm_campaign") or "ig_sales_copilot"),
                prospect_ref=arguments.get("prospect_ref"),
            )
        return None


class CompositeToolRegistry:
    """Unified per-tenant tool registry combining Built-in KB + Adapter + External MCP."""

    def __init__(
        self,
        *,
        tenant: SalesTenant,
        db: Optional[AsyncSession] = None,
        swimbuddz_adapter: Optional[SwimBuddzHttpToolProvider] = None,
        mcp_servers: Optional[list[McpToolServer]] = None,
    ) -> None:
        self.tenant = tenant
        self.db = db
        self.swimbuddz_adapter = swimbuddz_adapter
        self.mcp_servers = list(mcp_servers or [])
        self._descriptors: list[ToolDescriptor] = []
        self._mcp_dispatch: dict[str, tuple[McpToolServer, str]] = {}
        self._build_descriptors()

    def _destinations_map(self) -> dict[str, str]:
        custom = dict(self.tenant.link_destinations_json or {})
        if custom:
            return custom
        if self.tenant.tool_adapter == "swimbuddz_http":
            return dict(DEFAULT_SWIMBUDDZ_DESTINATIONS)
        return {"website": "/"}

    def _build_descriptors(self) -> None:
        used_names: set[str] = set()
        descriptors: list[ToolDescriptor] = []

        # 1. Universal built-in tools (EVERY brand gets these automatically)
        dest_keys = list(self._destinations_map().keys())
        builtin_specs = [
            ToolDescriptor(
                name="search_knowledge_base",
                description=(
                    f"Search {self.tenant.name}'s Knowledge Base (FAQs, program guides, "
                    "locations, policies, product info, and imported web pages). Call this "
                    "whenever answering brand knowledge, FAQ, policy, or general offering questions."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Natural-language search query.",
                        },
                        "category": {
                            "type": "string",
                            "description": "Optional category filter (e.g. faq, programs, locations, policies, website).",
                        },
                    },
                    "required": ["query"],
                },
                source="builtin",
            ),
            ToolDescriptor(
                name="generate_tracked_link",
                description=(
                    f"Generate a tracked deep link for {self.tenant.name} so the prospect "
                    "can register, browse offerings, or complete checkout safely."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "destination": {
                            "type": "string",
                            "enum": dest_keys,
                        },
                    },
                    "required": ["destination"],
                },
                source="builtin",
            ),
            ToolDescriptor(
                name="update_lead_facts",
                description=(
                    "Persist newly learned structured facts about this prospect "
                    "(e.g. location, level/interest, goal, objection, stage)."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "location": {"type": "string"},
                        "swim_level": {"type": "string"},
                        "interest": {"type": "string"},
                        "goal": {"type": "string"},
                        "objection": {"type": "string"},
                        "stage": {"type": "string"},
                    },
                },
                source="builtin",
            ),
            ToolDescriptor(
                name="request_human_escalation",
                description=(
                    "Flag this thread for urgent human owner handling (bank receipts, "
                    "custom payment plans, complaints, refunds, medical/safety issues, "
                    "or corporate inquiries)."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "reason": {"type": "string"},
                        "urgency": {"type": "string", "enum": ["normal", "high"]},
                    },
                    "required": ["reason"],
                },
                source="builtin",
            ),
        ]
        for spec in builtin_specs:
            descriptors.append(spec)
            used_names.add(spec.name)

        # 2. Built-in SwimBuddz live catalog tools (ONLY when tenant uses swimbuddz_http)
        if self.swimbuddz_adapter is not None:
            for spec in self.swimbuddz_adapter.tool_descriptors():
                if spec.name not in used_names:
                    descriptors.append(spec)
                    used_names.add(spec.name)

        # 3. Dynamically discovered external MCP tools for this tenant
        for server in self.mcp_servers:
            if not server.is_active:
                continue
            allow_set = {
                t.strip() for t in (server.allowed_tools_json or []) if t and t.strip()
            }
            server_slug = (
                re.sub(r"[^a-z0-9]+", "_", server.name.lower()).strip("_") or "mcp"
            )
            for raw_tool in server.cached_tools_json or []:
                if not isinstance(raw_tool, dict):
                    continue
                orig_name = str(raw_tool.get("name") or "").strip()
                if not orig_name:
                    continue
                if allow_set and orig_name not in allow_set:
                    continue
                safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", orig_name)
                if safe_name in used_names:
                    safe_name = f"{server_slug}__{safe_name}"[:64]
                if safe_name in used_names:
                    continue
                descriptors.append(
                    ToolDescriptor(
                        name=safe_name,
                        description=str(
                            raw_tool.get("description")
                            or f"MCP tool {orig_name} from {server.name}"
                        ),
                        parameters=raw_tool.get("parameters")
                        or {"type": "object", "properties": {}},
                        source="mcp",
                        server_name=server.name,
                    )
                )
                used_names.add(safe_name)
                self._mcp_dispatch[safe_name] = (server, orig_name)

        self._descriptors = descriptors

    def list_tool_descriptors(self) -> list[dict[str, Any]]:
        return [
            {
                "name": d.name,
                "description": d.description,
                "source": d.source,
                "server_name": d.server_name,
                "parameters": d.parameters,
            }
            for d in self._descriptors
        ]

    def openai_tool_schemas(self) -> list[dict[str, Any]]:
        return [d.to_openai_schema() for d in self._descriptors]

    async def generate_tracked_link(
        self,
        *,
        destination: str,
        utm_campaign: str = "ig_sales_copilot",
        prospect_ref: Optional[str] = None,
    ) -> dict[str, Any]:
        dests = self._destinations_map()
        key = (destination or "").strip().lower()
        path = dests.get(key) or (
            key if key.startswith("/") else next(iter(dests.values()), "/")
        )
        base = (self.tenant.public_web_url or "https://swimbuddz.com").rstrip("/")
        url = path if path.startswith(("http://", "https://")) else f"{base}{path}"
        params: dict[str, str] = {
            "utm_source": "instagram_dm",
            "utm_medium": "sales_copilot",
            "utm_campaign": utm_campaign,
        }
        if prospect_ref:
            params["ref"] = prospect_ref[:40]
        sep = "&" if "?" in url else "?"
        return {"destination": key, "url": f"{url}{sep}{urlencode(params)}"}

    async def get_live_academy_cohorts(
        self, *, location: Optional[str] = None, level: Optional[str] = None
    ) -> dict[str, Any]:
        if self.swimbuddz_adapter is not None:
            return await self.swimbuddz_adapter.get_live_academy_cohorts(
                location=location, level=level
            )
        return {"source": "unavailable", "cohorts": [], "allowed_prices_ngn": []}

    async def get_club_overview(
        self, *, location: Optional[str] = None
    ) -> dict[str, Any]:
        if self.swimbuddz_adapter is not None:
            return await self.swimbuddz_adapter.get_club_overview(location=location)
        return {"source": "unavailable", "locations": [], "plans": []}

    async def execute_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Dispatch any built-in, SwimBuddz adapter, or external MCP tool call."""
        if name == "search_knowledge_base":
            if self.db is None:
                return {"source": "knowledge_base", "results": []}
            hits = await search_knowledge_base(
                self.db,
                tenant_id=self.tenant.id,
                query=str(arguments.get("query") or ""),
                category=arguments.get("category"),
                limit=5,
            )
            return {"source": "knowledge_base", "results": hits}

        if name == "generate_tracked_link":
            return await self.generate_tracked_link(
                destination=str(arguments.get("destination") or "website"),
                utm_campaign=str(arguments.get("utm_campaign") or "ig_sales_copilot"),
                prospect_ref=arguments.get("prospect_ref"),
            )

        if self.swimbuddz_adapter is not None:
            adapter_res = await self.swimbuddz_adapter.execute_adapter_tool(
                name, arguments
            )
            if adapter_res is not None:
                return adapter_res

        if name in self._mcp_dispatch:
            server, orig_tool_name = self._mcp_dispatch[name]
            try:
                return await mcp_call_tool(
                    server_url=server.server_url,
                    tool_name=orig_tool_name,
                    arguments=arguments,
                    auth_header_name=server.auth_header_name,
                    auth_token=server.auth_token,
                )
            except Exception as exc:
                logger.warning(
                    "MCP tool %s (%s) failed: %s", orig_tool_name, server.name, exc
                )
                return {
                    "source": "mcp_error",
                    "server": server.name,
                    "error": str(exc)[:240],
                }

        return {"status": "unknown_tool", "name": name}


def get_tool_provider_for_tenant(
    *,
    tenant_slug: str,
    tool_adapter: str,
    tool_base_url: str,
    public_web_url: str,
    link_destinations: Optional[dict[str, str]] = None,
) -> SwimBuddzHttpToolProvider:
    """Factory resolving the built-in HTTP tool connector (legacy & SwimBuddz fast path)."""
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
        link_destinations=link_destinations,
    )


async def build_tool_registry_for_tenant(
    db: AsyncSession, tenant: SalesTenant
) -> CompositeToolRegistry:
    """Build a complete per-tenant CompositeToolRegistry (Built-in + Adapter + MCP)."""
    adapter: Optional[SwimBuddzHttpToolProvider] = None
    if tenant.tool_adapter == "swimbuddz_http":
        adapter = get_tool_provider_for_tenant(
            tenant_slug=tenant.slug,
            tool_adapter=tenant.tool_adapter,
            tool_base_url=tenant.tool_base_url,
            public_web_url=tenant.public_web_url,
            link_destinations=dict(tenant.link_destinations_json or {}) or None,
        )

    mcp_servers = list(
        (
            await db.scalars(
                select(McpToolServer)
                .where(
                    McpToolServer.tenant_id == tenant.id,
                    McpToolServer.is_active.is_(True),
                )
                .order_by(McpToolServer.created_at.asc())
            )
        ).all()
    )

    # Best-effort lazy discovery if an active MCP server has never been synced yet
    for srv in mcp_servers:
        if not srv.cached_tools_json:
            try:
                srv.cached_tools_json = await mcp_discover_tools(
                    server_url=srv.server_url,
                    auth_header_name=srv.auth_header_name,
                    auth_token=srv.auth_token,
                    allowed_tools=list(srv.allowed_tools_json or []),
                )
                srv.last_error = None
            except Exception as exc:
                srv.last_error = str(exc)[:400]

    return CompositeToolRegistry(
        tenant=tenant,
        db=db,
        swimbuddz_adapter=adapter,
        mcp_servers=mcp_servers,
    )
