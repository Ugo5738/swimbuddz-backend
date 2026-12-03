"""Authorization helpers for the private media vault."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from libs.auth.dependencies import is_admin_or_service
from libs.auth.models import AuthUser
from libs.common.datetime_utils import utc_now
from libs.common.service_client import get_member_by_auth_id, get_member_attendance
from services.media_service.models import (
    MediaVault,
    MediaVaultGrant,
    MediaVaultStandingGrant,
    MediaVaultAttendanceDeny,
)

ROLE_RANK = {"viewer": 0, "contributor": 1, "curator": 2, "admin": 3}


@dataclass(frozen=True)
class VaultActor:
    auth_id: uuid.UUID
    member_id: Optional[uuid.UUID]
    is_admin: bool


async def resolve_actor(user: AuthUser) -> VaultActor:
    try:
        auth_id = uuid.UUID(str(user.user_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authenticated user identifier",
        ) from exc
    admin = is_admin_or_service(user)
    member = await get_member_by_auth_id(str(user.user_id), calling_service="media")
    member_id = uuid.UUID(str(member["id"])) if member else None
    return VaultActor(auth_id=auth_id, member_id=member_id, is_admin=admin)


async def verified_attendee_role(
    db: AsyncSession, *, vault: MediaVault, actor: VaultActor
) -> Optional[str]:
    """Compute attendee access on demand; explicit denials override attendance."""
    if (
        not actor.member_id
        or not vault.session_id
        or vault.deleted_at
        or vault.status == "archived"
    ):
        return None
    if not vault.attendee_can_view:
        return None
    denied = await db.scalar(
        select(MediaVaultAttendanceDeny.id).where(
            MediaVaultAttendanceDeny.vault_id == vault.id,
            MediaVaultAttendanceDeny.member_id == actor.member_id,
        )
    )
    if denied:
        return None
    rows = await get_member_attendance(
        str(actor.member_id),
        session_ids=[str(vault.session_id)],
        calling_service="media",
    )
    if not any(
        row.get("status", "").lower() in {"present", "late"}
        and row.get("role", "swimmer").lower() == "swimmer"
        for row in rows
    ):
        return None
    return "contributor" if vault.attendee_can_contribute else "viewer"


async def active_standing_vault_role(
    db: AsyncSession,
    *,
    member_id: Optional[uuid.UUID],
    at: Optional[datetime] = None,
) -> Optional[str]:
    """Return the highest active standing role for a member across operational vaults."""
    if not member_id:
        return None
    now = at or utc_now()
    rows = await db.execute(
        select(MediaVaultStandingGrant.role).where(
            MediaVaultStandingGrant.member_id == member_id,
            MediaVaultStandingGrant.starts_at <= now,
            or_(
                MediaVaultStandingGrant.expires_at.is_(None),
                MediaVaultStandingGrant.expires_at >= now,
            ),
            MediaVaultStandingGrant.revoked_at.is_(None),
        )
    )
    roles = list(rows.scalars().all())
    if not roles:
        return None
    return max(roles, key=lambda role: ROLE_RANK.get(role, -1))


async def effective_vault_role(
    db: AsyncSession,
    *,
    vault_id: uuid.UUID,
    actor: VaultActor,
    at: Optional[datetime] = None,
    include_attendee: bool = True,
) -> Optional[str]:
    if actor.is_admin:
        return "admin"
    if not actor.member_id:
        return None
    now = at or utc_now()
    rows = await db.execute(
        select(MediaVaultGrant.role).where(
            MediaVaultGrant.vault_id == vault_id,
            MediaVaultGrant.member_id == actor.member_id,
            MediaVaultGrant.starts_at <= now,
            MediaVaultGrant.expires_at >= now,
            MediaVaultGrant.revoked_at.is_(None),
        )
    )
    roles = list(rows.scalars().all())
    vault = await db.get(MediaVault, vault_id)
    if (
        vault
        and vault.owner_member_id is None
        and vault.deleted_at is None
        and vault.status != "archived"
    ):
        standing_role = await active_standing_vault_role(
            db, member_id=actor.member_id, at=now
        )
        if standing_role:
            roles.append(standing_role)
    if roles:
        return max(roles, key=lambda role: ROLE_RANK.get(role, -1))
    if not vault or not include_attendee:
        return None
    return await verified_attendee_role(db, vault=vault, actor=actor)


async def require_vault_role(
    db: AsyncSession,
    *,
    vault: MediaVault,
    actor: VaultActor,
    minimum: str,
) -> str:
    role = await effective_vault_role(db, vault_id=vault.id, actor=actor)
    if vault.owner_member_id and actor.member_id == vault.owner_member_id and not role:
        role = "contributor"
    if not role or ROLE_RANK.get(role, -1) < ROLE_RANK[minimum]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"{minimum.capitalize()} vault access is required",
        )
    return role


async def require_upload_window(
    vault: MediaVault, *, bypass_time_window: bool = False
) -> None:
    now = utc_now()
    if vault.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Media vault not found")
    if vault.status == "archived":
        raise HTTPException(status_code=409, detail="This vault is archived")
    if bypass_time_window:
        return
    if now < vault.upload_opens_at:
        raise HTTPException(status_code=409, detail="The upload window is not open yet")
    if now > vault.upload_closes_at:
        raise HTTPException(status_code=409, detail="The upload window has closed")


async def get_vault_or_404(db: AsyncSession, vault_id: uuid.UUID) -> MediaVault:
    result = await db.execute(
        select(MediaVault).where(
            MediaVault.id == vault_id, MediaVault.deleted_at.is_(None)
        )
    )
    vault = result.scalar_one_or_none()
    if not vault:
        raise HTTPException(status_code=404, detail="Media vault not found")
    return vault
