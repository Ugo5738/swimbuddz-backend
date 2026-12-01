"""Curator editorial parity, standing curator grants, vault clips, and vault context enrichment."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from services.media_service.routers import vaults
from services.media_service.schemas.vault import (
    ClipCreate,
    ReviewUpdate,
    SessionMediaPolicyUpdate,
    StandingGrantCreate,
)
from services.media_service.services import vault_access
from services.media_service.tasks.member_clips import _clip_filename, _merge_clip_labels
from services.media_service.tasks.vault_lifecycle import vault_fields_from_session


def test_standing_grant_schema_defaults_and_validation():
    grant = StandingGrantCreate(member_id=uuid.uuid4())
    assert grant.role == "curator"
    assert grant.can_download_originals is True
    assert grant.expires_at is None

    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    with pytest.raises(ValidationError, match="expires_at must be after starts_at"):
        StandingGrantCreate(
            member_id=uuid.uuid4(),
            role="curator",
            starts_at=start,
            expires_at=start - timedelta(days=1),
        )


@pytest.mark.asyncio
async def test_standing_curator_covers_operational_vaults_but_never_personal_vaults(
    monkeypatch,
):
    member_id = uuid.uuid4()
    actor = vault_access.VaultActor(
        auth_id=uuid.uuid4(), member_id=member_id, is_admin=False
    )
    op_vault = SimpleNamespace(
        id=uuid.uuid4(), owner_member_id=None, deleted_at=None, status="review"
    )
    personal_vault = SimpleNamespace(
        id=uuid.uuid4(), owner_member_id=uuid.uuid4(), deleted_at=None, status="open"
    )
    archived_vault = SimpleNamespace(
        id=uuid.uuid4(), owner_member_id=None, deleted_at=None, status="archived"
    )

    monkeypatch.setattr(
        vault_access,
        "active_standing_vault_role",
        AsyncMock(return_value="curator"),
    )
    monkeypatch.setattr(
        vault_access, "verified_attendee_role", AsyncMock(return_value=None)
    )

    empty_rows = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    db_op = SimpleNamespace(
        execute=AsyncMock(return_value=empty_rows),
        get=AsyncMock(return_value=op_vault),
    )
    assert (
        await vault_access.effective_vault_role(
            db_op, vault_id=op_vault.id, actor=actor
        )
        == "curator"
    )

    db_personal = SimpleNamespace(
        execute=AsyncMock(return_value=empty_rows),
        get=AsyncMock(return_value=personal_vault),
    )
    assert (
        await vault_access.effective_vault_role(
            db_personal, vault_id=personal_vault.id, actor=actor
        )
        is None
    )

    db_archived = SimpleNamespace(
        execute=AsyncMock(return_value=empty_rows),
        get=AsyncMock(return_value=archived_vault),
    )
    assert (
        await vault_access.effective_vault_role(
            db_archived, vault_id=archived_vault.id, actor=actor
        )
        is None
    )


@pytest.mark.asyncio
async def test_curator_can_clip_and_save_to_vault_without_member_clip_flag_or_daily_cap(
    monkeypatch,
):
    member_id = uuid.uuid4()
    vault_id = uuid.uuid4()
    video = SimpleNamespace(
        id=uuid.uuid4(),
        vault_id=vault_id,
        allow_member_clips=False,
        object_key="vaults/2026-12-01/v/originals/1/raw.mov",
        proxy_object_key="vault-derivatives/v/1/proxy.mp4",
    )
    added = []
    db = SimpleNamespace(
        get=AsyncMock(return_value=video),
        add=MagicMock(side_effect=added.append),
        commit=AsyncMock(),
        scalar=AsyncMock(return_value=99),  # exceeds member 5/day limit
    )
    monkeypatch.setattr(
        vaults,
        "resolve_actor",
        AsyncMock(
            return_value=SimpleNamespace(
                member_id=member_id, is_admin=False, auth_id=uuid.uuid4()
            )
        ),
    )
    monkeypatch.setattr(
        vaults, "get_vault_or_404", AsyncMock(return_value=SimpleNamespace(id=vault_id))
    )
    monkeypatch.setattr(
        vaults, "effective_vault_role", AsyncMock(return_value="curator")
    )
    enqueue = AsyncMock()
    monkeypatch.setattr(
        vaults,
        "_get_redis_pool",
        AsyncMock(return_value=SimpleNamespace(enqueue_job=enqueue)),
    )

    response = await vaults.request_member_clip(
        video.id,
        ClipCreate(
            start_ms=4000,
            end_ms=16000,
            save_to_vault=True,
            title="Freestyle Push-Off",
            labels=["Reel", "Freestyle"],
        ),
        current_user=SimpleNamespace(user_id=str(uuid.uuid4())),
        db=db,
    )
    assert response.status == "pending"
    assert response.save_to_vault is True
    assert len(added) == 1
    assert added[0].requested_by_role == "curator"
    assert added[0].save_to_vault is True
    assert added[0].clip_title == "Freestyle Push-Off"
    assert added[0].clip_labels == ["Reel", "Freestyle"]
    enqueue.assert_awaited_once()


@pytest.mark.asyncio
async def test_regular_member_cannot_save_clip_into_vault(monkeypatch):
    member_id = uuid.uuid4()
    vault_id = uuid.uuid4()
    video = SimpleNamespace(
        id=uuid.uuid4(),
        vault_id=vault_id,
        allow_member_clips=True,
        proxy_object_key="vault-derivatives/v/1/proxy.mp4",
    )
    db = SimpleNamespace(get=AsyncMock(return_value=video))
    monkeypatch.setattr(
        vaults,
        "resolve_actor",
        AsyncMock(
            return_value=SimpleNamespace(
                member_id=member_id, is_admin=False, auth_id=uuid.uuid4()
            )
        ),
    )
    monkeypatch.setattr(
        vaults, "get_vault_or_404", AsyncMock(return_value=SimpleNamespace(id=vault_id))
    )
    monkeypatch.setattr(
        vaults, "effective_vault_role", AsyncMock(return_value="viewer")
    )

    with pytest.raises(HTTPException) as exc:
        await vaults.request_member_clip(
            video.id,
            ClipCreate(start_ms=1000, end_ms=5000, save_to_vault=True),
            current_user=SimpleNamespace(user_id=str(uuid.uuid4())),
            db=db,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_curator_bypasses_upload_window_while_contributor_does_not(monkeypatch):
    vault_id = uuid.uuid4()
    vault = SimpleNamespace(id=vault_id)
    payload = vaults.UploadBatchCreate(
        expected_files=1,
        expected_bytes=1024,
        consent_attested=True,
        consent_attestation_text="I confirm consent and safeguarding notice was followed.",
    )
    monkeypatch.setattr(
        vaults,
        "resolve_actor",
        AsyncMock(
            return_value=SimpleNamespace(
                auth_id=uuid.uuid4(), member_id=uuid.uuid4(), is_admin=False
            )
        ),
    )
    monkeypatch.setattr(vaults, "get_vault_or_404", AsyncMock(return_value=vault))
    create_batch_mock = AsyncMock(return_value="ok")
    monkeypatch.setattr(vaults, "_create_batch", create_batch_mock)

    monkeypatch.setattr(vaults, "require_vault_role", AsyncMock(return_value="curator"))
    await vaults.create_member_batch(
        vault_id, payload, current_user=SimpleNamespace(), db=AsyncMock()
    )
    assert create_batch_mock.await_args.kwargs["bypass_upload_window"] is True

    monkeypatch.setattr(
        vaults, "require_vault_role", AsyncMock(return_value="contributor")
    )
    await vaults.create_member_batch(
        vault_id, payload, current_user=SimpleNamespace(), db=AsyncMock()
    )
    assert create_batch_mock.await_args.kwargs["bypass_upload_window"] is False


@pytest.mark.asyncio
async def test_curator_can_update_visibility_on_approved_cleared_media(monkeypatch):
    media_id = uuid.uuid4()
    vault_id = uuid.uuid4()
    video = SimpleNamespace(
        id=media_id,
        media_type=vaults.MediaType.VIDEO,
        processing_status="ready",
        review_status="approved",
        consent_status="cleared",
        session_visibility="private",
        allow_member_clips=False,
        allow_member_downloads=False,
        source_session_id=uuid.uuid4(),
        proxy_object_key="vault-derivatives/v/1/proxy.mp4",
        thumbnail_object_key="vault-derivatives/v/1/thumb.jpg",
    )
    monkeypatch.setattr(
        vaults,
        "resolve_actor",
        AsyncMock(return_value=SimpleNamespace(member_id=uuid.uuid4(), is_admin=False)),
    )
    monkeypatch.setattr(
        vaults,
        "get_vault_or_404",
        AsyncMock(return_value=SimpleNamespace(id=vault_id, session_id=None)),
    )
    monkeypatch.setattr(vaults, "require_vault_role", AsyncMock(return_value="curator"))
    monkeypatch.setattr(vaults, "write_audit", AsyncMock())
    db = SimpleNamespace(
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [video])),
        commit=AsyncMock(),
    )

    res = await vaults.change_session_media_visibility(
        vault_id,
        SessionMediaPolicyUpdate(
            media_item_ids=[media_id],
            session_visibility="session_participants",
            allow_member_clips=True,
            allow_member_downloads=False,
        ),
        current_user=SimpleNamespace(user_id=str(uuid.uuid4())),
        db=db,
    )
    assert res["updated"] == 1
    assert video.session_visibility == "session_participants"
    assert video.allow_member_clips is True


def test_additive_and_subtractive_label_mutations():
    assert vaults._apply_label_mutations(
        ["Freestyle", "Yaba"], add_labels=["reel", "freestyle"]
    ) == ["Freestyle", "Yaba", "reel"]
    assert vaults._apply_label_mutations(
        ["Freestyle", "Yaba", "Reel"], remove_labels=["yaba"]
    ) == ["Freestyle", "Reel"]
    assert vaults._apply_label_mutations(["Old"], replace=["Fresh", "Clip"]) == [
        "Fresh",
        "Clip",
    ]

    parsed = ReviewUpdate(add_labels=["  Reel ", "reel", "Coaching"])
    assert parsed.add_labels == ["Reel", "Coaching"]


def test_programme_and_location_enrichment_for_academy_yaba_and_club():
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    fields = vault_fields_from_session(
        {
            "id": str(uuid.uuid4()),
            "title": "Beginner Freestyle Week 3",
            "session_type": "cohort_class",
            "location": "rowe_park_pool",
            "location_name": "Rowe Park Sports Centre",
            "cohort_id": str(uuid.uuid4()),
            "starts_at": "2026-12-05T07:00:00+01:00",
            "ends_at": "2026-12-05T08:30:00+01:00",
            "timezone": "Africa/Lagos",
        },
        now=now,
    )
    assert fields["settings_json"]["session_type"] == "cohort_class"
    assert fields["settings_json"]["session_location"] == "rowe_park_pool"

    fake_vault = SimpleNamespace(
        event_id=None, session_id=uuid.uuid4(), title="Beginner Freestyle Week 3"
    )
    assert vaults._programme_label_for("cohort_class", vault=fake_vault) == "Academy"
    assert vaults._programme_label_for("club", vault=fake_vault) == "Club"
    assert (
        vaults._location_area_for(
            location_enum="rowe_park_pool", location_name="Rowe Park Sports Centre"
        )
        == "Yaba"
    )
    assert (
        vaults._location_area_for(
            location_enum="sunfit_pool", location_name="Sunfit Pool"
        )
        == "Ago"
    )
    assert (
        vaults._location_area_for(
            location_enum="federal_palace_pool", location_name="Federal Palace"
        )
        == "Victoria Island"
    )


def test_clip_filename_and_label_merging():
    name = _clip_filename(
        clip_title="Amara 25m Freestyle",
        original_filename="IMG_1001.MOV",
        start_ms=4000,
        end_ms=16000,
    )
    assert name == "Amara 25m Freestyle-clip-00m04s-00m16s.mp4"
    assert _merge_clip_labels(["Reel", "clip", "Freestyle"]) == [
        "Reel",
        "clip",
        "Freestyle",
    ]
    assert _merge_clip_labels(["Reel"]) == ["Reel", "Clip"]
