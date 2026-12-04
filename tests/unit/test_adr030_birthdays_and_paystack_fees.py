"""Unit tests for ADR-030: birthday hardening and unified Paystack fee pass-through."""

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import uuid

import pytest
from pydantic import ValidationError

from services.communications_service.tasks.birthdays import (
    _resolve_admin_reminder_emails,
)
from services.communications_service.templates.birthdays import (
    send_birthday_admin_reminder_email,
)
from services.members_service.routers.admin.birthdays import (
    AdminBirthdayItem,
    _build_whatsapp_shoutout,
    _next_occurrence,
)
from services.members_service.schemas.member import MemberProfileInput
from services.payments_service.models import Payment, PaymentPurpose, PaymentStatus
from services.payments_service.routers.charges import (
    ChargeEstimateRequest,
    estimate_additional_charges,
)
from services.payments_service.services.additional_charges import (
    calculate_additional_charges,
)
from services.payments_service.services.ledger_emit import build_post_kwargs
from services.payments_service.services import session_settlement


class _Scalars:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self._rows


def _paystack_policy():
    return SimpleNamespace(
        id="paystack-ng",
        label="Online payment processing",
        calculation_mode="gross_up",
        rate_basis_points=150,
        fixed_amount_kobo=10_000,
        waive_fixed_below_kobo=250_000,
        cap_amount_kobo=200_000,
    )


# ---------------------------------------------------------------------------
# 1. Birthday DOB validation & admin reminder emails
# ---------------------------------------------------------------------------


def test_profile_dob_rejects_future_and_current_year_dates():
    today = date.today()
    with pytest.raises(ValidationError, match="future"):
        MemberProfileInput(
            date_of_birth=datetime(today.year + 1, 6, 1, tzinfo=timezone.utc)
        )

    with pytest.raises(ValidationError, match="at least 3 years old"):
        MemberProfileInput(
            date_of_birth=datetime(
                today.year, today.month, today.day, tzinfo=timezone.utc
            )
        )

    with pytest.raises(ValidationError, match="1900-01-01"):
        MemberProfileInput(date_of_birth=datetime(1899, 12, 31, tzinfo=timezone.utc))


def test_profile_dob_accepts_valid_adult_and_youth_dates():
    adult = MemberProfileInput(date_of_birth=datetime(1994, 12, 1, tzinfo=timezone.utc))
    assert adult.date_of_birth.year == 1994

    youth = MemberProfileInput(
        date_of_birth=datetime(date.today().year - 10, 5, 10, tzinfo=timezone.utc)
    )
    assert youth.date_of_birth is not None


def test_resolve_admin_reminder_emails_filters_placeholders_and_deduplicates():
    fake_settings = SimpleNamespace(
        BIRTHDAY_NOTIFICATION_EMAILS=["contactugodaniels@gmail.com"]
    )
    admins = [
        {"email": "admin@admin.com"},
        {"email": "CONTACTUGODANIELS@gmail.com"},
        {"email": "ops@swimbuddz.com"},
        {"email": ""},
    ]
    with patch(
        "services.communications_service.tasks.birthdays.get_settings",
        return_value=fake_settings,
    ):
        recipients = _resolve_admin_reminder_emails(admins)

    assert recipients == ["contactugodaniels@gmail.com", "ops@swimbuddz.com"]


@pytest.mark.asyncio
async def test_send_birthday_admin_reminder_email_includes_shoutout_and_dashboard_link():
    members = [
        {"id": "m-1", "first_name": "Chinonye", "last_name": "Ibezute", "age": 32},
        {"id": "m-2", "first_name": "Zara", "last_name": "Okoro", "age": 12},
    ]
    with patch(
        "services.communications_service.templates.birthdays.send_email",
        new_callable=AsyncMock,
        return_value=True,
    ) as mock_send:
        ok = await send_birthday_admin_reminder_email(
            to_email="contactugodaniels@gmail.com",
            birthday_members=members,
            celebrated_member_ids=["m-1"],
            birthdays_url="https://swimbuddz.com/admin/communications/birthdays",
        )

    assert ok is True
    mock_send.assert_awaited_once()
    to_email, subject, body, html_body = mock_send.await_args.args
    assert to_email == "contactugodaniels@gmail.com"
    assert "2 SwimBuddz birthdays today" in subject
    assert "Chinonye Ibezute" in body
    assert "Zara Okoro" in body
    assert "Under 18" in body
    assert "Happy Birthday Chinonye Ibezute & Zara Okoro!" in body
    assert "https://swimbuddz.com/admin/communications/birthdays" in html_body


def test_next_occurrence_and_whatsapp_shoutout_helpers():
    assert _next_occurrence(date(1996, 2, 29), date(2026, 2, 28)) == date(2026, 3, 1)
    assert _next_occurrence(date(1994, 12, 1), date(2026, 12, 3)) == date(2027, 12, 1)
    assert _build_whatsapp_shoutout([]) is None

    shoutout = _build_whatsapp_shoutout(
        [
            AdminBirthdayItem(
                member_id="1",
                first_name="Chinonye",
                last_name="Ibezute",
                email="nonyemercy01@gmail.com",
                date_of_birth="1994-12-01",
                age=32,
                is_adult=True,
                days_until=0,
                next_birthday="2026-12-01",
            )
        ]
    )
    assert shoutout is not None
    assert "Happy Birthday Chinonye Ibezute!" in shoutout


# ---------------------------------------------------------------------------
# 2. Paystack gross_up threshold math & zero-subtotal guard
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gross_up_includes_fixed_fee_when_grossed_total_crosses_waiver_threshold():
    db = SimpleNamespace(execute=AsyncMock(return_value=_Scalars([_paystack_policy()])))

    # ₦2,480 without fixed fee grosses up to ₦2,517.77 (>= ₦2,500), where Paystack
    # DOES charge the ₦100 flat fee. Must include fixed ₦100 in gross-up!
    lines, total = await calculate_additional_charges(
        db,
        purpose=PaymentPurpose.SESSION_BOOKING,
        payment_method="paystack",
        subtotal_kobo=248_000,
    )
    assert lines[0]["fixed_amount_kobo"] == 10_000
    assert total == 13_929
    # Verify Paystack's 1.5% + ₦100 on ₦2,619.29 leaves >= ₦2,480.00 net
    gross = 248_000 + total
    paystack_fee = round(gross * 0.015) + 10_000
    assert gross - paystack_fee >= 248_000


@pytest.mark.asyncio
async def test_gross_up_waives_fixed_fee_when_grossed_total_stays_below_threshold():
    db = SimpleNamespace(execute=AsyncMock(return_value=_Scalars([_paystack_policy()])))

    # ₦2,000 grosses up to ₦2,030.46 (< ₦2,500), so fixed ₦100 stays waived.
    lines, total = await calculate_additional_charges(
        db,
        purpose=PaymentPurpose.SESSION_BOOKING,
        payment_method="paystack",
        subtotal_kobo=200_000,
    )
    assert lines[0]["fixed_amount_kobo"] == 0
    assert total == 3_046


@pytest.mark.asyncio
async def test_calculate_additional_charges_zero_subtotal_returns_zero():
    db = SimpleNamespace(execute=AsyncMock(return_value=_Scalars([_paystack_policy()])))
    lines, total = await calculate_additional_charges(
        db,
        purpose=PaymentPurpose.SESSION_BOOKING,
        payment_method="paystack",
        subtotal_kobo=0,
    )
    assert lines == []
    assert total == 0
    db.execute.assert_not_awaited()


# ---------------------------------------------------------------------------
# 3. Stateless estimate endpoint (Bubbles-before-fees + bank-transfer zero-fee hint)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_estimate_endpoint_deducts_bubbles_before_fees_and_exposes_paystack_fee():
    policy = _paystack_policy()

    # Case A: Full Bubbles payment -> ₦0 processing fee
    db = SimpleNamespace(execute=AsyncMock(return_value=_Scalars([policy])))
    res = await estimate_additional_charges(
        ChargeEstimateRequest(
            purpose=PaymentPurpose.SESSION_BOOKING,
            payment_method="paystack",
            subtotal_kobo=1_000_000,
            bubbles_to_apply=100,
        ),
        db=db,
    )
    assert res.cash_subtotal_kobo == 0
    assert res.additional_charges_total_kobo == 0
    assert res.total_kobo == 0

    # Case B: Partial Bubbles (50 🫧 on ₦10,000 -> fee strictly on ₦5,000)
    db = SimpleNamespace(execute=AsyncMock(return_value=_Scalars([policy])))
    res_partial = await estimate_additional_charges(
        ChargeEstimateRequest(
            purpose=PaymentPurpose.SESSION_BOOKING,
            payment_method="paystack",
            subtotal_kobo=1_000_000,
            bubbles_to_apply=50,
        ),
        db=db,
    )
    assert res_partial.cash_subtotal_kobo == 500_000
    assert res_partial.additional_charges_total_kobo == 17_767
    assert res_partial.total_kobo == 517_767

    # Case C: manual_transfer -> ₦0 charge, still exposes paystack fee for UX hint
    db = SimpleNamespace(
        execute=AsyncMock(side_effect=[_Scalars([]), _Scalars([policy])])
    )
    res_bank = await estimate_additional_charges(
        ChargeEstimateRequest(
            purpose=PaymentPurpose.WALLET_TOPUP,
            payment_method="manual_transfer",
            subtotal_kobo=2_000_000,
        ),
        db=db,
    )
    assert res_bank.additional_charges_total_kobo == 0
    assert res_bank.total_kobo == 2_000_000
    assert res_bank.paystack_additional_charges_total_kobo == 40_610


# ---------------------------------------------------------------------------
# 4. Ledger split for processing fees (wallet_topup & product/session payments)
# ---------------------------------------------------------------------------


def test_ledger_emit_splits_wallet_topup_processing_fee_out_of_bubbles_liability():
    payment = Payment(
        reference=f"TOP-{uuid.uuid4().hex[:8]}",
        member_auth_id="auth-123",
        purpose=PaymentPurpose.WALLET_TOPUP,
        amount=20406.10,
        currency="NGN",
        provider="paystack",
        payment_metadata={
            "subtotal_kobo": 2_000_000,
            "additional_charges_total_kobo": 40_610,
        },
    )
    kwargs = build_post_kwargs(payment)
    assert kwargs is not None
    assert sum(line.get("debit", 0) for line in kwargs["lines"]) == 2_040_610
    assert sum(line.get("credit", 0) for line in kwargs["lines"]) == 2_040_610

    by_ref = {line["account_ref"]: line for line in kwargs["lines"]}
    assert by_ref["paystack_clearing"]["debit"] == 2_040_610
    assert by_ref["bubbles_liability"]["credit"] == 2_000_000
    assert by_ref["expense_psp_fees"]["credit"] == 40_610


def test_ledger_emit_splits_product_checkout_quote_processing_fee():
    payment = Payment(
        reference=f"PAY-{uuid.uuid4().hex[:8]}",
        member_auth_id="auth-123",
        purpose=PaymentPurpose.ACADEMY_COHORT,
        amount=202000.0,
        currency="NGN",
        provider="paystack",
        payment_metadata={
            "checkout_quote": {
                "net_subtotal_kobo": 20_000_000,
                "additional_charges_total_kobo": 200_000,
            }
        },
    )
    kwargs = build_post_kwargs(payment)
    assert kwargs is not None
    by_ref = {line["account_ref"]: line for line in kwargs["lines"]}
    assert by_ref["paystack_clearing"]["debit"] == 20_200_000
    assert by_ref["deferred_revenue_academy"]["credit"] == 20_000_000
    assert by_ref["expense_psp_fees"]["credit"] == 200_000


# ---------------------------------------------------------------------------
# 5. Admin combined session settlement with Paystack additional charges
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_apply_session_settlement_accepts_grossed_up_payment_amount(monkeypatch):
    confirm = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(session_settlement, "sessions_request", confirm)

    payment = Payment(
        id=uuid.uuid4(),
        reference="PAY-SETTLE-TEST",
        member_auth_id="auth-1",
        purpose=PaymentPurpose.SESSION_BUNDLE,
        amount=15330.0,
        currency="NGN",
        status=PaymentStatus.PAID,
        paid_at=datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc),
        payment_metadata={
            "booking_ids": ["b1"],
            "subtotal_kobo": 1_500_000,
            "additional_charges_total_kobo": 33_000,
            session_settlement.METADATA_KEY: {
                "version": 1,
                "total_kobo": 1_500_000,
                "lines": [{"kind": "booking", "amount_kobo": 1_500_000}],
                "guest_participant_ids": [],
            },
        },
    )

    await session_settlement.apply_session_settlement(payment)
    confirm.assert_awaited_once()
    sent_payload = confirm.await_args.args[1]
    assert sent_payload["total_kobo"] == 1_500_000


# ---------------------------------------------------------------------------
# 6. intent_creation Bubbles-before-fees regression tests (non-product intents)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_fee_intent_full_bubbles_skips_paystack_charges(monkeypatch):
    from services.payments_service.routers.intents import intent_creation as intents
    from services.payments_service.schemas import CreatePaymentIntentRequest

    db = SimpleNamespace(
        add=lambda obj: None,
        commit=AsyncMock(),
        rollback=AsyncMock(),
        refresh=AsyncMock(
            side_effect=lambda p, **kw: setattr(
                p, "created_at", datetime.now(timezone.utc)
            )
        ),
        execute=AsyncMock(return_value=_Scalars([_paystack_policy()])),
    )
    monkeypatch.setattr(
        intents,
        "_member_for_payment_quote",
        AsyncMock(return_value={"id": str(uuid.uuid4())}),
    )
    monkeypatch.setattr(
        intents,
        "_get_internal_session_access",
        AsyncMock(
            return_value={
                "sign_in_allowed": True,
                "fee_amount_kobo": 1_000_000,
                "session_type": "club",
            }
        ),
    )
    monkeypatch.setattr(
        intents,
        "_quote_ride_selection",
        AsyncMock(return_value={"total_kobo": 0, "lines": []}),
    )
    monkeypatch.setattr(
        intents, "create_wallet_hold", AsyncMock(return_value={"id": "hold-1"})
    )
    charge_spy = AsyncMock(
        side_effect=AssertionError("Must not calculate provider fees on ₦0 cash")
    )
    monkeypatch.setattr(intents, "calculate_additional_charges", charge_spy)

    async def settle(**kw):
        p = kw["payment"]
        p.status = PaymentStatus.PAID
        p.entitlement_applied_at = datetime.now(timezone.utc)
        return p

    monkeypatch.setattr(intents, "_mark_paid_and_apply", settle)

    res = await intents.create_payment_intent(
        CreatePaymentIntentRequest(
            purpose=PaymentPurpose.SESSION_FEE,
            session_id=uuid.uuid4(),
            bubbles_to_apply=100,
        ),
        SimpleNamespace(user_id="member-1", email="swimmer@example.com"),
        db,
    )
    assert res.amount == 0
    assert res.additional_charges == []
    assert res.additional_charges_total == 0
    charge_spy.assert_not_awaited()


@pytest.mark.asyncio
async def test_session_fee_intent_partial_bubbles_charges_fee_on_cash_remainder_only(
    monkeypatch,
):
    from services.payments_service.routers.intents import intent_creation as intents
    from services.payments_service.schemas import CreatePaymentIntentRequest

    db = SimpleNamespace(
        add=lambda obj: None,
        commit=AsyncMock(),
        rollback=AsyncMock(),
        refresh=AsyncMock(
            side_effect=lambda p, **kw: setattr(
                p, "created_at", datetime.now(timezone.utc)
            )
        ),
        execute=AsyncMock(return_value=_Scalars([_paystack_policy()])),
    )
    monkeypatch.setattr(
        intents,
        "_member_for_payment_quote",
        AsyncMock(return_value={"id": str(uuid.uuid4())}),
    )
    monkeypatch.setattr(
        intents,
        "_get_internal_session_access",
        AsyncMock(
            return_value={
                "sign_in_allowed": True,
                "fee_amount_kobo": 1_000_000,
                "session_type": "club",
            }
        ),
    )
    monkeypatch.setattr(
        intents,
        "_quote_ride_selection",
        AsyncMock(return_value={"total_kobo": 0, "lines": []}),
    )
    monkeypatch.setattr(
        intents, "create_wallet_hold", AsyncMock(return_value={"id": "hold-2"})
    )
    monkeypatch.setattr(intents, "_paystack_enabled", lambda: True)
    monkeypatch.setattr(
        intents,
        "_initialize_paystack",
        AsyncMock(return_value=("https://paystack.test/checkout", "access-code")),
    )

    res = await intents.create_payment_intent(
        CreatePaymentIntentRequest(
            purpose=PaymentPurpose.SESSION_FEE,
            session_id=uuid.uuid4(),
            bubbles_to_apply=50,
        ),
        SimpleNamespace(user_id="member-1", email="swimmer@example.com"),
        db,
    )
    # ₦10,000 - 50 Bubbles (₦5,000) = ₦5,000 cash -> gross_up 1.5%+₦100 = ₦177.67
    assert res.additional_charges_total == 177.67
    assert res.amount == 5177.67
    assert res.checkout_url == "https://paystack.test/checkout"
