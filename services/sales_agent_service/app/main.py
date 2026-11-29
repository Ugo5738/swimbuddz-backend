"""FastAPI entrypoint for the detachable Sales Agent Harness Service (port 8019)."""

from __future__ import annotations

from fastapi import FastAPI
from libs.common.error_handler import add_exception_handlers
from libs.common.health import register_health_check
from libs.common.middleware import add_observability_middleware
from services.sales_agent_service.routers.admin import router as admin_router
from services.sales_agent_service.routers.webhooks import router as webhooks_router


def create_app() -> FastAPI:
    """Create and configure the Sales Agent Harness FastAPI app."""
    app = FastAPI(
        title="Sales Agent Harness Service",
        version="0.1.0",
        description=(
            "Detachable, multi-tenant AI Sales Agent Harness (SwimBuddz = Tenant #1). "
            "See docs/design/SALES_AGENT_HARNESS_DESIGN.md and ADR-027."
        ),
    )

    add_observability_middleware(app, timing_name="sales_agent")
    add_exception_handlers(app)
    register_health_check(app, "sales_agent")

    # Meta webhook routes (Gateway: /api/v1/sales-agent/webhooks/* -> /webhooks/*)
    app.include_router(webhooks_router)
    # Admin Copilot Inbox routes (Gateway: /api/v1/sales-agent/admin/* -> /admin/*)
    app.include_router(admin_router)

    return app


app = create_app()
