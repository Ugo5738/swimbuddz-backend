"""Admin birthday roster & upcoming celebrations endpoint (ADR-030)."""

from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from libs.auth.dependencies import require_admin
from libs.auth.models import AuthUser
from libs.db.session import get_async_db
from services.members_service.models import Member, MemberProfile
from services.members_service.routers.internal._helpers import _LAGOS_TZ, _age_on

router = APIRouter()

ADULT_CUTOFF_AGE = 18
SUSPICIOUS_MIN_AGE = 5


class AdminBirthdayItem(BaseModel):
    member_id: str
    first_name: str
    last_name: str
    email: str
    date_of_birth: str
    age: int
    is_adult: bool
    days_until: int
    next_birthday: str


class AdminBirthdaysOverview(BaseModel):
    date: str
    today: list[AdminBirthdayItem]
    upcoming: list[AdminBirthdayItem]
    missing_dob_count: int
    suspicious_dob: list[AdminBirthdayItem]
    whatsapp_shoutout_template: Optional[str] = None


def _next_occurrence(dob: date, today: date) -> date:
    """Return the next birthday date on or after ``today`` (handling Feb 29)."""
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, dob.month, dob.day)
        except ValueError:
            # Feb 29 observed on Mar 1 in non-leap years.
            candidate = date(year, 3, 1)
        if candidate >= today:
            return candidate
    return date(today.year + 1, dob.month, dob.day)


def _build_whatsapp_shoutout(today_items: list[AdminBirthdayItem]) -> Optional[str]:
    if not today_items:
        return None
    names = [
        f"{item.first_name.strip()} {item.last_name.strip()}".strip()
        for item in today_items
    ]
    if len(names) == 1:
        headline = f"Happy Birthday {names[0]}!"
    elif len(names) == 2:
        headline = f"Happy Birthday {names[0]} & {names[1]}!"
    else:
        headline = f"Happy Birthday {', '.join(names[:-1])} & {names[-1]}!"
    return (
        f"🎉🎂 {headline}\n\n"
        "Wishing you strong strokes, calm waters, great health, and an amazing year ahead "
        "from everyone in the SwimBuddz family! 🏊‍♂️💙"
    )


@router.get("/birthdays", response_model=AdminBirthdaysOverview)
async def get_admin_birthdays(
    days: int = Query(default=30, ge=1, le=365),
    _admin: AuthUser = Depends(require_admin),
    db: AsyncSession = Depends(get_async_db),
):
    """Return today's birthdays, upcoming birthdays, and DOB data-quality alerts."""
    target = datetime.now(_LAGOS_TZ).date()

    rows = (
        await db.execute(
            select(Member, MemberProfile)
            .outerjoin(MemberProfile, MemberProfile.member_id == Member.id)
            .where(
                Member.is_active.is_(True),
                Member.approval_status == "approved",
            )
        )
    ).all()

    today_items: list[AdminBirthdayItem] = []
    upcoming_items: list[AdminBirthdayItem] = []
    suspicious_items: list[AdminBirthdayItem] = []
    missing_dob_count = 0

    for member, profile in rows:
        if profile is None or profile.date_of_birth is None:
            missing_dob_count += 1
            continue

        dob_dt = profile.date_of_birth
        dob_date = dob_dt.date() if isinstance(dob_dt, datetime) else dob_dt
        next_bday = _next_occurrence(dob_date, target)
        days_until = (next_bday - target).days
        age_today = _age_on(dob_dt, target)
        turning_age = _age_on(dob_dt, next_bday)

        item = AdminBirthdayItem(
            member_id=str(member.id),
            first_name=member.first_name or "",
            last_name=member.last_name or "",
            email=member.email,
            date_of_birth=dob_date.isoformat(),
            age=turning_age if days_until > 0 else age_today,
            is_adult=age_today >= ADULT_CUTOFF_AGE,
            days_until=days_until,
            next_birthday=next_bday.isoformat(),
        )

        if dob_date > target or age_today < SUSPICIOUS_MIN_AGE:
            suspicious_items.append(item)

        if days_until == 0:
            today_items.append(item)
        elif 0 < days_until <= days:
            upcoming_items.append(item)

    today_items.sort(key=lambda item: (item.first_name.lower(), item.last_name.lower()))
    upcoming_items.sort(
        key=lambda item: (
            item.days_until,
            item.first_name.lower(),
            item.last_name.lower(),
        )
    )
    suspicious_items.sort(key=lambda item: item.date_of_birth, reverse=True)

    return AdminBirthdaysOverview(
        date=target.isoformat(),
        today=today_items,
        upcoming=upcoming_items,
        missing_dob_count=missing_dob_count,
        suspicious_dob=suspicious_items,
        whatsapp_shoutout_template=_build_whatsapp_shoutout(today_items),
    )
