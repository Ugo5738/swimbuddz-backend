"""Detachable, multi-tenant AI Sales Agent Harness service (port 8019).

SwimBuddz is strictly Tenant #1. Zero imports from other `services/*` packages;
all business catalog reads go through per-tenant HTTP/MCP tool adapters.
"""
