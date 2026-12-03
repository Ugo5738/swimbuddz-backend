"""Integration tests for V2 seed blocks (Beginner Method + Coach L1) & V2 Syllabus Bridge."""

import pytest
from sqlalchemy import select

from libs.auth.dependencies import get_current_user, get_optional_user
from scripts.seed.academy_curriculum_v2 import seed_academy_curriculum_v2
from services.academy_service.app.main import app as academy_app
from services.academy_service.models import (
    AcademyModule,
    AcademyModuleVersion,
)
from tests.conftest import make_member_user
from tests.factories import CohortFactory, EnrollmentFactory, ProgramFactory


async def _module_version_by_code(db_session, code: str) -> AcademyModuleVersion:
    mod = await db_session.scalar(
        select(AcademyModule).where(AcademyModule.code == code)
    )
    assert mod is not None, f"Missing seeded module {code}"
    ver = await db_session.scalar(
        select(AcademyModuleVersion).where(
            AcademyModuleVersion.module_id == mod.id,
            AcademyModuleVersion.state == "published",
        )
    )
    assert ver is not None, f"Missing published version for {code}"
    return ver


@pytest.mark.asyncio
@pytest.mark.integration
async def test_seed_includes_beginner_method_and_coach_l1_blocks_idempotently(
    db_session,
):
    first = await seed_academy_curriculum_v2(db_session)
    assert first["drills_created"] >= 35  # 11 F1-A1 + 18 Beginner + 6 Coach L1
    assert first["modules_created"] >= 13  # 6 F1-A1 + 4 Beginner + 3 Coach L1
    assert first["milestones_created"] >= 14  # 7 F1-A1 + 4 Beginner + 3 Coach L1
    assert first["quizzes_created"] >= 6  # 3 F1-F4 + 3 Coach L1

    # Idempotent re-run creates zero duplicates
    second = await seed_academy_curriculum_v2(db_session)
    assert all(count == 0 for count in second.values()), second


@pytest.mark.asyncio
@pytest.mark.integration
async def test_stack_same_v2_blocks_across_student_and_coach_programs_and_read_syllabus(
    academy_client, db_session
):
    await seed_academy_curriculum_v2(db_session)

    student_prog = ProgramFactory.create(
        name="Adult Beginner Freestyle", is_published=True
    )
    coach_prog = ProgramFactory.create(
        name="SwimBuddz Level 1 Coach Certification", is_published=True
    )
    draft_prog = ProgramFactory.create(name="Unpublished Draft", is_published=False)
    db_session.add_all([student_prog, coach_prog, draft_prog])
    await db_session.commit()

    mod_s1 = await _module_version_by_code(db_session, "MOD-BEG-S1-COMFORT")
    mod_s2 = await _module_version_by_code(db_session, "MOD-BEG-S2-MOVEMENT")
    mod_s3 = await _module_version_by_code(db_session, "MOD-BEG-S3-HEAD-ROTATION")
    mod_s4 = await _module_version_by_code(db_session, "MOD-BEG-S4-BODY-ROTATION")
    mod_c1 = await _module_version_by_code(db_session, "MOD-COACH-L1-FOUNDATIONS")
    mod_c2 = await _module_version_by_code(db_session, "MOD-COACH-L1-OPS-VIDEO")
    mod_c3 = await _module_version_by_code(db_session, "MOD-COACH-L1-PRACTICUM")

    # Stack Stages 1-4 onto Student Beginner Program
    for idx, mv in enumerate([mod_s1, mod_s2, mod_s3, mod_s4]):
        res = await academy_client.post(
            f"/academy/admin/programs/{student_prog.id}/curriculum/modules",
            json={"module_version_id": str(mv.id), "order_index": idx},
        )
        assert res.status_code == 201, res.text

    # Reuse the EXACT SAME Beginner modules inside Coach Level 1 alongside Coach blocks
    for idx, mv in enumerate([mod_c1, mod_s1, mod_s2, mod_s3, mod_s4, mod_c2, mod_c3]):
        res = await academy_client.post(
            f"/academy/admin/programs/{coach_prog.id}/curriculum/modules",
            json={"module_version_id": str(mv.id), "order_index": idx},
        )
        assert res.status_code == 201, res.text

    # Public anonymous caller reads published Student & Coach V2 syllabi
    prev_opt = academy_app.dependency_overrides.get(get_optional_user)
    academy_app.dependency_overrides[get_optional_user] = lambda: None
    try:
        student_res = await academy_client.get(
            f"/academy/programs/{student_prog.id}/curriculum-v2"
        )
        assert student_res.status_code == 200, student_res.text
        student_data = student_res.json()
        assert student_data["has_v2_curriculum"] is True
        assert [m["code"] for m in student_data["modules"]] == [
            "MOD-BEG-S1-COMFORT",
            "MOD-BEG-S2-MOVEMENT",
            "MOD-BEG-S3-HEAD-ROTATION",
            "MOD-BEG-S4-BODY-ROTATION",
        ]
        assert student_data["total_lessons"] == 7
        assert student_data["total_milestones"] == 4
        # Stage 4 lesson carries snorkel 90-deg rotation + broken-arm pull drills
        s4_drills = [
            d["code"]
            for lesson in student_data["modules"][3]["lessons"]
            for d in lesson["drills"]
        ]
        assert "DRL-BEG-SNORKEL-90-ROLL" in s4_drills
        assert "DRL-BEG-EXTENDED-BROKEN-ARM" in s4_drills
        assert "DRL-BEG-HIGH-ELBOW-RECOVERY" in s4_drills

        coach_res = await academy_client.get(
            f"/academy/programs/{coach_prog.id}/curriculum-v2"
        )
        assert coach_res.status_code == 200, coach_res.text
        coach_data = coach_res.json()
        assert [m["code"] for m in coach_data["modules"]] == [
            "MOD-COACH-L1-FOUNDATIONS",
            "MOD-BEG-S1-COMFORT",
            "MOD-BEG-S2-MOVEMENT",
            "MOD-BEG-S3-HEAD-ROTATION",
            "MOD-BEG-S4-BODY-ROTATION",
            "MOD-COACH-L1-OPS-VIDEO",
            "MOD-COACH-L1-PRACTICUM",
        ]
        assert coach_data["total_milestones"] == 7

        # Unpublished program hidden from anonymous callers (404)
        draft_anon = await academy_client.get(
            f"/academy/programs/{draft_prog.id}/curriculum-v2"
        )
        assert draft_anon.status_code == 404
    finally:
        if prev_opt is None:
            academy_app.dependency_overrides.pop(get_optional_user, None)
        else:
            academy_app.dependency_overrides[get_optional_user] = prev_opt

    # Admin can still read unpublished draft program V2 syllabus
    draft_admin = await academy_client.get(
        f"/academy/programs/{draft_prog.id}/curriculum-v2"
    )
    assert draft_admin.status_code == 200
    assert draft_admin.json()["has_v2_curriculum"] is False


@pytest.mark.asyncio
@pytest.mark.integration
async def test_enrollment_v2_plan_exposes_stacked_modules_before_and_after_freeze(
    academy_client, db_session, seed_member_row
):
    await seed_academy_curriculum_v2(db_session)

    learner = await seed_member_row()
    program = ProgramFactory.create(name="Accelerated Beginner", is_published=True)
    cohort = CohortFactory.create(program_id=program.id)
    enrollment = EnrollmentFactory.create(
        program_id=program.id,
        cohort_id=cohort.id,
        member_id=learner.id,
        member_auth_id=learner.auth_id,
    )
    db_session.add_all([program, cohort, enrollment])
    await db_session.commit()

    mod_s1 = await _module_version_by_code(db_session, "MOD-BEG-S1-COMFORT")
    mod_s3 = await _module_version_by_code(db_session, "MOD-BEG-S3-HEAD-ROTATION")
    for idx, mv in enumerate([mod_s1, mod_s3]):
        res = await academy_client.post(
            f"/academy/admin/programs/{program.id}/curriculum/modules",
            json={"module_version_id": str(mv.id), "order_index": idx},
        )
        assert res.status_code == 201, res.text

    # Before cohort freeze: learner still sees stacked V2 modules/lessons/drills
    prev_user = academy_app.dependency_overrides.get(get_current_user)
    academy_app.dependency_overrides[get_current_user] = lambda: make_member_user(
        user_id=learner.auth_id
    )
    try:
        before_freeze = await academy_client.get(
            f"/academy/competencies/enrollments/{enrollment.id}/v2-plan"
        )
        assert before_freeze.status_code == 200, before_freeze.text
        body = before_freeze.json()
        assert body["has_frozen_requirements"] is False
        assert body["has_v2_syllabus"] is True
        assert [m["code"] for m in body["modules"]] == [
            "MOD-BEG-S1-COMFORT",
            "MOD-BEG-S3-HEAD-ROTATION",
        ]
        assert body["milestones"] == []
    finally:
        if prev_user is None:
            academy_app.dependency_overrides.pop(get_current_user, None)
        else:
            academy_app.dependency_overrides[get_current_user] = prev_user

    # Freeze cohort requirements as admin
    freeze_res = await academy_client.post(
        f"/academy/admin/cohorts/{cohort.id}/curriculum/requirements/freeze"
    )
    assert freeze_res.status_code == 201, freeze_res.text

    # After freeze: learner sees BOTH stacked modules AND frozen milestones with remedial drills
    academy_app.dependency_overrides[get_current_user] = lambda: make_member_user(
        user_id=learner.auth_id
    )
    try:
        after_freeze = await academy_client.get(
            f"/academy/competencies/enrollments/{enrollment.id}/v2-plan"
        )
        assert after_freeze.status_code == 200, after_freeze.text
        body = after_freeze.json()
        assert body["has_frozen_requirements"] is True
        assert body["has_v2_syllabus"] is True
        assert len(body["modules"]) == 2
        ms_codes = [m["code"] for m in body["milestones"]]
        assert "MS-BEG-S1-COMFORT" in ms_codes
        assert "MS-BEG-S3-SIDE-BREATH" in ms_codes
        s3_ms = next(
            m for m in body["milestones"] if m["code"] == "MS-BEG-S3-SIDE-BREATH"
        )
        assert any(
            d["code"] == "DRL-BEG-QUADRANT-SIDE-BREATH"
            for d in s3_ms["remedial_drills"]
        )
    finally:
        if prev_user is None:
            academy_app.dependency_overrides.pop(get_current_user, None)
        else:
            academy_app.dependency_overrides[get_current_user] = prev_user
