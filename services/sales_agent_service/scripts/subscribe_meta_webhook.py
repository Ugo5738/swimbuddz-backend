"""One-shot CLI helper to subscribe & verify a Meta Page / Instagram account for webhooks.

Usage (Unified / Facebook Page-linked Business Portfolio — RECOMMENDED):
    python -m services.sales_agent_service.scripts.subscribe_meta_webhook \
        --page-id 107360787630178

Usage (Standalone Instagram Login):
    python -m services.sales_agent_service.scripts.subscribe_meta_webhook \
        --account-id 17841473496646479 \
        --host graph.instagram.com
"""

from __future__ import annotations

import argparse
import asyncio
from typing import Optional

import httpx
from libs.common.config import get_settings


async def _fetch_page_access_token(
    *,
    client: httpx.AsyncClient,
    host: str,
    version: str,
    page_id: str,
    system_user_token: str,
) -> str:
    """Exchange a Business System User token for a Page Access Token on `page_id`."""
    url = f"https://{host}/{version}/{page_id}"
    resp = await client.get(
        url,
        params={"fields": "id,name,access_token,instagram_business_account"},
        headers={"Authorization": f"Bearer {system_user_token}"},
    )
    print(f"GET /{page_id} -> HTTP {resp.status_code}")
    resp.raise_for_status()
    data = resp.json()
    ig_id = (data.get("instagram_business_account") or {}).get("id")
    print(f"Page: {data.get('name')} ({data.get('id')}), Linked IG ID: {ig_id}")
    page_token = data.get("access_token")
    if not page_token:
        raise RuntimeError(
            "Meta did not return a Page access_token; ensure the System User has "
            "pages_show_list + pages_read_engagement + Full Control on this Page."
        )
    return str(page_token)


async def subscribe_account(
    *,
    target_id: str,
    access_token: str,
    host: str = "graph.facebook.com",
    fields: str = "messages,messaging_postbacks,message_reactions",
    is_page: bool = False,
) -> dict:
    version = getattr(get_settings(), "META_GRAPH_API_VERSION", "v21.0")
    clean_host = host.rstrip("/")
    async with httpx.AsyncClient(timeout=20.0) as client:
        effective_token = access_token
        if is_page and clean_host == "graph.facebook.com":
            effective_token = await _fetch_page_access_token(
                client=client,
                host=clean_host,
                version=version,
                page_id=target_id,
                system_user_token=access_token,
            )

        url = f"https://{clean_host}/{version}/{target_id}/subscribed_apps"
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {effective_token}"},
            data={"subscribed_fields": fields},
        )
        print(
            f"POST /{target_id}/subscribed_apps -> HTTP {resp.status_code}: {resp.text}"
        )
        resp.raise_for_status()

        verify = await client.get(
            url,
            headers={"Authorization": f"Bearer {effective_token}"},
        )
        print(
            f"GET  /{target_id}/subscribed_apps -> HTTP {verify.status_code}: {verify.text}"
        )
        return resp.json()


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Subscribe a Meta Facebook Page or IG account to messaging webhooks."
    )
    parser.add_argument(
        "--page-id",
        default="",
        help="Linked Facebook Page ID (e.g. 107360787630178) — recommended on graph.facebook.com",
    )
    parser.add_argument(
        "--account-id",
        default=getattr(settings, "SWIMBUDDZ_IG_ACCOUNT_ID", ""),
        help="Numeric Instagram Account ID (used if --page-id is omitted)",
    )
    parser.add_argument(
        "--access-token",
        default=getattr(settings, "SWIMBUDDZ_IG_ACCESS_TOKEN", ""),
        help="System User or Instagram Access Token",
    )
    parser.add_argument(
        "--host",
        default="graph.facebook.com",
        choices=["graph.facebook.com", "graph.instagram.com"],
        help="Meta Graph API host (graph.facebook.com for Unified/FB Login, graph.instagram.com for IG Login)",
    )
    parser.add_argument(
        "--fields",
        default="messages,messaging_postbacks,message_reactions",
        help="Comma-separated webhook fields to subscribe",
    )
    args = parser.parse_args()
    target_id: Optional[str] = (args.page_id or "").strip() or (
        args.account_id or ""
    ).strip()
    if not target_id or not args.access_token:
        raise SystemExit(
            "Provide --page-id (recommended on graph.facebook.com) or --account-id, plus --access-token (or env vars)."
        )
    asyncio.run(
        subscribe_account(
            target_id=target_id,
            access_token=args.access_token,
            host=args.host,
            fields=args.fields,
            is_page=bool((args.page_id or "").strip()),
        )
    )


if __name__ == "__main__":
    main()
