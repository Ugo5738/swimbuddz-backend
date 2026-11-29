"""One-shot CLI helper to subscribe a Meta Instagram Business account to webhooks.

Usage:
    python -m services.sales_agent_service.scripts.subscribe_meta_webhook \
        --account-id <SWIMBUDDZ_IG_ACCOUNT_ID> \
        --access-token <SWIMBUDDZ_IG_ACCESS_TOKEN> \
        --host graph.facebook.com
"""

from __future__ import annotations

import argparse
import asyncio

import httpx
from libs.common.config import get_settings


async def subscribe_account(
    *,
    account_id: str,
    access_token: str,
    host: str = "graph.facebook.com",
    fields: str = "messages,messaging_postbacks,message_reactions",
) -> dict:
    version = getattr(get_settings(), "META_GRAPH_API_VERSION", "v21.0")
    url = f"https://{host.rstrip('/')}/{version}/{account_id}/subscribed_apps"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {access_token}"},
            data={"subscribed_fields": fields},
        )
        print(f"HTTP {resp.status_code}: {resp.text}")
        resp.raise_for_status()
        return resp.json()


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Subscribe an IG account to Meta webhooks."
    )
    parser.add_argument(
        "--account-id",
        default=getattr(settings, "SWIMBUDDZ_IG_ACCOUNT_ID", ""),
        help="Numeric Instagram Account ID (or Page ID for Facebook Login)",
    )
    parser.add_argument(
        "--access-token",
        default=getattr(settings, "SWIMBUDDZ_IG_ACCESS_TOKEN", ""),
        help="Long-lived Instagram / Business Integration Access Token",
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
    if not args.account_id or not args.access_token:
        raise SystemExit(
            "Both --account-id and --access-token (or env vars) are required."
        )
    asyncio.run(
        subscribe_account(
            account_id=args.account_id,
            access_token=args.access_token,
            host=args.host,
            fields=args.fields,
        )
    )


if __name__ == "__main__":
    main()
