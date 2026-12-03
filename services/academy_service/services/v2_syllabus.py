"""Read-only V2 syllabus resolver for published Programmes and Enrollments.

Assembles a Programme's stacked V2 building blocks:
  Programme -> Published Modules (ordered)
    -> Published Lessons (ordered) -> Published Drills (ordered, with focal cue & steps)
    -> Published Milestones (ordered, with rubric goal, criteria & safety gate)
    -> Published Quizzes (with passing threshold & question count)
  plus any standalone Programme-level published Milestones not already covered by a module.

Read-only: never mutates StudentProgress, graduation, class balances, or snapshots.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.academy_service.models import (
    AcademyDrill,
    AcademyDrillVersion,
    AcademyKnowledgeQuiz,
    AcademyKnowledgeQuizVersion,
    AcademyLessonBlueprint,
    AcademyLessonDrill,
    AcademyLessonVersion,
    AcademyMilestoneDefinition,
    AcademyMilestoneVersion,
    AcademyModule,
    AcademyModuleLesson,
    AcademyModuleMilestone,
    AcademyModuleQuiz,
    AcademyModuleVersion,
    AcademyProgramMilestoneAssignment,
    AcademyProgramModule,
)


def _extract_rubric_summary(
    rubric: dict[str, Any] | None,
) -> tuple[str | None, list[str]]:
    if not isinstance(rubric, dict):
        return None, []
    goal = rubric.get("goal")
    goal_str = str(goal) if isinstance(goal, str) and goal.strip() else None
    raw_criteria = rubric.get("criteria")
    criteria: list[str] = []
    if isinstance(raw_criteria, list):
        for item in raw_criteria:
            if isinstance(item, str) and item.strip():
                criteria.append(item.strip())
            elif isinstance(item, dict):
                label = item.get("label") or item.get("title") or item.get("code")
                if isinstance(label, str) and label.strip():
                    criteria.append(label.strip())
    return goal_str, criteria


async def build_program_v2_syllabus(
    db: AsyncSession,
    program_id: uuid.UUID,
) -> dict[str, Any]:
    """Resolve stacked published V2 modules, lessons, drills, milestones, and quizzes."""
    module_links = (
        (
            await db.execute(
                select(AcademyProgramModule)
                .where(AcademyProgramModule.program_id == program_id)
                .order_by(AcademyProgramModule.order_index, AcademyProgramModule.id)
            )
        )
        .scalars()
        .all()
    )
    direct_milestone_links = (
        (
            await db.execute(
                select(AcademyProgramMilestoneAssignment)
                .where(AcademyProgramMilestoneAssignment.program_id == program_id)
                .order_by(
                    AcademyProgramMilestoneAssignment.target_week.asc().nulls_last(),
                    AcademyProgramMilestoneAssignment.id,
                )
            )
        )
        .scalars()
        .all()
    )

    module_version_ids = [link.module_version_id for link in module_links]

    # 1. Batch-load published Module versions + definitions
    module_versions = (
        (
            await db.execute(
                select(AcademyModuleVersion).where(
                    AcademyModuleVersion.id.in_(module_version_ids),
                    AcademyModuleVersion.state == "published",
                )
            )
        )
        .scalars()
        .all()
        if module_version_ids
        else []
    )
    mod_ver_by_id = {v.id: v for v in module_versions}
    published_mod_ver_ids = [
        link.module_version_id
        for link in module_links
        if link.module_version_id in mod_ver_by_id
    ]

    mod_def_ids = {v.module_id for v in module_versions}
    mod_defs = (
        (
            await db.execute(
                select(AcademyModule).where(AcademyModule.id.in_(mod_def_ids))
            )
        )
        .scalars()
        .all()
        if mod_def_ids
        else []
    )
    mod_def_by_id = {d.id: d for d in mod_defs}

    # 2. Batch-load Module -> Lesson / Milestone / Quiz links
    mod_lesson_links = (
        (
            await db.execute(
                select(AcademyModuleLesson)
                .where(AcademyModuleLesson.module_version_id.in_(published_mod_ver_ids))
                .order_by(AcademyModuleLesson.order_index, AcademyModuleLesson.id)
            )
        )
        .scalars()
        .all()
        if published_mod_ver_ids
        else []
    )
    mod_milestone_links = (
        (
            await db.execute(
                select(AcademyModuleMilestone)
                .where(
                    AcademyModuleMilestone.module_version_id.in_(published_mod_ver_ids)
                )
                .order_by(AcademyModuleMilestone.order_index, AcademyModuleMilestone.id)
            )
        )
        .scalars()
        .all()
        if published_mod_ver_ids
        else []
    )
    mod_quiz_links = (
        (
            await db.execute(
                select(AcademyModuleQuiz)
                .where(AcademyModuleQuiz.module_version_id.in_(published_mod_ver_ids))
                .order_by(AcademyModuleQuiz.id)
            )
        )
        .scalars()
        .all()
        if published_mod_ver_ids
        else []
    )

    # 3. Batch-load Lessons + Lesson Drills + Drills
    lesson_version_ids = {link.lesson_version_id for link in mod_lesson_links}
    lesson_versions = (
        (
            await db.execute(
                select(AcademyLessonVersion).where(
                    AcademyLessonVersion.id.in_(lesson_version_ids),
                    AcademyLessonVersion.state == "published",
                )
            )
        )
        .scalars()
        .all()
        if lesson_version_ids
        else []
    )
    lesson_ver_by_id = {v.id: v for v in lesson_versions}
    lesson_def_ids = {v.lesson_id for v in lesson_versions}
    lesson_defs = (
        (
            await db.execute(
                select(AcademyLessonBlueprint).where(
                    AcademyLessonBlueprint.id.in_(lesson_def_ids)
                )
            )
        )
        .scalars()
        .all()
        if lesson_def_ids
        else []
    )
    lesson_def_by_id = {d.id: d for d in lesson_defs}

    published_lesson_ver_ids = list(lesson_ver_by_id.keys())
    lesson_drill_links = (
        (
            await db.execute(
                select(AcademyLessonDrill)
                .where(
                    AcademyLessonDrill.lesson_version_id.in_(published_lesson_ver_ids)
                )
                .order_by(AcademyLessonDrill.order_index, AcademyLessonDrill.id)
            )
        )
        .scalars()
        .all()
        if published_lesson_ver_ids
        else []
    )
    drill_version_ids = {link.drill_version_id for link in lesson_drill_links}
    drill_versions = (
        (
            await db.execute(
                select(AcademyDrillVersion).where(
                    AcademyDrillVersion.id.in_(drill_version_ids),
                    AcademyDrillVersion.state == "published",
                )
            )
        )
        .scalars()
        .all()
        if drill_version_ids
        else []
    )
    drill_ver_by_id = {v.id: v for v in drill_versions}
    drill_def_ids = {v.drill_id for v in drill_versions}
    drill_defs = (
        (
            await db.execute(
                select(AcademyDrill).where(AcademyDrill.id.in_(drill_def_ids))
            )
        )
        .scalars()
        .all()
        if drill_def_ids
        else []
    )
    drill_def_by_id = {d.id: d for d in drill_defs}

    # 4. Batch-load Milestones (from modules + standalone direct assignments)
    milestone_version_ids = {
        link.milestone_version_id for link in mod_milestone_links
    } | {link.milestone_version_id for link in direct_milestone_links}
    milestone_versions = (
        (
            await db.execute(
                select(AcademyMilestoneVersion).where(
                    AcademyMilestoneVersion.id.in_(milestone_version_ids),
                    AcademyMilestoneVersion.state == "published",
                )
            )
        )
        .scalars()
        .all()
        if milestone_version_ids
        else []
    )
    ms_ver_by_id = {v.id: v for v in milestone_versions}
    ms_def_ids = {v.definition_id for v in milestone_versions}
    ms_defs = (
        (
            await db.execute(
                select(AcademyMilestoneDefinition).where(
                    AcademyMilestoneDefinition.id.in_(ms_def_ids)
                )
            )
        )
        .scalars()
        .all()
        if ms_def_ids
        else []
    )
    ms_def_by_id = {d.id: d for d in ms_defs}

    # 5. Batch-load Quizzes
    quiz_version_ids = {link.quiz_version_id for link in mod_quiz_links}
    quiz_versions = (
        (
            await db.execute(
                select(AcademyKnowledgeQuizVersion).where(
                    AcademyKnowledgeQuizVersion.id.in_(quiz_version_ids),
                    AcademyKnowledgeQuizVersion.state == "published",
                )
            )
        )
        .scalars()
        .all()
        if quiz_version_ids
        else []
    )
    quiz_ver_by_id = {v.id: v for v in quiz_versions}
    quiz_def_ids = {v.quiz_id for v in quiz_versions}
    quiz_defs = (
        (
            await db.execute(
                select(AcademyKnowledgeQuiz).where(
                    AcademyKnowledgeQuiz.id.in_(quiz_def_ids)
                )
            )
        )
        .scalars()
        .all()
        if quiz_def_ids
        else []
    )
    quiz_def_by_id = {d.id: d for d in quiz_defs}

    # Group child links by parent version id
    drills_by_lesson_ver: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for link in lesson_drill_links:
        dv = drill_ver_by_id.get(link.drill_version_id)
        if dv is None:
            continue
        dd = drill_def_by_id.get(dv.drill_id)
        if dd is None:
            continue
        drills_by_lesson_ver.setdefault(link.lesson_version_id, []).append(
            {
                "drill_id": str(dd.id),
                "drill_version_id": str(dv.id),
                "code": dd.code,
                "title": dd.title,
                "description": dd.description,
                "version": dv.version,
                "primary_focal_cue": link.focal_cue_override or dv.primary_focal_cue,
                "steps": dv.steps_json if isinstance(dv.steps_json, list) else [],
                "order_index": link.order_index,
                "sets": link.sets,
                "distance_m": (
                    float(link.distance_m) if link.distance_m is not None else None
                ),
                "requires_supervision": bool(dv.requires_supervision),
            }
        )

    lessons_by_mod_ver: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for link in mod_lesson_links:
        lv = lesson_ver_by_id.get(link.lesson_version_id)
        if lv is None:
            continue
        ld = lesson_def_by_id.get(lv.lesson_id)
        if ld is None:
            continue
        lessons_by_mod_ver.setdefault(link.module_version_id, []).append(
            {
                "lesson_id": str(ld.id),
                "lesson_version_id": str(lv.id),
                "code": ld.code,
                "title": ld.title,
                "description": ld.description,
                "version": lv.version,
                "duration_minutes": lv.duration_minutes,
                "order_index": link.order_index,
                "blocks": lv.blocks_json if isinstance(lv.blocks_json, list) else [],
                "drills": drills_by_lesson_ver.get(lv.id, []),
            }
        )

    module_milestone_def_ids: set[uuid.UUID] = set()
    milestones_by_mod_ver: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for link in mod_milestone_links:
        mv = ms_ver_by_id.get(link.milestone_version_id)
        if mv is None:
            continue
        md = ms_def_by_id.get(mv.definition_id)
        if md is None:
            continue
        module_milestone_def_ids.add(md.id)
        goal, criteria = _extract_rubric_summary(mv.rubric_json)
        milestones_by_mod_ver.setdefault(link.module_version_id, []).append(
            {
                "definition_id": str(md.id),
                "version_id": str(mv.id),
                "code": md.code,
                "title": md.title,
                "description": md.description,
                "version": mv.version,
                "rubric_goal": goal,
                "criteria": criteria,
                "evidence_policy": mv.evidence_policy,
                "safety_gate": bool(mv.safety_gate),
                "required_for_completion": bool(
                    link.required_for_completion or mv.safety_gate
                ),
                "order_index": link.order_index,
            }
        )

    unique_quiz_ids: set[uuid.UUID] = set()
    quizzes_by_mod_ver: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for link in mod_quiz_links:
        qv = quiz_ver_by_id.get(link.quiz_version_id)
        if qv is None:
            continue
        qd = quiz_def_by_id.get(qv.quiz_id)
        if qd is None:
            continue
        unique_quiz_ids.add(qd.id)
        questions = qv.questions_json if isinstance(qv.questions_json, list) else []
        quizzes_by_mod_ver.setdefault(link.module_version_id, []).append(
            {
                "quiz_id": str(qd.id),
                "quiz_version_id": str(qv.id),
                "code": qd.code,
                "title": qd.title,
                "description": qd.description,
                "version": qv.version,
                "passing_percent": qv.passing_percent,
                "question_count": len(questions),
                "required_for_completion": bool(link.required_for_completion),
            }
        )

    modules_payload: list[dict[str, Any]] = []
    total_lessons = 0
    for link in module_links:
        mv = mod_ver_by_id.get(link.module_version_id)
        if mv is None:
            continue
        md = mod_def_by_id.get(mv.module_id)
        if md is None:
            continue
        lessons = lessons_by_mod_ver.get(mv.id, [])
        total_lessons += len(lessons)
        modules_payload.append(
            {
                "assignment_id": str(link.id),
                "order_index": link.order_index,
                "module_id": str(md.id),
                "module_version_id": str(mv.id),
                "code": md.code,
                "title": md.title,
                "description": md.description,
                "version": mv.version,
                "outcomes": (
                    mv.outcomes_json if isinstance(mv.outcomes_json, list) else []
                ),
                "lessons": lessons,
                "milestones": milestones_by_mod_ver.get(mv.id, []),
                "quizzes": quizzes_by_mod_ver.get(mv.id, []),
            }
        )

    standalone_milestones: list[dict[str, Any]] = []
    all_milestone_def_ids = set(module_milestone_def_ids)
    for link in direct_milestone_links:
        mv = ms_ver_by_id.get(link.milestone_version_id)
        if mv is None:
            continue
        md = ms_def_by_id.get(mv.definition_id)
        if md is None:
            continue
        all_milestone_def_ids.add(md.id)
        if md.id in module_milestone_def_ids:
            continue
        goal, criteria = _extract_rubric_summary(mv.rubric_json)
        standalone_milestones.append(
            {
                "assignment_id": str(link.id),
                "definition_id": str(md.id),
                "version_id": str(mv.id),
                "code": md.code,
                "title": md.title,
                "description": md.description,
                "version": mv.version,
                "rubric_goal": goal,
                "criteria": criteria,
                "evidence_policy": mv.evidence_policy,
                "safety_gate": bool(mv.safety_gate),
                "required_for_completion": bool(
                    link.required_for_completion or mv.safety_gate
                ),
                "target_week": link.target_week,
            }
        )

    has_v2 = bool(modules_payload or standalone_milestones)
    return {
        "program_id": str(program_id),
        "has_v2_curriculum": has_v2,
        "modules": modules_payload,
        "standalone_milestones": standalone_milestones,
        "total_modules": len(modules_payload),
        "total_lessons": total_lessons,
        "total_milestones": len(all_milestone_def_ids),
        "total_quizzes": len(unique_quiz_ids),
    }
