"""Request dependencies for the detachable multi-tenant Sales Agent Service."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from libs.auth.dependencies import require_admin
from libs.auth.models import AuthUser
from libs.common.config import get_settings
from services.sales_agent_service.app.db import get_sales_agent_db
from services.sales_agent_service.models import SalesOperator, SalesTenant
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

TENANT_ID_HEADER = "X-Sales-Agent-Tenant-Id"
TENANT_SLUG_HEADER = "X-Sales-Agent-Tenant-Slug"


async def resolve_active_tenant(
    request: Request,
    db: AsyncSession = Depends(get_sales_agent_db),
) -> SalesTenant:
    """Resolve the active tenant for an admin request.

    Resolution order:
    1. Explicit `X-Sales-Agent-Tenant-Id` UUID header
    2. Explicit `X-Sales-Agent-Tenant-Slug` header
    3. `SALES_AGENT_DEFAULT_TENANT_ID` env setting
    4. Sole active tenant fallback (auto-seeds SwimBuddz Tenant #1 if DB is empty)
    """
    raw_id = (
        request.headers.get(TENANT_ID_HEADER)
        or request.query_params.get("tenant_id")
        or ""
    ).strip()
    if raw_id:
        try:
            tid = uuid.UUID(raw_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{TENANT_ID_HEADER} must be a valid UUID.",
            ) from exc
        tenant = await db.scalar(
            select(SalesTenant).where(
                SalesTenant.id == tid, SalesTenant.is_active.is_(True)
            )
        )
        if not tenant:
            raise HTTPException(status_code=404, detail="Sales Agent tenant not found.")
        return tenant

    raw_slug = (request.headers.get(TENANT_SLUG_HEADER) or "").strip().lower()
    if raw_slug:
        tenant = await db.scalar(
            select(SalesTenant).where(
                SalesTenant.slug == raw_slug, SalesTenant.is_active.is_(True)
            )
        )
        if not tenant:
            raise HTTPException(status_code=404, detail="Sales Agent tenant not found.")
        return tenant

    env_default = (
        getattr(get_settings(), "SALES_AGENT_DEFAULT_TENANT_ID", "") or ""
    ).strip()
    if env_default:
        try:
            tid = uuid.UUID(env_default)
            tenant = await db.scalar(
                select(SalesTenant).where(
                    SalesTenant.id == tid, SalesTenant.is_active.is_(True)
                )
            )
            if tenant:
                return tenant
        except ValueError:
            pass

    tenants = list(
        (
            await db.scalars(
                select(SalesTenant)
                .where(SalesTenant.is_active.is_(True))
                .order_by(SalesTenant.created_at.asc())
            )
        ).all()
    )
    if len(tenants) == 0:
        from services.sales_agent_service.services.seed import (
            ensure_default_swimbuddz_tenant,
        )

        tenant = await ensure_default_swimbuddz_tenant(db)
        await db.commit()
        return tenant

    # Prefer Tenant #1 (`swimbuddz`) as graceful default when multiple brands exist
    # and the caller didn't pass an explicit tenant header.
    for t in tenants:
        if t.slug == "swimbuddz":
            return t
    return tenants[0]


async def require_sales_operator(
    current_user: AuthUser = Depends(require_admin),
    tenant: SalesTenant = Depends(resolve_active_tenant),
    db: AsyncSession = Depends(get_sales_agent_db),
) -> tuple[SalesOperator, SalesTenant]:
    """Authenticate an admin/operator and upsert their thin `sa_operators` row."""
    external_id = str(current_user.user_id)
    operator: Optional[SalesOperator] = await db.scalar(
        select(SalesOperator).where(
            SalesOperator.tenant_id == tenant.id,
            SalesOperator.external_auth_id == external_id,
        )
    )
    if operator is None:
        operator = SalesOperator(
            tenant_id=tenant.id,
            external_auth_id=external_id,
            email=(current_user.email or "admin@swimbuddz.com").lower(),
            display_name=current_user.email or "Operator",
            role="owner",
            is_active=True,
        )
        db.add(operator)
        await db.flush()
    if not operator.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operator account is deactivated for this tenant.",
        )
    return operator, tenant
