"""Universal Model Context Protocol (MCP) Streamable HTTP client (`ADR-027` v2).

Allows ANY onboarded tenant to plug in external read-only MCP servers
(Shopify MCP, Cal.com MCP, custom FastMCP servers, or self-hosted n8n 1.123+
MCP Server Trigger workflows) with zero harness code changes per brand.

Implements JSON-RPC 2.0 over Streamable HTTP:
- `initialize` (negotiates protocol version + optional `Mcp-Session-Id`)
- `tools/list` (discovers tool names, descriptions, and JSON input schemas)
- `tools/call` (invokes a tool and normalizes MCP `content[]` results)
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
from libs.common.logging import get_logger

logger = get_logger(__name__)

_MCP_PROTOCOL_VERSION = "2025-03-26"
_DEFAULT_TIMEOUT = 15.0


def validate_mcp_server_url(server_url: str) -> str:
    """Validate that an MCP server URL uses http(s) and has a host."""
    cleaned = (server_url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("MCP server URL must start with http:// or https://")
    return cleaned


def _build_mcp_headers(
    *,
    auth_header_name: str = "Authorization",
    auth_token: Optional[str] = None,
    session_id: Optional[str] = None,
) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    tok = (auth_token or "").strip()
    hdr = (auth_header_name or "Authorization").strip()
    if tok and hdr:
        if hdr.lower() == "authorization" and " " not in tok:
            headers[hdr] = f"Bearer {tok}"
        else:
            headers[hdr] = tok
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    return headers


def _parse_jsonrpc_response(resp: httpx.Response) -> dict[str, Any]:
    """Parse either plain JSON or Streamable-HTTP SSE (`data: {...}`) MCP responses."""
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype:
        last_payload: Optional[dict[str, Any]] = None
        for line in resp.text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            raw_json = line[5:].strip()
            if not raw_json or raw_json == "[DONE]":
                continue
            try:
                parsed = json.loads(raw_json)
                if isinstance(parsed, dict):
                    last_payload = parsed
                    if "result" in parsed or "error" in parsed:
                        return parsed
            except json.JSONDecodeError:
                continue
        if last_payload is not None:
            return last_payload
        raise ValueError("Empty SSE response from MCP server")

    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("MCP server returned non-object JSON-RPC response")
    return data


async def _mcp_rpc(
    client: httpx.AsyncClient,
    *,
    server_url: str,
    method: str,
    params: Optional[dict[str, Any]] = None,
    auth_header_name: str = "Authorization",
    auth_token: Optional[str] = None,
    session_id: Optional[str] = None,
) -> tuple[dict[str, Any], Optional[str]]:
    payload: dict[str, Any] = {
        "jsonrpc": "2.0",
        "id": uuid.uuid4().hex[:12],
        "method": method,
    }
    if params is not None:
        payload["params"] = params

    resp = await client.post(
        server_url,
        headers=_build_mcp_headers(
            auth_header_name=auth_header_name,
            auth_token=auth_token,
            session_id=session_id,
        ),
        json=payload,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"MCP HTTP {resp.status_code}: {resp.text[:300]}")
    next_session_id = resp.headers.get("mcp-session-id") or session_id
    body = _parse_jsonrpc_response(resp)
    if "error" in body and body["error"]:
        err = body["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise RuntimeError(f"MCP JSON-RPC error ({method}): {msg}")
    result = body.get("result")
    return (result if isinstance(result, dict) else {"value": result}), next_session_id


async def mcp_discover_tools(
    *,
    server_url: str,
    auth_header_name: str = "Authorization",
    auth_token: Optional[str] = None,
    allowed_tools: Optional[list[str]] = None,
    timeout: float = _DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """Run MCP `initialize` + `tools/list` and return normalized tool schemas."""
    url = validate_mcp_server_url(server_url)
    allow_set = {t.strip() for t in (allowed_tools or []) if t and t.strip()}

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        session_id: Optional[str] = None
        try:
            _, session_id = await _mcp_rpc(
                client,
                server_url=url,
                method="initialize",
                params={
                    "protocolVersion": _MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {
                        "name": "swimbuddz-sales-agent-harness",
                        "version": "2.0.0",
                    },
                },
                auth_header_name=auth_header_name,
                auth_token=auth_token,
            )
            # Best-effort `notifications/initialized` per MCP spec
            try:
                await client.post(
                    url,
                    headers=_build_mcp_headers(
                        auth_header_name=auth_header_name,
                        auth_token=auth_token,
                        session_id=session_id,
                    ),
                    json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                )
            except Exception:
                pass
        except Exception as exc:
            # Some lightweight MCP servers accept stateless `tools/list` directly.
            logger.debug("MCP initialize skipped/failed on %s: %s", url, exc)

        result, _ = await _mcp_rpc(
            client,
            server_url=url,
            method="tools/list",
            params={},
            auth_header_name=auth_header_name,
            auth_token=auth_token,
            session_id=session_id,
        )

    raw_tools = result.get("tools") or []
    normalized: list[dict[str, Any]] = []
    for item in raw_tools:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        if allow_set and name not in allow_set:
            continue
        schema = (
            item.get("inputSchema")
            or item.get("parameters")
            or {
                "type": "object",
                "properties": {},
            }
        )
        normalized.append(
            {
                "name": name,
                "description": str(item.get("description") or f"MCP tool {name}"),
                "parameters": schema,
            }
        )
    return normalized


async def mcp_call_tool(
    *,
    server_url: str,
    tool_name: str,
    arguments: Optional[dict[str, Any]] = None,
    auth_header_name: str = "Authorization",
    auth_token: Optional[str] = None,
    timeout: float = _DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Execute one MCP `tools/call` and return a JSON-serializable result dict."""
    url = validate_mcp_server_url(server_url)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        session_id: Optional[str] = None
        try:
            _, session_id = await _mcp_rpc(
                client,
                server_url=url,
                method="initialize",
                params={
                    "protocolVersion": _MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {
                        "name": "swimbuddz-sales-agent-harness",
                        "version": "2.0.0",
                    },
                },
                auth_header_name=auth_header_name,
                auth_token=auth_token,
            )
        except Exception:
            session_id = None

        result, _ = await _mcp_rpc(
            client,
            server_url=url,
            method="tools/call",
            params={"name": tool_name, "arguments": arguments or {}},
            auth_header_name=auth_header_name,
            auth_token=auth_token,
            session_id=session_id,
        )

    # Normalize standard MCP `content: [{"type": "text", "text": "..."}]` payloads
    if isinstance(result.get("structuredContent"), dict):
        return {
            "source": "mcp_live",
            **result["structuredContent"],
        }

    content_blocks = result.get("content")
    if isinstance(content_blocks, list):
        texts: list[str] = []
        for blk in content_blocks:
            if isinstance(blk, dict) and blk.get("type") == "text":
                texts.append(str(blk.get("text") or ""))
        joined = "\n".join(t for t in texts if t).strip()
        if joined:
            try:
                parsed = json.loads(joined)
                if isinstance(parsed, dict):
                    return {"source": "mcp_live", **parsed}
                return {"source": "mcp_live", "data": parsed}
            except json.JSONDecodeError:
                return {"source": "mcp_live", "text": joined[:4000]}
    return {"source": "mcp_live", "result": result}
