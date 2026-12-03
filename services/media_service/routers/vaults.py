"""Private, session/date-specific media vault API."""

from __future__ import annotations

import hashlib
import math
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import PurePath
from typing import Literal, Optional

from arq import create_pool
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import (
    Float,
    String,
    and_,
    asc,
    case,
    cast,
    desc,
    false,
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession

from libs.auth.dependencies import get_current_user, require_admin
from libs.auth.models import AuthUser
from libs.common.arq_config import get_redis_settings
from libs.common.config import get_settings
from libs.common.datetime_utils import utc_now
from libs.common.logging import get_logger
from libs.common.service_client import (
    dispatch_notification,
    get_member_attendance,
    get_members_bulk,
    get_sessions_by_ids,
    search_members,
)
from libs.db.session import get_async_db
from services.media_service.models import (
    Album,
    AlbumItem,
    AlbumType,
    MediaAccessLogEvent,
    MediaAccessLogObject,
    MediaItem,
    MediaItemMemberShare,
    MediaItemFeaturedMember,
    MediaTakedownRequest,
    MediaTransferLog,
    MediaType,
    MediaUploadBatch,
    MediaVault,
    MediaVaultExport,
    MediaVaultGrant,
    MediaVaultStandingGrant,
    MediaVaultAttendanceDeny,
    MediaVaultClip,
    MediaVaultGuestLink,
)
from services.media_service.schemas import (
    BandwidthSummary,
    BulkReviewRequest,
    BulkVaultGrantCreate,
    BulkVaultGrantResponse,
    CuratorMemberOption,
    DownloadAuthorizationResponse,
    ExportCreate,
    ExportResponse,
    GuestLinkCreate,
    GuestLinkResponse,
    GuestVaultResponse,
    MultipartCompleteRequest,
    MultipartInitiateRequest,
    MultipartInitiateResponse,
    MultipartSignPartsRequest,
    MultipartSignPartsResponse,
    MemberVideoShareRequest,
    MediaAssignmentRequest,
    MediaAssignmentResponse,
    MemberVideoShareResponse,
    MemberVideoItem,
    MemberVideosResponse,
    SessionMediaPolicyUpdate,
    StandingGrantCreate,
    StandingGrantResponse,
    ClipCreate,
    ClipResponse,
    PublishRequest,
    ReviewUpdate,
    TakedownCreate,
    TakedownResolve,
    TakedownResponse,
    TransferCompletionRequest,
    UploadBatchCreate,
    UploadBatchResponse,
    VaultAssignmentSummaryResponse,
    VaultCreate,
    VaultGrantCreate,
    VaultGrantResponse,
    VaultListResponse,
    VaultMediaListResponse,
    VaultMediaDeleteRequest,
    VaultMediaDeleteResponse,
    VaultMediaResponse,
    VaultResponse,
    VaultUpdate,
    AttendanceAccessChange,
    PersonalCollectionCreate,
    PersonalCollectionUpdate,
    PersonalMediaShareUpdate,
)
from services.media_service.services.storage import (
    AWS_REGION,
    BucketType,
    recommended_multipart_part_size,
    storage_service,
)
from services.media_service.services.audit import write_audit
from services.media_service.services.vault_grants import (
    ensure_contributor_window,
    notify_vault_access,
    sync_volunteer_grants as sync_vault_volunteer_grants,
)
from services.media_service.services.vault_templates import (
    DEFAULT_MEDIA_VAULT_CHECKLIST,
    DEFAULT_MEDIA_VAULT_CONSENT_NOTICE,
    MEDIA_VAULT_UPLOAD_WINDOW_HOURS,
    default_media_coverage_settings,
)
from services.media_service.services.vault_access import (
    ROLE_RANK,
    VaultActor,
    active_standing_vault_role,
    effective_vault_role,
    get_vault_or_404,
    require_upload_window,
    require_vault_role,
    resolve_actor,
    verified_attendee_role,
)

router = APIRouter(prefix="/media/vaults", tags=["media-vaults"])
settings = get_settings()
logger = get_logger(__name__)
_redis_pool = None
_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._()\- ]+")
_SUPPORTED_FALLBACK_EXTENSIONS = {
    ".heic",
    ".heif",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".tif",
    ".tiff",
    ".mov",
    ".mp4",
    ".m4v",
    ".avi",
    ".mkv",
}


async def _get_redis_pool():
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = await create_pool(get_redis_settings())
    return _redis_pool


def _safe_filename(filename: str) -> str:
    basename = PurePath(filename.replace("\\", "/")).name.strip()
    cleaned = _FILENAME_SAFE.sub("_", basename)[:240]
    return cleaned or f"upload-{uuid.uuid4()}"


def _canonical_private_url(key: str) -> str:
    return (
        f"https://{storage_service.bucket_private}.s3.{AWS_REGION}."
        f"amazonaws.com/{key}"
    )


def _media_type_for(content_type: str, filename: str) -> MediaType:
    normalized = content_type.split(";", 1)[0].lower()
    if normalized.startswith("image/"):
        return MediaType.IMAGE
    if normalized.startswith("video/"):
        return MediaType.VIDEO
    extension = PurePath(filename.lower()).suffix
    if normalized == "application/octet-stream" and extension in {
        ".mov",
        ".mp4",
        ".m4v",
        ".avi",
        ".mkv",
    }:
        return MediaType.VIDEO
    if normalized == "application/octet-stream" and extension in (
        _SUPPORTED_FALLBACK_EXTENSIONS - {".mov", ".mp4", ".m4v", ".avi", ".mkv"}
    ):
        return MediaType.IMAGE
    raise HTTPException(
        status_code=415,
        detail="Only full-quality image and video originals are accepted",
    )


def _request_metadata(request: Request) -> tuple[Optional[str], Optional[str]]:
    forwarded = request.headers.get("x-forwarded-for")
    ip = forwarded.split(",", 1)[0].strip() if forwarded else None
    if not ip and request.client:
        ip = request.client.host
    return ip, request.headers.get("user-agent")


_SESSION_LOCATION_AREA_LABELS = {
    "rowe_park_pool": "Yaba",
    "sunfit_pool": "Ago",
    "federal_palace_pool": "Victoria Island",
    "open_water": "Open Water",
}

_KNOWN_LOCATION_AREAS = (
    ("yaba", "Yaba"),
    ("rowe park", "Yaba"),
    ("victoria island", "Victoria Island"),
    ("federal palace", "Victoria Island"),
    (" vi ", "Victoria Island"),
    ("ago", "Ago"),
    ("sunfit", "Ago"),
    ("festac", "Festac"),
    ("lekki", "Lekki"),
    ("ikoyi", "Ikoyi"),
    ("ikeja", "Ikeja"),
    ("surulere", "Surulere"),
    ("open water", "Open Water"),
)


def _programme_label_for(session_type: Optional[str], *, vault: MediaVault) -> str:
    normalized = (session_type or "").strip().lower()
    if normalized in {"cohort_class", "academy"}:
        return "Academy"
    if normalized == "club":
        return "Club"
    if normalized == "community":
        return "Community"
    if normalized == "event" or vault.event_id is not None:
        return "Event"
    title_low = (vault.title or "").lower()
    if any(
        word in title_low
        for word in ("academy", "cohort", "beginner", "freestyle class", "accelerated")
    ):
        return "Academy"
    if "club" in title_low:
        return "Club"
    if "community" in title_low:
        return "Community"
    return "Session" if vault.session_id is not None else "Standalone"


def _location_area_for(
    *,
    location_enum: Optional[str],
    location_name: Optional[str],
    location_address: Optional[str] = None,
    title: Optional[str] = None,
) -> Optional[str]:
    enum_key = (location_enum or "").strip().lower()
    if enum_key in _SESSION_LOCATION_AREA_LABELS:
        return _SESSION_LOCATION_AREA_LABELS[enum_key]
    haystack = f" {location_name or ''} {location_address or ''} {title or ''} ".lower()
    for needle, area in _KNOWN_LOCATION_AREAS:
        if needle in haystack:
            return area
    return (location_name or "").strip() or None


async def _load_vault_session_context(
    vaults: list[MediaVault],
) -> dict[uuid.UUID, dict[str, Optional[str]]]:
    """Resolve session_type, programme_label, location_area, and cohort_id in at most one batch call."""
    missing_session_ids: list[str] = []
    for vault in vaults:
        if not vault.session_id:
            continue
        cfg = vault.settings_json or {}
        if not cfg.get("session_type"):
            missing_session_ids.append(str(vault.session_id))
    sessions_by_id: dict[str, dict] = {}
    if missing_session_ids:
        unique_ids = list(dict.fromkeys(missing_session_ids))
        for offset in range(0, len(unique_ids), 200):
            try:
                rows = await get_sessions_by_ids(
                    unique_ids[offset : offset + 200], calling_service="media"
                )
                for row in rows:
                    sessions_by_id[str(row["id"])] = row
            except Exception:
                logger.warning(
                    "Could not enrich media vault list with session context",
                    exc_info=True,
                )
                break
    context: dict[uuid.UUID, dict[str, Optional[str]]] = {}
    for vault in vaults:
        cfg = vault.settings_json or {}
        session_row = (
            sessions_by_id.get(str(vault.session_id), {}) if vault.session_id else {}
        )
        session_type = (
            cfg.get("session_type")
            or session_row.get("session_type")
            or ("event" if vault.event_id else None)
        )
        location_enum = cfg.get("session_location") or session_row.get("location")
        location_name = vault.location_name or session_row.get("location_name")
        location_address = cfg.get("location_address") or session_row.get(
            "location_address"
        )
        cohort_id = cfg.get("cohort_id") or session_row.get("cohort_id")
        context[vault.id] = {
            "session_type": str(session_type) if session_type else None,
            "programme_label": _programme_label_for(
                str(session_type) if session_type else None, vault=vault
            ),
            "location_area": _location_area_for(
                location_enum=str(location_enum) if location_enum else None,
                location_name=str(location_name) if location_name else None,
                location_address=str(location_address) if location_address else None,
                title=vault.title,
            ),
            "location_name": str(location_name) if location_name else None,
            "cohort_id": str(cohort_id) if cohort_id else None,
        }
    return context


def _parse_optional_uuid(raw: Optional[str]) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def _apply_label_mutations(
    existing: Optional[list[str]],
    *,
    replace: Optional[list[str]] = None,
    add_labels: Optional[list[str]] = None,
    remove_labels: Optional[list[str]] = None,
) -> list[str]:
    """Apply replace, add, and/or remove label mutations case-insensitively."""
    current = list(replace if replace is not None else (existing or []))
    if remove_labels:
        remove_keys = {label.casefold() for label in remove_labels}
        current = [label for label in current if label.casefold() not in remove_keys]
    if add_labels:
        seen = {label.casefold() for label in current}
        for label in add_labels:
            if label.casefold() not in seen and len(current) < 20:
                current.append(label)
                seen.add(label.casefold())
    return current[:20]


async def _vault_response(
    db: AsyncSession, vault: MediaVault, actor: VaultActor
) -> VaultResponse:
    counts = await db.execute(
        select(
            func.count(MediaItem.id),
            func.count(case((MediaItem.review_status == "unreviewed", MediaItem.id))),
            func.count(case((MediaItem.media_type == MediaType.VIDEO, MediaItem.id))),
            func.count(case((MediaItem.media_type == MediaType.IMAGE, MediaItem.id))),
            func.count(case((MediaItem.review_status == "shortlisted", MediaItem.id))),
            func.count(
                case(
                    (
                        MediaItem.review_status.in_(["approved", "published"]),
                        MediaItem.id,
                    )
                )
            ),
            func.count(
                case(
                    (
                        and_(
                            MediaItem.review_status.in_(["approved", "published"]),
                            MediaItem.consent_status == "cleared",
                        ),
                        MediaItem.id,
                    )
                )
            ),
        ).where(
            MediaItem.vault_id == vault.id,
            MediaItem.soft_deleted_at.is_(None),
            MediaItem.processing_status == "ready",
        )
    )
    (
        item_count,
        pending_count,
        video_count,
        photo_count,
        shortlisted_count,
        approved_count,
        social_ready_count,
    ) = counts.one()
    assigned_role = await effective_vault_role(
        db, vault_id=vault.id, actor=actor, include_attendee=False
    )
    is_assigned = bool(
        actor.is_admin or assigned_role in {"contributor", "curator", "admin"}
    )
    role = assigned_role or await verified_attendee_role(db, vault=vault, actor=actor)
    if vault.owner_member_id == actor.member_id:
        role = role or "contributor"
    ctx = (await _load_vault_session_context([vault])).get(vault.id, {})
    response = VaultResponse.model_validate(vault)
    return response.model_copy(
        update={
            "effective_role": role,
            "is_assigned": is_assigned,
            "location_name": vault.location_name or ctx.get("location_name"),
            "item_count": int(item_count or 0),
            "pending_review_count": int(pending_count or 0),
            "video_count": int(video_count or 0),
            "photo_count": int(photo_count or 0),
            "shortlisted_count": int(shortlisted_count or 0),
            "approved_count": int(approved_count or 0),
            "social_ready_count": int(social_ready_count or 0),
            "session_type": ctx.get("session_type"),
            "programme_label": ctx.get("programme_label"),
            "location_area": ctx.get("location_area"),
            "cohort_id": _parse_optional_uuid(ctx.get("cohort_id")),
        }
    )


async def _vault_list_responses(
    db: AsyncSession, vaults: list[MediaVault], actor: VaultActor
) -> list[VaultResponse]:
    """Fetch list counters, session context, and effective roles in batches."""
    if not vaults:
        return []
    ids = [vault.id for vault in vaults]
    rows = await db.execute(
        select(
            MediaItem.vault_id,
            func.count(MediaItem.id),
            func.count(case((MediaItem.review_status == "unreviewed", MediaItem.id))),
            func.count(case((MediaItem.media_type == MediaType.VIDEO, MediaItem.id))),
            func.count(case((MediaItem.media_type == MediaType.IMAGE, MediaItem.id))),
            func.count(case((MediaItem.review_status == "shortlisted", MediaItem.id))),
            func.count(
                case(
                    (
                        MediaItem.review_status.in_(["approved", "published"]),
                        MediaItem.id,
                    )
                )
            ),
            func.count(
                case(
                    (
                        and_(
                            MediaItem.review_status.in_(["approved", "published"]),
                            MediaItem.consent_status == "cleared",
                        ),
                        MediaItem.id,
                    )
                )
            ),
        )
        .where(
            MediaItem.vault_id.in_(ids),
            MediaItem.soft_deleted_at.is_(None),
            MediaItem.processing_status == "ready",
        )
        .group_by(MediaItem.vault_id)
    )
    counts = {
        vault_id: (
            int(total or 0),
            int(pending or 0),
            int(videos or 0),
            int(photos or 0),
            int(shortlisted or 0),
            int(approved or 0),
            int(social_ready or 0),
        )
        for vault_id, total, pending, videos, photos, shortlisted, approved, social_ready in rows
    }
    roles: dict[uuid.UUID, str] = {}
    standing_role: Optional[str] = None
    if not actor.is_admin and actor.member_id:
        now = utc_now()
        rows = await db.execute(
            select(MediaVaultGrant.vault_id, MediaVaultGrant.role).where(
                MediaVaultGrant.vault_id.in_(ids),
                MediaVaultGrant.member_id == actor.member_id,
                MediaVaultGrant.revoked_at.is_(None),
                MediaVaultGrant.starts_at <= now,
                MediaVaultGrant.expires_at >= now,
            )
        )
        for vault_id, role in rows:
            if ROLE_RANK.get(role, 0) > ROLE_RANK.get(roles.get(vault_id), -1):
                roles[vault_id] = role
        standing_role = await active_standing_vault_role(
            db, member_id=actor.member_id, at=now
        )
    session_context = await _load_vault_session_context(vaults)
    results: list[VaultResponse] = []
    for vault in vaults:
        if actor.is_admin:
            resolved_role: Optional[str] = "admin"
        else:
            resolved_role = roles.get(vault.id)
            if (
                standing_role
                and vault.owner_member_id is None
                and vault.status != "archived"
                and ROLE_RANK.get(standing_role, -1)
                > ROLE_RANK.get(resolved_role or "", -1)
            ):
                resolved_role = standing_role
        (
            total_c,
            pending_c,
            video_c,
            photo_c,
            shortlisted_c,
            approved_c,
            social_ready_c,
        ) = counts.get(vault.id, (0, 0, 0, 0, 0, 0, 0))
        ctx = session_context.get(vault.id, {})
        results.append(
            VaultResponse.model_validate(vault).model_copy(
                update={
                    "effective_role": resolved_role,
                    "is_assigned": bool(
                        actor.is_admin
                        or resolved_role in {"contributor", "curator", "admin"}
                    ),
                    "location_name": vault.location_name or ctx.get("location_name"),
                    "item_count": total_c,
                    "pending_review_count": pending_c,
                    "video_count": video_c,
                    "photo_count": photo_c,
                    "shortlisted_count": shortlisted_c,
                    "approved_count": approved_c,
                    "social_ready_count": social_ready_c,
                    "session_type": ctx.get("session_type"),
                    "programme_label": ctx.get("programme_label"),
                    "location_area": ctx.get("location_area"),
                    "cohort_id": _parse_optional_uuid(ctx.get("cohort_id")),
                }
            )
        )
    return results


async def _media_response(
    item: MediaItem, *, featured_member_ids: Optional[list[uuid.UUID]] = None
) -> VaultMediaResponse:
    """Attach short-lived URLs only for small, explicitly-built derivatives."""
    response = VaultMediaResponse.model_validate(item)
    ttl = settings.MEDIA_VAULT_SIGNED_URL_TTL_SECONDS
    preview_url = None
    thumbnail_url = None
    if item.proxy_object_key:
        preview_url = await storage_service.generate_presigned_url(
            item.proxy_object_key, BucketType.PRIVATE, ttl
        )
    if item.thumbnail_object_key:
        thumbnail_url = await storage_service.generate_presigned_url(
            item.thumbnail_object_key, BucketType.PRIVATE, ttl
        )
        if item.media_type == MediaType.IMAGE:
            preview_url = thumbnail_url
    metadata = dict(item.metadata_info or {})
    if item.processing_status != "ready":
        preview_status = "unavailable"
    elif item.media_type == MediaType.VIDEO and metadata.get("proxy_status") in {
        "pending",
        "processing",
    }:
        preview_status = str(metadata["proxy_status"])
        preview_url = None
    elif preview_url:
        preview_status = "ready"
    elif thumbnail_url:
        preview_status = "thumbnail_ready"
    else:
        preview_status = str(
            metadata.get("thumbnail_status")
            or metadata.get("proxy_status")
            or "pending"
        )
    return response.model_copy(
        update={
            "source_media_id": item.source_media_id,
            "preview_url": preview_url,
            "thumbnail_url": thumbnail_url,
            "preview_status": preview_status,
            "duration_seconds": metadata.get("duration_seconds"),
            "labels": list(item.vault_labels or []),
            "featured_member_ids": list(featured_member_ids or []),
            "session_visibility": item.session_visibility,
            "allow_member_clips": bool(item.allow_member_clips),
            "allow_member_downloads": bool(item.allow_member_downloads),
        }
    )


async def _enqueue_default_thumbnail(item: MediaItem) -> None:
    """Queue a thumbnail and (for videos) a browser-ready proxy after upload."""

    pool = await _get_redis_pool()
    await pool.enqueue_job(
        "task_build_vault_preview",
        str(item.id),
        item.media_type == MediaType.VIDEO,
        _queue_name="arq:media",
    )


async def _guest_link_or_404(
    db: AsyncSession, token: str, *, require_active: bool = True
) -> MediaVaultGuestLink:
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    result = await db.execute(
        select(MediaVaultGuestLink)
        .join(MediaVault, MediaVault.id == MediaVaultGuestLink.vault_id)
        .where(
            MediaVaultGuestLink.token_hash == token_hash,
            MediaVault.deleted_at.is_(None),
        )
    )
    link = result.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=404, detail="Upload link not found")
    if require_active and (link.revoked_at or link.expires_at < utc_now()):
        raise HTTPException(status_code=410, detail="This upload link has expired")
    return link


async def _batch_for_actor(
    db: AsyncSession,
    batch_id: uuid.UUID,
    *,
    actor: Optional[VaultActor] = None,
    guest_link: Optional[MediaVaultGuestLink] = None,
) -> MediaUploadBatch:
    result = await db.execute(
        select(MediaUploadBatch).where(MediaUploadBatch.id == batch_id)
    )
    batch = result.scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Upload batch not found")
    if guest_link:
        if batch.guest_link_id != guest_link.id:
            raise HTTPException(
                status_code=403, detail="Upload link cannot use this batch"
            )
    elif actor:
        vault = await get_vault_or_404(db, batch.vault_id)
        role = await effective_vault_role(db, vault_id=vault.id, actor=actor)
        owns_batch = (
            actor.member_id is not None and batch.uploader_member_id == actor.member_id
        )
        if not actor.is_admin and not owns_batch and ROLE_RANK.get(role or "", 0) < 2:
            raise HTTPException(status_code=403, detail="Batch access denied")
    return batch


async def _create_batch(
    db: AsyncSession,
    *,
    vault: MediaVault,
    payload: UploadBatchCreate,
    auth_id: Optional[uuid.UUID],
    member_id: Optional[uuid.UUID],
    guest_link: Optional[MediaVaultGuestLink],
    bypass_upload_window: bool = False,
) -> MediaUploadBatch:
    await require_upload_window(vault, bypass_time_window=bypass_upload_window)
    if payload.expected_bytes > vault.max_total_bytes - vault.used_bytes:
        raise HTTPException(status_code=413, detail="Vault storage allowance exceeded")
    if guest_link and payload.expected_bytes > (
        guest_link.max_total_bytes - guest_link.used_bytes
    ):
        raise HTTPException(status_code=413, detail="Upload-link allowance exceeded")
    batch = MediaUploadBatch(
        vault_id=vault.id,
        uploader_member_id=member_id,
        uploader_auth_id=auth_id,
        guest_link_id=guest_link.id if guest_link else None,
        expected_files=payload.expected_files,
        expected_bytes=payload.expected_bytes,
        consent_attested_at=utc_now(),
        consent_attestation_text=payload.consent_attestation_text,
        checklist_completed=payload.checklist_completed,
        notes=payload.notes,
    )
    db.add(batch)
    await db.commit()
    await db.refresh(batch)
    return batch


async def _initiate_upload(
    db: AsyncSession,
    *,
    batch: MediaUploadBatch,
    payload: MultipartInitiateRequest,
    uploader_id: uuid.UUID,
    actor_member_id: Optional[uuid.UUID],
    request: Request,
    bypass_upload_window: bool = False,
) -> MultipartInitiateResponse:
    vault = await db.scalar(
        select(MediaVault).where(MediaVault.id == batch.vault_id).with_for_update()
    )
    if not vault:
        raise HTTPException(status_code=404, detail="Media vault not found")
    await require_upload_window(vault, bypass_time_window=bypass_upload_window)
    if batch.status != "open":
        raise HTTPException(status_code=409, detail="Upload batch is not open")
    if payload.size_bytes > vault.max_file_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds this vault's {vault.max_file_bytes}-byte limit",
        )
    pending = await db.scalar(
        select(func.coalesce(func.sum(MediaItem.size_bytes), 0)).where(
            MediaItem.vault_id == vault.id,
            MediaItem.processing_status == "uploading",
        )
    )
    if (
        vault.used_bytes + int(pending or 0) + payload.size_bytes
        > vault.max_total_bytes
    ):
        raise HTTPException(status_code=413, detail="Vault storage allowance exceeded")
    batch_totals = await db.execute(
        select(
            func.coalesce(func.sum(MediaItem.size_bytes), 0),
            func.count(MediaItem.id),
        ).where(
            MediaItem.upload_batch_id == batch.id,
            MediaItem.processing_status.in_(["uploading", "ready"]),
        )
    )
    batch_declared, batch_item_count = batch_totals.one()
    if int(batch_declared or 0) + payload.size_bytes > batch.expected_bytes:
        raise HTTPException(
            status_code=413,
            detail="File exceeds the upload batch's declared byte allowance",
        )
    if int(batch_item_count or 0) >= batch.expected_files:
        raise HTTPException(
            status_code=409,
            detail="Upload batch already has its declared number of files",
        )
    if batch.guest_link_id:
        guest_link = await db.scalar(
            select(MediaVaultGuestLink)
            .where(MediaVaultGuestLink.id == batch.guest_link_id)
            .with_for_update()
        )
        if not guest_link or guest_link.revoked_at or guest_link.expires_at < utc_now():
            raise HTTPException(
                status_code=410, detail="Upload link is no longer active"
            )
        guest_pending = await db.scalar(
            select(func.coalesce(func.sum(MediaItem.size_bytes), 0))
            .join(
                MediaUploadBatch,
                MediaUploadBatch.id == MediaItem.upload_batch_id,
            )
            .where(
                MediaUploadBatch.guest_link_id == guest_link.id,
                MediaItem.processing_status == "uploading",
            )
        )
        if (
            guest_link.used_bytes + int(guest_pending or 0) + payload.size_bytes
            > guest_link.max_total_bytes
        ):
            raise HTTPException(
                status_code=413, detail="Upload-link allowance exceeded"
            )
    if batch.completed_files >= batch.expected_files:
        raise HTTPException(
            status_code=409, detail="Batch file count is already complete"
        )

    source_session_id = vault.session_id
    if payload.session_id:
        if vault.session_id and payload.session_id != vault.session_id:
            raise HTTPException(
                status_code=422, detail="Recording must belong to its assigned session"
            )
        if not vault.session_id:
            if (
                not batch.uploader_member_id
                or vault.owner_member_id != batch.uploader_member_id
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Only your own uploads can be linked to a session",
                )
            attendance = await get_member_attendance(
                str(batch.uploader_member_id),
                session_ids=[str(payload.session_id)],
                calling_service="media",
            )
            if not any(
                row.get("status", "").lower() in {"present", "late"}
                for row in attendance
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Only attended sessions can be linked to a personal upload",
                )
        source_session_id = payload.session_id

    media_type = _media_type_for(payload.content_type, payload.filename)
    filename = _safe_filename(payload.filename)
    media_id = uuid.uuid4()
    key = (
        f"vaults/{vault.capture_date.isoformat()}/{vault.id}/"
        f"originals/{media_id}/{filename}"
    )
    upload_id = await storage_service.create_multipart_upload(
        file_key=key,
        content_type=payload.content_type,
        download_name=filename,
        metadata={
            "vault-id": str(vault.id),
            "media-item-id": str(media_id),
            "original-filename": filename[:128],
        },
    )
    duplicate_id = None
    if payload.client_fingerprint:
        duplicate_id = await db.scalar(
            select(MediaItem.id)
            .where(
                MediaItem.vault_id == vault.id,
                MediaItem.client_fingerprint == payload.client_fingerprint,
                MediaItem.size_bytes == payload.size_bytes,
                MediaItem.processing_status == "ready",
                MediaItem.soft_deleted_at.is_(None),
            )
            .limit(1)
        )
    item = MediaItem(
        id=media_id,
        media_type=media_type,
        file_url=_canonical_private_url(key),
        thumbnail_url=None,
        uploaded_by=uploader_id,
        vault_id=vault.id,
        source_session_id=source_session_id,
        upload_batch_id=batch.id,
        object_key=key,
        bucket_type=BucketType.PRIVATE.value,
        original_filename=filename,
        content_type=payload.content_type,
        size_bytes=payload.size_bytes,
        client_fingerprint=payload.client_fingerprint,
        checksum_sha256=payload.checksum_sha256,
        multipart_upload_id=upload_id,
        captured_at=payload.captured_at,
        processing_status="uploading",
        review_status="unreviewed",
        consent_status="unreviewed",
        vault_labels=payload.labels,
        session_visibility=vault.default_session_visibility,
        allow_member_clips=vault.default_allow_member_clips,
        allow_member_downloads=vault.default_allow_member_downloads,
        duplicate_of_id=duplicate_id,
        is_processed=True,
        metadata_info={"original_preserved": True, "auto_transcoded": False},
    )
    ip, user_agent = _request_metadata(request)
    db.add(item)
    db.add(
        MediaTransferLog(
            vault_id=vault.id,
            media_item_id=media_id,
            object_key=key,
            actor_id=uploader_id,
            actor_member_id=actor_member_id,
            transfer_type="original",
            direction="upload",
            delivery_method="s3_multipart",
            bytes_authorized=payload.size_bytes,
            ip_address=ip,
            user_agent=user_agent,
            metadata_json={"batch_id": str(batch.id)},
        )
    )
    try:
        await db.commit()
    except Exception:
        await storage_service.abort_multipart_upload(file_key=key, upload_id=upload_id)
        raise

    part_size = recommended_multipart_part_size(payload.size_bytes)
    return MultipartInitiateResponse(
        media_item_id=media_id,
        object_key=key,
        upload_id=upload_id,
        part_size=part_size,
        part_count=math.ceil(payload.size_bytes / part_size),
        expires_in_seconds=settings.MEDIA_VAULT_MULTIPART_URL_TTL_SECONDS,
        duplicate_of_id=duplicate_id,
    )


async def _upload_item_for_batch(
    db: AsyncSession, item_id: uuid.UUID, batch: MediaUploadBatch
) -> MediaItem:
    result = await db.execute(
        select(MediaItem).where(
            MediaItem.id == item_id,
            MediaItem.upload_batch_id == batch.id,
            MediaItem.soft_deleted_at.is_(None),
        )
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Upload item not found")
    return item


async def _sign_parts(
    item: MediaItem, payload: MultipartSignPartsRequest
) -> MultipartSignPartsResponse:
    if item.processing_status != "uploading" or not item.multipart_upload_id:
        raise HTTPException(status_code=409, detail="Upload is not active")
    part_size = recommended_multipart_part_size(int(item.size_bytes or 0))
    part_count = math.ceil(int(item.size_bytes or 0) / part_size)
    unique_parts = sorted(set(payload.part_numbers))
    if any(number < 1 or number > part_count for number in unique_parts):
        raise HTTPException(status_code=422, detail="Invalid multipart part number")
    parts = await storage_service.sign_multipart_parts(
        file_key=item.object_key,
        upload_id=item.multipart_upload_id,
        part_numbers=unique_parts,
        expiration=settings.MEDIA_VAULT_MULTIPART_URL_TTL_SECONDS,
    )
    return MultipartSignPartsResponse(
        parts=parts,
        expires_in_seconds=settings.MEDIA_VAULT_MULTIPART_URL_TTL_SECONDS,
    )


async def _complete_upload(
    db: AsyncSession,
    *,
    item: MediaItem,
    batch: MediaUploadBatch,
    payload: MultipartCompleteRequest,
    guest_link: Optional[MediaVaultGuestLink] = None,
) -> VaultMediaResponse:
    await get_vault_or_404(db, batch.vault_id)
    if item.processing_status == "ready":
        return await _media_response(item)
    if item.processing_status != "uploading" or not item.multipart_upload_id:
        raise HTTPException(status_code=409, detail="Upload is not active")
    sorted_parts = sorted(payload.parts, key=lambda part: part.part_number)
    if len({part.part_number for part in sorted_parts}) != len(sorted_parts):
        raise HTTPException(status_code=422, detail="Duplicate part numbers")
    await storage_service.complete_multipart_upload(
        file_key=item.object_key,
        upload_id=item.multipart_upload_id,
        parts=[
            {"PartNumber": part.part_number, "ETag": part.etag} for part in sorted_parts
        ],
    )
    metadata = await storage_service.head_object(item.object_key, BucketType.PRIVATE)
    actual_size = int(metadata["size_bytes"])
    if actual_size != item.size_bytes:
        item.processing_status = "failed"
        await db.commit()
        raise HTTPException(
            status_code=409,
            detail="Uploaded object size did not match the declared original",
        )

    locked_batch = await db.scalar(
        select(MediaUploadBatch)
        .where(MediaUploadBatch.id == batch.id)
        .with_for_update()
    )
    if not locked_batch:
        raise HTTPException(status_code=409, detail="Upload batch no longer exists")
    batch = locked_batch
    item.processing_status = "ready"
    item.multipart_upload_id = None
    item.metadata_info = {
        **(item.metadata_info or {}),
        "etag": metadata.get("etag"),
        "original_preserved": True,
        "auto_transcoded": False,
        "thumbnail_status": "pending",
        **({"proxy_status": "pending"} if item.media_type == MediaType.VIDEO else {}),
    }
    batch.completed_files += 1
    batch.completed_bytes += actual_size
    if batch.completed_files >= batch.expected_files:
        batch.status = "complete"
    vault = await db.scalar(
        select(MediaVault).where(MediaVault.id == batch.vault_id).with_for_update()
    )
    if not vault or vault.deleted_at is not None:
        raise HTTPException(status_code=409, detail="Media vault no longer exists")
    vault.used_bytes += actual_size
    if guest_link:
        locked_link = await db.scalar(
            select(MediaVaultGuestLink)
            .where(MediaVaultGuestLink.id == guest_link.id)
            .with_for_update()
        )
        if locked_link:
            locked_link.used_bytes += actual_size
    transfer = await db.scalar(
        select(MediaTransferLog)
        .where(
            MediaTransferLog.media_item_id == item.id,
            MediaTransferLog.direction == "upload",
        )
        .order_by(desc(MediaTransferLog.created_at))
        .limit(1)
    )
    if transfer:
        transfer.status = "completed"
        transfer.bytes_transferred = actual_size
        transfer.measurement_source = "s3_head"
        transfer.completed_at = utc_now()
    await db.commit()
    await db.refresh(item)
    try:
        await _enqueue_default_thumbnail(item)
    except Exception:
        # A derivative must never make a successful original upload fail. The
        # item list retries missing thumbnails when a curator opens the vault.
        logger.exception("Could not queue default vault thumbnail for %s", item.id)
        metadata = dict(item.metadata_info or {})
        metadata["thumbnail_status"] = "failed"
        if item.media_type == MediaType.VIDEO:
            metadata["proxy_status"] = "failed"
        item.metadata_info = metadata
        await db.commit()
    if batch.status == "complete":
        now = utc_now()
        curator_ids = set(
            (
                await db.execute(
                    select(MediaVaultGrant.member_id).where(
                        MediaVaultGrant.vault_id == vault.id,
                        MediaVaultGrant.role.in_(["curator", "admin"]),
                        MediaVaultGrant.revoked_at.is_(None),
                        MediaVaultGrant.starts_at <= now,
                        MediaVaultGrant.expires_at >= now,
                    )
                )
            )
            .scalars()
            .all()
        )
        if vault.owner_member_id is None and vault.status != "archived":
            standing_ids = (
                (
                    await db.execute(
                        select(MediaVaultStandingGrant.member_id).where(
                            MediaVaultStandingGrant.role.in_(["curator", "admin"]),
                            MediaVaultStandingGrant.revoked_at.is_(None),
                            MediaVaultStandingGrant.starts_at <= now,
                            or_(
                                MediaVaultStandingGrant.expires_at.is_(None),
                                MediaVaultStandingGrant.expires_at >= now,
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )
            curator_ids.update(standing_ids)
        if curator_ids:
            await dispatch_notification(
                type="media_vault_batch_ready",
                category="media",
                member_ids=[
                    str(member_id) for member_id in sorted(curator_ids, key=str)
                ],
                title=f"New media is ready in {vault.title}",
                body=f"{batch.completed_files} full-quality files are ready to review.",
                action_url=f"/account/media-vault/{vault.id}",
                calling_service="media",
            )
    return await _media_response(item)


async def _abort_upload(db: AsyncSession, *, item: MediaItem) -> None:
    if item.processing_status == "uploading" and item.multipart_upload_id:
        await storage_service.abort_multipart_upload(
            file_key=item.object_key,
            upload_id=item.multipart_upload_id,
        )
        item.multipart_upload_id = None
        item.processing_status = "aborted"
        transfer = await db.scalar(
            select(MediaTransferLog)
            .where(
                MediaTransferLog.media_item_id == item.id,
                MediaTransferLog.direction == "upload",
                MediaTransferLog.status == "authorized",
            )
            .order_by(desc(MediaTransferLog.created_at))
            .limit(1)
        )
        if transfer:
            transfer.status = "aborted"
            transfer.completed_at = utc_now()
        await db.commit()


# Guest routes are declared before /{vault_id} routes to avoid path ambiguity.


@router.get("/guest/{token}", response_model=GuestVaultResponse)
async def get_guest_vault(token: str, db: AsyncSession = Depends(get_async_db)):
    link = await _guest_link_or_404(db, token)
    vault = await get_vault_or_404(db, link.vault_id)
    await require_upload_window(vault)
    return GuestVaultResponse(
        vault_id=vault.id,
        title=vault.title,
        capture_date=vault.capture_date,
        location_name=vault.location_name,
        upload_closes_at=vault.upload_closes_at,
        max_file_bytes=vault.max_file_bytes,
        remaining_bytes=max(0, link.max_total_bytes - link.used_bytes),
        consent_notice=vault.consent_notice,
        shot_checklist=vault.shot_checklist,
        link_label=link.label,
    )


@router.post(
    "/guest/{token}/batches",
    response_model=UploadBatchResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_guest_batch(
    token: str,
    payload: UploadBatchCreate,
    db: AsyncSession = Depends(get_async_db),
):
    link = await _guest_link_or_404(db, token)
    vault = await get_vault_or_404(db, link.vault_id)
    return await _create_batch(
        db,
        vault=vault,
        payload=payload,
        auth_id=None,
        member_id=None,
        guest_link=link,
    )


@router.post(
    "/guest/{token}/batches/{batch_id}/uploads/initiate",
    response_model=MultipartInitiateResponse,
)
async def initiate_guest_upload(
    token: str,
    batch_id: uuid.UUID,
    payload: MultipartInitiateRequest,
    request: Request,
    db: AsyncSession = Depends(get_async_db),
):
    link = await _guest_link_or_404(db, token)
    batch = await _batch_for_actor(db, batch_id, guest_link=link)
    return await _initiate_upload(
        db,
        batch=batch,
        payload=payload,
        uploader_id=link.id,
        actor_member_id=None,
        request=request,
    )


@router.post(
    "/guest/{token}/batches/{batch_id}/uploads/{item_id}/parts",
    response_model=MultipartSignPartsResponse,
)
async def sign_guest_parts(
    token: str,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: MultipartSignPartsRequest,
    db: AsyncSession = Depends(get_async_db),
):
    link = await _guest_link_or_404(db, token)
    batch = await _batch_for_actor(db, batch_id, guest_link=link)
    item = await _upload_item_for_batch(db, item_id, batch)
    return await _sign_parts(item, payload)


@router.get("/guest/{token}/batches/{batch_id}/uploads/{item_id}/parts")
async def resume_guest_parts(
    token: str,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_db),
):
    link = await _guest_link_or_404(db, token)
    batch = await _batch_for_actor(db, batch_id, guest_link=link)
    item = await _upload_item_for_batch(db, item_id, batch)
    if not item.multipart_upload_id:
        return {"parts": [], "status": item.processing_status}
    parts = await storage_service.list_multipart_parts(
        file_key=item.object_key, upload_id=item.multipart_upload_id
    )
    return {"parts": parts, "status": item.processing_status}


@router.post(
    "/guest/{token}/batches/{batch_id}/uploads/{item_id}/complete",
    response_model=VaultMediaResponse,
)
async def complete_guest_upload(
    token: str,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: MultipartCompleteRequest,
    db: AsyncSession = Depends(get_async_db),
):
    link = await _guest_link_or_404(db, token)
    batch = await _batch_for_actor(db, batch_id, guest_link=link)
    item = await _upload_item_for_batch(db, item_id, batch)
    return await _complete_upload(
        db, item=item, batch=batch, payload=payload, guest_link=link
    )


@router.delete(
    "/guest/{token}/batches/{batch_id}/uploads/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def abort_guest_upload(
    token: str,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_db),
):
    link = await _guest_link_or_404(db, token)
    batch = await _batch_for_actor(db, batch_id, guest_link=link)
    item = await _upload_item_for_batch(db, item_id, batch)
    await _abort_upload(db, item=item)


@router.get("/my-assignments/summary", response_model=VaultAssignmentSummaryResponse)
async def get_my_vault_assignment_summary(
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Lightweight summary of a member's active contributor/curator/admin vault assignments.

    Avoids cross-service attendance calls so MemberLayout and Dashboard can
    conditionally surface Media Curator navigation with minimal latency.
    """
    actor = await resolve_actor(current_user)
    if actor.is_admin:
        counts = await db.execute(
            select(
                func.count(MediaVault.id),
                func.count(
                    case(
                        (
                            select(MediaItem.id)
                            .where(
                                MediaItem.vault_id == MediaVault.id,
                                MediaItem.soft_deleted_at.is_(None),
                                MediaItem.processing_status == "ready",
                            )
                            .exists(),
                            MediaVault.id,
                        )
                    )
                ),
            ).where(
                MediaVault.deleted_at.is_(None),
                MediaVault.owner_member_id.is_(None),
                MediaVault.status != "archived",
            )
        )
        total_v, non_empty_v = counts.one()
        pending_items = await db.scalar(
            select(func.count(MediaItem.id))
            .join(MediaVault, MediaVault.id == MediaItem.vault_id)
            .where(
                MediaVault.deleted_at.is_(None),
                MediaVault.owner_member_id.is_(None),
                MediaVault.status != "archived",
                MediaItem.soft_deleted_at.is_(None),
                MediaItem.processing_status == "ready",
                MediaItem.review_status == "unreviewed",
            )
        )
        return VaultAssignmentSummaryResponse(
            has_assignments=bool(total_v),
            assigned_vault_count=int(total_v or 0),
            non_empty_vault_count=int(non_empty_v or 0),
            pending_review_count=int(pending_items or 0),
            is_standing_curator=False,
            highest_role="admin",
        )
    if not actor.member_id:
        return VaultAssignmentSummaryResponse()
    now = utc_now()
    standing_role = await active_standing_vault_role(
        db, member_id=actor.member_id, at=now
    )
    is_standing_privileged = standing_role in {"contributor", "curator", "admin"}
    direct_rows = (
        await db.execute(
            select(MediaVaultGrant.vault_id, MediaVaultGrant.role)
            .join(MediaVault, MediaVault.id == MediaVaultGrant.vault_id)
            .where(
                MediaVault.deleted_at.is_(None),
                MediaVaultGrant.member_id == actor.member_id,
                MediaVaultGrant.role.in_(["contributor", "curator", "admin"]),
                MediaVaultGrant.revoked_at.is_(None),
                MediaVaultGrant.starts_at <= now,
                MediaVaultGrant.expires_at >= now,
            )
        )
    ).all()
    direct_ids = {vault_id for vault_id, _ in direct_rows}
    roles_seen = [role for _, role in direct_rows]
    if is_standing_privileged and standing_role:
        roles_seen.append(standing_role)
    if not direct_ids and not is_standing_privileged:
        return VaultAssignmentSummaryResponse()
    vault_filter = (
        or_(
            MediaVault.id.in_(direct_ids),
            and_(
                MediaVault.owner_member_id.is_(None),
                MediaVault.status != "archived",
            ),
        )
        if is_standing_privileged
        else MediaVault.id.in_(direct_ids)
    )
    assigned_vault_ids = list(
        (
            await db.scalars(
                select(MediaVault.id).where(
                    MediaVault.deleted_at.is_(None),
                    vault_filter,
                )
            )
        ).all()
    )
    if not assigned_vault_ids:
        return VaultAssignmentSummaryResponse(
            has_assignments=is_standing_privileged,
            is_standing_curator=standing_role in {"curator", "admin"},
            highest_role=standing_role,
        )
    stats = (
        await db.execute(
            select(
                func.count(func.distinct(MediaItem.vault_id)),
                func.count(
                    case((MediaItem.review_status == "unreviewed", MediaItem.id))
                ),
            ).where(
                MediaItem.vault_id.in_(assigned_vault_ids),
                MediaItem.soft_deleted_at.is_(None),
                MediaItem.processing_status == "ready",
            )
        )
    ).one()
    highest_role = (
        max(roles_seen, key=lambda r: ROLE_RANK.get(r, -1)) if roles_seen else None
    )
    return VaultAssignmentSummaryResponse(
        has_assignments=True,
        assigned_vault_count=len(assigned_vault_ids),
        non_empty_vault_count=int(stats[0] or 0),
        pending_review_count=int(stats[1] or 0),
        is_standing_curator=standing_role in {"curator", "admin"},
        highest_role=highest_role,
    )


@router.get("/standing-grants", response_model=list[StandingGrantResponse])
async def list_standing_grants(
    include_revoked: bool = False,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    """List standing operational media vault curators/collaborators (Admin only)."""
    query = select(MediaVaultStandingGrant)
    if not include_revoked:
        query = query.where(MediaVaultStandingGrant.revoked_at.is_(None))
    rows = list(
        (
            await db.scalars(query.order_by(desc(MediaVaultStandingGrant.created_at)))
        ).all()
    )
    members_by_id: dict[str, dict] = {}
    if rows:
        try:
            members = await get_members_bulk(
                list({str(row.member_id) for row in rows}), calling_service="media"
            )
            members_by_id = {str(m["id"]): m for m in members}
        except Exception:
            logger.warning(
                "Could not enrich standing vault grants with member details",
                exc_info=True,
            )
    results: list[StandingGrantResponse] = []
    for row in rows:
        member = members_by_id.get(str(row.member_id), {})
        full_name = (
            f"{member.get('first_name', '')} {member.get('last_name', '')}".strip()
            or None
        )
        results.append(
            StandingGrantResponse.model_validate(row).model_copy(
                update={
                    "member_name": full_name,
                    "member_email": member.get("email"),
                }
            )
        )
    return results


@router.post("/standing-grants", response_model=StandingGrantResponse, status_code=201)
async def create_standing_grant(
    payload: StandingGrantCreate,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    """Assign a member a standing role across all existing and future operational vaults."""
    actor = await resolve_actor(current_user)
    now = utc_now()
    starts_at = payload.starts_at or now
    grant = await db.scalar(
        select(MediaVaultStandingGrant).where(
            MediaVaultStandingGrant.member_id == payload.member_id,
            MediaVaultStandingGrant.role == payload.role,
        )
    )
    if grant is None:
        grant = MediaVaultStandingGrant(
            member_id=payload.member_id,
            role=payload.role,
            starts_at=starts_at,
            expires_at=payload.expires_at,
            can_download_originals=payload.can_download_originals,
            notes=payload.notes,
            created_by=actor.auth_id,
        )
        db.add(grant)
    else:
        grant.starts_at = starts_at
        grant.expires_at = payload.expires_at
        grant.can_download_originals = payload.can_download_originals
        grant.notes = payload.notes
        grant.revoked_at = None
        grant.created_by = actor.auth_id
    await write_audit(
        db,
        action="media.vault.standing_grant.create",
        actor=current_user,
        entity_type="media_vault_standing_grant",
        entity_id=payload.member_id,
        new_value={
            "member_id": str(payload.member_id),
            "role": payload.role,
            "starts_at": starts_at.isoformat(),
            "expires_at": payload.expires_at.isoformat()
            if payload.expires_at
            else None,
            "notes": payload.notes,
        },
    )
    await db.commit()
    await db.refresh(grant)
    try:
        await dispatch_notification(
            type="media_vault_access_granted",
            category="media",
            member_ids=[str(payload.member_id)],
            title="You are now a SwimBuddz Media Curator",
            body=(
                "You have standing access to all existing and upcoming SwimBuddz session vaults "
                "to sort, tag, clip, and prepare media for social and members."
                if payload.role == "curator"
                else f"You have been granted standing {payload.role} access to SwimBuddz media vaults."
            ),
            action_url="/account/media-vault?view=assignments",
            icon="camera",
            calling_service="media",
        )
    except Exception:
        logger.warning(
            "Could not dispatch standing curator notification", exc_info=True
        )
    member_name = None
    member_email = None
    try:
        members = await get_members_bulk(
            [str(payload.member_id)], calling_service="media"
        )
        if members:
            member_name = (
                f"{members[0].get('first_name', '')} {members[0].get('last_name', '')}".strip()
                or None
            )
            member_email = members[0].get("email")
    except Exception:
        pass
    return StandingGrantResponse.model_validate(grant).model_copy(
        update={"member_name": member_name, "member_email": member_email}
    )


@router.delete("/standing-grants/{grant_id}", status_code=204)
async def revoke_standing_grant(
    grant_id: uuid.UUID,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    """Revoke a standing media vault grant immediately across all operational vaults."""
    grant = await db.get(MediaVaultStandingGrant, grant_id)
    if not grant:
        raise HTTPException(status_code=404, detail="Standing grant not found")
    grant.revoked_at = utc_now()
    await write_audit(
        db,
        action="media.vault.standing_grant.revoke",
        actor=current_user,
        entity_type="media_vault_standing_grant",
        entity_id=grant.id,
        new_value={"member_id": str(grant.member_id), "role": grant.role},
    )
    await db.commit()


@router.get("", response_model=VaultListResponse)
async def list_vaults(
    capture_from: Optional[datetime] = None,
    capture_to: Optional[datetime] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    query = select(MediaVault).where(MediaVault.deleted_at.is_(None))
    attended_ids: list[uuid.UUID] = []
    if not actor.is_admin:
        if not actor.member_id:
            return VaultListResponse(items=[], total=0)
        try:
            attendance = await get_member_attendance(
                str(actor.member_id), calling_service="media"
            )
        except Exception:
            logger.exception("Could not retrieve attendance for Vault listing")
            attendance = []
        attended_ids = [
            uuid.UUID(str(row["session_id"]))
            for row in attendance
            if row.get("status", "").lower() in {"present", "late"}
            and row.get("role", "swimmer").lower() == "swimmer"
        ]
        denied_ids = select(MediaVaultAttendanceDeny.vault_id).where(
            MediaVaultAttendanceDeny.member_id == actor.member_id
        )
        now = utc_now()
        standing_role = await active_standing_vault_role(
            db, member_id=actor.member_id, at=now
        )
        access_clauses = [
            MediaVault.owner_member_id == actor.member_id,
            and_(
                MediaVault.session_id.in_(attended_ids),
                MediaVault.attendee_can_view.is_(True),
                MediaVault.status != "archived",
                ~MediaVault.id.in_(denied_ids),
            ),
            and_(
                MediaVaultGrant.member_id == actor.member_id,
                MediaVaultGrant.revoked_at.is_(None),
                MediaVaultGrant.starts_at <= now,
                MediaVaultGrant.expires_at >= now,
            ),
        ]
        if standing_role:
            access_clauses.append(
                and_(
                    MediaVault.owner_member_id.is_(None),
                    MediaVault.status != "archived",
                )
            )
        query = query.outerjoin(MediaVaultGrant).where(or_(*access_clauses))
    if capture_from:
        query = query.where(MediaVault.capture_date >= capture_from.date())
    if capture_to:
        query = query.where(MediaVault.capture_date <= capture_to.date())
    if status_filter:
        query = query.where(MediaVault.status == status_filter)
    result = await db.execute(
        query.distinct().order_by(desc(MediaVault.capture_date), MediaVault.title)
    )
    vaults = list(result.scalars().all())
    responses = await _vault_list_responses(db, vaults, actor)
    if not actor.is_admin:
        attended_set = set(attended_ids)
        for entry in responses:
            if entry.owner_member_id == actor.member_id:
                entry.effective_role = entry.effective_role or "contributor"
            elif entry.session_id in attended_set and entry.attendee_can_view:
                if entry.effective_role not in {"admin", "curator", "contributor"}:
                    entry.effective_role = (
                        "contributor" if entry.attendee_can_contribute else "viewer"
                    )
    return VaultListResponse(items=responses, total=len(responses))


DEFAULT_VAULT_TAGS = [
    "Freestyle",
    "Backstroke",
    "Breaststroke",
    "Butterfly",
    "Drills",
    "Coaching",
    "Water confidence",
    "Progress",
    "Member stories",
    "Reel",
    "Social Ready",
    "Before & After",
    "Clip",
    "Academy",
    "Club",
    "Community",
    "Event",
]


def _library_access_conditions(
    actor: VaultActor, attended_ids: list[uuid.UUID] | None = None
):
    """Apply the same row visibility as the per-vault view before pagination."""
    conditions = [
        MediaItem.vault_id.is_not(None),
        select(MediaVault.id)
        .where(
            MediaVault.id == MediaItem.vault_id,
            MediaVault.deleted_at.is_(None),
        )
        .exists(),
        MediaItem.soft_deleted_at.is_(None),
        MediaItem.processing_status == "ready",
    ]
    if actor.is_admin:
        return conditions
    if not actor.member_id:
        return [*conditions, false()]
    now = utc_now()
    grant = (
        select(MediaVaultGrant.id)
        .where(
            MediaVaultGrant.vault_id == MediaItem.vault_id,
            MediaVaultGrant.member_id == actor.member_id,
            MediaVaultGrant.revoked_at.is_(None),
            MediaVaultGrant.starts_at <= now,
            MediaVaultGrant.expires_at >= now,
            or_(
                MediaVaultGrant.role.in_(["curator", "admin"]),
                and_(
                    MediaVaultGrant.role.in_(["viewer", "contributor"]),
                    or_(
                        MediaItem.uploaded_by == actor.auth_id,
                        and_(
                            MediaItem.review_status.in_(["approved", "published"]),
                            MediaItem.consent_status == "cleared",
                        ),
                    ),
                ),
            ),
        )
        .exists()
    )
    operational_vault = (
        select(MediaVault.id)
        .where(
            MediaVault.id == MediaItem.vault_id,
            MediaVault.owner_member_id.is_(None),
            MediaVault.status != "archived",
            MediaVault.deleted_at.is_(None),
        )
        .correlate(MediaItem)
        .exists()
    )
    standing_grant = and_(
        operational_vault,
        select(MediaVaultStandingGrant.id)
        .where(
            MediaVaultStandingGrant.member_id == actor.member_id,
            MediaVaultStandingGrant.revoked_at.is_(None),
            MediaVaultStandingGrant.starts_at <= now,
            or_(
                MediaVaultStandingGrant.expires_at.is_(None),
                MediaVaultStandingGrant.expires_at >= now,
            ),
            or_(
                MediaVaultStandingGrant.role.in_(["curator", "admin"]),
                and_(
                    MediaVaultStandingGrant.role.in_(["viewer", "contributor"]),
                    or_(
                        MediaItem.uploaded_by == actor.auth_id,
                        and_(
                            MediaItem.review_status.in_(["approved", "published"]),
                            MediaItem.consent_status == "cleared",
                        ),
                    ),
                ),
            ),
        )
        .correlate(MediaItem)
        .exists(),
    )
    owns_collection = (
        select(MediaVault.id)
        .where(
            MediaVault.id == MediaItem.vault_id,
            MediaVault.owner_member_id == actor.member_id,
            MediaItem.uploaded_by == actor.auth_id,
        )
        .exists()
    )
    denied = select(MediaVaultAttendanceDeny.vault_id).where(
        MediaVaultAttendanceDeny.member_id == actor.member_id
    )
    attended = (
        select(MediaVault.id)
        .where(
            MediaVault.id == MediaItem.vault_id,
            MediaVault.session_id.in_(attended_ids or []),
            MediaVault.attendee_can_view.is_(True),
            ~MediaVault.id.in_(denied),
            or_(
                MediaItem.uploaded_by == actor.auth_id,
                and_(
                    MediaItem.review_status.in_(["approved", "published"]),
                    MediaItem.consent_status == "cleared",
                    MediaItem.session_visibility == "session_participants",
                ),
            ),
        )
        .correlate(MediaItem)
        .exists()
    )
    return [*conditions, or_(grant, standing_grant, owns_collection, attended)]


@router.get("/library", response_model=VaultMediaListResponse)
async def list_media_library(
    vault_id: Optional[uuid.UUID] = None,
    tags: list[str] = Query(default=[]),
    tag_match: Literal["any", "all"] = "any",
    media_type: Optional[Literal["IMAGE", "VIDEO"]] = None,
    search: Optional[str] = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=100),
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    attendance_ids: list[uuid.UUID] = []
    if actor.member_id and not actor.is_admin:
        try:
            records = await get_member_attendance(
                str(actor.member_id), calling_service="media"
            )
            attendance_ids = [
                uuid.UUID(str(r["session_id"]))
                for r in records
                if r.get("status", "").lower() in {"present", "late"}
                and r.get("role", "swimmer").lower() == "swimmer"
            ]
        except Exception:
            logger.exception("Could not check attendance for media library")
    conditions = _library_access_conditions(actor, attendance_ids)
    if vault_id:
        conditions.append(MediaItem.vault_id == vault_id)
    if media_type:
        conditions.append(MediaItem.media_type == media_type)
    if len(tags) > 20 or any(len(tag) > 40 for tag in tags):
        raise HTTPException(
            status_code=422, detail="Choose up to 20 tags of at most 40 characters"
        )
    if tags:
        matches = [
            MediaItem.vault_labels.contains([tag]) for tag in dict.fromkeys(tags)
        ]
        conditions.append(and_(*matches) if tag_match == "all" else or_(*matches))
    if search and search.strip():
        term = f"%{search.strip()}%"
        conditions.append(
            or_(
                MediaItem.original_filename.ilike(term),
                cast(MediaItem.vault_labels, String).ilike(term),
            )
        )
    total = int(
        await db.scalar(select(func.count(MediaItem.id)).where(*conditions)) or 0
    )
    result = await db.execute(
        select(MediaItem)
        .where(*conditions)
        .order_by(desc(MediaItem.created_at), desc(MediaItem.id))
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return VaultMediaListResponse(
        items=[await _media_response(item) for item in result.scalars()],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/tags", response_model=list[str])
async def list_media_tags(
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    rows = await db.execute(
        select(func.jsonb_array_elements_text(MediaItem.vault_labels))
        .where(*_library_access_conditions(actor))
        .distinct()
    )
    return sorted(set(DEFAULT_VAULT_TAGS) | set(rows.scalars()), key=str.casefold)


async def _member_can_view_video(
    db: AsyncSession,
    *,
    member_id: uuid.UUID,
    item: MediaItem,
    vault: MediaVault,
) -> bool:
    if (
        item.media_type not in {MediaType.VIDEO, MediaType.IMAGE}
        or item.processing_status != "ready"
    ):
        return False
    if item.soft_deleted_at or vault.deleted_at or vault.status == "archived":
        return False
    if (
        item.review_status not in {"approved", "published"}
        or item.consent_status != "cleared"
    ):
        return False
    if item.session_visibility == "community":
        return True
    if item.session_visibility == "selected_members":
        return bool(
            await db.scalar(
                select(MediaItemMemberShare.id).where(
                    MediaItemMemberShare.media_item_id == item.id,
                    MediaItemMemberShare.member_id == member_id,
                    MediaItemMemberShare.revoked_at.is_(None),
                )
            )
        )
    linked_session_id = item.source_session_id or vault.session_id
    if item.session_visibility == "session_participants" and linked_session_id:
        session_vault = vault
        if vault.session_id != linked_session_id:
            session_vault = await db.scalar(
                select(MediaVault).where(
                    MediaVault.session_id == linked_session_id,
                    MediaVault.deleted_at.is_(None),
                )
            )
        if session_vault:
            if not session_vault.attendee_can_view:
                return False
            denied = await db.scalar(
                select(MediaVaultAttendanceDeny.id).where(
                    MediaVaultAttendanceDeny.vault_id == session_vault.id,
                    MediaVaultAttendanceDeny.member_id == member_id,
                )
            )
            if denied:
                return False
        records = await get_member_attendance(
            str(member_id),
            session_ids=[str(linked_session_id)],
            calling_service="media",
        )
        return any(
            r.get("status", "").lower() in {"present", "late"}
            and r.get("role", "swimmer").lower() == "swimmer"
            for r in records
        )
    return False


@router.get("/my-swim-uploads", response_model=VaultMediaListResponse)
async def list_my_swim_uploads(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=60),
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Member's own private videos, including submissions awaiting review."""
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        return VaultMediaListResponse(items=[], total=0, page=page, page_size=page_size)
    conditions = [
        or_(
            MediaVault.owner_member_id == actor.member_id,
            MediaItem.uploaded_by == actor.auth_id,
        ),
        MediaVault.deleted_at.is_(None),
        MediaItem.uploaded_by == actor.auth_id,
        MediaItem.soft_deleted_at.is_(None),
        MediaItem.processing_status == "ready",
    ]
    total = int(
        await db.scalar(
            select(func.count(MediaItem.id))
            .join(MediaVault, MediaVault.id == MediaItem.vault_id)
            .where(*conditions)
        )
        or 0
    )
    rows = await db.scalars(
        select(MediaItem)
        .join(MediaVault, MediaVault.id == MediaItem.vault_id)
        .where(*conditions)
        .order_by(desc(MediaItem.created_at))
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return VaultMediaListResponse(
        items=[await _media_response(item) for item in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/my-swim-sessions", response_model=list[dict])
async def list_my_swim_sessions(current_user: AuthUser = Depends(get_current_user)):
    """Sessions the member actually attended; for attributing personal uploads."""
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        return []
    attendance = await get_member_attendance(
        str(actor.member_id), calling_service="media"
    )
    session_ids = list(
        dict.fromkeys(
            str(row["session_id"])
            for row in attendance
            if row.get("status", "").lower() in {"present", "late"}
            and row.get("role", "swimmer").lower() == "swimmer"
        )
    )[:200]
    result = []
    for offset in range(0, len(session_ids), 100):
        result.extend(
            await get_sessions_by_ids(
                session_ids[offset : offset + 100], calling_service="media"
            )
        )
    return sorted(result, key=lambda value: value.get("starts_at") or "", reverse=True)


@router.post("/my-swim-vault", response_model=VaultResponse)
async def get_or_create_my_swim_vault(
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Private member-owned collection for unsolicited swim progress uploads."""
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        raise HTTPException(
            status_code=403, detail="A SwimBuddz member profile is required"
        )
    vault = await db.scalar(
        select(MediaVault)
        .where(
            MediaVault.owner_member_id == actor.member_id,
            MediaVault.settings_json.contains({"member_self_upload": True}),
            MediaVault.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if vault is not None and (
        vault.max_file_bytes < 5 * 1024**4 or vault.max_total_bytes < 5 * 1024**4
    ):
        vault.max_file_bytes = 5 * 1024**4
        vault.max_total_bytes = 5 * 1024**4
        await db.commit()
    if vault is None:
        now = utc_now()
        vault = MediaVault(
            owner_member_id=actor.member_id,
            title="My Swim Uploads",
            max_file_bytes=5 * 1024**4,
            max_total_bytes=5 * 1024**4,
            retention_days=730,
            description="Private member uploads awaiting SwimBuddz review",
            capture_date=now.date(),
            upload_opens_at=now - timedelta(minutes=1),
            upload_closes_at=now + timedelta(days=3650),
            status="open",
            created_by=actor.auth_id,
            settings_json={"member_self_upload": True},
            default_session_visibility="private",
            attendee_can_view=False,
            attendee_can_contribute=False,
        )
        db.add(vault)
        await db.commit()
        await db.refresh(vault)
    return await _vault_response(db, vault, actor)


@router.get("/my-attended-vaults", response_model=VaultListResponse)
async def list_my_attended_vaults(
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        return VaultListResponse(items=[], total=0)
    records = await get_member_attendance(str(actor.member_id), calling_service="media")
    ids = list(
        {
            uuid.UUID(str(row["session_id"]))
            for row in records
            if row.get("status", "").lower() in {"present", "late"}
            and row.get("role", "swimmer").lower() == "swimmer"
        }
    )
    if not ids:
        return VaultListResponse(items=[], total=0)
    blocked = select(MediaVaultAttendanceDeny.vault_id).where(
        MediaVaultAttendanceDeny.member_id == actor.member_id
    )
    items = list(
        (
            await db.scalars(
                select(MediaVault)
                .where(
                    MediaVault.session_id.in_(ids),
                    MediaVault.attendee_can_view.is_(True),
                    MediaVault.deleted_at.is_(None),
                    MediaVault.status != "archived",
                    ~MediaVault.id.in_(blocked),
                )
                .order_by(desc(MediaVault.capture_date))
            )
        ).all()
    )
    responses = await _vault_list_responses(db, items, actor)
    for item in responses:
        item.effective_role = (
            "contributor" if item.attendee_can_contribute else "viewer"
        )
    return VaultListResponse(items=responses, total=len(responses))


@router.post("/my-session-vault/{session_id}", response_model=VaultResponse)
async def get_or_create_attended_session_vault(
    session_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        raise HTTPException(status_code=403, detail="Member profile required")
    records = await get_member_attendance(
        str(actor.member_id), session_ids=[str(session_id)], calling_service="media"
    )
    if not any(
        row.get("status", "").lower() in {"present", "late"}
        and row.get("role", "swimmer").lower() == "swimmer"
        for row in records
    ):
        raise HTTPException(
            status_code=403, detail="Only verified attendees can access session media"
        )
    vault = await db.scalar(
        select(MediaVault).where(
            MediaVault.session_id == session_id,
            MediaVault.deleted_at.is_(None),
        )
    )
    if not vault:
        sessions = await get_sessions_by_ids([str(session_id)], calling_service="media")
        row = next(
            (row for row in sessions if str(row.get("id")) == str(session_id)), None
        )
        if not row:
            raise HTTPException(status_code=404, detail="Session unavailable")
        starts = row.get("starts_at")
        if not starts:
            raise HTTPException(
                status_code=422, detail="Session start time unavailable"
            )
        if isinstance(starts, str):
            starts = datetime.fromisoformat(starts.replace("Z", "+00:00"))
        now = utc_now()
        vault = MediaVault(
            session_id=session_id,
            title=str(row.get("title") or "SwimBuddz Session Media"),
            capture_date=starts.date(),
            starts_at=starts,
            location_name=row.get("location_name"),
            upload_opens_at=starts,
            upload_closes_at=max(now + timedelta(days=7), starts + timedelta(days=7)),
            status="open",
            max_file_bytes=5 * 1024**4,
            max_total_bytes=5 * 1024**4,
            default_session_visibility="session_participants",
            default_allow_member_clips=True,
            attendee_can_view=True,
            attendee_can_contribute=True,
            settings_json={"attendee_created": True},
            created_by=actor.auth_id,
        )
        db.add(vault)
        try:
            await db.commit()
            await db.refresh(vault)
        except Exception:
            await db.rollback()
            vault = await db.scalar(
                select(MediaVault).where(
                    MediaVault.session_id == session_id, MediaVault.deleted_at.is_(None)
                )
            )
            if not vault:
                raise
    role = await verified_attendee_role(db, vault=vault, actor=actor)
    if not role:
        raise HTTPException(
            status_code=403, detail="Your session media access is disabled"
        )
    return await _vault_response(db, vault, actor)


@router.get("/my-collections", response_model=VaultListResponse)
async def list_my_collections(
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        return VaultListResponse(items=[], total=0)
    items = list(
        (
            await db.scalars(
                select(MediaVault)
                .where(
                    MediaVault.owner_member_id == actor.member_id,
                    MediaVault.deleted_at.is_(None),
                )
                .order_by(desc(MediaVault.created_at))
            )
        ).all()
    )
    return VaultListResponse(
        items=await _vault_list_responses(db, items, actor), total=len(items)
    )


@router.post("/my-collections", response_model=VaultResponse, status_code=201)
async def create_my_collection(
    payload: PersonalCollectionCreate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        raise HTTPException(status_code=403, detail="Member profile required")
    now = utc_now()
    vault = MediaVault(
        owner_member_id=actor.member_id,
        title=payload.title.strip(),
        description=payload.description,
        capture_date=now.date(),
        status="open",
        max_file_bytes=5 * 1024**4,
        max_total_bytes=5 * 1024**4,
        upload_opens_at=now - timedelta(minutes=1),
        upload_closes_at=now + timedelta(days=3650),
        default_session_visibility="community"
        if payload.share_with_community
        else "private",
        attendee_can_view=False,
        attendee_can_contribute=False,
        created_by=actor.auth_id,
        settings_json={"personal_collection": True},
    )
    db.add(vault)
    await db.commit()
    await db.refresh(vault)
    return await _vault_response(db, vault, actor)


@router.patch("/my-collections/{vault_id}", response_model=VaultResponse)
async def rename_my_collection(
    vault_id: uuid.UUID,
    payload: PersonalCollectionUpdate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    if not actor.member_id or vault.owner_member_id != actor.member_id:
        raise HTTPException(status_code=403, detail="Not your collection")
    if payload.title is not None:
        vault.title = payload.title.strip()
    if payload.description is not None:
        vault.description = payload.description
    if payload.share_with_community is not None:
        vault.default_session_visibility = (
            "community" if payload.share_with_community else "private"
        )
    await db.commit()
    await db.refresh(vault)
    return await _vault_response(db, vault, actor)


@router.get("/{vault_id}/attendee-denials", response_model=list[str])
async def list_attendee_denials(
    vault_id: uuid.UUID,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    vault = await get_vault_or_404(db, vault_id)
    if not vault.session_id:
        return []
    ids = await db.scalars(
        select(MediaVaultAttendanceDeny.member_id).where(
            MediaVaultAttendanceDeny.vault_id == vault_id
        )
    )
    return [str(member_id) for member_id in ids]


@router.post("/{vault_id}/attendee-access", response_model=dict)
async def change_attendee_access(
    vault_id: uuid.UUID,
    payload: AttendanceAccessChange,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    if not vault.session_id:
        raise HTTPException(status_code=422, detail="Not a session Vault")
    existing = await db.scalar(
        select(MediaVaultAttendanceDeny).where(
            MediaVaultAttendanceDeny.vault_id == vault.id,
            MediaVaultAttendanceDeny.member_id == payload.member_id,
        )
    )
    if payload.deny and not existing:
        db.add(
            MediaVaultAttendanceDeny(
                vault_id=vault.id,
                member_id=payload.member_id,
                created_by=actor.auth_id,
            )
        )
    elif not payload.deny and existing:
        await db.delete(existing)
    await write_audit(
        db,
        action="media.attendee_access.changed",
        actor=current_user,
        entity_type="media_vault",
        entity_id=vault.id,
        new_value={"member_id": str(payload.member_id), "denied": payload.deny},
    )
    await db.commit()
    return {"denied": payload.deny}


@router.post("/my-media/{media_item_id}/share-community", response_model=dict)
async def share_personal_media_with_community(
    media_item_id: uuid.UUID,
    payload: PersonalMediaShareUpdate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    item = await db.get(MediaItem, media_item_id)
    vault = await db.get(MediaVault, item.vault_id) if item else None
    if (
        not actor.member_id
        or not item
        or not vault
        or (
            vault.owner_member_id != actor.member_id
            or item.uploaded_by != actor.auth_id
        )
    ):
        raise HTTPException(status_code=403, detail="Not your recording")
    if payload.share_with_community and (
        item.processing_status != "ready"
        or item.review_status not in {"approved", "published"}
        or item.consent_status != "cleared"
    ):
        raise HTTPException(
            status_code=409,
            detail="You can share this recording after it has been approved and consent-cleared",
        )
    item.session_visibility = "community" if payload.share_with_community else "private"
    if not payload.share_with_community:
        item.allow_member_clips = False
        item.allow_member_downloads = False
    await write_audit(
        db,
        action="media.member.community_share_changed",
        actor=current_user,
        entity_type="media_item",
        entity_id=item.id,
        new_value={"shared": payload.share_with_community},
    )
    await db.commit()
    return {"shared": payload.share_with_community}


@router.get("/my-videos", response_model=MemberVideosResponse)
async def my_session_videos(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=60),
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Personal videos expressly shared with a member after consent clearance."""
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        return MemberVideosResponse(items=[], total=0, page=page, page_size=page_size)

    # Attendance is resolved by the owning attendance service, not guessed
    # from a confirmed booking. Absentees must not see session-only footage.
    try:
        attendance = await get_member_attendance(
            str(actor.member_id), calling_service="media"
        )
    except Exception:
        # Explicit per-member grants remain valid if the attendance service
        # is temporarily unavailable. Never assume attendance in this case.
        logger.exception("Attendance lookup failed for personal media gallery")
        attendance = []
    attended_ids = [
        uuid.UUID(str(row["session_id"]))
        for row in attendance
        if row.get("status", "").lower() in {"present", "late"}
        and row.get("role", "swimmer").lower() == "swimmer"
    ]
    personal_share = (
        (MediaItem.session_visibility == "selected_members")
        & (MediaItemMemberShare.member_id == actor.member_id)
        & (MediaItemMemberShare.revoked_at.is_(None))
    )
    exclusions = select(MediaVaultAttendanceDeny.vault_id).where(
        MediaVaultAttendanceDeny.member_id == actor.member_id
    )
    session_audience = (
        (MediaItem.session_visibility == "session_participants")
        & func.coalesce(MediaItem.source_session_id, MediaVault.session_id).in_(
            attended_ids
        )
        & (MediaVault.attendee_can_view.is_(True))
        & ~MediaVault.id.in_(exclusions)
    )
    conditions = [
        or_(
            personal_share,
            session_audience,
            MediaItem.uploaded_by == actor.auth_id,
            MediaItem.session_visibility == "community",
        ),
        MediaItem.soft_deleted_at.is_(None),
        MediaItem.processing_status == "ready",
        MediaItem.media_type.in_([MediaType.VIDEO, MediaType.IMAGE]),
        MediaItem.consent_status == "cleared",
        MediaItem.review_status.in_(["approved", "published"]),
        MediaVault.deleted_at.is_(None),
        MediaVault.status != "archived",
    ]
    total = await db.scalar(
        select(func.count(func.distinct(MediaItem.id)))
        .join(MediaVault, MediaVault.id == MediaItem.vault_id)
        .outerjoin(
            MediaItemMemberShare, MediaItemMemberShare.media_item_id == MediaItem.id
        )
        .where(*conditions)
        .distinct()
    )
    results = await db.execute(
        select(
            MediaItem, MediaVault.title, MediaVault.capture_date, MediaVault.session_id
        )
        .join(MediaVault, MediaVault.id == MediaItem.vault_id)
        .outerjoin(
            MediaItemMemberShare, MediaItemMemberShare.media_item_id == MediaItem.id
        )
        .where(*conditions)
        .distinct()
        .order_by(
            desc(MediaVault.capture_date),
            desc(MediaItem.created_at),
            desc(MediaItem.id),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    recordings = list(results)
    linked_ids = list(
        {
            str(item.source_session_id or session_id)
            for item, _title, _capture_date, session_id in recordings
            if (item.source_session_id or session_id)
        }
    )
    session_rows = []
    for offset in range(0, len(linked_ids), 100):
        try:
            session_rows.extend(
                await get_sessions_by_ids(
                    linked_ids[offset : offset + 100], calling_service="media"
                )
            )
        except Exception:
            logger.exception(
                "Could not load optional swim session labels for media gallery"
            )
    sessions = {row["id"]: row for row in session_rows}
    return MemberVideosResponse(
        items=[
            MemberVideoItem(
                media=await _media_response(item),
                vault_title=title,
                capture_date=capture_date,
                session_id=item.source_session_id or session_id,
                session_title=sessions.get(
                    str(item.source_session_id or session_id), {}
                ).get("title"),
                session_starts_at=sessions.get(
                    str(item.source_session_id or session_id), {}
                ).get("starts_at"),
                location_name=sessions.get(
                    str(item.source_session_id or session_id), {}
                ).get("location_name"),
                session_type=sessions.get(
                    str(item.source_session_id or session_id), {}
                ).get("session_type"),
            )
            for item, title, capture_date, session_id in recordings
        ],
        total=int(total or 0),
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=VaultResponse, status_code=201)
async def create_vault(
    payload: VaultCreate,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    values = payload.model_dump()
    if payload.ends_at:
        values["upload_closes_at"] = max(
            payload.upload_closes_at,
            payload.ends_at + timedelta(hours=MEDIA_VAULT_UPLOAD_WINDOW_HOURS),
        )
    if not values["shot_checklist"]:
        values["shot_checklist"] = list(DEFAULT_MEDIA_VAULT_CHECKLIST)
    if not values["consent_notice"]:
        values["consent_notice"] = DEFAULT_MEDIA_VAULT_CONSENT_NOTICE
    current = utc_now()
    initial_status = "scheduled"
    if values["upload_opens_at"] <= current <= values["upload_closes_at"]:
        initial_status = "open"
    elif current > values["upload_closes_at"]:
        initial_status = "review"
    settings_json = default_media_coverage_settings()
    if payload.session_id:
        try:
            session_rows = await get_sessions_by_ids(
                [str(payload.session_id)], calling_service="media"
            )
            if session_rows:
                srow = session_rows[0]
                if srow.get("session_type"):
                    settings_json["session_type"] = str(srow["session_type"])
                if srow.get("location"):
                    settings_json["session_location"] = str(srow["location"])
                if srow.get("location_address"):
                    settings_json["location_address"] = str(srow["location_address"])
                if srow.get("cohort_id"):
                    settings_json["cohort_id"] = str(srow["cohort_id"])
                if srow.get("club_id"):
                    settings_json["club_id"] = str(srow["club_id"])
        except Exception:
            logger.warning(
                "Could not snapshot session metadata during manual vault creation",
                exc_info=True,
            )
    vault = MediaVault(
        **values,
        status=initial_status,
        auto_transcode=False,
        settings_json=settings_json,
        created_by=actor.auth_id,
    )
    db.add(vault)
    try:
        await db.commit()
    except Exception as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A media vault already exists for this session or event",
        ) from exc
    await db.refresh(vault)
    if vault.session_id or vault.event_id:
        try:
            await sync_vault_volunteer_grants(db, vault=vault, created_by=actor.auth_id)
        except Exception:
            # Volunteer synchronization is retryable from the vault admin screen.
            await db.rollback()
            vault = await get_vault_or_404(db, vault.id)
    return await _vault_response(db, vault, actor)


@router.post("/grants/bulk", response_model=BulkVaultGrantResponse)
async def bulk_grant_vault_access(
    payload: BulkVaultGrantCreate,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    """Grant access to one member across multiple existing vaults atomically.

    This does not create a future-vault wildcard grant. Existing grants of
    the same role are renewed; their original source is preserved.
    """
    actor = await resolve_actor(current_user)
    query = select(MediaVault).where(
        MediaVault.deleted_at.is_(None),
        MediaVault.status != "archived",
    )
    if payload.scope == "selected":
        query = query.where(MediaVault.id.in_(payload.vault_ids))
    vaults = list((await db.scalars(query.order_by(MediaVault.capture_date))).all())
    if payload.scope == "selected" and len(vaults) != len(payload.vault_ids):
        raise HTTPException(
            status_code=422, detail="A selected vault is unavailable or archived"
        )
    if not vaults:
        raise HTTPException(status_code=422, detail="There are no eligible vaults")
    existing_rows = await db.scalars(
        select(MediaVaultGrant).where(
            MediaVaultGrant.vault_id.in_([vault.id for vault in vaults]),
            MediaVaultGrant.member_id == payload.member_id,
            MediaVaultGrant.role == payload.role,
        )
    )
    existing = {grant.vault_id: grant for grant in existing_rows}
    for vault in vaults:
        starts_at, expires_at = payload.starts_at, payload.expires_at
        if payload.role == "contributor":
            starts_at, expires_at = ensure_contributor_window(
                vault, starts_at=starts_at, expires_at=expires_at
            )
        grant = existing.get(vault.id)
        if grant is None:
            db.add(
                MediaVaultGrant(
                    vault_id=vault.id,
                    member_id=payload.member_id,
                    role=payload.role,
                    starts_at=starts_at,
                    expires_at=expires_at,
                    can_download_originals=payload.can_download_originals,
                    source="bulk_manual",
                    created_by=actor.auth_id,
                )
            )
        else:
            grant.starts_at = starts_at
            grant.expires_at = expires_at
            grant.can_download_originals = payload.can_download_originals
            grant.revoked_at = None
    await write_audit(
        db,
        action="media.vault.grants.bulk",
        actor=current_user,
        entity_type="media_vault",
        entity_id=payload.member_id,
        new_value={
            "member_id": str(payload.member_id),
            "vault_ids": [str(v.id) for v in vaults],
            "scope": payload.scope,
            "role": payload.role,
            "expires_at": payload.expires_at.isoformat(),
        },
    )
    await db.commit()
    return BulkVaultGrantResponse(
        granted_count=len(vaults), vault_ids=[vault.id for vault in vaults]
    )


@router.get("/{vault_id}", response_model=VaultResponse)
async def get_vault(
    vault_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="viewer")
    return await _vault_response(db, vault, actor)


@router.patch("/{vault_id}", response_model=VaultResponse)
async def update_vault(
    vault_id: uuid.UUID,
    payload: VaultUpdate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    values = payload.model_dump(exclude_unset=True)
    apply_existing = values.pop("apply_defaults_to_existing", False)
    audience = values.get(
        "default_session_visibility", vault.default_session_visibility
    )
    if audience == "session_participants" and not vault.session_id:
        raise HTTPException(
            status_code=422, detail="Session participants require a linked session"
        )
    if audience == "private":
        values["default_allow_member_clips"] = False
        values["default_allow_member_downloads"] = False
    for key, value in values.items():
        setattr(vault, key, value)
    preview_jobs: list[uuid.UUID] = []
    if apply_existing:
        if not actor.is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only administrators can update existing media permissions",
            )
        rows = await db.scalars(
            select(MediaItem).where(
                MediaItem.vault_id == vault.id,
                MediaItem.soft_deleted_at.is_(None),
                MediaItem.processing_status == "ready",
                MediaItem.media_type == MediaType.VIDEO,
            )
        )
        items = list(rows)
        if audience != "private" and any(
            item.review_status not in {"approved", "published"}
            or item.consent_status != "cleared"
            for item in items
        ):
            raise HTTPException(
                status_code=422,
                detail="Review and clear consent for all existing videos first, or use future uploads only",
            )
        for item in items:
            item.session_visibility = audience
            item.allow_member_clips = (
                vault.default_allow_member_clips if audience != "private" else False
            )
            item.allow_member_downloads = (
                vault.default_allow_member_downloads if audience != "private" else False
            )
            if audience != "private" and not item.proxy_object_key:
                metadata = dict(item.metadata_info or {})
                if metadata.get("proxy_status") not in {"pending", "processing"}:
                    metadata["proxy_status"] = "pending"
                    item.metadata_info = metadata
                    preview_jobs.append(item.id)
        await write_audit(
            db,
            action="media.vault.defaults.apply_existing",
            actor=current_user,
            entity_type="media_vault",
            entity_id=vault.id,
            new_value={
                "audience": audience,
                "updated_count": len(items),
                "clips": vault.default_allow_member_clips,
                "full_downloads": vault.default_allow_member_downloads,
            },
        )
    if vault.upload_closes_at <= vault.upload_opens_at:
        raise HTTPException(status_code=422, detail="Invalid upload window")
    await db.commit()
    await db.refresh(vault)
    for item_id in preview_jobs:
        try:
            pool = await _get_redis_pool()
            await pool.enqueue_job(
                "task_build_vault_preview",
                str(item_id),
                True,
                False,
                _queue_name="arq:media",
            )
        except Exception:
            logger.exception(
                "Could not schedule vault defaults preview for media %s", item_id
            )
    return await _vault_response(db, vault, actor)


@router.delete("/{vault_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_vault(
    vault_id: uuid.UUID,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    """Remove a vault from use while retaining originals for recovery.

    Existing S3 objects are deliberately not deleted here. Admins can remove
    individual files from storage through the separate, explicit media action.
    """
    vault = await get_vault_or_404(db, vault_id)
    deleted_at = utc_now()
    vault.deleted_at = deleted_at
    vault.status = "archived"
    grants = await db.scalars(
        select(MediaVaultGrant).where(
            MediaVaultGrant.vault_id == vault_id,
            MediaVaultGrant.revoked_at.is_(None),
        )
    )
    for grant in grants:
        grant.revoked_at = deleted_at
    links = await db.scalars(
        select(MediaVaultGuestLink).where(
            MediaVaultGuestLink.vault_id == vault_id,
            MediaVaultGuestLink.revoked_at.is_(None),
        )
    )
    for link in links:
        link.revoked_at = deleted_at
    await write_audit(
        db,
        action="media.vault.delete",
        actor=current_user,
        entity_id=vault_id,
        entity_type="media_vault",
        new_value={"deleted_at": deleted_at.isoformat(), "storage_deleted": False},
    )
    await db.commit()


@router.get("/{vault_id}/grants", response_model=list[VaultGrantResponse])
async def list_grants(
    vault_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    rows = await db.execute(
        select(MediaVaultGrant)
        .where(MediaVaultGrant.vault_id == vault_id)
        .order_by(desc(MediaVaultGrant.created_at))
    )
    return list(rows.scalars().all())


@router.post(
    "/{vault_id}/grants/sync-volunteers",
    response_model=list[VaultGrantResponse],
)
async def sync_volunteer_grants(
    vault_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    return await sync_vault_volunteer_grants(db, vault=vault, created_by=actor.auth_id)


@router.post("/{vault_id}/grants", response_model=VaultGrantResponse, status_code=201)
async def create_grant(
    vault_id: uuid.UUID,
    payload: VaultGrantCreate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    if vault.status == "archived":
        raise HTTPException(
            status_code=409, detail="Archived vaults cannot be reopened"
        )
    starts_at = payload.starts_at
    expires_at = payload.expires_at
    if payload.role == "contributor":
        starts_at, expires_at = ensure_contributor_window(
            vault,
            starts_at=payload.starts_at,
            expires_at=payload.expires_at,
        )
    existing = await db.scalar(
        select(MediaVaultGrant).where(
            MediaVaultGrant.vault_id == vault_id,
            MediaVaultGrant.member_id == payload.member_id,
            MediaVaultGrant.role == payload.role,
        )
    )
    if existing:
        existing.starts_at = starts_at
        existing.expires_at = expires_at
        existing.can_download_originals = payload.can_download_originals
        existing.revoked_at = None
        grant = existing
    else:
        grant = MediaVaultGrant(
            vault_id=vault_id,
            member_id=payload.member_id,
            role=payload.role,
            starts_at=starts_at,
            expires_at=expires_at,
            can_download_originals=payload.can_download_originals,
            source="manual",
            created_by=actor.auth_id,
        )
        db.add(grant)
    await db.commit()
    await db.refresh(grant)
    notification_result = await notify_vault_access(
        vault=vault,
        member_id=payload.member_id,
        role=payload.role,
        expires_at=expires_at,
    )
    response = VaultGrantResponse.model_validate(grant)
    return response.model_copy(
        update={"notification_dispatched": notification_result is not None}
    )


@router.delete("/{vault_id}/grants/{grant_id}", status_code=204)
async def revoke_grant(
    vault_id: uuid.UUID,
    grant_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    grant = await db.scalar(
        select(MediaVaultGrant).where(
            MediaVaultGrant.id == grant_id,
            MediaVaultGrant.vault_id == vault_id,
        )
    )
    if not grant:
        raise HTTPException(status_code=404, detail="Grant not found")
    grant.revoked_at = utc_now()
    await db.commit()


@router.post(
    "/{vault_id}/guest-links", response_model=GuestLinkResponse, status_code=201
)
async def create_guest_link(
    vault_id: uuid.UUID,
    payload: GuestLinkCreate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    if vault.status == "archived":
        raise HTTPException(
            status_code=409, detail="Archived vaults cannot be reopened"
        )
    if payload.expires_at <= utc_now():
        raise HTTPException(status_code=422, detail="Expiry must be in the future")
    vault.upload_opens_at = min(vault.upload_opens_at, utc_now())
    vault.upload_closes_at = max(vault.upload_closes_at, payload.expires_at)
    vault.status = "open"
    raw_token = secrets.token_urlsafe(32)
    link = MediaVaultGuestLink(
        vault_id=vault_id,
        token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
        label=payload.label,
        expires_at=payload.expires_at,
        max_total_bytes=payload.max_total_bytes,
        created_by=actor.auth_id,
    )
    db.add(link)
    await db.commit()
    await db.refresh(link)
    response = GuestLinkResponse.model_validate(link)
    return response.model_copy(
        update={
            "upload_url": (
                f"{settings.FRONTEND_URL.rstrip('/')}/media-vault/upload/{raw_token}"
            )
        }
    )


@router.get("/{vault_id}/guest-links", response_model=list[GuestLinkResponse])
async def list_guest_links(
    vault_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    rows = await db.execute(
        select(MediaVaultGuestLink)
        .where(MediaVaultGuestLink.vault_id == vault_id)
        .order_by(desc(MediaVaultGuestLink.created_at))
    )
    return list(rows.scalars().all())


@router.delete("/{vault_id}/guest-links/{link_id}", status_code=204)
async def revoke_guest_link(
    vault_id: uuid.UUID,
    link_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    link = await db.scalar(
        select(MediaVaultGuestLink).where(
            MediaVaultGuestLink.id == link_id,
            MediaVaultGuestLink.vault_id == vault_id,
        )
    )
    if not link:
        raise HTTPException(status_code=404, detail="Guest link not found")
    link.revoked_at = utc_now()
    await db.commit()


@router.post("/{vault_id}/batches", response_model=UploadBatchResponse, status_code=201)
async def create_member_batch(
    vault_id: uuid.UUID,
    payload: UploadBatchCreate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    role = await require_vault_role(db, vault=vault, actor=actor, minimum="contributor")
    can_bypass_window = (
        actor.is_admin or ROLE_RANK.get(role, -1) >= ROLE_RANK["curator"]
    )
    return await _create_batch(
        db,
        vault=vault,
        payload=payload,
        auth_id=actor.auth_id,
        member_id=actor.member_id,
        guest_link=None,
        bypass_upload_window=can_bypass_window,
    )


@router.post(
    "/{vault_id}/batches/{batch_id}/uploads/initiate",
    response_model=MultipartInitiateResponse,
)
async def initiate_member_upload(
    vault_id: uuid.UUID,
    batch_id: uuid.UUID,
    payload: MultipartInitiateRequest,
    request: Request,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    role = await require_vault_role(db, vault=vault, actor=actor, minimum="contributor")
    can_bypass_window = (
        actor.is_admin or ROLE_RANK.get(role, -1) >= ROLE_RANK["curator"]
    )
    batch = await _batch_for_actor(db, batch_id, actor=actor)
    if batch.vault_id != vault_id:
        raise HTTPException(status_code=404, detail="Batch not found in this vault")
    return await _initiate_upload(
        db,
        batch=batch,
        payload=payload,
        uploader_id=actor.auth_id,
        actor_member_id=actor.member_id,
        request=request,
        bypass_upload_window=can_bypass_window,
    )


@router.post(
    "/{vault_id}/batches/{batch_id}/uploads/{item_id}/parts",
    response_model=MultipartSignPartsResponse,
)
async def sign_member_parts(
    vault_id: uuid.UUID,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: MultipartSignPartsRequest,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    batch = await _batch_for_actor(db, batch_id, actor=actor)
    if batch.vault_id != vault_id:
        raise HTTPException(status_code=404, detail="Batch not found in this vault")
    item = await _upload_item_for_batch(db, item_id, batch)
    return await _sign_parts(item, payload)


@router.get("/{vault_id}/batches/{batch_id}/uploads/{item_id}/parts")
async def resume_member_parts(
    vault_id: uuid.UUID,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    batch = await _batch_for_actor(db, batch_id, actor=actor)
    if batch.vault_id != vault_id:
        raise HTTPException(status_code=404, detail="Batch not found in this vault")
    item = await _upload_item_for_batch(db, item_id, batch)
    if not item.multipart_upload_id:
        return {"parts": [], "status": item.processing_status}
    parts = await storage_service.list_multipart_parts(
        file_key=item.object_key, upload_id=item.multipart_upload_id
    )
    return {"parts": parts, "status": item.processing_status}


@router.post(
    "/{vault_id}/batches/{batch_id}/uploads/{item_id}/complete",
    response_model=VaultMediaResponse,
)
async def complete_member_upload(
    vault_id: uuid.UUID,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: MultipartCompleteRequest,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    batch = await _batch_for_actor(db, batch_id, actor=actor)
    if batch.vault_id != vault_id:
        raise HTTPException(status_code=404, detail="Batch not found in this vault")
    item = await _upload_item_for_batch(db, item_id, batch)
    return await _complete_upload(db, item=item, batch=batch, payload=payload)


@router.delete("/{vault_id}/batches/{batch_id}/uploads/{item_id}", status_code=204)
async def abort_member_upload(
    vault_id: uuid.UUID,
    batch_id: uuid.UUID,
    item_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    batch = await _batch_for_actor(db, batch_id, actor=actor)
    if batch.vault_id != vault_id:
        raise HTTPException(status_code=404, detail="Batch not found in this vault")
    item = await _upload_item_for_batch(db, item_id, batch)
    await _abort_upload(db, item=item)


@router.get("/{vault_id}/items", response_model=VaultMediaListResponse)
async def list_vault_items(
    vault_id: uuid.UUID,
    review_status: Optional[str] = None,
    consent_status: Optional[str] = None,
    media_type: Optional[str] = None,
    processing_status: str = "ready",
    label: Optional[str] = None,
    min_rating: Optional[int] = Query(default=None, ge=1, le=5),
    ready_for_social: bool = False,
    sort: Literal[
        "newest", "oldest", "duration_desc", "duration_asc", "rating_desc", "filename"
    ] = "newest",
    search: Optional[str] = None,
    duplicate_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=60, ge=1, le=200),
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    role = await effective_vault_role(db, vault_id=vault.id, actor=actor)
    if vault.owner_member_id == actor.member_id and not role:
        role = "contributor"
    if not role:
        raise HTTPException(status_code=403, detail="Vault access required")
    allowed_processing_states = {"ready", "uploading", "failed", "aborted", "all"}
    if processing_status not in allowed_processing_states:
        raise HTTPException(status_code=422, detail="Invalid processing status")
    conditions = [MediaItem.vault_id == vault_id, MediaItem.soft_deleted_at.is_(None)]
    if processing_status != "all":
        conditions.append(MediaItem.processing_status == processing_status)
    elif not actor.is_admin:
        conditions.append(MediaItem.processing_status == "ready")
    if role in {"viewer", "contributor"} and not actor.is_admin:
        # Explicit Vault grants (or standing operational grants) permit collaboration;
        # automatic attendance never widens private or individually selected recording audiences.
        now = utc_now()
        active_grant = await db.scalar(
            select(MediaVaultGrant.id).where(
                MediaVaultGrant.vault_id == vault.id,
                MediaVaultGrant.member_id == actor.member_id,
                MediaVaultGrant.revoked_at.is_(None),
                MediaVaultGrant.starts_at <= now,
                MediaVaultGrant.expires_at >= now,
            )
        )
        if (
            not active_grant
            and vault.owner_member_id is None
            and vault.status != "archived"
        ):
            active_grant = await active_standing_vault_role(
                db, member_id=actor.member_id, at=now
            )
        allowed = and_(
            MediaItem.review_status.in_(["approved", "published"]),
            MediaItem.consent_status == "cleared",
        )
        if not active_grant and vault.owner_member_id != actor.member_id:
            explicit_share = (
                select(MediaItemMemberShare.id)
                .where(
                    MediaItemMemberShare.media_item_id == MediaItem.id,
                    MediaItemMemberShare.member_id == actor.member_id,
                    MediaItemMemberShare.revoked_at.is_(None),
                )
                .exists()
            )
            allowed = and_(
                allowed,
                or_(
                    MediaItem.session_visibility.in_(
                        ["session_participants", "community"]
                    ),
                    and_(
                        MediaItem.session_visibility == "selected_members",
                        explicit_share,
                    ),
                ),
            )
        conditions.append(
            or_(
                MediaItem.uploaded_by == actor.auth_id,
                allowed,
            )
        )
    if review_status:
        conditions.append(MediaItem.review_status == review_status)
    if consent_status:
        conditions.append(MediaItem.consent_status == consent_status)
    if ready_for_social:
        conditions.append(MediaItem.review_status.in_(["approved", "published"]))
        conditions.append(MediaItem.consent_status == "cleared")
    if min_rating is not None:
        conditions.append(MediaItem.rating >= min_rating)
    if media_type:
        conditions.append(MediaItem.media_type == media_type.upper())
    if label:
        conditions.append(MediaItem.vault_labels.contains([label.strip()]))
    if search:
        term = f"%{search.strip()}%"
        conditions.append(
            or_(
                MediaItem.original_filename.ilike(term),
                cast(MediaItem.vault_labels, String).ilike(term),
                MediaItem.review_notes.ilike(term),
            )
        )
    if duplicate_only:
        conditions.append(MediaItem.duplicate_of_id.is_not(None))
    total = int(
        await db.scalar(select(func.count(MediaItem.id)).where(*conditions)) or 0
    )
    duration_expr = cast(MediaItem.metadata_info["duration_seconds"].astext, Float)
    order_by_clauses = {
        "newest": (
            desc(func.coalesce(MediaItem.captured_at, MediaItem.created_at)),
            desc(MediaItem.id),
        ),
        "oldest": (
            asc(func.coalesce(MediaItem.captured_at, MediaItem.created_at)),
            asc(MediaItem.id),
        ),
        "duration_desc": (
            desc(func.coalesce(duration_expr, 0.0)),
            desc(MediaItem.created_at),
        ),
        "duration_asc": (
            asc(func.coalesce(duration_expr, 999999.0)),
            desc(MediaItem.created_at),
        ),
        "rating_desc": (
            desc(func.coalesce(MediaItem.rating, 0)),
            desc(MediaItem.created_at),
        ),
        "filename": (
            asc(func.coalesce(MediaItem.original_filename, "")),
            desc(MediaItem.created_at),
        ),
    }[sort]
    result = await db.execute(
        select(MediaItem)
        .where(*conditions)
        .order_by(*order_by_clauses)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(result.scalars())
    featured_by_item: dict[uuid.UUID, list[uuid.UUID]] = {}
    if items:
        featured_rows = (
            await db.execute(
                select(
                    MediaItemFeaturedMember.media_item_id,
                    MediaItemFeaturedMember.member_id,
                ).where(
                    MediaItemFeaturedMember.media_item_id.in_([i.id for i in items])
                )
            )
        ).all()
        for item_id, member_id in featured_rows:
            featured_by_item.setdefault(item_id, []).append(member_id)
    missing_thumbnails: list[MediaItem] = []
    for item in items:
        if item.processing_status != "ready" or item.thumbnail_object_key:
            continue
        metadata = dict(item.metadata_info or {})
        if metadata.get("thumbnail_status") in {"pending", "processing"}:
            continue
        metadata["thumbnail_status"] = "pending"
        item.metadata_info = metadata
        missing_thumbnails.append(item)
    if missing_thumbnails:
        await db.commit()
        queue_failed = False
        for item in missing_thumbnails:
            try:
                await _enqueue_default_thumbnail(item)
            except Exception:
                logger.exception("Could not queue vault thumbnail for %s", item.id)
                metadata = dict(item.metadata_info or {})
                metadata["thumbnail_status"] = "failed"
                item.metadata_info = metadata
                queue_failed = True
        if queue_failed:
            await db.commit()
    return VaultMediaListResponse(
        items=[
            await _media_response(
                item, featured_member_ids=featured_by_item.get(item.id, [])
            )
            for item in items
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/my-videos/{media_item_id}/clips", response_model=ClipResponse, status_code=202
)
async def request_member_clip(
    media_item_id: uuid.UUID,
    payload: ClipCreate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Queue a short clip derivative or (for curators/admins) save a trimmed clip into the vault."""
    actor = await resolve_actor(current_user)
    is_admin = bool(getattr(actor, "is_admin", False))
    member_id = getattr(actor, "member_id", None)
    auth_id = getattr(actor, "auth_id", None) or getattr(current_user, "user_id", None)
    if not is_admin and not member_id:
        raise HTTPException(status_code=403, detail="Member profile required")
    item = await db.get(MediaItem, media_item_id)
    if not item or not item.vault_id:
        raise HTTPException(status_code=404, detail="Recording unavailable")
    vault = await get_vault_or_404(db, item.vault_id)
    vault_role: Optional[str] = "admin" if is_admin else None
    if not is_admin:
        vault_role = await effective_vault_role(db, vault_id=vault.id, actor=actor)
    is_curator_or_admin = is_admin or vault_role in {"curator", "admin"}
    if payload.save_to_vault and not is_curator_or_admin:
        raise HTTPException(
            status_code=403,
            detail="Only vault curators and administrators can save clips to a vault",
        )
    if not is_curator_or_admin:
        if not item.allow_member_clips or not await _member_can_view_video(
            db, member_id=member_id, item=item, vault=vault
        ):
            raise HTTPException(
                status_code=403, detail="Clipping is not permitted for this recording"
            )
    has_source = bool(
        (getattr(item, "object_key", None) or item.proxy_object_key)
        if payload.save_to_vault
        else item.proxy_object_key
    )
    if not has_source:
        raise HTTPException(status_code=409, detail="Playback preview is not ready yet")
    if not is_curator_or_admin and member_id:
        since = utc_now() - timedelta(days=1)
        clip_count = await db.scalar(
            select(func.count(MediaVaultClip.id)).where(
                MediaVaultClip.member_id == member_id,
                MediaVaultClip.created_at >= since,
            )
        )
        if int(clip_count or 0) >= 5:
            raise HTTPException(status_code=429, detail="Daily clip limit reached")
    resolved_clip_member_id = member_id or (
        uuid.UUID(str(auth_id)) if auth_id else uuid.uuid4()
    )
    requested_by_role = (
        "admin" if is_admin else ("curator" if is_curator_or_admin else "member")
    )
    clip = MediaVaultClip(
        id=uuid.uuid4(),
        media_item_id=item.id,
        member_id=resolved_clip_member_id,
        start_ms=payload.start_ms,
        end_ms=payload.end_ms,
        status="pending",
        requested_by_role=requested_by_role,
        save_to_vault=bool(payload.save_to_vault and is_curator_or_admin),
        clip_title=payload.title.strip() if payload.title else None,
        clip_labels=list(payload.labels or []),
        expires_at=utc_now() + timedelta(hours=24),
    )
    db.add(clip)
    await db.commit()
    try:
        pool = await _get_redis_pool()
        await pool.enqueue_job(
            "task_build_member_vault_clip", str(clip.id), _queue_name="arq:media"
        )
    except Exception:
        clip.status = "failed"
        clip.error_message = "Clip processing queue unavailable; try again"
        await db.commit()
        raise HTTPException(status_code=503, detail=clip.error_message)
    return ClipResponse(
        id=clip.id,
        status=clip.status,
        start_ms=clip.start_ms,
        end_ms=clip.end_ms,
        expires_at=clip.expires_at,
        save_to_vault=clip.save_to_vault,
        saved_media_item_id=clip.saved_media_item_id,
    )


@router.get("/my-videos/clips/{clip_id}", response_model=ClipResponse)
async def get_my_member_clip(
    clip_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    is_admin = bool(getattr(actor, "is_admin", False))
    member_id = getattr(actor, "member_id", None)
    clip = await db.get(MediaVaultClip, clip_id)
    if not clip or (not is_admin and clip.member_id != member_id):
        raise HTTPException(status_code=404, detail="Clip not found")
    item = await db.get(MediaItem, clip.media_item_id)
    vault = await db.get(MediaVault, item.vault_id) if item else None
    is_curator_or_admin = is_admin
    if not is_admin and vault:
        role = await effective_vault_role(db, vault_id=vault.id, actor=actor)
        is_curator_or_admin = role in {"curator", "admin"}
    if not is_curator_or_admin:
        if (
            not item
            or not vault
            or not item.allow_member_clips
            or not await _member_can_view_video(
                db, member_id=member_id, item=item, vault=vault
            )
        ):
            raise HTTPException(status_code=403, detail="Recording access was revoked")
    if not getattr(clip, "save_to_vault", False) and clip.expires_at <= utc_now():
        raise HTTPException(status_code=410, detail="Clip expired")
    url = None
    if clip.status == "ready" and clip.object_key:
        download_stem = (
            _safe_filename(clip.clip_title)
            if getattr(clip, "clip_title", None)
            else f"swimbuddz-swim-clip-{clip.id}"
        )
        if not download_stem.lower().endswith(".mp4"):
            download_stem = f"{download_stem}.mp4"
        url, method = await storage_service.generate_private_download_url(
            file_key=clip.object_key,
            expiration=settings.MEDIA_VAULT_SIGNED_URL_TTL_SECONDS,
            download_name=download_stem,
        )
        await write_audit(
            db,
            action="media.clip.download.authorized",
            actor=current_user,
            entity_type="media_vault_clip",
            entity_id=clip.id,
            new_value={"media_item_id": str(item.id), "delivery_method": method},
        )
        await db.commit()
    return ClipResponse(
        id=clip.id,
        status=clip.status,
        start_ms=clip.start_ms,
        end_ms=clip.end_ms,
        expires_at=clip.expires_at,
        save_to_vault=bool(getattr(clip, "save_to_vault", False)),
        saved_media_item_id=getattr(clip, "saved_media_item_id", None),
        download_url=url,
        error_message=clip.error_message if clip.status == "failed" else None,
    )


@router.get("/{vault_id}/member-search", response_model=list[CuratorMemberOption])
async def search_members_for_vault_curation(
    vault_id: uuid.UUID,
    q: str = Query(min_length=2, max_length=120),
    limit: int = Query(default=15, ge=1, le=30),
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Curator-scoped swimmer lookup for tagging featured members and individual sharing."""
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    rows = await search_members(q.strip(), calling_service="media", limit=limit)
    return [
        CuratorMemberOption(
            id=uuid.UUID(str(row["id"])),
            first_name=str(row.get("first_name") or ""),
            last_name=str(row.get("last_name") or ""),
            email=row.get("email"),
        )
        for row in rows
        if row.get("id")
    ]


@router.patch("/{vault_id}/items/visibility", response_model=dict)
async def change_session_media_visibility(
    vault_id: uuid.UUID,
    payload: SessionMediaPolicyUpdate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Curators and admins decide whether reviewed footage may be seen by attendees."""
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    ids = set(payload.media_item_ids)
    items = list(
        (
            await db.scalars(
                select(MediaItem).where(
                    MediaItem.vault_id == vault_id,
                    MediaItem.id.in_(ids),
                    MediaItem.soft_deleted_at.is_(None),
                )
            )
        ).all()
    )
    if len(items) != len(ids):
        raise HTTPException(
            status_code=404, detail="One or more recordings are unavailable"
        )
    if payload.session_visibility == "session_participants" and any(
        not (item.source_session_id or vault.session_id) for item in items
    ):
        raise HTTPException(
            status_code=422,
            detail="Session participant sharing needs an associated session",
        )
    if payload.session_visibility != "private" and any(
        item.media_type not in {MediaType.VIDEO, MediaType.IMAGE}
        or item.processing_status != "ready"
        or item.review_status not in {"approved", "published"}
        or item.consent_status != "cleared"
        for item in items
    ):
        raise HTTPException(
            status_code=422,
            detail="Only ready, consent-cleared approved videos or photos can be shared",
        )
    preview_jobs: list[tuple[uuid.UUID, bool]] = []
    for item in items:
        item.session_visibility = payload.session_visibility
        item.allow_member_clips = (
            payload.allow_member_clips
            if payload.session_visibility != "private"
            and item.media_type == MediaType.VIDEO
            else False
        )
        item.allow_member_downloads = (
            payload.allow_member_downloads
            if payload.session_visibility != "private"
            else False
        )
        if payload.session_visibility != "private":
            is_video = item.media_type == MediaType.VIDEO
            derivative_key = (
                item.proxy_object_key if is_video else item.thumbnail_object_key
            )
            status_key = "proxy_status" if is_video else "thumbnail_status"
            if not derivative_key:
                metadata = dict(item.metadata_info or {})
                if metadata.get(status_key) not in {"pending", "processing"}:
                    metadata[status_key] = "pending"
                    item.metadata_info = metadata
                    preview_jobs.append((item.id, is_video))
    await write_audit(
        db,
        action="media.vault.visibility.update",
        actor=current_user,
        entity_id=vault_id,
        entity_type="media_vault",
        new_value={
            "item_ids": [str(i) for i in ids],
            "visibility": payload.session_visibility,
            "allow_member_clips": payload.allow_member_clips,
            "allow_member_downloads": payload.allow_member_downloads,
        },
    )
    await db.commit()
    for item_id, is_video in preview_jobs:
        try:
            pool = await _get_redis_pool()
            await pool.enqueue_job(
                "task_build_vault_preview",
                str(item_id),
                is_video,
                False,
                _queue_name="arq:media",
            )
        except Exception:
            logger.exception("Could not schedule shared recording preview %s", item_id)
    return {"updated": len(items)}


@router.post("/my-media/{media_item_id}/preview", status_code=202)
async def request_my_shared_preview(
    media_item_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Allow an authorised member to retry playback preparation, once per window."""
    actor = await resolve_actor(current_user)
    item = await db.get(MediaItem, media_item_id)
    vault = await db.get(MediaVault, item.vault_id) if item else None
    can_view = bool(
        actor.member_id
        and item
        and vault
        and await _member_can_view_video(
            db, member_id=actor.member_id, item=item, vault=vault
        )
    )
    if not can_view and actor.member_id and item and vault:
        role = await effective_vault_role(db, vault_id=vault.id, actor=actor)
        can_view = bool(
            role in {"viewer", "contributor", "curator", "admin"}
            and item.processing_status == "ready"
            and item.soft_deleted_at is None
            and vault.deleted_at is None
            and vault.status != "archived"
            and (
                role in {"curator", "admin"}
                or item.uploaded_by == actor.auth_id
                or (
                    item.review_status in {"approved", "published"}
                    and item.consent_status == "cleared"
                )
            )
        )
    if not can_view:
        raise HTTPException(status_code=403, detail="This media is not shared with you")
    if item.media_type == MediaType.VIDEO and item.proxy_object_key:
        return {"status": "ready"}
    if item.media_type == MediaType.IMAGE and item.thumbnail_object_key:
        return {"status": "ready"}
    metadata = dict(item.metadata_info or {})
    now = utc_now()
    last_request = metadata.get("member_preview_requested_at")
    if last_request:
        try:
            from datetime import datetime as _dt

            elapsed = now - _dt.fromisoformat(last_request)
            if elapsed < timedelta(minutes=5):
                return {"status": str(metadata.get("proxy_status") or "pending")}
        except (ValueError, TypeError):
            pass
    status_key = (
        "proxy_status" if item.media_type == MediaType.VIDEO else "thumbnail_status"
    )
    metadata[status_key] = "pending"
    metadata["member_preview_requested_at"] = now.isoformat()
    item.metadata_info = metadata
    await db.commit()
    try:
        pool = await _get_redis_pool()
        await pool.enqueue_job(
            "task_build_vault_preview",
            str(item.id),
            item.media_type == MediaType.VIDEO,
            False,
            _queue_name="arq:media",
        )
    except Exception:
        logger.exception("Failed to enqueue private member media preview %s", item.id)
        metadata[status_key] = "failed"
        item.metadata_info = metadata
        await db.commit()
        raise HTTPException(
            status_code=503, detail="Preview service unavailable; retry shortly"
        )
    return {"status": "pending"}


@router.patch("/{vault_id}/items/assignment", response_model=MediaAssignmentResponse)
async def assign_media_to_swimmers_or_session(
    vault_id: uuid.UUID,
    payload: MediaAssignmentRequest,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Associate existing media; optionally grant explicitly approved access."""
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    ids = set(payload.media_item_ids)
    items = list(
        (
            await db.scalars(
                select(MediaItem).where(
                    MediaItem.vault_id == vault.id,
                    MediaItem.id.in_(ids),
                    MediaItem.soft_deleted_at.is_(None),
                )
            )
        ).all()
    )
    if len(items) != len(ids):
        raise HTTPException(
            status_code=404, detail="One or more media items were not found"
        )
    if (
        payload.session_id
        and vault.session_id
        and vault.session_id != payload.session_id
    ):
        raise HTTPException(
            status_code=422,
            detail="Media in a session-specific Vault cannot be reassigned to an unrelated session",
        )
    if payload.session_id:
        sessions = await get_sessions_by_ids(
            [str(payload.session_id)], calling_service="media"
        )
        if not any(str(row["id"]) == str(payload.session_id) for row in sessions):
            raise HTTPException(
                status_code=422, detail="Selected session does not exist"
            )
    existing = list(
        (
            await db.scalars(
                select(MediaItemFeaturedMember).where(
                    MediaItemFeaturedMember.media_item_id.in_(ids),
                )
            )
        ).all()
    )
    existing_pairs = {(row.media_item_id, row.member_id) for row in existing}
    targets = set(payload.member_ids)
    existing_shares = {}
    preview_jobs: list[tuple[uuid.UUID, bool]] = []
    if payload.grant_access_to_featured:
        if not targets:
            raise HTTPException(
                status_code=422, detail="Select a swimmer before granting access"
            )
        if any(
            item.processing_status != "ready"
            or item.review_status not in {"approved", "published"}
            or item.consent_status != "cleared"
            or item.media_type not in {MediaType.IMAGE, MediaType.VIDEO}
            or item.session_visibility == "session_participants"
            for item in items
        ):
            raise HTTPException(
                status_code=422,
                detail="Sharing requires approved, consent-cleared media with Private or Selected Members visibility",
            )
        shares = await db.scalars(
            select(MediaItemMemberShare).where(
                MediaItemMemberShare.media_item_id.in_(ids),
                MediaItemMemberShare.member_id.in_(targets),
            )
        )
        existing_shares = {(row.media_item_id, row.member_id): row for row in shares}
    if payload.replace_featured:
        for row in existing:
            if row.member_id not in targets:
                await db.delete(row)
    for item in items:
        if payload.session_id:
            item.source_session_id = payload.session_id
            if item.session_visibility == "session_participants":
                # Changing a session must never silently expose this recording
                # to an entirely different audience.
                item.session_visibility = "private"
                item.allow_member_clips = False
                item.allow_member_downloads = False
        if payload.grant_access_to_featured:
            item.session_visibility = "selected_members"
            if item.media_type == MediaType.VIDEO and not item.proxy_object_key:
                preview_jobs.append((item.id, True))
            if item.media_type == MediaType.IMAGE and not item.thumbnail_object_key:
                preview_jobs.append((item.id, False))
        for member_id in targets:
            if payload.grant_access_to_featured:
                share = existing_shares.get((item.id, member_id))
                if share:
                    share.revoked_at = None
                else:
                    db.add(
                        MediaItemMemberShare(
                            media_item_id=item.id,
                            member_id=member_id,
                            created_by=uuid.UUID(str(current_user.user_id)),
                        )
                    )
            if (item.id, member_id) not in existing_pairs:
                db.add(
                    MediaItemFeaturedMember(
                        media_item_id=item.id,
                        member_id=member_id,
                        created_by=uuid.UUID(str(current_user.user_id)),
                    )
                )
    await write_audit(
        db,
        action="media.vault.assignment.updated",
        actor=current_user,
        entity_type="media_vault",
        entity_id=vault_id,
        new_value={
            "media_item_ids": [str(x) for x in ids],
            "member_ids": [str(x) for x in targets],
            "session_id": str(payload.session_id) if payload.session_id else None,
            "grant_access_to_featured": payload.grant_access_to_featured,
        },
    )
    await db.commit()
    for item_id, is_video in preview_jobs:
        try:
            pool = await _get_redis_pool()
            await pool.enqueue_job(
                "task_build_vault_preview",
                str(item_id),
                is_video,
                False,
                _queue_name="arq:media",
            )
        except Exception:
            logger.exception(
                "Could not queue newly shared media derivative %s", item_id
            )
    return MediaAssignmentResponse(updated_count=len(items))


@router.post("/{vault_id}/items/shares", response_model=MemberVideoShareResponse)
async def share_vault_videos_with_members(
    vault_id: uuid.UUID,
    payload: MemberVideoShareRequest,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Explicit sharing; attendance by itself is never permission to see recordings."""
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    ids = list(set(payload.media_item_ids))
    member_ids = list(set(payload.member_ids))
    rows = await db.scalars(
        select(MediaItem).where(
            MediaItem.vault_id == vault_id,
            MediaItem.id.in_(ids),
            MediaItem.soft_deleted_at.is_(None),
        )
    )
    items = list(rows.all())
    if len(items) != len(ids):
        raise HTTPException(
            status_code=404, detail="One or more media items were not found"
        )
    if payload.action == "grant" and any(
        item.session_visibility != "selected_members" for item in items
    ):
        raise HTTPException(
            status_code=422,
            detail="Switch visibility to Selected Members before granting individual access",
        )
    if payload.action == "grant" and any(
        item.media_type not in {MediaType.VIDEO, MediaType.IMAGE}
        or item.processing_status != "ready"
        or item.review_status not in {"approved", "published"}
        or item.consent_status != "cleared"
        for item in items
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Only approved, consent-cleared, ready videos may be shared with members"
            ),
        )
    existing_rows = await db.scalars(
        select(MediaItemMemberShare).where(
            MediaItemMemberShare.media_item_id.in_(ids),
            MediaItemMemberShare.member_id.in_(member_ids),
        )
    )
    existing = {(row.media_item_id, row.member_id): row for row in existing_rows}
    now = utc_now()
    changed = 0
    for item in items:
        for member_id in member_ids:
            share = existing.get((item.id, member_id))
            if payload.action == "revoke":
                if share and share.revoked_at is None:
                    share.revoked_at = now
                    changed += 1
            elif share:
                if share.revoked_at is not None:
                    share.revoked_at = None
                    changed += 1
            else:
                db.add(
                    MediaItemMemberShare(
                        media_item_id=item.id,
                        member_id=member_id,
                        created_by=uuid.UUID(str(current_user.user_id)),
                    )
                )
                changed += 1
    preview_jobs: list[tuple[uuid.UUID, bool]] = []
    if payload.action == "grant":
        for item in items:
            is_video = item.media_type == MediaType.VIDEO
            if (is_video and item.proxy_object_key) or (
                not is_video and item.thumbnail_object_key
            ):
                continue
            key = "proxy_status" if is_video else "thumbnail_status"
            metadata = dict(item.metadata_info or {})
            if metadata.get(key) not in {"pending", "processing"}:
                metadata[key] = "pending"
                item.metadata_info = metadata
                preview_jobs.append((item.id, is_video))
    await write_audit(
        db,
        action=f"media.vault.member_share.{payload.action}",
        actor=current_user,
        entity_id=vault_id,
        entity_type="media_vault",
        new_value={
            "media_item_ids": [str(x) for x in ids],
            "member_ids": [str(x) for x in member_ids],
            "changed": changed,
        },
    )
    await db.commit()
    # Video derivatives are prepared in the existing worker. Member sharing
    # never changes the original or publishes it, and a queue outage should
    # not roll back a successfully saved access grant.
    for media_item_id, is_video in preview_jobs:
        try:
            pool = await _get_redis_pool()
            await pool.enqueue_job(
                "task_build_vault_preview",
                str(media_item_id),
                is_video,
                False,
                _queue_name="arq:media",
            )
        except Exception:
            logger.exception("Could not queue shared member video %s", media_item_id)
    return MemberVideoShareResponse(affected_count=changed)


@router.patch("/{vault_id}/items/{item_id}", response_model=VaultMediaResponse)
async def review_item(
    vault_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: ReviewUpdate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    item = await db.scalar(
        select(MediaItem).where(MediaItem.id == item_id, MediaItem.vault_id == vault_id)
    )
    if not item:
        raise HTTPException(status_code=404, detail="Vault media not found")
    updates = payload.model_dump(exclude_unset=True)
    replace_labels = updates.pop("labels", None)
    add_labels = updates.pop("add_labels", None)
    remove_labels = updates.pop("remove_labels", None)
    for key, value in updates.items():
        setattr(item, key, value)
    if (
        replace_labels is not None
        or add_labels is not None
        or remove_labels is not None
    ):
        item.vault_labels = _apply_label_mutations(
            item.vault_labels,
            replace=replace_labels,
            add_labels=add_labels,
            remove_labels=remove_labels,
        )
    item.reviewed_by = actor.auth_id
    item.reviewed_at = utc_now()
    await db.commit()
    await db.refresh(item)
    return await _media_response(item)


@router.patch("/{vault_id}/items", response_model=list[VaultMediaResponse])
async def bulk_review_items(
    vault_id: uuid.UUID,
    payload: BulkReviewRequest,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    rows = await db.execute(
        select(MediaItem).where(
            MediaItem.vault_id == vault_id,
            MediaItem.id.in_(payload.media_item_ids),
            MediaItem.soft_deleted_at.is_(None),
        )
    )
    items = list(rows.scalars().all())
    updates = payload.model_dump(exclude={"media_item_ids"}, exclude_unset=True)
    replace_labels = updates.pop("labels", None)
    add_labels = updates.pop("add_labels", None)
    remove_labels = updates.pop("remove_labels", None)
    has_label_mutation = (
        replace_labels is not None
        or add_labels is not None
        or remove_labels is not None
    )
    for item in items:
        for key, value in updates.items():
            setattr(item, key, value)
        if has_label_mutation:
            item.vault_labels = _apply_label_mutations(
                item.vault_labels,
                replace=replace_labels,
                add_labels=add_labels,
                remove_labels=remove_labels,
            )
        item.reviewed_by = actor.auth_id
        item.reviewed_at = utc_now()
    await db.commit()
    return [await _media_response(item) for item in items]


@router.post(
    "/{vault_id}/items/delete",
    response_model=VaultMediaDeleteResponse,
)
async def delete_vault_items(
    vault_id: uuid.UUID,
    payload: VaultMediaDeleteRequest,
    request: Request,
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    """Remove vault media, optionally deleting every stored copy permanently."""

    vault = await get_vault_or_404(db, vault_id)
    rows = await db.execute(
        select(MediaItem).where(
            MediaItem.vault_id == vault_id,
            MediaItem.id.in_(payload.media_item_ids),
            MediaItem.soft_deleted_at.is_(None),
        )
    )
    items = list(rows.scalars().all())
    if len(items) != len(set(payload.media_item_ids)):
        raise HTTPException(
            status_code=404, detail="One or more vault items are missing"
        )

    deleted_at = utc_now()
    bytes_deleted = 0
    for item in items:
        previous = {
            "filename": item.original_filename,
            "size_bytes": item.size_bytes,
            "processing_status": item.processing_status,
            "labels": list(item.vault_labels or []),
            "published_media_id": (
                str(item.published_media_id) if item.published_media_id else None
            ),
        }
        if item.multipart_upload_id:
            await storage_service.abort_multipart_upload(
                file_key=item.object_key,
                upload_id=item.multipart_upload_id,
            )
            item.multipart_upload_id = None

        if payload.delete_from_storage:
            for key in {
                item.object_key,
                item.proxy_object_key,
                item.thumbnail_object_key,
            }:
                if key:
                    await storage_service.delete_media(
                        key,
                        bucket_type=BucketType.PRIVATE,
                        is_key=True,
                        strict=True,
                    )
            if item.processing_status == "ready":
                bytes_deleted += int(item.size_bytes or 0)

            if item.published_media_id:
                published = await db.get(MediaItem, item.published_media_id)
                if published and not published.soft_deleted_at:
                    album_items = await db.execute(
                        select(AlbumItem).where(AlbumItem.media_item_id == published.id)
                    )
                    for album_item in album_items.scalars().all():
                        await db.delete(album_item)
                    await storage_service.delete_media(
                        published.file_url,
                        published.thumbnail_url,
                        bucket_type=BucketType.PUBLIC,
                        strict=True,
                    )
                    published.soft_deleted_at = deleted_at
                item.published_media_id = None
                item.published_at = None

        item.soft_deleted_at = deleted_at
        item.metadata_info = {
            **(item.metadata_info or {}),
            "vault_delete_mode": (
                "permanent" if payload.delete_from_storage else "vault_only"
            ),
            "vault_deleted_at": deleted_at.isoformat(),
        }
        await write_audit(
            db,
            action=(
                "media.vault.delete_permanently"
                if payload.delete_from_storage
                else "media.vault.remove"
            ),
            actor=current_user,
            entity_id=item.id,
            request=request,
            old_value=previous,
            new_value={
                "soft_deleted_at": deleted_at.isoformat(),
                "storage_deleted": payload.delete_from_storage,
            },
        )

    if payload.delete_from_storage:
        vault.used_bytes = max(0, int(vault.used_bytes or 0) - bytes_deleted)
    await db.commit()
    return VaultMediaDeleteResponse(
        removed_count=len(items),
        storage_deleted_count=len(items) if payload.delete_from_storage else 0,
        bytes_deleted=bytes_deleted,
    )


@router.post("/{vault_id}/publish", response_model=list[VaultMediaResponse])
async def publish_items(
    vault_id: uuid.UUID,
    payload: PublishRequest,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    rows = await db.execute(
        select(MediaItem).where(
            MediaItem.vault_id == vault_id,
            MediaItem.id.in_(payload.media_item_ids),
            MediaItem.processing_status == "ready",
            MediaItem.soft_deleted_at.is_(None),
        )
    )
    items = list(rows.scalars().all())
    invalid = [
        item.id
        for item in items
        if item.review_status not in {"approved", "shortlisted"}
        or item.consent_status != "cleared"
    ]
    if invalid:
        raise HTTPException(
            status_code=409,
            detail=(
                "Every published item must be approved/shortlisted and "
                "consent-cleared"
            ),
        )
    if not vault.published_album_id:
        album_type = (
            AlbumType.SESSION
            if vault.session_id
            else AlbumType.EVENT
            if vault.event_id
            else AlbumType.GENERAL
        )
        linked_entity_type = (
            "session" if vault.session_id else "event" if vault.event_id else None
        )
        album = Album(
            title=payload.album_title or vault.title,
            description=vault.description,
            album_type=album_type,
            linked_entity_id=vault.session_id or vault.event_id,
            linked_entity_type=linked_entity_type,
            is_public=payload.make_album_public,
            created_by=actor.auth_id,
        )
        db.add(album)
        await db.flush()
        vault.published_album_id = album.id
    else:
        album = await db.get(Album, vault.published_album_id)
        if album and payload.make_album_public:
            album.is_public = True
    max_order = int(
        await db.scalar(
            select(func.coalesce(func.max(AlbumItem.order), 0)).where(
                AlbumItem.album_id == vault.published_album_id
            )
        )
        or 0
    )
    for item in items:
        if item.published_media_id:
            continue
        public_key = (
            f"gallery/vaults/{vault.id}/{item.id}/"
            f"{_safe_filename(item.original_filename or str(item.id))}"
        )
        public_url = await storage_service.copy_private_to_public(
            source_key=item.object_key,
            destination_key=public_key,
            content_type=item.content_type or "application/octet-stream",
        )
        published = MediaItem(
            media_type=item.media_type,
            file_url=public_url,
            thumbnail_url=None,
            title=item.title or item.original_filename,
            description=item.description,
            alt_text=item.alt_text,
            metadata_info={
                **(item.metadata_info or {}),
                "source_vault_id": str(vault.id),
                "source_media_id": str(item.id),
            },
            is_processed=True,
            uploaded_by=actor.auth_id,
            vault_labels=list(item.vault_labels or []),
        )
        db.add(published)
        await db.flush()
        max_order += 1
        db.add(
            AlbumItem(
                album_id=vault.published_album_id,
                media_item_id=published.id,
                order=max_order,
            )
        )
        item.published_media_id = published.id
        item.published_at = utc_now()
        item.review_status = "published"
    vault.status = "published"
    await db.commit()
    return [await _media_response(item) for item in items]


@router.post(
    "/{vault_id}/items/{item_id}/preview/generate",
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_item_preview(
    vault_id: uuid.UUID,
    item_id: uuid.UUID,
    force: bool = False,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Queue an optional review derivative; never touches the original object."""
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    item = await db.scalar(
        select(MediaItem).where(
            MediaItem.id == item_id,
            MediaItem.vault_id == vault_id,
            MediaItem.processing_status == "ready",
            MediaItem.soft_deleted_at.is_(None),
        )
    )
    if not item:
        raise HTTPException(status_code=404, detail="Vault media not found")
    if not (
        vault.owner_member_id == actor.member_id and item.uploaded_by == actor.auth_id
    ):
        await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    is_video = item.media_type == MediaType.VIDEO
    force = force and is_video
    if not force and (
        (is_video and item.proxy_object_key)
        or (not is_video and item.thumbnail_object_key)
    ):
        return {"status": "ready"}
    metadata = dict(item.metadata_info or {})
    status_key = "proxy_status" if is_video else "thumbnail_status"
    if metadata.get(status_key) not in {"pending", "processing"}:
        metadata[status_key] = "pending"
        item.metadata_info = metadata
        await db.commit()
        pool = await _get_redis_pool()
        await pool.enqueue_job(
            "task_build_vault_preview",
            str(item.id),
            is_video,
            force and is_video,
            _queue_name="arq:media",
        )
    return {"status": metadata.get(status_key, "pending")}


@router.post(
    "/my-videos/{media_item_id}/download",
    response_model=DownloadAuthorizationResponse,
)
async def authorize_member_video_download(
    media_item_id: uuid.UUID,
    request: Request,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """Download only an individually allowed, consent-cleared original recording."""
    actor = await resolve_actor(current_user)
    if not actor.member_id:
        raise HTTPException(status_code=403, detail="Member profile required")
    item = await db.get(MediaItem, media_item_id)
    if not item or not item.vault_id or not item.object_key:
        raise HTTPException(status_code=404, detail="Video unavailable")
    vault = await get_vault_or_404(db, item.vault_id)
    if not item.allow_member_downloads or not await _member_can_view_video(
        db, member_id=actor.member_id, item=item, vault=vault
    ):
        raise HTTPException(status_code=403, detail="Full video download not permitted")
    # Bound network egress per request; larger recordings can be shared as short clips.
    if int(item.size_bytes or 0) > 512 * 1024**2:
        raise HTTPException(
            status_code=413,
            detail="Full video exceeds the 512 MiB member download limit; save a short clip instead",
        )
    ttl = min(settings.MEDIA_VAULT_SIGNED_URL_TTL_SECONDS, 300)
    url, method = await storage_service.generate_private_download_url(
        file_key=item.object_key,
        expiration=ttl,
        download_name=item.original_filename or f"swimbuddz-{item.id}.mp4",
    )
    ip, agent = _request_metadata(request)
    transfer = MediaTransferLog(
        vault_id=vault.id,
        media_item_id=item.id,
        object_key=item.object_key,
        actor_id=actor.auth_id,
        actor_member_id=actor.member_id,
        transfer_type="original",
        direction="download",
        delivery_method=method,
        bytes_authorized=int(item.size_bytes or 0),
        ip_address=ip,
        user_agent=agent,
    )
    db.add(transfer)
    await write_audit(
        db,
        action="media.member_original_download.authorized",
        actor=current_user,
        entity_type="media_vault",
        entity_id=vault.id,
        new_value={
            "media_item_id": str(item.id),
            "bytes_authorized": int(item.size_bytes or 0),
        },
    )
    await db.commit()
    await db.refresh(transfer)
    return DownloadAuthorizationResponse(
        transfer_id=transfer.id,
        url=url,
        expires_in_seconds=ttl,
        bytes_authorized=int(item.size_bytes or 0),
        filename=item.original_filename or f"swimbuddz-{item.id}.mp4",
    )


@router.post(
    "/{vault_id}/items/{item_id}/download",
    response_model=DownloadAuthorizationResponse,
)
async def authorize_item_download(
    vault_id: uuid.UUID,
    item_id: uuid.UUID,
    request: Request,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    role = await require_vault_role(db, vault=vault, actor=actor, minimum="contributor")
    item = await db.scalar(
        select(MediaItem).where(
            MediaItem.id == item_id,
            MediaItem.vault_id == vault_id,
            MediaItem.processing_status == "ready",
            MediaItem.soft_deleted_at.is_(None),
        )
    )
    if not item:
        raise HTTPException(status_code=404, detail="Vault media not found")
    if role == "contributor" and item.uploaded_by != actor.auth_id:
        raise HTTPException(status_code=403, detail="Original download denied")
    ttl = settings.MEDIA_VAULT_SIGNED_URL_TTL_SECONDS
    url, delivery_method = await storage_service.generate_private_download_url(
        file_key=item.object_key,
        expiration=ttl,
        download_name=item.original_filename or str(item.id),
    )
    ip, user_agent = _request_metadata(request)
    transfer = MediaTransferLog(
        vault_id=vault_id,
        media_item_id=item.id,
        object_key=item.object_key,
        actor_id=actor.auth_id,
        actor_member_id=actor.member_id,
        transfer_type="original",
        direction="download",
        delivery_method=delivery_method,
        bytes_authorized=int(item.size_bytes or 0),
        ip_address=ip,
        user_agent=user_agent,
    )
    db.add(transfer)
    await db.commit()
    await db.refresh(transfer)
    return DownloadAuthorizationResponse(
        transfer_id=transfer.id,
        url=url,
        expires_in_seconds=ttl,
        bytes_authorized=int(item.size_bytes or 0),
        filename=item.original_filename or str(item.id),
    )


@router.post("/{vault_id}/transfers/{transfer_id}/complete", status_code=204)
async def complete_transfer_measurement(
    vault_id: uuid.UUID,
    transfer_id: uuid.UUID,
    payload: TransferCompletionRequest,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    transfer = await db.scalar(
        select(MediaTransferLog).where(
            MediaTransferLog.id == transfer_id,
            MediaTransferLog.vault_id == vault_id,
        )
    )
    if not transfer:
        raise HTTPException(status_code=404, detail="Transfer not found")
    if transfer.actor_id != actor.auth_id and not actor.is_admin:
        raise HTTPException(status_code=403, detail="Transfer access denied")
    transfer.status = "completed" if payload.succeeded else "failed"
    transfer.bytes_transferred = min(
        payload.bytes_transferred, transfer.bytes_authorized
    )
    transfer.measurement_source = "client_callback"
    transfer.completed_at = utc_now()
    await db.commit()


@router.post("/{vault_id}/exports", response_model=ExportResponse, status_code=202)
async def create_export(
    vault_id: uuid.UUID,
    payload: ExportCreate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    export_stats = await db.execute(
        select(
            func.count(MediaItem.id),
            func.coalesce(func.sum(MediaItem.size_bytes), 0),
        ).where(
            MediaItem.vault_id == vault_id,
            MediaItem.id.in_(payload.media_item_ids),
            MediaItem.processing_status == "ready",
            MediaItem.soft_deleted_at.is_(None),
        )
    )
    count, selected_bytes = export_stats.one()
    count = int(count or 0)
    if count != len(set(payload.media_item_ids)):
        raise HTTPException(
            status_code=404, detail="One or more media items are missing"
        )
    if payload.preset == "original" and int(selected_bytes or 0) >= 5 * 1024**4:
        raise HTTPException(
            status_code=413,
            detail="Select less than five TiB per original ZIP export",
        )
    export = MediaVaultExport(
        vault_id=vault_id,
        requested_by=actor.auth_id,
        preset=payload.preset,
        media_item_ids=[str(item_id) for item_id in payload.media_item_ids],
        expires_at=utc_now() + timedelta(hours=settings.MEDIA_VAULT_EXPORT_TTL_HOURS),
    )
    db.add(export)
    await db.commit()
    await db.refresh(export)
    pool = await _get_redis_pool()
    await pool.enqueue_job(
        "task_build_vault_export",
        str(export.id),
        _queue_name="arq:media",
    )
    return export


@router.get("/{vault_id}/exports", response_model=list[ExportResponse])
async def list_exports(
    vault_id: uuid.UUID,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    rows = await db.execute(
        select(MediaVaultExport)
        .where(MediaVaultExport.vault_id == vault_id)
        .order_by(desc(MediaVaultExport.created_at))
        .limit(100)
    )
    return list(rows.scalars().all())


@router.post(
    "/{vault_id}/exports/{export_id}/download",
    response_model=DownloadAuthorizationResponse,
)
async def authorize_export_download(
    vault_id: uuid.UUID,
    export_id: uuid.UUID,
    request: Request,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="curator")
    export = await db.scalar(
        select(MediaVaultExport).where(
            MediaVaultExport.id == export_id,
            MediaVaultExport.vault_id == vault_id,
        )
    )
    if not export or export.status != "ready" or not export.object_key:
        raise HTTPException(status_code=409, detail="Export is not ready")
    if export.expires_at < utc_now():
        raise HTTPException(status_code=410, detail="Export has expired")
    ttl = min(
        settings.MEDIA_VAULT_SIGNED_URL_TTL_SECONDS,
        max(60, int((export.expires_at - utc_now()).total_seconds())),
    )
    url, delivery_method = await storage_service.generate_private_download_url(
        file_key=export.object_key,
        expiration=ttl,
        download_name=f"{vault.capture_date.isoformat()}-{vault.title}.zip",
    )
    ip, user_agent = _request_metadata(request)
    transfer = MediaTransferLog(
        vault_id=vault_id,
        export_id=export.id,
        object_key=export.object_key,
        actor_id=actor.auth_id,
        actor_member_id=actor.member_id,
        transfer_type="export",
        direction="download",
        delivery_method=delivery_method,
        bytes_authorized=export.size_bytes,
        ip_address=ip,
        user_agent=user_agent,
    )
    db.add(transfer)
    await db.commit()
    await db.refresh(transfer)
    return DownloadAuthorizationResponse(
        transfer_id=transfer.id,
        url=url,
        expires_in_seconds=ttl,
        bytes_authorized=export.size_bytes,
        filename=f"{vault.capture_date.isoformat()}-{vault.title}.zip",
    )


@router.get("/admin/bandwidth", response_model=BandwidthSummary)
async def bandwidth_summary(
    months: int = Query(default=12, ge=1, le=36),
    current_user: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    start = utc_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    start = (start - timedelta(days=31 * (months - 1))).replace(day=1)
    month_expr = func.date_trunc("month", MediaTransferLog.created_at)
    reconciled_sources = ("s3_access_log",)
    is_reconciled = MediaTransferLog.measurement_source.in_(reconciled_sources)
    transfer_rows = await db.execute(
        select(
            month_expr.label("month"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            MediaTransferLog.direction == "upload",
                            MediaTransferLog.bytes_transferred,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            MediaTransferLog.direction == "download",
                            MediaTransferLog.bytes_authorized,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            MediaTransferLog.direction == "download",
                            MediaTransferLog.bytes_transferred,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (MediaTransferLog.direction == "download") & ~is_reconciled,
                            MediaTransferLog.bytes_authorized,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .where(
            MediaTransferLog.created_at >= start,
        )
        .group_by(month_expr)
        .order_by(month_expr)
    )
    access_month_expr = func.date_trunc("month", MediaAccessLogEvent.occurred_at)
    # Matched original/export requests and unattributed derivative preview
    # downloads are disjoint S3 request IDs. Original requests without a
    # matching authorization are NOT added here: their authorized-byte
    # estimate may still be included below, so counting both would inflate
    # the effective usage number.
    is_matched = MediaAccessLogEvent.match_status == "matched"
    is_derivative_delivery = and_(
        MediaAccessLogEvent.object_key.like("vault-derivatives/%"),
        MediaAccessLogEvent.match_status != "matched",
    )
    access_rows = await db.execute(
        select(
            access_month_expr.label("month"),
            func.coalesce(
                func.sum(
                    case(
                        (is_matched, MediaAccessLogEvent.bytes_sent),
                        else_=0,
                    )
                ),
                0,
            ).label("matched_bytes"),
            func.coalesce(
                func.sum(
                    case(
                        (is_derivative_delivery, MediaAccessLogEvent.bytes_sent),
                        else_=0,
                    )
                ),
                0,
            ).label("unattributed_derivative_bytes"),
        )
        .where(
            MediaAccessLogEvent.occurred_at >= start,
            MediaAccessLogEvent.provider == "s3",
            or_(is_matched, is_derivative_delivery),
        )
        .group_by(access_month_expr)
        .order_by(access_month_expr)
    )
    buckets_by_month: dict[str, dict[str, int | str]] = {}
    for month, upload, authorized, completed, pending in transfer_rows.all():
        month_key = month.astimezone(timezone.utc).strftime("%Y-%m")
        buckets_by_month[month_key] = {
            "month": month_key,
            "upload_bytes": int(upload),
            "download_authorized_bytes": int(authorized),
            "download_completed_bytes": int(completed),
            "download_reconciled_bytes": 0,
            "download_pending_estimate_bytes": int(pending),
            "download_effective_bytes": int(pending),
        }
    for month, reconciled, derivative_bytes in access_rows.all():
        month_key = month.astimezone(timezone.utc).strftime("%Y-%m")
        bucket = buckets_by_month.setdefault(
            month_key,
            {
                "month": month_key,
                "upload_bytes": 0,
                "download_authorized_bytes": 0,
                "download_completed_bytes": 0,
                "download_reconciled_bytes": 0,
                "download_pending_estimate_bytes": 0,
                "download_effective_bytes": 0,
            },
        )
        bucket["download_reconciled_bytes"] = int(reconciled)
        bucket["download_effective_bytes"] = (
            int(bucket["download_pending_estimate_bytes"])
            + int(reconciled)
            + int(derivative_bytes)
        )
    buckets = [buckets_by_month[key] for key in sorted(buckets_by_month)]
    current_key = utc_now().strftime("%Y-%m")
    current_effective = next(
        (
            bucket["download_effective_bytes"]
            for bucket in buckets
            if bucket["month"] == current_key
        ),
        0,
    )
    last_processed_at = await db.scalar(
        select(func.max(MediaAccessLogObject.processed_at)).where(
            MediaAccessLogObject.provider == "s3",
            MediaAccessLogObject.status == "completed",
        )
    )
    allowance = 100 * 1024**3
    return BandwidthSummary(
        months=buckets,
        current_month_download_bytes=current_effective,
        allowance_remaining_bytes=max(0, allowance - current_effective),
        reconciliation_enabled=bool(
            settings.MEDIA_VAULT_BANDWIDTH_RECONCILIATION_ENABLED
            and settings.MEDIA_VAULT_ACCESS_LOG_BUCKET.strip()
        ),
        reconciliation_last_processed_at=last_processed_at,
        measurement_note=(
            "Estimated vault usage includes S3-measured matched original/export "
            "downloads, S3-measured unattributed preview/derivative downloads, "
            "and authorized-byte estimates for original/export transfers not yet "
            "reconciled. Unmatched original S3 requests are excluded to avoid "
            "potential double counting against estimates. S3 access logs are "
            "best-effort and can be delayed or incomplete. The 100 GiB allowance "
            "is AWS-account-wide; AWS Billing remains authoritative, and these "
            "figures do not measure Supabase egress."
        ),
    )


@router.post(
    "/{vault_id}/items/{item_id}/takedown",
    response_model=TakedownResponse,
    status_code=201,
)
async def request_takedown(
    vault_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: TakedownCreate,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    role = await require_vault_role(db, vault=vault, actor=actor, minimum="contributor")
    item = await db.scalar(
        select(MediaItem).where(MediaItem.id == item_id, MediaItem.vault_id == vault_id)
    )
    if not item:
        raise HTTPException(status_code=404, detail="Vault media not found")
    if role == "contributor" and item.uploaded_by != actor.auth_id:
        raise HTTPException(status_code=403, detail="Takedown access denied")
    item.consent_status = "takedown"
    if item.published_media_id:
        published = await db.get(MediaItem, item.published_media_id)
        if published:
            album_items = await db.execute(
                select(AlbumItem).where(AlbumItem.media_item_id == published.id)
            )
            for album_item in album_items.scalars().all():
                await db.delete(album_item)
            await storage_service.delete_media(
                published.file_url,
                bucket_type=BucketType.PUBLIC,
                strict=True,
            )
            published.soft_deleted_at = utc_now()
        item.metadata_info = {
            **(item.metadata_info or {}),
            "takedown_published_media_id": str(item.published_media_id),
        }
        item.published_media_id = None
        item.published_at = None
        item.review_status = "rejected"
    takedown = MediaTakedownRequest(
        media_item_id=item.id,
        requested_by=actor.auth_id,
        reason=payload.reason,
    )
    db.add(takedown)
    await db.commit()
    await db.refresh(takedown)
    return takedown


@router.patch("/{vault_id}/takedowns/{takedown_id}", response_model=TakedownResponse)
async def resolve_takedown(
    vault_id: uuid.UUID,
    takedown_id: uuid.UUID,
    payload: TakedownResolve,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    actor = await resolve_actor(current_user)
    vault = await get_vault_or_404(db, vault_id)
    await require_vault_role(db, vault=vault, actor=actor, minimum="admin")
    takedown = await db.scalar(
        select(MediaTakedownRequest)
        .join(MediaItem)
        .where(
            MediaTakedownRequest.id == takedown_id,
            MediaItem.vault_id == vault_id,
        )
    )
    if not takedown:
        raise HTTPException(status_code=404, detail="Takedown request not found")
    takedown.status = payload.status
    takedown.resolution_notes = payload.resolution_notes
    takedown.resolved_by = actor.auth_id
    takedown.resolved_at = utc_now()
    await db.commit()
    await db.refresh(takedown)
    return takedown
