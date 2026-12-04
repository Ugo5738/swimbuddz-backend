"""Birthday-related email templates.

Sent by the daily birthday cron in services.communications_service.tasks.birthdays.
"""

from html import escape

from libs.common.config import get_settings
from libs.common.emails.core import send_email
from services.communications_service.templates.base import (
    GRADIENT_CYAN,
    cta_button,
    info_box,
    sign_off,
    wrap_html,
)


async def send_birthday_email(
    to_email: str,
    member_name: str,
    dashboard_url: str = "https://swimbuddz.com/account",
) -> bool:
    """Send a birthday card email to an adult member."""
    subject = f"Happy birthday, {member_name}!"

    body = (
        f"Hi {member_name},\n\n"
        "Happy birthday from everyone at SwimBuddz!\n\n"
        "We hope your year ahead is full of strong strokes, calm waters, "
        "and plenty of moments worth celebrating — in and out of the pool.\n\n"
        "If you fancy marking the occasion with a swim, we'd love to see you "
        "at the next session.\n\n"
        f"Visit your dashboard: {dashboard_url}\n\n"
        "See you in the water,\n"
        "The SwimBuddz Team"
    )

    body_html = (
        f"<p>Hi {member_name},</p>"
        "<p><strong>Happy birthday from everyone at SwimBuddz!</strong></p>"
        + info_box(
            content=(
                "We hope your year ahead is full of strong strokes, calm waters, "
                "and plenty of moments worth celebrating — in and out of the pool."
            ),
            bg_color="#f0f9ff",
            border_color="#0891b2",
        )
        + "<p>If you fancy marking the occasion with a swim, we'd love to see you "
        "at the next session.</p>"
        + cta_button("Find a swim", dashboard_url, color="#0891b2")
        + sign_off("See you in the water!")
    )

    html_body = wrap_html(
        title=f"Happy birthday, {member_name}!",
        subtitle="A little something from the SwimBuddz family",
        body_html=body_html,
        header_gradient=GRADIENT_CYAN,
        preheader=f"Happy birthday from SwimBuddz, {member_name}!",
    )

    return await send_email(to_email, subject, body, html_body)


async def send_birthday_admin_reminder_email(
    to_email: str,
    birthday_members: list[dict],
    celebrated_member_ids: set[str] | list[str],
    birthdays_url: str | None = None,
) -> bool:
    """Send the daily branded admin reminder email for today's member birthdays."""
    celebrated = set(celebrated_member_ids)
    count = len(birthday_members)
    names = [
        " ".join(
            part
            for part in (
                (m.get("first_name") or "").strip(),
                (m.get("last_name") or "").strip(),
            )
            if part
        )
        or (m.get("first_name") or "Member").strip()
        for m in birthday_members
    ]
    subject = (
        f"🎂 1 SwimBuddz birthday today: {names[0]}"
        if count == 1
        else f"🎂 {count} SwimBuddz birthdays today: {', '.join(names)}"
    )

    if len(names) == 1:
        shoutout_headline = f"Happy Birthday {names[0]}!"
    elif len(names) == 2:
        shoutout_headline = f"Happy Birthday {names[0]} & {names[1]}!"
    else:
        shoutout_headline = f"Happy Birthday {', '.join(names[:-1])} & {names[-1]}!"

    whatsapp_snippet = (
        f"🎉🎂 {shoutout_headline}\n\n"
        "Wishing you strong strokes, calm waters, great health, and an amazing year ahead "
        "from everyone in the SwimBuddz family! 🏊‍♂️💙"
    )

    target_url = (
        birthdays_url
        or f"{get_settings().FRONTEND_URL.rstrip('/')}/admin/communications/birthdays"
    )

    plain_lines: list[str] = []
    html_items: list[str] = []
    for member, full_name in zip(birthday_members, names):
        age = member.get("age")
        member_id = str(member.get("id") or "")
        if member_id in celebrated:
            status_label = "Birthday email sent"
        elif isinstance(age, int) and age < 18:
            status_label = (
                f"Under 18 (age {age}) — direct email skipped; verify DOB if unexpected"
            )
        else:
            status_label = (
                "Direct birthday email not sent (opted out or delivery error)"
            )
        plain_lines.append(f"- {full_name} ({status_label})")
        html_items.append(
            f"<li><strong>{escape(full_name)}</strong> — {escape(status_label)}</li>"
        )

    body = (
        f"Good morning,\n\n"
        f"{'1 SwimBuddz member is' if count == 1 else f'{count} SwimBuddz members are'} "
        "celebrating a birthday today:\n\n"
        + "\n".join(plain_lines)
        + "\n\nReady-to-copy WhatsApp shoutout:\n"
        + f"{whatsapp_snippet}\n\n"
        + f"View Birthdays Dashboard: {target_url}\n"
    )

    body_html = (
        f"<p>Good morning,</p>"
        f"<p><strong>{'1 SwimBuddz member is' if count == 1 else f'{count} SwimBuddz members are'} "
        "celebrating a birthday today:</strong></p>"
        f"<ul>{''.join(html_items)}</ul>"
        + info_box(
            content=(
                "<strong>Ready-to-copy WhatsApp shoutout:</strong><br/><br/>"
                + escape(whatsapp_snippet).replace("\n", "<br/>")
            ),
            bg_color="#f0f9ff",
            border_color="#0891b2",
        )
        + cta_button(
            "Open Birthdays Dashboard", escape(target_url, quote=True), color="#0891b2"
        )
        + sign_off("SwimBuddz Automated Birthday Alerts")
    )

    html_body = wrap_html(
        title=f"{count} {'Birthday' if count == 1 else 'Birthdays'} Today",
        subtitle="Daily WhatsApp shoutout reminder",
        body_html=body_html,
        header_gradient=GRADIENT_CYAN,
        preheader=f"Today's SwimBuddz birthdays: {', '.join(names)}",
    )

    return await send_email(to_email, subject, body, html_body)
