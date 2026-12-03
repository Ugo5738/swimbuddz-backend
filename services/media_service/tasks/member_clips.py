"""Short, private member clip derivatives and curated vault clips."""

from __future__ import annotations

import asyncio
import re
import subprocess
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import select

from libs.common.datetime_utils import utc_now
from libs.common.logging import get_logger
from libs.db.config import AsyncSessionLocal
from services.media_service.models import (
    MediaItem,
    MediaType,
    MediaVault,
    MediaVaultClip,
)
from services.media_service.services.storage import (
    AWS_REGION,
    BucketType,
    storage_service,
)

logger = get_logger(__name__)
_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._()\- ]+")


def _format_span_token(total_seconds: int) -> str:
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    if hours > 0:
        return f"{hours:02d}h{minutes:02d}m{seconds:02d}s"
    return f"{minutes:02d}m{seconds:02d}s"


def _clip_filename(
    *,
    clip_title: str | None,
    original_filename: str | None,
    start_ms: int,
    end_ms: int,
) -> str:
    start_s = max(0, start_ms // 1000)
    end_s = max(start_s + 1, end_ms // 1000)
    span = f"{_format_span_token(start_s)}-{_format_span_token(end_s)}"
    raw_base = (clip_title or "").strip() or (
        Path(original_filename).stem if original_filename else "swim-clip"
    )
    cleaned = _FILENAME_SAFE.sub("_", raw_base).strip(" ._")[:160] or "swim-clip"
    return f"{cleaned}-clip-{span}.mp4"


def _merge_clip_labels(labels: list[str] | None) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for raw in [*(labels or []), "Clip"]:
        label = " ".join(str(raw).strip().split())
        if not label:
            continue
        key = label.casefold()
        if key not in seen:
            merged.append(label[:40])
            seen.add(key)
    return merged[:20]


async def build_member_vault_clip(clip_id: str) -> dict:
    uid = uuid.UUID(clip_id)
    async with AsyncSessionLocal() as db:
        clip = await db.get(MediaVaultClip, uid)
        if not clip or clip.status != "pending":
            return {"status": "not_pending"}
        item = await db.get(MediaItem, clip.media_item_id)
        is_privileged = getattr(clip, "requested_by_role", "member") in {
            "curator",
            "admin",
        }
        save_to_vault = bool(getattr(clip, "save_to_vault", False)) and is_privileged
        source_key = (
            (item.object_key or item.proxy_object_key)
            if (item and save_to_vault)
            else (item.proxy_object_key if item else None)
        )
        if (
            not item
            or not source_key
            or (not is_privileged and not item.allow_member_clips)
        ):
            clip.status = "failed"
            clip.error_message = "Source video is no longer accessible for clipping"
            await db.commit()
            return {"status": "failed"}
        vault = await db.get(MediaVault, item.vault_id) if item.vault_id else None
        if not vault or vault.deleted_at is not None:
            clip.status = "failed"
            clip.error_message = "Source vault is no longer available"
            await db.commit()
            return {"status": "failed"}
        clip.status = "processing"
        await db.commit()
        vault_id = item.vault_id
        vault_capture_date = vault.capture_date.isoformat()
        source_session_id = item.source_session_id or vault.session_id
        source_consent = item.consent_status
        source_filename = item.original_filename
        source_uploaded_by = item.uploaded_by
        clip_title = getattr(clip, "clip_title", None)
        clip_labels = list(getattr(clip, "clip_labels", None) or [])
        start = clip.start_ms / 1000
        duration = (clip.end_ms - clip.start_ms) / 1000
    try:
        with tempfile.TemporaryDirectory() as folder:
            source = str(Path(folder) / "source.mp4")
            target = str(Path(folder) / "clip.mp4")
            thumb = str(Path(folder) / "thumb.jpg")
            await asyncio.to_thread(
                storage_service.s3_client.download_file,
                storage_service.bucket_private,
                source_key,
                source,
            )

            def render():
                duration_probe = subprocess.run(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration",
                        "-of",
                        "default=noprint_wrappers=1:nokey=1",
                        source,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=45,
                )
                if duration_probe.returncode:
                    raise RuntimeError("Unable to inspect video duration")
                total_seconds = float(duration_probe.stdout.strip())
                if start >= total_seconds or start + duration > total_seconds + 0.25:
                    raise ValueError(
                        "Requested clip range exceeds source video duration"
                    )
                crf = "20" if save_to_vault else "26"
                preset = "fast" if save_to_vault else "veryfast"
                audio_bitrate = "128k" if save_to_vault else "96k"
                encode_timeout = max(600, min(7200, int(duration * 4) + 300))
                encode_res = subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-ss",
                        f"{start:.3f}",
                        "-i",
                        source,
                        "-t",
                        f"{duration:.3f}",
                        "-c:v",
                        "libx264",
                        "-preset",
                        preset,
                        "-crf",
                        crf,
                        "-c:a",
                        "aac",
                        "-b:a",
                        audio_bitrate,
                        "-movflags",
                        "+faststart",
                        target,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=encode_timeout,
                )
                if encode_res.returncode:
                    return encode_res, False
                thumb_ok = False
                if save_to_vault:
                    thumb_res = subprocess.run(
                        [
                            "ffmpeg",
                            "-y",
                            "-ss",
                            str(min(0.5, max(0.0, duration / 3))),
                            "-i",
                            target,
                            "-frames:v",
                            "1",
                            "-vf",
                            "scale='min(720,iw)':-2",
                            thumb,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                    thumb_ok = thumb_res.returncode == 0 and Path(thumb).exists()
                return encode_res, thumb_ok

            result, thumb_ok = await asyncio.to_thread(render)
            if result.returncode:
                raise RuntimeError(result.stderr[-500:])
            clip_size = Path(target).stat().st_size
            if not save_to_vault and clip_size > 512 * 1024**2:
                raise ValueError(
                    "The clip exceeds the 512 MiB download size limit; select a shorter range"
                )
            if save_to_vault:
                new_media_id = uuid.uuid4()
                filename = _clip_filename(
                    clip_title=clip_title,
                    original_filename=source_filename,
                    start_ms=int(start * 1000),
                    end_ms=int((start + duration) * 1000),
                )
                object_key = (
                    f"vaults/{vault_capture_date}/{vault_id}/"
                    f"originals/{new_media_id}/{filename}"
                )
                with open(target, "rb") as stream:
                    await storage_service.upload_private_fileobj(
                        file_key=object_key, fileobj=stream, content_type="video/mp4"
                    )
                thumb_key: str | None = None
                if thumb_ok:
                    thumb_key = f"vault-derivatives/{vault_id}/{new_media_id}/thumb.jpg"
                    with open(thumb, "rb") as thumb_stream:
                        await storage_service.upload_private_fileobj(
                            file_key=thumb_key,
                            fileobj=thumb_stream,
                            content_type="image/jpeg",
                        )
                canonical_url = (
                    f"https://{storage_service.bucket_private}.s3.{AWS_REGION}."
                    f"amazonaws.com/{object_key}"
                )
                async with AsyncSessionLocal() as db:
                    clip = await db.get(MediaVaultClip, uid)
                    vault_row = await db.get(MediaVault, vault_id)
                    if not clip or not vault_row:
                        return {"status": "missing"}
                    new_item = MediaItem(
                        id=new_media_id,
                        media_type=MediaType.VIDEO,
                        file_url=canonical_url,
                        thumbnail_url=None,
                        title=clip_title or Path(filename).stem,
                        uploaded_by=source_uploaded_by,
                        source_media_id=clip.media_item_id,
                        vault_id=vault_id,
                        source_session_id=source_session_id,
                        object_key=object_key,
                        bucket_type=BucketType.PRIVATE.value,
                        original_filename=filename,
                        content_type="video/mp4",
                        size_bytes=clip_size,
                        processing_status="ready",
                        review_status="shortlisted",
                        consent_status=(
                            source_consent
                            if source_consent in {"restricted", "takedown"}
                            else "unreviewed"
                        ),
                        vault_labels=_merge_clip_labels(clip_labels),
                        session_visibility="private",
                        allow_member_clips=bool(vault_row.default_allow_member_clips),
                        allow_member_downloads=bool(
                            vault_row.default_allow_member_downloads
                        ),
                        proxy_object_key=object_key,
                        thumbnail_object_key=thumb_key,
                        is_processed=True,
                        metadata_info={
                            "original_preserved": True,
                            "auto_transcoded": False,
                            "is_curated_clip": True,
                            "clipped_from_media_id": str(clip.media_item_id),
                            "clip_start_ms": clip.start_ms,
                            "clip_end_ms": clip.end_ms,
                            "duration_seconds": round(duration, 2),
                            "proxy_status": "ready",
                            "thumbnail_status": "ready" if thumb_key else "pending",
                        },
                    )
                    db.add(new_item)
                    # Flush the new MediaItem before referencing it from
                    # MediaVaultClip.saved_media_item_id so Postgres FK
                    # constraint fk_media_vault_clips_saved_media_item_id
                    # sees the parent media_items row first.
                    await db.flush()
                    vault_row.used_bytes = int(vault_row.used_bytes or 0) + clip_size
                    clip.status = "ready"
                    clip.object_key = object_key
                    clip.saved_media_item_id = new_media_id
                    await db.commit()
                return {"status": "ready", "saved_media_item_id": str(new_media_id)}

            object_key = f"vault-derivatives/{vault_id}/{uid}/member-clip.mp4"
            with open(target, "rb") as stream:
                await storage_service.upload_private_fileobj(
                    file_key=object_key, fileobj=stream, content_type="video/mp4"
                )
        async with AsyncSessionLocal() as db:
            clip = await db.get(MediaVaultClip, uid)
            if not clip:
                return {"status": "missing"}
            clip.status = "ready"
            clip.object_key = object_key
            await db.commit()
        return {"status": "ready"}
    except Exception as exc:
        logger.exception("Member video clip %s failed", uid)
        user_error = (
            str(exc)[:300]
            if isinstance(exc, ValueError)
            else "Clip rendering failed while saving. Please try again or contact the media team."
        )
        async with AsyncSessionLocal() as db:
            clip = await db.get(MediaVaultClip, uid)
            if clip:
                clip.status = "failed"
                clip.error_message = user_error
                await db.commit()
        return {"status": "failed"}


async def cleanup_expired_member_clips() -> dict:
    """Remove expired temporary derivatives, leaving source originals and saved vault clips unchanged."""
    async with AsyncSessionLocal() as db:
        clips = list(
            (
                await db.scalars(
                    select(MediaVaultClip)
                    .where(
                        MediaVaultClip.expires_at < utc_now(),
                        MediaVaultClip.object_key.is_not(None),
                        MediaVaultClip.save_to_vault.is_(False),
                    )
                    .limit(100)
                )
            ).all()
        )
        count = 0
        for clip in clips:
            try:
                await asyncio.to_thread(
                    storage_service.s3_client.delete_object,
                    Bucket=storage_service.bucket_private,
                    Key=clip.object_key,
                )
                clip.object_key = None
                clip.status = "expired"
                count += 1
            except Exception:
                logger.exception("Could not clean up member clip %s", clip.id)
        await db.commit()
    return {"deleted": count}
