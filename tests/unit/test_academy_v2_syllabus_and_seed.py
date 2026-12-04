"""Unit tests for V2 curriculum seed integrity (F1-A1 + Beginner Method + Coach L1)
and the read-only V2 syllabus resolver.
"""

import re
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts.seed.academy_curriculum_v2 import (
    DRILLS,
    LESSONS,
    MILESTONES,
    MODULES,
    QUIZZES,
    REMEDIAL_DRILLS,
)
from services.academy_service.services.v2_syllabus import (
    _extract_rubric_summary,
    build_program_v2_syllabus,
)

CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{2,79}$")


@pytest.mark.unit
def test_v2_seed_catalog_codes_and_referential_integrity():
    drill_codes = [item["code"] for item in DRILLS]
    milestone_codes = [item["code"] for item in MILESTONES]
    quiz_codes = [item["code"] for item in QUIZZES]
    lesson_codes = [item["code"] for item in LESSONS]
    module_codes = [item["code"] for item in MODULES]

    # Unique, valid stable codes across every catalog kind
    for label, codes in [
        ("drills", drill_codes),
        ("milestones", milestone_codes),
        ("quizzes", quiz_codes),
        ("lessons", lesson_codes),
        ("modules", module_codes),
    ]:
        assert len(codes) == len(set(codes)), f"Duplicate codes in {label}"
        for code in codes:
            assert CODE_RE.match(code), f"Invalid code {code} in {label}"

    # Verify Beginner Method (18 drills, 4 modules) & Coach L1 (6 drills, 3 modules) present
    beg_drills = [c for c in drill_codes if c.startswith("DRL-BEG-")]
    coach_drills = [c for c in drill_codes if c.startswith("DRL-COACH-")]
    assert len(beg_drills) == 18
    assert len(coach_drills) == 6
    assert {
        "MOD-BEG-S1-COMFORT",
        "MOD-BEG-S2-MOVEMENT",
        "MOD-BEG-S3-HEAD-ROTATION",
        "MOD-BEG-S4-BODY-ROTATION",
        "MOD-COACH-L1-FOUNDATIONS",
        "MOD-COACH-L1-OPS-VIDEO",
        "MOD-COACH-L1-PRACTICUM",
    }.issubset(set(module_codes))

    drill_set = set(drill_codes)
    milestone_set = set(milestone_codes)
    quiz_set = set(quiz_codes)
    lesson_set = set(lesson_codes)

    # Validate Drill fields
    for item in DRILLS:
        assert item["primary_focal_cue"].strip()
        assert isinstance(item["steps_json"], list) and len(item["steps_json"]) >= 2
        assert isinstance(item["safety_json"], dict)

    # Validate Milestone fields
    for item in MILESTONES:
        assert item["evidence_policy"] in {"video", "time_trial", "observation"}
        assert isinstance(item["rubric_json"], dict) and item["rubric_json"].get("goal")
        assert isinstance(item["rubric_json"].get("criteria"), list)
        assert len(item["rubric_json"]["criteria"]) >= 2

    # Validate Quiz fields
    for item in QUIZZES:
        assert 1 <= item["passing_percent"] <= 100
        assert len(item["questions_json"]) >= 1
        for q in item["questions_json"]:
            assert 0 <= q["correct_index"] < len(q["options"])

    # Validate Lesson -> Drill links
    for item in LESSONS:
        assert item["duration_minutes"] > 0
        seen_drills = set()
        seen_orders = set()
        for drill_code, order_index, sets, _distance in item["drills"]:
            assert (
                drill_code in drill_set
            ), f"Missing drill {drill_code} in {item['code']}"
            assert drill_code not in seen_drills
            assert order_index not in seen_orders
            assert sets > 0
            seen_drills.add(drill_code)
            seen_orders.add(order_index)

    # Validate Module -> Lesson / Milestone / Quiz links
    for item in MODULES:
        assert len(item["outcomes_json"]) >= 1
        assert len(item["lessons"]) == len(set(item["lessons"]))
        for lesson_code in item["lessons"]:
            assert (
                lesson_code in lesson_set
            ), f"Missing lesson {lesson_code} in {item['code']}"
        seen_ms_orders = set()
        for ms_code, _req, order_idx in item["milestones"]:
            assert (
                ms_code in milestone_set
            ), f"Missing milestone {ms_code} in {item['code']}"
            assert order_idx not in seen_ms_orders
            seen_ms_orders.add(order_idx)
        for qz_code, _req in item["quizzes"]:
            assert qz_code in quiz_set, f"Missing quiz {qz_code} in {item['code']}"

    # Validate Remedial drill links
    seen_pairs = set()
    for ms_code, drill_code, priority, tip in REMEDIAL_DRILLS:
        assert ms_code in milestone_set
        assert drill_code in drill_set
        assert (ms_code, drill_code) not in seen_pairs
        assert priority >= 0
        assert tip.strip()
        seen_pairs.add((ms_code, drill_code))


@pytest.mark.unit
def test_extract_rubric_summary_handles_mixed_shapes():
    goal, criteria = _extract_rubric_summary(
        {
            "goal": "Swim 25m calmly",
            "criteria": [
                "side-breathing",
                {"label": "Neutral head"},
                {"code": "steady-exhale"},
            ],
        }
    )
    assert goal == "Swim 25m calmly"
    assert criteria == ["side-breathing", "Neutral head", "steady-exhale"]
    assert _extract_rubric_summary(None) == (None, [])


class _FakeResult:
    def __init__(self, items):
        self._items = items

    def scalars(self):
        return self

    def all(self):
        return self._items


@pytest.mark.asyncio
@pytest.mark.unit
async def test_build_program_v2_syllabus_empty_program():
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_FakeResult([]), _FakeResult([])])
    program_id = uuid.uuid4()

    result = await build_program_v2_syllabus(db, program_id)

    assert result == {
        "program_id": str(program_id),
        "has_v2_curriculum": False,
        "modules": [],
        "standalone_milestones": [],
        "total_modules": 0,
        "total_lessons": 0,
        "total_milestones": 0,
        "total_quizzes": 0,
    }


@pytest.mark.asyncio
@pytest.mark.unit
async def test_build_program_v2_syllabus_assembles_stacked_modules_and_deduplicates_milestones():
    program_id = uuid.uuid4()
    mod_def_id = uuid.uuid4()
    mod_ver_id = uuid.uuid4()
    lesson_def_id = uuid.uuid4()
    lesson_ver_id = uuid.uuid4()
    drill_def_id = uuid.uuid4()
    drill_ver_id = uuid.uuid4()
    ms_mod_def_id = uuid.uuid4()
    ms_mod_ver_id = uuid.uuid4()
    ms_extra_def_id = uuid.uuid4()
    ms_extra_ver_id = uuid.uuid4()
    quiz_def_id = uuid.uuid4()
    quiz_ver_id = uuid.uuid4()

    mod_link = SimpleNamespace(
        id=uuid.uuid4(),
        program_id=program_id,
        module_version_id=mod_ver_id,
        order_index=0,
    )
    direct_ms_links = [
        # Duplicate of module milestone -> must NOT appear in standalone_milestones
        SimpleNamespace(
            id=uuid.uuid4(),
            program_id=program_id,
            milestone_version_id=ms_mod_ver_id,
            required_for_completion=True,
            target_week=2,
        ),
        # Distinct standalone milestone -> appears in standalone_milestones
        SimpleNamespace(
            id=uuid.uuid4(),
            program_id=program_id,
            milestone_version_id=ms_extra_ver_id,
            required_for_completion=False,
            target_week=5,
        ),
    ]

    mod_ver = SimpleNamespace(
        id=mod_ver_id,
        module_id=mod_def_id,
        version=1,
        state="published",
        outcomes_json=["Swim calmly"],
    )
    mod_def = SimpleNamespace(
        id=mod_def_id,
        code="MOD-BEG-S1-COMFORT",
        title="Beginner Stage 1",
        description="Comfort in water",
    )
    mod_lesson_link = SimpleNamespace(
        id=uuid.uuid4(),
        module_version_id=mod_ver_id,
        lesson_version_id=lesson_ver_id,
        order_index=0,
    )
    mod_ms_link = SimpleNamespace(
        id=uuid.uuid4(),
        module_version_id=mod_ver_id,
        milestone_version_id=ms_mod_ver_id,
        required_for_completion=True,
        order_index=0,
    )
    mod_quiz_link = SimpleNamespace(
        id=uuid.uuid4(),
        module_version_id=mod_ver_id,
        quiz_version_id=quiz_ver_id,
        required_for_completion=True,
    )
    lesson_ver = SimpleNamespace(
        id=lesson_ver_id,
        lesson_id=lesson_def_id,
        version=1,
        state="published",
        duration_minutes=60,
        blocks_json=[{"duration_minutes": 20, "activity": "Breathing"}],
    )
    lesson_def = SimpleNamespace(
        id=lesson_def_id,
        code="LSN-BEG-S1-COMFORT",
        title="Stage 1 Comfort",
        description="Safe entry & breathing",
    )
    lesson_drill_link = SimpleNamespace(
        id=uuid.uuid4(),
        lesson_version_id=lesson_ver_id,
        drill_version_id=drill_ver_id,
        order_index=0,
        sets=3,
        distance_m=None,
        focal_cue_override="Exhale steadily through your nose",
    )
    drill_ver = SimpleNamespace(
        id=drill_ver_id,
        drill_id=drill_def_id,
        version=1,
        state="published",
        primary_focal_cue="Default cue",
        steps_json=["Inhale mouth", "Exhale nose"],
        requires_supervision=True,
    )
    drill_def = SimpleNamespace(
        id=drill_def_id,
        code="DRL-BEG-MOUTH-NOSE-BREATHING",
        title="Mouth-In / Nose-Out Breathing",
        description="Rhythmic breathing",
    )
    ms_versions = [
        SimpleNamespace(
            id=ms_mod_ver_id,
            definition_id=ms_mod_def_id,
            version=1,
            state="published",
            rubric_json={"goal": "15 calm cycles", "criteria": ["nose-exhale"]},
            evidence_policy="video",
            safety_gate=True,
        ),
        SimpleNamespace(
            id=ms_extra_ver_id,
            definition_id=ms_extra_def_id,
            version=1,
            state="published",
            rubric_json={"goal": "Pass Gate 1", "criteria": ["teach-back"]},
            evidence_policy="observation",
            safety_gate=True,
        ),
    ]
    ms_defs = [
        SimpleNamespace(
            id=ms_mod_def_id,
            code="MS-BEG-S1-COMFORT",
            title="Stage 1 Comfort",
            description="Water comfort",
        ),
        SimpleNamespace(
            id=ms_extra_def_id,
            code="MS-COACH-L1-GATE1",
            title="Coach Gate 1",
            description="Assistant clearance",
        ),
    ]
    quiz_ver = SimpleNamespace(
        id=quiz_ver_id,
        quiz_id=quiz_def_id,
        version=1,
        state="published",
        passing_percent=100,
        questions_json=[{"id": "q1"}, {"id": "q2"}],
    )
    quiz_def = SimpleNamespace(
        id=quiz_def_id,
        code="QZ-COACH-ETIQUETTE-SAFETY",
        title="Etiquette & Safety",
        description="Safety quiz",
    )

    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _FakeResult([mod_link]),
            _FakeResult(direct_ms_links),
            _FakeResult([mod_ver]),
            _FakeResult([mod_def]),
            _FakeResult([mod_lesson_link]),
            _FakeResult([mod_ms_link]),
            _FakeResult([mod_quiz_link]),
            _FakeResult([lesson_ver]),
            _FakeResult([lesson_def]),
            _FakeResult([lesson_drill_link]),
            _FakeResult([drill_ver]),
            _FakeResult([drill_def]),
            _FakeResult(ms_versions),
            _FakeResult(ms_defs),
            _FakeResult([quiz_ver]),
            _FakeResult([quiz_def]),
        ]
    )

    result = await build_program_v2_syllabus(db, program_id)

    assert result["has_v2_curriculum"] is True
    assert result["total_modules"] == 1
    assert result["total_lessons"] == 1
    assert result["total_milestones"] == 2  # deduplicated
    assert result["total_quizzes"] == 1
    assert result["modules"][0]["lessons"][0]["drills"][0]["primary_focal_cue"] == (
        "Exhale steadily through your nose"
    )
    assert len(result["standalone_milestones"]) == 1
    assert result["standalone_milestones"][0]["code"] == "MS-COACH-L1-GATE1"
    # Safety gate forces required_for_completion=True even when assignment had False
    assert result["standalone_milestones"][0]["required_for_completion"] is True


@pytest.mark.asyncio
@pytest.mark.unit
async def test_get_program_curriculum_v2_endpoint_auth_and_visibility():
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from libs.auth.dependencies import get_optional_user
    from libs.db.session import get_async_db
    from services.academy_service.app.main import app as academy_app
    from tests.conftest import make_admin_user, make_member_user

    published_id = uuid.uuid4()
    draft_id = uuid.uuid4()

    fake_db = AsyncMock()

    async def _fake_get(_model, key):
        if key == published_id:
            return SimpleNamespace(id=published_id, is_published=True)
        if key == draft_id:
            return SimpleNamespace(id=draft_id, is_published=False)
        return None

    fake_db.get = AsyncMock(side_effect=_fake_get)

    async def _get_db():
        yield fake_db

    fake_payload = {
        "program_id": str(published_id),
        "has_v2_curriculum": True,
        "modules": [],
        "standalone_milestones": [],
        "total_modules": 0,
        "total_lessons": 0,
        "total_milestones": 0,
        "total_quizzes": 0,
    }

    academy_app.dependency_overrides[get_async_db] = _get_db
    try:
        with patch(
            "services.academy_service.routers.programs.build_program_v2_syllabus",
            new=AsyncMock(return_value=fake_payload),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=academy_app), base_url="http://test"
            ) as client:
                # Anonymous caller -> 200 on published, 404 on draft
                academy_app.dependency_overrides[get_optional_user] = lambda: None
                res_pub = await client.get(
                    f"/academy/programs/{published_id}/curriculum-v2"
                )
                assert res_pub.status_code == 200
                assert res_pub.json()["has_v2_curriculum"] is True

                res_draft_anon = await client.get(
                    f"/academy/programs/{draft_id}/curriculum-v2"
                )
                assert res_draft_anon.status_code == 404

                # Non-admin member -> still 404 on draft
                academy_app.dependency_overrides[get_optional_user] = (
                    lambda: make_member_user()
                )
                res_draft_member = await client.get(
                    f"/academy/programs/{draft_id}/curriculum-v2"
                )
                assert res_draft_member.status_code == 404

                # Admin -> 200 on draft
                academy_app.dependency_overrides[get_optional_user] = (
                    lambda: make_admin_user()
                )
                res_draft_admin = await client.get(
                    f"/academy/programs/{draft_id}/curriculum-v2"
                )
                assert res_draft_admin.status_code == 200
    finally:
        academy_app.dependency_overrides.clear()


@pytest.mark.unit
def test_v2_draft_programs_seed_specs_integrity():
    from scripts.seed.academy_v2_draft_programs import DRAFT_PROGRAMS

    catalog_module_codes = {item["code"] for item in MODULES}
    slugs = [item["slug"] for item in DRAFT_PROGRAMS]

    assert len(DRAFT_PROGRAMS) == 3
    assert len(slugs) == len(set(slugs))
    assert set(slugs) == {
        "standard-adult-beginner",
        "accelerated-beginner",
        "level-1-coach-certification",
    }

    for spec in DRAFT_PROGRAMS:
        # Always created as unpublished drafts for admin review before publishing
        assert spec["is_published"] is False
        assert spec["duration_weeks"] > 0
        assert spec["default_capacity"] > 0
        assert spec["price_naira"] >= 0
        assert spec["membership_policy"] in {"open", "active_required", "included"}
        # Module codes must all exist in the canonical V2 catalog and be unique per stack
        codes = spec["module_codes"]
        assert len(codes) >= 3
        assert len(codes) == len(set(codes))
        for code in codes:
            assert code in catalog_module_codes, f"Unknown module code {code}"
