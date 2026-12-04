"""POST /payments/intents — kick off a payment for a member.

Branches on `PaymentPurpose` to compute the correct amount (and any
community-extension top-ups for Club purchases), applies discounts +
Bubbles, persists a PENDING Payment row, and (for the paystack
method) initializes the Paystack checkout and returns the
authorization URL.
"""

import uuid
from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from libs.auth.dependencies import _service_role_jwt, get_current_user
from libs.auth.models import AuthUser
from libs.common.config import get_settings
from libs.common.currency import (
    KOBO_PER_BUBBLE,
    bubbles_to_naira,
    kobo_to_naira,
    naira_to_kobo,
)
from libs.common.datetime_utils import utc_now
from libs.common.logging import get_logger
from libs.common.service_client import (
    create_wallet_hold,
    get_member_by_auth_id,
    internal_get,
    internal_post,
    release_wallet_hold,
)
from libs.db.session import get_async_db
from services.payments_service.models import Payment, PaymentPurpose, PaymentStatus
from services.payments_service.schemas import (
    CreatePaymentIntentRequest,
    PaymentIntentResponse,
)
from services.payments_service.services.additional_charges import (
    calculate_additional_charges,
)
from services.payments_service.services.checkout_pricing import (
    PRODUCT_PURPOSES,
    price_product_checkout,
    product_components,
    verify_expected_total,
)
from services.payments_service.services.academy_pricing import (
    academy_payment_context,
    academy_payment_metadata,
)

settings = get_settings()
logger = get_logger(__name__)

FULFILLMENT_META_KEY = "fulfillment"
MAX_FULFILLMENT_RETRIES = 8
BASE_FULFILLMENT_RETRY_MINUTES = 2

from ._discounts import _validate_and_apply_discount
from ._entitlement import _mark_paid_and_apply
from ._helpers import (
    _require_attendance_status,
    _resolve_club_amount,
    _set_pending_tier_payment_for_payment,
)
from ._paystack import _initialize_paystack, _paystack_enabled

router = APIRouter()


def _service_error_detail(response: httpx.Response, fallback: str) -> str:
    try:
        payload = response.json()
        detail = payload.get("detail") if isinstance(payload, dict) else None
        return str(detail or fallback)
    except ValueError:
        return fallback


async def _member_for_payment_quote(member_auth_id: str) -> dict:
    try:
        member = await get_member_by_auth_id(
            member_auth_id,
            calling_service="payments",
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify your member profile. Please try again.",
        ) from exc
    if not member or not member.get("id"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member profile not found. Complete registration first.",
        )
    return member


async def _approved_club_application_context(
    application_id: uuid.UUID,
    payment_mode: str | None,
    community_experience_selected: bool | None = None,
) -> dict:
    headers = {"Authorization": f"Bearer {_service_role_jwt('payments')}"}
    params = {}
    if payment_mode:
        params["payment_mode"] = payment_mode
    if community_experience_selected is not None:
        params["community_experience_selected"] = str(
            community_experience_selected
        ).lower()
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            f"{settings.MEMBERS_SERVICE_URL}/clubs/internal/applications/{application_id}/payment-context",
            params=params or None,
            headers=headers,
        )
    if response.status_code >= 400:
        raise HTTPException(
            status_code=(
                response.status_code
                if response.status_code in {400, 403, 404, 409}
                else 502
            ),
            detail=_service_error_detail(
                response, "Could not price this Club application"
            ),
        )
    return response.json()


async def _reserve_club_application_capacity(
    application_id: uuid.UUID,
    *,
    payment_reference: str,
    payment_mode: str = "quarterly_prepaid",
    community_experience_selected: bool = False,
    community_experience_fee_kobo: int = 0,
) -> dict:
    """Hold all selected Club-quarter seats before checkout is exposed."""
    try:
        response = await internal_post(
            service_url=settings.MEMBERS_SERVICE_URL,
            path=f"/clubs/internal/applications/{application_id}/reservation",
            calling_service="payments",
            json={
                "payment_reference": payment_reference,
                "community_experience_selected": community_experience_selected,
                "community_experience_fee_kobo": community_experience_fee_kobo,
                **(
                    {"payment_mode": payment_mode}
                    if payment_mode != "quarterly_prepaid"
                    else {}
                ),
            },
            timeout=120,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not reserve the selected Club place. Please try again.",
        ) from exc
    if response.status_code >= 400:
        raise HTTPException(
            status_code=(
                response.status_code
                if response.status_code in {400, 403, 404, 409}
                else status.HTTP_502_BAD_GATEWAY
            ),
            detail=_service_error_detail(
                response, "Could not reserve the selected Club place"
            ),
        )
    return response.json()


async def _release_club_application_capacity(
    application_id: uuid.UUID,
    *,
    payment_reference: str,
) -> None:
    """Best-effort release used when checkout cannot be created."""
    try:
        response = await internal_post(
            service_url=settings.MEMBERS_SERVICE_URL,
            path=(
                f"/clubs/internal/applications/{application_id}/" "reservation/release"
            ),
            calling_service="payments",
            json={"payment_reference": payment_reference},
            timeout=15,
        )
        if response.status_code >= 400:
            logger.warning(
                "Club capacity release failed application_id=%s reference=%s: %s %s",
                application_id,
                payment_reference,
                response.status_code,
                response.text,
            )
    except httpx.HTTPError:
        logger.exception(
            "Could not release Club capacity application_id=%s reference=%s",
            application_id,
            payment_reference,
        )


async def _community_experience_context(
    offering_id: uuid.UUID, member_auth_id: str
) -> dict:
    headers = {"Authorization": f"Bearer {_service_role_jwt('payments')}"}
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(
            (
                f"{settings.MEMBERS_SERVICE_URL}/clubs/community-experiences/"
                f"internal/{offering_id}/payment-context"
            ),
            params={"member_auth_id": member_auth_id},
            headers=headers,
        )
    if response.status_code >= 400:
        detail = "Could not price this Community Experience"
        try:
            detail = response.json().get("detail") or detail
        except ValueError:
            pass
        raise HTTPException(
            status_code=response.status_code,
            detail=detail,
        )
    return response.json()


async def _quote_ride_selection(
    *,
    member_id: str,
    session_id: uuid.UUID,
    ride_config_id: uuid.UUID | None,
    pickup_location_id: uuid.UUID | None,
    num_seats: int,
) -> dict:
    """Return one server-priced ride line, or an empty quote when unselected."""
    if ride_config_id is None and pickup_location_id is None:
        return {"total_kobo": 0, "lines": []}
    if ride_config_id is None or pickup_location_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ride_config_id and pickup_location_id must be provided together",
        )

    try:
        response = await internal_post(
            service_url=settings.TRANSPORT_SERVICE_URL,
            path="/internal/transport/ride-quotes",
            calling_service="payments",
            json={
                "member_id": member_id,
                "selections": [
                    {
                        "session_id": str(session_id),
                        "ride_config_id": str(ride_config_id),
                        "pickup_location_id": str(pickup_location_id),
                        "num_seats": num_seats,
                    }
                ],
            },
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not price the selected ride. Please try again.",
        ) from exc
    if response.status_code >= 400:
        response_status = (
            response.status_code
            if response.status_code < 500
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(
            status_code=response_status,
            detail=_service_error_detail(response, "Could not price the selected ride"),
        )

    try:
        quote = response.json()
        total_kobo = int(quote["total_kobo"])
        lines = quote["lines"]
        if len(lines) != 1:
            raise ValueError("ride quote must contain one line")
        line = lines[0]
        if (
            str(line["session_id"]) != str(session_id)
            or str(line["ride_config_id"]) != str(ride_config_id)
            or str(line["pickup_location_id"]) != str(pickup_location_id)
            or int(line["num_seats"]) != num_seats
            or int(line["amount_kobo"]) != total_kobo
        ):
            raise ValueError("ride quote does not match the requested selection")
    except (KeyError, TypeError, ValueError) as exc:
        logger.error("Transport service returned an invalid ride quote: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not validate the selected-ride price",
        ) from exc
    return {"total_kobo": total_kobo, "lines": lines}


async def _get_internal_session_quote(session_id: uuid.UUID) -> dict:
    try:
        response = await internal_get(
            service_url=settings.SESSIONS_SERVICE_URL,
            path=f"/internal/sessions/{session_id}",
            calling_service="payments",
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not price the selected session. Please try again.",
        ) from exc
    if response.status_code >= 400:
        response_status = (
            response.status_code
            if response.status_code < 500
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(
            status_code=response_status,
            detail=_service_error_detail(
                response, "Could not price the selected session"
            ),
        )
    try:
        session = response.json()
        session["pool_fee"] = int(session.get("pool_fee") or 0)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not validate the selected-session price",
        ) from exc
    return session


async def _get_internal_session_access(
    *,
    session_id: uuid.UUID,
    member_auth_id: str,
) -> dict:
    """Fetch and validate one backend-owned member/session access decision."""
    try:
        response = await internal_get(
            service_url=settings.SESSIONS_SERVICE_URL,
            path=f"/internal/sessions/{session_id}/access",
            calling_service="payments",
            params={"member_auth_id": member_auth_id},
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify session access. Please try again.",
        ) from exc
    if response.status_code >= 400:
        response_status = (
            response.status_code
            if response.status_code < 500
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(
            status_code=response_status,
            detail=_service_error_detail(response, "Could not verify session access"),
        )

    try:
        access = response.json()
        uuid.UUID(str(access["member_id"]))
        for field in (
            "confirmed_booking",
            "visible",
            "bookable",
            "digest_eligible",
            "prompt_eligible",
            "sign_in_allowed",
            "sign_in_eligible",
        ):
            if not isinstance(access[field], bool):
                raise TypeError(f"{field} must be a boolean")
        if access.get("confirmed_booking_id") is not None:
            uuid.UUID(str(access["confirmed_booking_id"]))
        if access["confirmed_booking"] != bool(access.get("confirmed_booking_id")):
            raise ValueError("confirmed booking fields are inconsistent")
        if not isinstance(access["required_tier"], str):
            raise TypeError("required_tier must be a string")
        if access.get("fee_amount_kobo") is not None:
            access["fee_amount_kobo"] = int(access["fee_amount_kobo"])
            if access["fee_amount_kobo"] < 0:
                raise ValueError("fee_amount_kobo cannot be negative")
        if access.get("access_source") is not None and not isinstance(
            access["access_source"], str
        ):
            raise TypeError("access_source must be a string")
    except (KeyError, TypeError, ValueError) as exc:
        logger.error("Sessions service returned an invalid access decision: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not validate session access",
        ) from exc
    return access


def _validate_bundle_reservation_quote(
    reservation: dict,
    *,
    payment_intent_id: uuid.UUID,
    session_ids: list[uuid.UUID],
) -> None:
    expected_session_ids = {str(session_id) for session_id in session_ids}
    try:
        uuid.UUID(str(reservation["member_id"]))
        if str(uuid.UUID(str(reservation["payment_intent_id"]))) != str(
            payment_intent_id
        ):
            raise ValueError("payment intent does not match")
        pool_total_kobo = int(reservation["pool_total_kobo"])
        lines = reservation["lines"]
        if pool_total_kobo < 0 or not isinstance(lines, list):
            raise ValueError("invalid reservation total or lines")

        returned_session_ids: list[str] = []
        booking_ids: list[str] = []
        line_total = 0
        for line in lines:
            session_id = str(uuid.UUID(str(line["session_id"])))
            booking_id = str(uuid.UUID(str(line["booking_id"])))
            amount_kobo = int(line["amount_kobo"])
            if amount_kobo < 0:
                raise ValueError("reservation line amount cannot be negative")
            returned_session_ids.append(session_id)
            booking_ids.append(booking_id)
            line_total += amount_kobo

        if (
            len(lines) != len(session_ids)
            or len(set(returned_session_ids)) != len(returned_session_ids)
            or set(returned_session_ids) != expected_session_ids
            or len(set(booking_ids)) != len(booking_ids)
            or line_total != pool_total_kobo
        ):
            raise ValueError("reservation lines do not match the requested bundle")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid session reservation quote: {exc}") from exc


def _validate_bundle_ride_quote(
    ride_quote: dict, *, ride_configs: dict[str, dict]
) -> None:
    try:
        total_kobo = int(ride_quote["total_kobo"])
        lines = ride_quote["lines"]
        if total_kobo < 0 or not isinstance(lines, list):
            raise ValueError("invalid ride total or lines")
        if len(lines) != len(ride_configs):
            raise ValueError("ride line count does not match selections")

        returned_session_ids: list[str] = []
        line_total = 0
        for line in lines:
            session_id = str(uuid.UUID(str(line["session_id"])))
            expected = ride_configs.get(session_id)
            if expected is None:
                raise ValueError("ride line belongs to an unselected session")
            amount_kobo = int(line["amount_kobo"])
            unit_amount_kobo = int(line["unit_amount_kobo"])
            num_seats = int(line["num_seats"])
            if amount_kobo < 0 or unit_amount_kobo < 0 or num_seats < 1:
                raise ValueError("ride line contains an invalid amount")
            if (
                str(uuid.UUID(str(line["ride_config_id"])))
                != str(expected["ride_config_id"])
                or str(uuid.UUID(str(line["pickup_location_id"])))
                != str(expected["pickup_location_id"])
                or num_seats != int(expected["num_seats"])
                or amount_kobo != unit_amount_kobo * num_seats
            ):
                raise ValueError("ride line does not match the requested selection")
            returned_session_ids.append(session_id)
            line_total += amount_kobo

        if (
            len(set(returned_session_ids)) != len(returned_session_ids)
            or set(returned_session_ids) != set(ride_configs)
            or line_total != total_kobo
        ):
            raise ValueError("ride lines do not match the requested selections")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid bundle ride quote: {exc}") from exc


async def _get_session_booking_quote(
    *,
    booking_id: uuid.UUID,
    member_auth_id: str,
) -> dict:
    try:
        response = await internal_get(
            service_url=settings.SESSIONS_SERVICE_URL,
            path=f"/internal/sessions/bookings/{booking_id}",
            calling_service="payments",
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify the session booking. Please try again.",
        ) from exc
    if response.status_code >= 400:
        response_status = (
            response.status_code
            if response.status_code < 500
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(
            status_code=response_status,
            detail=_service_error_detail(
                response, "Could not verify the session booking"
            ),
        )
    try:
        booking = response.json()
        booking["fee_amount_kobo"] = int(booking.get("fee_amount_kobo") or 0)
        booking_member_auth_id = str(booking["member_auth_id"])
        uuid.UUID(str(booking["member_id"]))
        uuid.UUID(str(booking["session_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Sessions service returned an invalid booking quote",
        ) from exc
    if booking_member_auth_id != member_auth_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This booking belongs to another member",
        )
    if str(booking.get("status") or "").lower() not in {"pending", "confirmed"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This booking is no longer payable",
        )
    if booking.get("wallet_transaction_id"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This booking has already been paid from the wallet",
        )
    if booking.get("payment_intent_id"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A payment is already linked to this booking",
        )
    return booking


async def _release_session_bundle_reservation(
    *, member_auth_id: str, payment_intent_id: uuid.UUID
) -> None:
    try:
        response = await internal_post(
            service_url=settings.SESSIONS_SERVICE_URL,
            path="/internal/sessions/bookings/bundle/release",
            calling_service="payments",
            json={
                "member_auth_id": member_auth_id,
                "payment_intent_id": str(payment_intent_id),
            },
        )
        if response.status_code >= 400:
            logger.error(
                "Bundle reservation release failed payment_intent_id=%s: %s %s",
                payment_intent_id,
                response.status_code,
                response.text,
            )
    except httpx.HTTPError:
        logger.exception(
            "Could not release bundle reservation payment_intent_id=%s",
            payment_intent_id,
        )


async def _reserve_and_quote_session_bundle(
    *,
    member_auth_id: str,
    payment_intent_id: uuid.UUID,
    session_ids: list[uuid.UUID],
    ride_configs: dict[str, dict],
) -> dict:
    """Reserve session capacity and obtain server-authoritative bundle pricing."""
    try:
        reservation_response = await internal_post(
            service_url=settings.SESSIONS_SERVICE_URL,
            path="/internal/sessions/bookings/bundle/reserve",
            calling_service="payments",
            json={
                "member_auth_id": member_auth_id,
                "payment_intent_id": str(payment_intent_id),
                "session_ids": [str(session_id) for session_id in session_ids],
            },
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        logger.warning("Session bundle reservation failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not reserve selected sessions. Please try again.",
        ) from exc

    if reservation_response.status_code >= 400:
        response_status = (
            reservation_response.status_code
            if reservation_response.status_code < 500
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(
            status_code=response_status,
            detail=_service_error_detail(
                reservation_response, "Could not reserve selected sessions"
            ),
        )
    try:
        reservation = reservation_response.json()
        _validate_bundle_reservation_quote(
            reservation,
            payment_intent_id=payment_intent_id,
            session_ids=session_ids,
        )
    except (KeyError, TypeError, ValueError) as exc:
        await _release_session_bundle_reservation(
            member_auth_id=member_auth_id,
            payment_intent_id=payment_intent_id,
        )
        logger.error("Sessions service returned an invalid bundle quote: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not validate the selected-session price",
        ) from exc

    ride_quote = {"total_kobo": 0, "lines": []}
    if ride_configs:
        selections = [
            {
                "session_id": session_id,
                **selection,
            }
            for session_id, selection in ride_configs.items()
        ]
        try:
            ride_response = await internal_post(
                service_url=settings.TRANSPORT_SERVICE_URL,
                path="/internal/transport/ride-quotes",
                calling_service="payments",
                json={
                    "member_id": reservation["member_id"],
                    "selections": selections,
                },
                timeout=30.0,
            )
        except httpx.HTTPError as exc:
            await _release_session_bundle_reservation(
                member_auth_id=member_auth_id,
                payment_intent_id=payment_intent_id,
            )
            logger.warning("Session bundle ride quote failed: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not price selected rides. Please try again.",
            ) from exc
        if ride_response.status_code >= 400:
            await _release_session_bundle_reservation(
                member_auth_id=member_auth_id,
                payment_intent_id=payment_intent_id,
            )
            response_status = (
                ride_response.status_code
                if ride_response.status_code < 500
                else status.HTTP_503_SERVICE_UNAVAILABLE
            )
            raise HTTPException(
                status_code=response_status,
                detail=_service_error_detail(
                    ride_response, "Could not price selected rides"
                ),
            )
        try:
            ride_quote = ride_response.json()
            _validate_bundle_ride_quote(ride_quote, ride_configs=ride_configs)
        except (KeyError, TypeError, ValueError) as exc:
            await _release_session_bundle_reservation(
                member_auth_id=member_auth_id,
                payment_intent_id=payment_intent_id,
            )
            logger.error("Transport service returned an invalid bundle quote: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not validate the selected-ride price",
            ) from exc

    return {
        "reservation": reservation,
        "ride_quote": ride_quote,
        "total_kobo": int(reservation["pool_total_kobo"])
        + int(ride_quote["total_kobo"]),
    }


@router.post(
    "/intents",
    response_model=PaymentIntentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_payment_intent(
    payload: CreatePaymentIntentRequest,
    current_user: AuthUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db),
):
    """
    Create a payment intent (records a pending payment) and (if configured) initializes Paystack checkout.
    """
    if payload.payment_method == "manual_transfer" and payload.currency != "NGN":
        raise HTTPException(422, "The bank-transfer account accepts NGN only")
    if payload.purpose in PRODUCT_PURPOSES:
        # Commercial components, wallet capture markers and fulfillment state
        # belong to the server, never to an arbitrary public metadata object.
        payload = payload.model_copy(update={"payment_metadata": {}})
    elif payload.purpose == PaymentPurpose.SESSION_BOOKING:
        payload = payload.model_copy(
            update={
                "payment_metadata": {
                    "booking_id": (payload.payment_metadata or {}).get("booking_id")
                }
            }
        )
    if payload.purpose == PaymentPurpose.POOL_ACCESS and payload.pool_access_booking_id:
        payload = payload.model_copy(
            update={"idempotency_key": payload.pool_access_booking_id}
        )
    payment_id = uuid.uuid4()
    payment_reference = Payment.generate_reference()
    session_booking_id: uuid.UUID | None = None
    if payload.purpose == PaymentPurpose.SESSION_BOOKING:
        from services.payments_service.services.booking_payment_attempts import (
            existing_booking_attempt,
            lock_booking_payment,
        )

        try:
            session_booking_id = uuid.UUID(
                str((payload.payment_metadata or {}).get("booking_id") or "")
            )
        except ValueError as exc:
            raise HTTPException(
                400, "payment_metadata.booking_id must be a valid UUID"
            ) from exc
        await lock_booking_payment(db, session_booking_id)
    previous = None
    if (
        payload.purpose
        in {
            *PRODUCT_PURPOSES,
            PaymentPurpose.SESSION_BOOKING,
            PaymentPurpose.POOL_ACCESS,
        }
        and payload.idempotency_key
    ):
        from services.payments_service.services.product_intent_retry import (
            find_product_retry,
            resume_product_payment,
        )

        payment_reference, previous = await find_product_retry(
            db, payload, current_user.user_id
        )
        if previous and payload.purpose != PaymentPurpose.SESSION_BOOKING:
            return await resume_product_payment(db, previous, payload)
    if session_booking_id:
        from services.payments_service.services.product_intent_retry import (
            resume_product_payment,
        )

        if previous and previous.status == PaymentStatus.FAILED:
            # A failed provider attempt keeps its original reference forever.
            # Derive a stable replacement so retrying the same browser key
            # after a lost response still follows one payment chain.
            payment_reference = f"PAY-{uuid.uuid5(uuid.NAMESPACE_URL, f'booking-retry:{previous.reference}').hex}"
        existing = await existing_booking_attempt(
            db,
            session_booking_id,
            current_user.user_id,
            payload,
            retry=previous,
            replacement_reference=payment_reference,
        )
        if existing:
            if existing.status != PaymentStatus.PAID:
                await _get_session_booking_quote(
                    booking_id=session_booking_id, member_auth_id=current_user.user_id
                )
            return await resume_product_payment(db, existing, payload)
        if previous and not (previous.payment_metadata or {}).get(
            "booking_attempt_superseded"
        ):
            return await resume_product_payment(db, previous, payload)
    bundle_reservation_active = False
    club_reservation_active = False

    async def release_active_bundle_reservation() -> None:
        nonlocal bundle_reservation_active
        if not bundle_reservation_active:
            return
        await _release_session_bundle_reservation(
            member_auth_id=current_user.user_id,
            payment_intent_id=payment_id,
        )
        bundle_reservation_active = False

    async def release_active_club_reservation() -> None:
        nonlocal club_reservation_active
        if not club_reservation_active or payload.club_application_id is None:
            return
        await _release_club_application_capacity(
            payload.club_application_id,
            payment_reference=payment_reference,
        )
        club_reservation_active = False

    # Community activation - ₦20,000/year
    if payload.purpose == PaymentPurpose.COMMUNITY:
        amount = float(
            getattr(settings, "COMMUNITY_ANNUAL_FEE_NGN", 20000) * payload.years
        )
        payment_metadata = {**(payload.payment_metadata or {}), "years": payload.years}

    # Club add-on - check if community extension needed
    elif payload.purpose == PaymentPurpose.CLUB:
        community_extension_months = 0
        community_extension_amount = 0.0
        requires_community_extension = False
        if payload.club_application_id:
            context = await _approved_club_application_context(
                payload.club_application_id,
                payload.club_payment_mode,
                payload.club_community_experience_selected,
            )
            if context.get("member_auth_id") != current_user.user_id:
                raise HTTPException(
                    status_code=403,
                    detail="This Club application belongs to another member",
                )
            if context.get("currency") != payload.currency:
                raise HTTPException(
                    status_code=400,
                    detail="Currency does not match the selected Club plan",
                )
            amount = kobo_to_naira(int(context["subtotal_kobo"]))
            months = int(context.get("months") or 3)
            cycle = context.get("billing_cycle") or "quarterly"
            payment_metadata = {
                **(payload.payment_metadata or {}),
                "months": months,
                "club_billing_cycle": cycle,
                "club_application_id": str(payload.club_application_id),
                "club_payment_mode": context["payment_mode"],
                "transition_expires_at": context.get("transition_expires_at"),
                "club_id": context["club_id"],
                "club_name": context["club_name"],
                "plan_version_id": context["plan_version_id"],
                "plan_version_ids": context.get("plan_version_ids")
                or [context["plan_version_id"]],
                "community_experience_selected": context[
                    "community_experience_selected"
                ],
                "community_experience_option": context.get(
                    "community_experience_option"
                ),
                "community_extension_months": int(
                    context.get("annual_membership_months") or 0
                ),
                "community_extension_amount": kobo_to_naira(
                    int(context.get("annual_membership_fee_kobo") or 0)
                ),
                "components_kobo": {
                    "club": int(context["club_fee_kobo"]),
                    "club_items": context.get("club_items") or [],
                    "annual_swimbuddz_membership": int(
                        context.get("annual_membership_fee_kobo") or 0
                    ),
                    "community_experience": int(
                        context["community_experience_fee_kobo"]
                    ),
                },
            }
        else:
            amount, months, cycle = _resolve_club_amount(payload)

            # Backwards-compatible checkout for members who pre-date the
            # location-specific Club application flow.
            try:
                headers = {"Authorization": f"Bearer {_service_role_jwt('payments')}"}
                async with httpx.AsyncClient(timeout=30) as client:
                    resp = await client.get(
                        f"{settings.MEMBERS_SERVICE_URL}/members/by-auth/{current_user.user_id}",
                        headers=headers,
                    )
                    if resp.status_code == 200:
                        member_data = resp.json()
                        membership = member_data.get("membership") or {}
                        community_until_str = membership.get("community_paid_until")
                        if community_until_str:
                            from dateutil.relativedelta import relativedelta

                            community_until = datetime.fromisoformat(
                                community_until_str.replace("Z", "+00:00")
                            )
                            club_end = utc_now() + relativedelta(months=months)
                            if club_end > community_until:
                                diff_days = (club_end - community_until).days
                                community_extension_months = max(
                                    1, (diff_days + 29) // 30
                                )
                                community_monthly_rate = (
                                    getattr(settings, "COMMUNITY_ANNUAL_FEE_NGN", 20000)
                                    / 12
                                )
                                community_extension_amount = round(
                                    community_monthly_rate * community_extension_months,
                                    2,
                                )
                                requires_community_extension = True
            except Exception as exc:
                logger.warning("Could not check community status: %s", exc)
            if requires_community_extension and payload.include_community_extension:
                amount += community_extension_amount
            payment_metadata = {
                **(payload.payment_metadata or {}),
                "months": months,
                "club_billing_cycle": str(cycle),
                "community_extension_months": community_extension_months
                if payload.include_community_extension
                else 0,
                "community_extension_amount": community_extension_amount
                if payload.include_community_extension
                else 0,
            }

    # Club bundle - Community + Club together
    elif payload.purpose == PaymentPurpose.CLUB_BUNDLE:
        community_fee = float(
            getattr(settings, "COMMUNITY_ANNUAL_FEE_NGN", 20000) * payload.years
        )
        club_amount, months, cycle = _resolve_club_amount(payload)
        amount = community_fee + club_amount
        payment_metadata = {
            **(payload.payment_metadata or {}),
            "years": payload.years,
            "months": months,
            "club_billing_cycle": str(cycle),
            "components": {
                "community": community_fee,
                "club": club_amount,
            },
        }

    elif payload.purpose == PaymentPurpose.COMMUNITY_EXPERIENCE:
        if (payload.payment_metadata or {}).get("experience_order_id"):
            raise HTTPException(
                422,
                "Named Experience orders must use their server-owned ticket checkout",
            )
        raise HTTPException(
            409,
            "Use the Community Experience participant checkout to reserve tickets before paying",
        )

    # Academy cohort enrollment
    elif payload.purpose == PaymentPurpose.ACADEMY_COHORT:
        if not payload.enrollment_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="enrollment_id is required for ACADEMY_COHORT payments",
            )
        context = await academy_payment_context(
            enrollment_id=payload.enrollment_id,
            member_auth_id=current_user.user_id,
            use_installments=payload.use_installments,
            amount_override_kobo=payload.amount_override_kobo,
        )
        if context["currency"] != payload.currency:
            raise HTTPException(409, "Use the enrollment's frozen checkout currency")
        amount = kobo_to_naira(int(context["subtotal_kobo"]))
        payment_metadata = {
            **(payload.payment_metadata or {}),
            **academy_payment_metadata(context),
        }

    # Store order payment
    elif payload.purpose == PaymentPurpose.STORE_ORDER:
        if not payload.order_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="order_id is required for STORE_ORDER payments",
            )
        # Lookup order and total from store_service
        headers = {"Authorization": f"Bearer {_service_role_jwt('payments')}"}
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{settings.STORE_SERVICE_URL}/store/admin/orders/{payload.order_id}",
                headers=headers,
            )
            if resp.status_code >= 400:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Failed to fetch order: {resp.text}",
                )
            order_data = resp.json()
            amount = float(order_data.get("total_ngn") or 0)

        if amount <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Order total must be greater than zero",
            )

        payment_metadata = {
            **(payload.payment_metadata or {}),
            "order_id": str(payload.order_id),
            "order_number": order_data.get("order_number"),
        }
        if payload.bubbles_to_apply:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Store Bubbles must be selected through store checkout",
            )

    # Independent Pool Access: server-owned price and reservation context.
    elif payload.purpose == PaymentPurpose.POOL_ACCESS:
        if not payload.pool_access_booking_id:
            raise HTTPException(400, "pool_access_booking_id is required")
        if (
            payload.payment_method != "paystack"
            or payload.discount_code
            or payload.bubbles_to_apply
        ):
            raise HTTPException(
                422, "Pool Access currently supports online payment without adjustments"
            )
        if not _paystack_enabled():
            raise HTTPException(503, "Online payments are currently unavailable")
        headers = {"Authorization": f"Bearer {_service_role_jwt('payments')}"}
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                f"{settings.POOLS_SERVICE_URL}/internal/pools/access/bookings/{payload.pool_access_booking_id}/quote",
                params={"member_auth_id": current_user.user_id},
                headers=headers,
            )
        if response.status_code >= 400:
            raise HTTPException(409, "Pool Access booking no longer available")
        quote = response.json()
        if payload.currency != quote["currency"]:
            raise HTTPException(409, "Booking currency mismatch")
        # Reserve exactly one payment reference while the inventory hold is valid.
        async with httpx.AsyncClient(timeout=30) as client:
            claimed = await client.post(
                f"{settings.POOLS_SERVICE_URL}/internal/pools/access/bookings/{payload.pool_access_booking_id}/claim-checkout",
                json={
                    "member_auth_id": current_user.user_id,
                    "payment_reference": payment_reference,
                },
                headers=headers,
            )
        if claimed.status_code >= 400:
            raise HTTPException(409, "This booking already has an active checkout")
        amount = kobo_to_naira(int(quote["total_kobo"]))
        payment_metadata = {
            "pool_access_booking_id": str(payload.pool_access_booking_id),
            "reservation_expires_at": quote["hold_expires_at"],
            "pool_access_subtotal_kobo": int(quote["total_kobo"]),
        }

    # Session fee payment (pool fee + ride share)
    elif payload.purpose == PaymentPurpose.SESSION_FEE:
        if not payload.session_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="session_id is required for SESSION_FEE payments",
            )
        member = await _member_for_payment_quote(current_user.user_id)
        access = await _get_internal_session_access(
            session_id=payload.session_id,
            member_auth_id=current_user.user_id,
        )
        if not access["sign_in_allowed"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    access.get("message")
                    or "Session sign-in is not currently available."
                ),
            )
        ride_quote = await _quote_ride_selection(
            member_id=str(member["id"]),
            session_id=payload.session_id,
            ride_config_id=payload.ride_config_id,
            pickup_location_id=payload.pickup_location_id,
            num_seats=payload.num_seats,
        )
        authoritative_session_fee_kobo = int(access.get("fee_amount_kobo") or 0)
        authoritative_total_kobo = authoritative_session_fee_kobo + int(
            ride_quote["total_kobo"]
        )
        if (
            payload.direct_amount is not None
            and naira_to_kobo(payload.direct_amount) != authoritative_total_kobo
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The session price changed. Refresh before paying.",
            )
        amount = kobo_to_naira(authoritative_total_kobo)
        attendance_status = _require_attendance_status(
            payload.attendance_status,
            source="attendance_status",
        )
        ride_line = ride_quote["lines"][0] if ride_quote["lines"] else None
        payment_metadata = {
            **(payload.payment_metadata or {}),
            "session_id": str(payload.session_id),
            "ride_config_id": (str(ride_line["ride_config_id"]) if ride_line else None),
            "pickup_location_id": (
                str(ride_line["pickup_location_id"]) if ride_line else None
            ),
            "attendance_status": attendance_status.value,
            "num_seats": int(ride_line["num_seats"]) if ride_line else 1,
            "passengers": (
                [passenger.model_dump() for passenger in payload.passengers]
                if ride_line and payload.passengers is not None
                else None
            ),
            "bubbles_to_apply": payload.bubbles_to_apply or 0,
            "server_price": {
                "pool_total_kobo": authoritative_session_fee_kobo,
                "access_source": access.get("access_source"),
                "ride_total_kobo": int(ride_quote["total_kobo"]),
                "total_kobo": authoritative_total_kobo,
            },
        }

    # Session booking — A1 Phase 3.3 Paystack pre-booking. The PENDING
    # SessionBooking was already created by sessions_service; this intent
    # just carries booking_id so the entitlement handler can confirm it.
    elif payload.purpose == PaymentPurpose.SESSION_BOOKING:
        raw_booking_id = (payload.payment_metadata or {}).get("booking_id")
        if not raw_booking_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "payment_metadata.booking_id is required for "
                    "SESSION_BOOKING payments"
                ),
            )
        try:
            booking_id = uuid.UUID(str(raw_booking_id))
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="payment_metadata.booking_id must be a valid UUID",
            ) from exc
        session_booking_id = booking_id
        booking_quote = await _get_session_booking_quote(
            booking_id=booking_id,
            member_auth_id=current_user.user_id,
        )
        booking_session_id = uuid.UUID(str(booking_quote["session_id"]))
        if payload.session_id is not None and payload.session_id != booking_session_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The booking does not belong to the selected session",
            )
        ride_quote = await _quote_ride_selection(
            member_id=str(booking_quote["member_id"]),
            session_id=booking_session_id,
            ride_config_id=payload.ride_config_id,
            pickup_location_id=payload.pickup_location_id,
            num_seats=payload.num_seats,
        )
        authoritative_total_kobo = int(booking_quote["fee_amount_kobo"]) + int(
            ride_quote["total_kobo"]
        )
        if (
            payload.direct_amount is not None
            and naira_to_kobo(payload.direct_amount) != authoritative_total_kobo
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The booking price changed. Refresh before paying.",
            )
        amount = kobo_to_naira(authoritative_total_kobo)
        ride_line = ride_quote["lines"][0] if ride_quote["lines"] else None
        payment_metadata = {
            **(payload.payment_metadata or {}),
            "booking_id": str(booking_id),
            "reservation_expires_at": booking_quote.get("expires_at"),
            "session_id": str(booking_session_id),
            "member_id": str(booking_quote["member_id"]),
            "ride_config_id": (str(ride_line["ride_config_id"]) if ride_line else None),
            "pickup_location_id": (
                str(ride_line["pickup_location_id"]) if ride_line else None
            ),
            "num_seats": int(ride_line["num_seats"]) if ride_line else 1,
            "passengers": (
                [passenger.model_dump() for passenger in payload.passengers]
                if ride_line and payload.passengers is not None
                else None
            ),
            "bubbles_to_apply": payload.bubbles_to_apply or 0,
            "server_price": {
                "pool_total_kobo": int(booking_quote["fee_amount_kobo"]),
                "ride_total_kobo": int(ride_quote["total_kobo"]),
                "total_kobo": authoritative_total_kobo,
            },
        }

    # Session bundle — book multiple sessions in one payment intent
    elif payload.purpose == PaymentPurpose.SESSION_BUNDLE:
        if not payload.session_ids or len(payload.session_ids) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="session_ids is required for SESSION_BUNDLE payments",
            )
        if len(payload.session_ids) > 10:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Maximum 10 sessions per bundle",
            )
        # Check for duplicates
        unique_ids = list({str(sid) for sid in payload.session_ids})
        if len(unique_ids) != len(payload.session_ids):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Duplicate session_ids in bundle",
            )
        if payload.direct_amount is not None and payload.direct_amount < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="direct_amount cannot be negative for SESSION_BUNDLE payments",
            )
        # Validate per-session ride configs (if provided) — every key must be
        # one of the session_ids in the bundle.
        ride_configs_meta: dict = {}
        if payload.session_ride_configs:
            bundle_id_set = {str(sid) for sid in payload.session_ids}
            for sid_key, ride_cfg in payload.session_ride_configs.items():
                if str(sid_key) not in bundle_id_set:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"session_ride_configs key {sid_key} is not in session_ids",
                    )
                ride_configs_meta[str(sid_key)] = {
                    "ride_config_id": str(ride_cfg.ride_config_id),
                    "pickup_location_id": str(ride_cfg.pickup_location_id),
                    "num_seats": int(ride_cfg.num_seats),
                    "passengers": (
                        [passenger.model_dump() for passenger in ride_cfg.passengers]
                        if ride_cfg.passengers is not None
                        else None
                    ),
                }
        bundle_quote = await _reserve_and_quote_session_bundle(
            member_auth_id=current_user.user_id,
            payment_intent_id=payment_id,
            session_ids=payload.session_ids,
            ride_configs=ride_configs_meta,
        )
        bundle_reservation_active = True
        authoritative_total_kobo = int(bundle_quote["total_kobo"])
        if (
            payload.direct_amount is not None
            and naira_to_kobo(payload.direct_amount) != authoritative_total_kobo
        ):
            await release_active_bundle_reservation()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "The bundle price changed. Refresh the selected sessions "
                    "before paying."
                ),
            )
        amount = kobo_to_naira(authoritative_total_kobo)
        reservation = bundle_quote["reservation"]
        ride_quote = bundle_quote["ride_quote"]
        quoted_ride_configs = {
            str(line["session_id"]): {
                "ride_config_id": str(line["ride_config_id"]),
                "pickup_location_id": str(line["pickup_location_id"]),
                "num_seats": int(line["num_seats"]),
                "passengers": ride_configs_meta.get(str(line["session_id"]), {}).get(
                    "passengers"
                ),
            }
            for line in ride_quote["lines"]
        }
        payment_metadata = {
            **(payload.payment_metadata or {}),
            "session_ids": [str(sid) for sid in payload.session_ids],
            "session_count": len(payload.session_ids),
            "booking_ids": [str(line["booking_id"]) for line in reservation["lines"]],
            "reservation_expires_at": reservation.get("expires_at"),
            "member_id": str(reservation["member_id"]),
            "session_ride_configs": quoted_ride_configs or None,
            "bundle_price": {
                "pool_total_kobo": int(reservation["pool_total_kobo"]),
                "ride_total_kobo": int(ride_quote["total_kobo"]),
                "total_kobo": authoritative_total_kobo,
                "session_lines": reservation["lines"],
                "ride_lines": ride_quote["lines"],
            },
        }

    # Standalone ride share payment (after session already booked)
    elif payload.purpose == PaymentPurpose.RIDE_SHARE:
        if not payload.session_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="session_id is required for RIDE_SHARE payments",
            )
        if not payload.ride_config_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ride_config_id is required for RIDE_SHARE payments",
            )
        if not payload.pickup_location_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="pickup_location_id is required for RIDE_SHARE payments",
            )
        access = await _get_internal_session_access(
            session_id=payload.session_id,
            member_auth_id=current_user.user_id,
        )
        if not access["confirmed_booking"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Book this session before purchasing its ride share.",
            )
        member = await _member_for_payment_quote(current_user.user_id)
        ride_quote = await _quote_ride_selection(
            member_id=str(member["id"]),
            session_id=payload.session_id,
            ride_config_id=payload.ride_config_id,
            pickup_location_id=payload.pickup_location_id,
            num_seats=payload.num_seats,
        )
        authoritative_total_kobo = int(ride_quote["total_kobo"])
        if (
            payload.direct_amount is not None
            and naira_to_kobo(payload.direct_amount) != authoritative_total_kobo
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The ride price changed. Refresh before paying.",
            )
        amount = kobo_to_naira(authoritative_total_kobo)
        ride_line = ride_quote["lines"][0]
        payment_metadata = {
            **(payload.payment_metadata or {}),
            "session_id": str(payload.session_id),
            "member_id": str(member["id"]),
            "ride_config_id": str(ride_line["ride_config_id"]),
            "pickup_location_id": str(ride_line["pickup_location_id"]),
            "num_seats": int(ride_line["num_seats"]),
            "passengers": (
                [passenger.model_dump() for passenger in payload.passengers]
                if payload.passengers is not None
                else None
            ),
            "server_price": {
                "ride_total_kobo": authoritative_total_kobo,
                "total_kobo": authoritative_total_kobo,
            },
        }

    else:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=f"Payment intent not implemented for purpose={payload.purpose}",
        )

    # Apply discount if provided
    original_amount = amount
    discount_applied = None
    discount_code_used = None
    checkout_quote = None
    if payload.purpose in PRODUCT_PURPOSES:
        checkout_quote = await price_product_checkout(
            db,
            purpose=payload.purpose,
            currency=payload.currency,
            components=product_components(
                payload.purpose, naira_to_kobo(amount), payment_metadata
            ),
            payment_method=payload.payment_method,
            discount_code=payload.discount_code,
            bubbles_to_apply=payload.bubbles_to_apply or 0,
            consume_discount=True,
        )
        verify_expected_total(checkout_quote, payload.expected_total_kobo)
        if (
            checkout_quote["total_kobo"]
            and payload.payment_method == "paystack"
            and not _paystack_enabled()
        ):
            raise HTTPException(
                503,
                "Online payment is temporarily unavailable. Please try again later.",
            )
        amount = kobo_to_naira(checkout_quote["net_subtotal_kobo"])
        discount_applied = kobo_to_naira(checkout_quote["discount_kobo"])
        discount_code_used = checkout_quote["discount_code"]
        payment_metadata = {
            **payment_metadata,
            "checkout_quote": checkout_quote,
            "discount_code": discount_code_used,
            "discount_applied": discount_applied,
            "original_amount": original_amount,
        }

    if payload.discount_code and checkout_quote is None:
        # Get components for smart discount matching (CLUB_BUNDLE has components in metadata)
        discount_components = (
            payment_metadata.get("components")
            if payload.purpose == PaymentPurpose.CLUB_BUNDLE
            else None
        )

        try:
            (
                amount,
                discount_applied,
                discount_obj,
                applies_to_component,
            ) = await _validate_and_apply_discount(
                db=db,
                discount_code=payload.discount_code,
                purpose=payload.purpose,
                original_amount=original_amount,
                member_auth_id=current_user.user_id,
                components=discount_components,
            )
        except Exception:
            await release_active_bundle_reservation()
            raise
        if discount_obj:
            discount_code_used = discount_obj.code
            payment_metadata = {
                **payment_metadata,
                "discount_code": discount_obj.code,
                "discount_type": discount_obj.discount_type.value,
                "discount_value": discount_obj.value,
                "discount_applied": discount_applied,
                "original_amount": original_amount,
                "discount_applies_to_component": applies_to_component,
            }

    # Bubbles are deducted BEFORE additional processing charges across ALL
    # intents so full-Bubbles checkouts carry ₦0 provider fee and partial splits
    # compute processing charges strictly on the remaining cash due (ADR-030).
    subtotal_amount = amount
    net_amount_kobo = naira_to_kobo(subtotal_amount)

    bubbles_purposes = {
        *PRODUCT_PURPOSES,
        PaymentPurpose.SESSION_FEE,
        PaymentPurpose.SESSION_BOOKING,
        PaymentPurpose.SESSION_BUNDLE,
        PaymentPurpose.RIDE_SHARE,
    }
    bubbles_to_apply_val = payload.bubbles_to_apply or 0
    wallet_hold_id: str | None = None

    async def release_active_wallet_hold() -> None:
        nonlocal wallet_hold_id
        if wallet_hold_id is None:
            return
        try:
            await release_wallet_hold(wallet_hold_id, calling_service="payments")
        except httpx.HTTPError:
            logger.exception("Failed to release wallet hold %s", wallet_hold_id)
        wallet_hold_id = None

    cash_subtotal_kobo = net_amount_kobo
    if bubbles_to_apply_val > 0:
        if payload.purpose not in bubbles_purposes:
            await release_active_bundle_reservation()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bubbles cannot be applied to this payment type",
            )
        if payload.payment_method != "paystack":
            await release_active_bundle_reservation()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bubbles can only be combined with online payment",
            )

        maximum_bubbles = (
            checkout_quote["maximum_bubbles"]
            if checkout_quote is not None
            else net_amount_kobo // KOBO_PER_BUBBLE
        )
        if bubbles_to_apply_val > maximum_bubbles:
            await release_active_bundle_reservation()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"At most {maximum_bubbles} whole Bubbles can be applied "
                    "to this payment"
                ),
            )
        try:
            hold = await create_wallet_hold(
                current_user.user_id,
                amount=bubbles_to_apply_val,
                idempotency_key=f"payment-intent:{payment_id}:bubbles",
                description=f"Payment {payload.purpose.value}",
                calling_service="payments",
                reference_type=payload.purpose.value,
                reference_id=str(payment_id),
                expires_in_seconds=1800,
            )
        except httpx.HTTPStatusError as exc:
            await release_active_bundle_reservation()
            upstream_status = exc.response.status_code
            detail = _service_error_detail(
                exc.response, "Could not reserve the selected Bubbles"
            )
            raise HTTPException(
                status_code=(
                    upstream_status
                    if upstream_status in {400, 402, 404, 409}
                    else status.HTTP_503_SERVICE_UNAVAILABLE
                ),
                detail=detail,
            ) from exc
        wallet_hold_id = str(hold["id"])
        cash_subtotal_kobo = net_amount_kobo - (bubbles_to_apply_val * KOBO_PER_BUBBLE)
        payment_metadata = {
            **payment_metadata,
            "bubbles_to_apply": bubbles_to_apply_val,
            "bubbles_value_ngn": bubbles_to_naira(bubbles_to_apply_val),
            "wallet_hold_id": wallet_hold_id,
        }

    # Additional charges are calculated after discounts and Bubbles against the
    # remaining cash the provider will process. Policies are optional and
    # independently scoped by payment purpose and method; inactive/missing
    # policies or zero-cash checkouts add nothing.
    try:
        charge_lines, charge_total_kobo = (
            (
                checkout_quote["additional_charges"],
                checkout_quote["additional_charges_total_kobo"],
            )
            if checkout_quote is not None
            else (
                await calculate_additional_charges(
                    db,
                    purpose=payload.purpose,
                    payment_method=payload.payment_method,
                    subtotal_kobo=cash_subtotal_kobo,
                )
                if cash_subtotal_kobo > 0
                else ([], 0)
            )
        )
    except Exception:
        await release_active_wallet_hold()
        await release_active_bundle_reservation()
        raise

    amount = kobo_to_naira(cash_subtotal_kobo + charge_total_kobo)
    if charge_total_kobo:
        payment_metadata = {
            **payment_metadata,
            "subtotal_kobo": cash_subtotal_kobo,
            "additional_charges": charge_lines,
            "additional_charges_total_kobo": charge_total_kobo,
        }

    if payload.purpose == PaymentPurpose.CLUB and payload.club_application_id:
        try:
            reservation = await _reserve_club_application_capacity(
                payload.club_application_id,
                payment_reference=payment_reference,
                payment_mode=str(payment_metadata.get("club_payment_mode")),
                community_experience_selected=bool(
                    payment_metadata.get("community_experience_selected")
                ),
                community_experience_fee_kobo=int(
                    (payment_metadata.get("components_kobo") or {}).get(
                        "community_experience"
                    )
                    or 0
                ),
            )
        except Exception:
            await release_active_wallet_hold()
            await release_active_bundle_reservation()
            raise
        club_reservation_active = True
        payment_metadata = {
            **payment_metadata,
            "club_capacity_reservation": {
                "session_holds": reservation.get("session_holds", False),
                "expires_at": reservation.get("expires_at"),
                "plan_version_ids": reservation.get("plan_version_ids") or [],
            },
        }

    payment = Payment(
        id=payment_id,
        reference=payment_reference,
        member_auth_id=current_user.user_id,
        payer_email=current_user.email,
        purpose=payload.purpose,
        amount=amount,
        currency=payload.currency,
        status=PaymentStatus.PENDING,
        payment_method=payload.payment_method,  # paystack or manual_transfer
        session_booking_id=session_booking_id,
        payment_metadata=payment_metadata,
        admin_payment_notification_required=(
            bubbles_to_apply_val > 0 and amount <= 0 and original_amount > 0
        ),
    )
    if (
        payload.purpose
        in {
            *PRODUCT_PURPOSES,
            PaymentPurpose.SESSION_BOOKING,
            PaymentPurpose.POOL_ACCESS,
        }
        and payload.idempotency_key
    ):
        from services.payments_service.services.product_intent_retry import (
            request_fingerprint,
        )

        payment.payment_metadata = {
            **payment.payment_metadata,
            "request_fingerprint": request_fingerprint(payload),
        }

    db.add(payment)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        await release_active_wallet_hold()
        await release_active_bundle_reservation()
        await release_active_club_reservation()
        raise
    await db.refresh(payment)

    checkout_url = None

    from services.payments_service.services.club_checkout_capacity import (
        protect_club_checkout,
    )

    # Paystack (and most payment providers) cannot initialize a transaction for 0 NGN.
    # A full discount, full Bubbles settlement, or genuinely free server-priced
    # bundle is completed internally and its entitlement applied immediately.
    if payment.amount <= 0:
        free_club_transition = (
            payload.purpose == PaymentPurpose.CLUB
            and payload.club_application_id is not None
            and payment_metadata.get("club_payment_mode") == "transition_per_session"
        )
        internally_settleable = (
            bool(payload.discount_code)
            or free_club_transition
            or (
                payload.purpose in bubbles_purposes
                and (bubbles_to_apply_val > 0 or original_amount <= 0)
            )
        )
        if not internally_settleable:
            await release_active_wallet_hold()
            await release_active_bundle_reservation()
            await release_active_club_reservation()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Amount must be greater than zero",
            )
        if payload.discount_code:
            settlement_provider = "discount"
            settlement_reference = f"discount:{(discount_code_used or payload.discount_code).upper().strip()}"
        else:
            settlement_provider = "internal"
            settlement_reference = f"free:{payment.reference}"
        # Once settlement starts, entitlement retry owns the reservations.
        await protect_club_checkout(db, payment)
        bundle_reservation_active = False
        club_reservation_active = False
        payment = await _mark_paid_and_apply(
            db=db,
            payment=payment,
            provider=settlement_provider,
            provider_reference=settlement_reference,
            paid_at=utc_now(),
            provider_payload={
                "discount_code": discount_code_used or payload.discount_code,
                "discount_applied": discount_applied,
                "original_amount": original_amount,
                "bubbles_to_apply": bubbles_to_apply_val,
            },
        )
        wallet_hold_id = None

    # Only initialize Paystack for online payments
    if (
        payment.status == PaymentStatus.PENDING
        and payload.payment_method == "paystack"
        and _paystack_enabled()
    ):
        if not current_user.email:
            payment.status = PaymentStatus.FAILED
            db.add(payment)
            await db.commit()
            await release_active_wallet_hold()
            await release_active_bundle_reservation()
            await release_active_club_reservation()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Authenticated user email is required to initialize Paystack",
            )
        # Determine redirect path based on purpose
        redirect_path = None
        if payload.purpose == PaymentPurpose.ACADEMY_COHORT and payload.enrollment_id:
            redirect_path = f"/account/academy/enrollment-success?enrollment_id={payload.enrollment_id}"
        elif payload.purpose == PaymentPurpose.POOL_ACCESS:
            redirect_path = "/pool-access/my-bookings"

        try:
            await protect_club_checkout(db, payment)
            # Persist uncertainty before contacting the provider. A timeout does
            # not prove that a hosted checkout was never created.
            if payment.purpose == PaymentPurpose.SESSION_BOOKING:
                from services.payments_service.services.booking_payment_attempts import (
                    initialize_booking_checkout,
                )

                authorization_url, access_code = await initialize_booking_checkout(
                    db, payment, current_user.email, redirect_path, _initialize_paystack
                )
            else:
                payment.payment_metadata = {
                    **(payment.payment_metadata or {}),
                    "provider_initialization_started_at": utc_now().isoformat(),
                }
                payment.provider, payment.provider_reference = (
                    "paystack",
                    payment.reference,
                )
                await db.commit()
                authorization_url, access_code = await _initialize_paystack(
                    payment, current_user.email, redirect_path
                )
        except Exception:
            if payload.purpose in {
                PaymentPurpose.SESSION_BOOKING,
                PaymentPurpose.POOL_ACCESS,
            } or (payload.purpose in PRODUCT_PURPOSES and payload.idempotency_key):
                # Provider may have accepted the request. Retain the reference,
                # code use and hold; a retry resumes this exact frozen payment.
                await _set_pending_tier_payment_for_payment(payment)
                raise
            payment.status = PaymentStatus.FAILED
            payment.payment_metadata = {
                **(payment.payment_metadata or {}),
                "checkout_initialization_failed_at": utc_now().isoformat(),
            }
            db.add(payment)
            await db.commit()
            await release_active_wallet_hold()
            await release_active_bundle_reservation()
            await release_active_club_reservation()
            raise
        # Booking initialization already persists under its commercial lock.
        # For other products, preserve any callback/reconciliation metadata
        # committed while the provider request was in flight.
        if payment.purpose != PaymentPurpose.SESSION_BOOKING:
            await db.refresh(payment, with_for_update=True)
        checkout_url = (
            authorization_url if payment.status == PaymentStatus.PENDING else None
        )
        if authorization_url and payment.purpose != PaymentPurpose.SESSION_BOOKING:
            payment.provider = "paystack"
            payment.provider_reference = payment.reference
            payment.payment_metadata = {
                **(payment.payment_metadata or {}),
                "paystack": {
                    "authorization_url": authorization_url,
                    "access_code": access_code,
                },
            }
            db.add(payment)
            await db.commit()
            await db.refresh(payment)

    if (
        payment.status == PaymentStatus.PENDING
        and payload.payment_method == "paystack"
        and not _paystack_enabled()
    ):
        payment.status = PaymentStatus.FAILED
        db.add(payment)
        await db.commit()
        await release_active_wallet_hold()
        await release_active_bundle_reservation()
        await release_active_club_reservation()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Online payment is temporarily unavailable. Please try again later.",
        )

    # Save pending payment reference to member for cross-device resumption
    if payment.status == PaymentStatus.PENDING:
        await _set_pending_tier_payment_for_payment(payment)

    # Build extension info for response (only for CLUB payments)
    response_extension_info = {}
    if payload.purpose == PaymentPurpose.CLUB:
        response_extension_info = {
            "requires_community_extension": requires_community_extension,
            "community_extension_months": community_extension_months,
            "community_extension_amount": community_extension_amount,
            "total_with_extension": (
                payment.amount + community_extension_amount
                if not payload.include_community_extension
                else None
            ),
        }

    if (
        payload.payment_method == "manual_transfer"
        and payment.status == PaymentStatus.PENDING
    ):
        from services.payments_service.services.manual_transfer import (
            transfer_checkout_url,
        )

        await protect_club_checkout(db, payment)
        checkout_url = transfer_checkout_url(payment.reference)

    return PaymentIntentResponse(
        reference=payment.reference,
        amount=payment.amount,
        currency=payment.currency,
        purpose=payment.purpose,
        status=payment.status,
        entitlement_applied_at=payment.entitlement_applied_at,
        checkout_url=checkout_url,
        created_at=payment.created_at,
        original_amount=original_amount if discount_applied else None,
        discount_applied=discount_applied,
        discount_code=discount_code_used,
        subtotal_amount=subtotal_amount,
        additional_charges=charge_lines,
        additional_charges_total=kobo_to_naira(charge_total_kobo),
        checkout_quote=checkout_quote,
        **response_extension_info,
    )
