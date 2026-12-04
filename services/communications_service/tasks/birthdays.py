"""Daily birthday-celebration task.

Runs from the ARQ worker at 06:00 UTC (~07:00 WAT). Pulls today's birthday
members from members_service, sends a birthday email to adults who haven't
opted out, creates an in-app notification for each, and posts a single
admin reminder so a human can do the WhatsApp shoutout.
"""

from uuid import UUID

from sqlalchemy import select

from libs.common.config import get_settings
from libs.common.logging import get_logger
from libs.common.service_client import (
    dispatch_notification,
    get_admin_members,
    get_birthdays_today,
)
from libs.db.session import get_async_db
from services.communications_service.models import Notification, NotificationPreferences
from services.communications_service.templates.birthdays import (
    send_birthday_admin_reminder_email,
    send_birthday_email,
)

logger = get_logger(__name__)

# Cutoff for sending the celebratory email directly to the member.
# Under-18s are still listed in the admin's WhatsApp reminder.
ADULT_CUTOFF_AGE = 18
_PLACEHOLDER_ADMIN_EMAILS = {"admin@admin.com", "noreply@swimbuddz.com"}


def _resolve_admin_reminder_emails(admins: list[dict]) -> list[str]:
    """Combine configured operational recipients and non-placeholder admin emails."""
    settings = get_settings()
    seen: set[str] = set()
    recipients: list[str] = []

    candidates = list(settings.BIRTHDAY_NOTIFICATION_EMAILS or []) + [
        a.get("email", "") for a in admins
    ]
    for raw in candidates:
        email = (raw or "").strip()
        lowered = email.lower()
        if not email or "@" not in email or lowered in _PLACEHOLDER_ADMIN_EMAILS:
            continue
        if lowered not in seen:
            seen.add(lowered)
            recipients.append(email)
    return recipients


async def send_daily_birthday_celebrations() -> None:
    """Send today's birthday emails + post the admin WhatsApp reminder."""
    members = await get_birthdays_today(calling_service="communications")

    if not members:
        logger.info("No birthdays today")
        return

    adults = [m for m in members if m.get("age", 0) >= ADULT_CUTOFF_AGE]

    async for db in get_async_db():
        try:
            sent_emails = 0
            celebrated_member_ids: list[str] = []

            if adults:
                adult_auth_ids = [m["auth_id"] for m in adults if m.get("auth_id")]
                prefs_result = await db.execute(
                    select(NotificationPreferences).where(
                        NotificationPreferences.member_auth_id.in_(adult_auth_ids)
                    )
                )
                prefs_map = {p.member_auth_id: p for p in prefs_result.scalars().all()}

                for m in adults:
                    pref = prefs_map.get(m.get("auth_id"))
                    if pref is not None and not pref.email_birthday:
                        continue

                    try:
                        success = await send_birthday_email(
                            to_email=m["email"],
                            member_name=m["first_name"],
                        )
                    except Exception:
                        logger.exception(
                            "Failed to send birthday email to %s", m["email"]
                        )
                        success = False

                    if success:
                        sent_emails += 1
                        celebrated_member_ids.append(m["id"])

                        db.add(
                            Notification(
                                member_id=UUID(m["id"]),
                                type="birthday",
                                category="announcements",
                                title="Happy birthday! 🎉",
                                body=(
                                    "Wishing you an amazing year ahead "
                                    "from the SwimBuddz family."
                                ),
                                icon="cake",
                            )
                        )

                await db.commit()

            # Admin WhatsApp-shoutout reminder. Lists EVERYONE with a birthday
            # today (including minors) so the human chooses how to celebrate.
            try:
                admins = await get_admin_members(calling_service="communications")
            except Exception:
                logger.exception("Failed to fetch admins for birthday reminder")
                admins = []

            if admins and members:
                names = [m["first_name"] for m in members]
                joined_names = ", ".join(names)
                count = len(names)
                title = (
                    f"{count} birthday today — post in WhatsApp"
                    if count == 1
                    else f"{count} birthdays today — post in WhatsApp"
                )
                body = f"Today's birthdays: {joined_names}"

                await dispatch_notification(
                    type="birthday_admin_reminder",
                    category="announcements",
                    member_ids=[a["id"] for a in admins],
                    title=title,
                    body=body,
                    icon="cake",
                    action_url="/admin/communications/birthdays",
                    metadata={
                        "birthday_count": count,
                        "celebrated_member_ids": celebrated_member_ids,
                        "all_birthday_member_ids": [m["id"] for m in members],
                    },
                    calling_service="communications",
                )

            # Branded admin reminder emails (e.g. contactugodaniels@gmail.com +
            # active non-placeholder admin roster emails) so daily birthdays are
            # never missed even when nobody checks the in-app admin bell.
            admin_emails = _resolve_admin_reminder_emails(admins)
            admin_emails_sent = 0
            for admin_email in admin_emails:
                try:
                    sent = await send_birthday_admin_reminder_email(
                        to_email=admin_email,
                        birthday_members=members,
                        celebrated_member_ids=celebrated_member_ids,
                    )
                    if sent:
                        admin_emails_sent += 1
                except Exception:
                    logger.exception(
                        "Failed to send admin birthday reminder email to %s",
                        admin_email,
                    )

            logger.info(
                "Birthday cron: %d total, %d member emails sent, %d admin in-app recipients, %d/%d admin emails sent",
                len(members),
                sent_emails,
                len(admins),
                admin_emails_sent,
                len(admin_emails),
            )

        except Exception:
            logger.exception("Error in send_daily_birthday_celebrations")
            await db.rollback()
        finally:
            await db.close()
            break
