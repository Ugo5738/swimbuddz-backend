#!/usr/bin/env python3
"""
Seed the 3 canonical SwimBuddz V2 Draft Programmes with their published V2 Modules stacked:
1. Standard Adult Beginner Programme (MOD-BEG-S1..S4 + MOD-A1-DEEP-WATER)
2. Accelerated Beginner Programme (MOD-BEG-S3..S4 + MOD-A1-DEEP-WATER)
3. Level 1 Coach Certification (12 Classes) (MOD-COACH-L1-FOUNDATIONS + MOD-BEG-S1..S4 + OPS-VIDEO + PRACTICUM)

PRODUCTION-SAFE & IDEMPOTENT:
- Creates each programme ONLY if its slug does not already exist, always as a Draft
  (`is_published=False`) so an admin can review pricing, copy, and modules before publishing.
- Never mutates existing programmes (published or draft) or overwrites admin edits.
- Attaches each published V2 Module version in order ONLY if not already linked.
- Requires `scripts/seed/academy_curriculum_v2.py` to have been run first.
"""

import asyncio
import os
import sys

from sqlalchemy import select

if "__file__" in globals():
    project_root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    if project_root not in sys.path:
        sys.path.insert(0, project_root)
elif os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())

from libs.common.currency import naira_to_kobo  # noqa: E402
from libs.db.config import AsyncSessionLocal  # noqa: E402
from services.academy_service.models import (  # noqa: E402
    AcademyModule,
    AcademyModuleVersion,
    AcademyProgramModule,
    BillingType,
    Program,
    ProgramLevel,
)

DRAFT_PROGRAMS: list[dict] = [
    {
        "slug": "standard-adult-beginner",
        "name": "Standard Adult Beginner Programme",
        "description": (
            "Our flagship 12-week adult Learn-to-Swim pathway built on the proven "
            "SwimBuddz Beginner Method: calm water comfort and nasal exhalation, "
            "gliding and vertical flutter kick, 4-step kickboard side breathing, "
            "snorkel 90-degree body rotation into full freestyle, and deep-water "
            "treading confidence for Club Readiness."
        ),
        "level": ProgramLevel.BEGINNER_1,
        "duration_weeks": 12,
        "default_capacity": 6,
        "currency": "NGN",
        "price_naira": 165_000,
        "billing_type": BillingType.ONE_TIME,
        "membership_policy": "included",
        "is_published": False,
        "prep_materials": {
            "safety_briefing": (
                "No prior swimming experience required. Every stage starts in chest-deep "
                "water under direct SwimBuddz coach supervision with a max 6:1 ratio."
            ),
            "required_equipment": [
                "Well-fitting swim goggles",
                "Silicone or fabric swim cap",
                "Fitted swimwear (no loose cotton shorts or T-shirts)",
                "Kickboard & center snorkel (introduced in Stage 2 and Stage 4)",
            ],
        },
        "faq_json": [
            {
                "question": "What if I have never put my face in the water before?",
                "answer": (
                    "Stage 1 starts right at the wall in chest-deep water with calm "
                    "entry/exit and mouth-in / nose-out breathing before any gliding."
                ),
            },
            {
                "question": "Does this prepare me for SwimBuddz Club sessions?",
                "answer": (
                    "Yes. Completing Stages 1–4 plus the Deep Water Treading module "
                    "builds the breath control, freestyle form, and safety skills tested "
                    "for Club Readiness."
                ),
            },
        ],
        "module_codes": [
            "MOD-BEG-S1-COMFORT",
            "MOD-BEG-S2-MOVEMENT",
            "MOD-BEG-S3-HEAD-ROTATION",
            "MOD-BEG-S4-BODY-ROTATION",
            "MOD-A1-DEEP-WATER",
        ],
    },
    {
        "slug": "accelerated-beginner",
        "name": "Accelerated Beginner Programme",
        "description": (
            "Designed for adult learners who are already comfortable putting their "
            "face in the water, gliding, and flutter-kicking with a board. Jumps straight "
            "into Stage 3 (4-step side breathing and unassisted trials), Stage 4 "
            "(snorkel 90-degree body rotation, broken-arm pull, high-elbow recovery, "
            "and full freestyle), plus Deep Water Treading."
        ),
        "level": ProgramLevel.BEGINNER_2,
        "duration_weeks": 6,
        "default_capacity": 6,
        "currency": "NGN",
        "price_naira": 165_000,
        "billing_type": BillingType.ONE_TIME,
        "membership_policy": "open",
        "is_published": False,
        "prep_materials": {
            "safety_briefing": (
                "Best suited for swimmers who can already submerge calmly, glide off the "
                "wall, recover to standing, and flutter-kick 12.5m with a kickboard."
            ),
            "required_equipment": [
                "Well-fitting swim goggles",
                "Swim cap & fitted swimwear",
                "Kickboard",
                "Center-mount swim snorkel (used in Stage 4 body-rotation drills)",
            ],
        },
        "faq_json": [
            {
                "question": "How do I know if I qualify for Accelerated instead of Standard?",
                "answer": (
                    "If you are already calm putting your face underwater, gliding, and "
                    "kicking with a board — or cleared Stages 1–2 at a Diagnostic Clinic — "
                    "Accelerated lets you start straight at Side Breathing."
                ),
            },
        ],
        "module_codes": [
            "MOD-BEG-S3-HEAD-ROTATION",
            "MOD-BEG-S4-BODY-ROTATION",
            "MOD-A1-DEEP-WATER",
        ],
    },
    {
        "slug": "level-1-coach-certification",
        "name": "Level 1 Coach Certification (12 Classes)",
        "description": (
            "SwimBuddz's practical 12-class Grade 1 Coach Training pathway. Combines "
            "SwimBuddz etiquette, safeguarding, adult fear psychology, and the mandatory "
            "Why -> Show -> Hear Back teach-back loop with hands-on mastery of all four "
            "Beginner Method teaching stages, consented milestone video review, "
            "end-of-class register operations, and a live 4–6 adult group teaching exam."
        ),
        "level": ProgramLevel.SPECIALTY,
        "duration_weeks": 12,
        "default_capacity": 6,
        "currency": "NGN",
        "price_naira": 0,
        "billing_type": BillingType.ONE_TIME,
        "membership_policy": "open",
        "is_published": False,
        "prep_materials": {
            "safety_briefing": (
                "Trainee candidates must pass the Class 1 water-readiness check, complete "
                "the Class 5 Assistant Gate before deck assisting, and hold a valid external "
                "First Aid/CPR credential prior to final Grade 1 certification."
            ),
            "required_equipment": [
                "Swimwear, goggles, cap, kickboard & center snorkel for in-water demos",
                "Smartphone with SwimBuddz Coach Dashboard access for register & Vault labs",
                "Waterproof deck notebook or laminated cue card",
            ],
        },
        "faq_json": [
            {
                "question": "Does this require admin approval before enrolling?",
                "answer": (
                    "Yes — enable 'Require admin approval' on every Coach Certification "
                    "cohort so SwimBuddz can vet candidates before deck placement."
                ),
            },
        ],
        "module_codes": [
            "MOD-COACH-L1-FOUNDATIONS",
            "MOD-BEG-S1-COMFORT",
            "MOD-BEG-S2-MOVEMENT",
            "MOD-BEG-S3-HEAD-ROTATION",
            "MOD-BEG-S4-BODY-ROTATION",
            "MOD-COACH-L1-OPS-VIDEO",
            "MOD-COACH-L1-PRACTICUM",
        ],
    },
]


async def _resolve_published_module_version(db, code: str) -> AcademyModuleVersion:
    stmt = (
        select(AcademyModuleVersion)
        .join(AcademyModule, AcademyModuleVersion.module_id == AcademyModule.id)
        .where(
            AcademyModule.code == code,
            AcademyModuleVersion.state == "published",
        )
        .order_by(AcademyModuleVersion.version.desc())
        .limit(1)
    )
    version = await db.scalar(stmt)
    if version is None:
        raise RuntimeError(
            f"Published V2 module {code!r} not found. "
            "Run scripts/seed/academy_curriculum_v2.py first."
        )
    return version


async def seed_v2_draft_programs(db) -> dict:
    """Idempotently create the 3 V2 Draft programmes and stack their published modules."""
    programs_created = 0
    module_links_created = 0
    summary: list[dict] = []

    for spec in DRAFT_PROGRAMS:
        program = await db.scalar(select(Program).where(Program.slug == spec["slug"]))
        created = False
        if program is None:
            program = Program(
                slug=spec["slug"],
                name=spec["name"],
                description=spec["description"],
                level=spec["level"],
                duration_weeks=spec["duration_weeks"],
                default_capacity=spec["default_capacity"],
                currency=spec["currency"],
                price_amount=naira_to_kobo(spec["price_naira"]),
                billing_type=spec["billing_type"],
                membership_policy=spec["membership_policy"],
                prep_materials=spec["prep_materials"],
                faq_json=spec["faq_json"],
                is_published=False,
            )
            db.add(program)
            await db.flush()
            programs_created += 1
            created = True

        existing_links = (
            (
                await db.execute(
                    select(AcademyProgramModule).where(
                        AcademyProgramModule.program_id == program.id
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_version_ids = {link.module_version_id for link in existing_links}
        existing_orders = {link.order_index for link in existing_links}

        added_for_program = 0
        for order_index, code in enumerate(spec["module_codes"]):
            mod_ver = await _resolve_published_module_version(db, code)
            if mod_ver.id in existing_version_ids or order_index in existing_orders:
                continue
            db.add(
                AcademyProgramModule(
                    program_id=program.id,
                    module_version_id=mod_ver.id,
                    order_index=order_index,
                )
            )
            existing_version_ids.add(mod_ver.id)
            existing_orders.add(order_index)
            module_links_created += 1
            added_for_program += 1

        summary.append(
            {
                "id": str(program.id),
                "slug": program.slug,
                "name": program.name,
                "is_published": program.is_published,
                "created": created,
                "total_stacked_modules": len(existing_version_ids),
                "module_links_added": added_for_program,
            }
        )

    await db.commit()
    return {
        "programs_created": programs_created,
        "module_links_created": module_links_created,
        "programs": summary,
    }


async def main() -> None:
    async with AsyncSessionLocal() as db:
        result = await seed_v2_draft_programs(db)
        print("Seeded SwimBuddz Academy V2 draft programmes:")
        print(
            f"  programs_created={result['programs_created']}, "
            f"module_links_created={result['module_links_created']}"
        )
        for item in result["programs"]:
            print(
                f"  - {item['name']} | id={item['id']} | slug={item['slug']} | "
                f"published={item['is_published']} | modules={item['total_stacked_modules']} "
                f"(created={item['created']}, links_added={item['module_links_added']})"
            )


if __name__ == "__main__":
    asyncio.run(main())
