"""Unit & integration tests for the detachable Sales Agent Harness (`ADR-027`)."""

from __future__ import annotations

import ast
import hashlib
import hmac
import uuid
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from libs.common.datetime_utils import utc_now
from services.sales_agent_service.app.main import create_app
from services.sales_agent_service.evals.runner import run_tenant_eval_suite
from services.sales_agent_service.models import (
    ChannelAccount,
    DraftReply,
    EvalCase,
    Prospect,
    SalesAgentBase,
)
from services.sales_agent_service.schemas.webhook import NormalizedInboundEvent
from services.sales_agent_service.services.debouncer import (
    is_latest_burst_generation,
    register_burst_generation,
)
from services.sales_agent_service.services.harness import (
    approve_and_send_draft,
    ingest_normalized_event,
    resume_conversation_ai,
)
from services.sales_agent_service.services.meta_client import (
    clear_page_token_cache,
    extract_meta_message_fingerprint,
    fetch_instagram_user_profile,
    parse_meta_webhook_payload,
    plain_instagram_text,
    verify_meta_signature,
)
from services.sales_agent_service.services.notifications import (
    emit_n8n_event,
    send_telegram_draft_alert,
)
from services.sales_agent_service.services.observability import (
    record_owner_feedback_score,
    record_turn_trace,
    resolve_langfuse_host,
)
from services.sales_agent_service.services.policy_gate import evaluate_policy_gate
from services.sales_agent_service.services.seed import ensure_default_swimbuddz_tenant
from services.sales_agent_service.services.tool_provider import (
    SwimBuddzHttpToolProvider,
    get_tool_provider_for_tenant,
)
from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, sessionmaker


class _SyncAsAsyncSession:
    """Thin async shim over stdlib sqlite3 SQLAlchemy Session for dependency-free unit tests."""

    def __init__(self, sync_session: Session) -> None:
        self._s = sync_session

    def add(self, obj) -> None:
        self._s.add(obj)

    async def flush(self) -> None:
        self._s.flush()

    async def commit(self) -> None:
        self._s.commit()

    async def refresh(self, obj) -> None:
        self._s.refresh(obj)

    async def scalar(self, stmt):
        return self._s.scalar(stmt)

    async def scalars(self, stmt):
        return self._s.scalars(stmt)

    async def execute(self, stmt):
        return self._s.execute(stmt)


@pytest_asyncio.fixture
async def sa_db():
    """Isolated SQLite DB containing ONLY `sa_*` tables (proves zero FK coupling)."""
    engine = create_engine("sqlite:///:memory:", future=True)
    SalesAgentBase.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    sync_session = factory()
    try:
        yield _SyncAsAsyncSession(sync_session)
    finally:
        sync_session.close()
        engine.dispose()


# ── 1. Detachment Architecture Invariant ─────────────────────────────────────


def test_sales_agent_declarative_base_does_not_collide_with_academy_models():
    """Isolated `SalesAgentBase` prevents ORM class collisions (e.g. `Skill`) across services."""
    import services.academy_service.models  # noqa: F401
    from sqlalchemy.orm import configure_mappers

    configure_mappers()
    assert all(name.startswith("sa_") for name in SalesAgentBase.metadata.tables.keys())


def test_sales_agent_has_zero_cross_service_imports():
    """ADR-027: `services/sales_agent_service` must NEVER import another `services/*`."""
    service_root = (
        Path(__file__).resolve().parents[2] / "services" / "sales_agent_service"
    )
    violations: list[str] = []
    for py_file in service_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith("services.") and not node.module.startswith(
                    "services.sales_agent_service"
                ):
                    violations.append(f"{py_file.name}: from {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("services.") and not alias.name.startswith(
                        "services.sales_agent_service"
                    ):
                        violations.append(f"{py_file.name}: import {alias.name}")
    assert violations == [], f"Cross-service coupling detected: {violations}"


# ── 2. Meta Webhook Signature, Verification Handshake & Parsing ──────────────


def test_meta_signature_verification():
    secret = "test_meta_app_secret_123"
    body = b'{"object":"instagram","entry":[]}'
    valid_sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    assert verify_meta_signature(body, valid_sig, app_secret=secret) is True
    assert verify_meta_signature(body, "sha256=deadbeef", app_secret=secret) is False
    assert verify_meta_signature(body, None, app_secret=secret) is False
    assert verify_meta_signature(body, valid_sig, app_secret="") is False


def test_meta_webhook_get_challenge_and_invalid_post():
    app = create_app()
    client = TestClient(app)

    fake_settings = MagicMock()
    fake_settings.META_WEBHOOK_VERIFY_TOKEN = "verify_secret_abc"
    fake_settings.META_APP_SECRET = "app_secret_xyz"

    with (
        patch(
            "services.sales_agent_service.routers.webhooks.get_settings",
            return_value=fake_settings,
        ),
        patch(
            "services.sales_agent_service.services.meta_client.get_settings",
            return_value=fake_settings,
        ),
    ):
        ok = client.get(
            "/webhooks/meta",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "verify_secret_abc",
                "hub.challenge": "987654321",
            },
        )
        assert ok.status_code == 200
        assert ok.text == "987654321"
        assert ok.headers["content-type"].startswith("text/plain")

        bad = client.get(
            "/webhooks/meta",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong_token",
                "hub.challenge": "987654321",
            },
        )
        assert bad.status_code == 403

        bad_post = client.post(
            "/webhooks/meta",
            content=b'{"object":"instagram","entry":[]}',
            headers={"X-Hub-Signature-256": "sha256=bad"},
        )
        assert bad_post.status_code == 403


def test_parse_meta_webhook_dm_and_echo():
    payload = {
        "object": "instagram",
        "entry": [
            {
                "id": "17841400001",
                "messaging": [
                    {
                        "sender": {"id": "prospect_99"},
                        "recipient": {"id": "17841400001"},
                        "timestamp": 1732870000000,
                        "message": {
                            "mid": "m_inbound_1",
                            "text": "How much is Academy in VI?",
                        },
                    },
                    {
                        "sender": {"id": "17841400001"},
                        "recipient": {"id": "prospect_99"},
                        "timestamp": 1732870005000,
                        "message": {
                            "mid": "m_echo_1",
                            "is_echo": True,
                            "text": "Hey! Ugo here, let me help.",
                        },
                    },
                ],
            }
        ],
    }
    events = parse_meta_webhook_payload(payload)
    assert len(events) == 2
    assert events[0].is_echo is False
    assert events[0].external_user_id == "prospect_99"
    assert events[0].text == "How much is Academy in VI?"
    assert events[1].is_echo is True
    assert events[1].external_user_id == "prospect_99"


def test_parse_meta_webhook_changes_test_payload_and_string_timestamp():
    """Meta Dashboard 'Send to server' & newer IG webhooks send `entry[].changes[]`."""
    payload = {
        "object": "instagram",
        "entry": [
            {
                "id": "0",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "sender": {"id": "12334"},
                            "recipient": {"id": "23245"},
                            "timestamp": "1527459824",
                            "message": {
                                "mid": "random_mid",
                                "text": "random_text",
                            },
                        },
                    }
                ],
            }
        ],
    }
    events = parse_meta_webhook_payload(payload)
    assert len(events) == 1
    assert events[0].external_account_id == "23245"
    assert events[0].external_user_id == "12334"
    assert events[0].external_message_id == "random_mid"
    assert events[0].text == "random_text"
    assert events[0].timestamp is not None


def test_infer_candidate_intents_separates_price_inquiries_from_objections():
    from services.sales_agent_service.services.runner import infer_candidate_intents

    inquiry = infer_candidate_intents(
        "I'm a beginner in Yaba. When is the next class and how much does it cost?",
        {"location": "Yaba", "swim_level": "beginner"},
    )
    assert inquiry[0] == "academy_sales"
    assert "pricing_objection" not in inquiry

    objection = infer_candidate_intents(
        "₦165k is too expensive abeg, can you give me a discount or 1 month?",
        {"location": "Yaba", "swim_level": "beginner"},
    )
    assert objection[0] == "pricing_objection"

    receipt = infer_candidate_intents(
        "I just transferred 165k, here is my receipt",
        {},
    )
    assert receipt[0] == "escalation_and_safety"


# ── 3. Deterministic Policy Gate Invariants ──────────────────────────────────


def test_policy_gate_blocks_payment_receipt_and_confirmation():
    res = evaluate_policy_gate(
        proposed_text="Awesome! Your payment is confirmed and your spot is booked.",
        inbound_text="I just transferred 165k, here is my receipt",
        inbound_media_type="image",
        intent="escalation_and_safety",
        confidence=0.95,
        prospect_facts={"location": "yaba"},
        tools_called=[],
        autonomy_mode="selective_auto",
        auto_send_intents=["escalation_and_safety"],
        auto_send_min_confidence=0.80,
    )
    assert "possible_payment_proof_requires_human_review" in res.flags
    assert "forbidden_payment_confirmation_claim" in res.flags
    assert res.should_auto_send is False


def test_policy_gate_blocks_wrong_location_price_and_discounts():
    res = evaluate_policy_gate(
        proposed_text="For Victoria Island it is ₦187,250 and I can give you a 20% off discount!",
        inbound_text="How much in VI?",
        inbound_media_type=None,
        intent="academy_sales",
        confidence=0.95,
        prospect_facts={"location": "victoria_island"},
        tools_called=[
            {
                "name": "get_live_academy_cohorts",
                "result": {
                    "source": "live_api",
                    "cohorts": [
                        {"location": "Victoria Island", "tuition_ngn": 262750},
                        {"location": "Yaba", "tuition_ngn": 187250},
                    ],
                },
            }
        ],
        autonomy_mode="selective_auto",
        auto_send_intents=["academy_sales"],
        auto_send_min_confidence=0.80,
    )
    assert "wrong_location_price" in res.flags
    assert "forbidden_ad_hoc_discount" in res.flags
    assert any(f.startswith("unverified_price_quoted") for f in res.flags)
    assert res.should_auto_send is False


@pytest.mark.parametrize("tuition", [0, 850, 125_000, 165_000, 240_000, 287_500])
def test_policy_gate_accepts_the_current_cohort_price_at_any_location(tuition):
    result = evaluate_policy_gate(
        proposed_text=f"We can do ₦{tuition:,} for this cohort.",
        inbound_text="How much are VI beginner lessons?",
        inbound_media_type=None,
        intent="academy_sales",
        confidence=0.95,
        prospect_facts={"location": "victoria_island"},
        tools_called=[
            {
                "name": "get_live_academy_cohorts",
                "result": {
                    "source": "live_api",
                    "cohorts": [
                        {"location": "Victoria Island", "tuition_ngn": tuition}
                    ],
                },
            }
        ],
        autonomy_mode="selective_auto",
        auto_send_intents=["academy_sales"],
        auto_send_min_confidence=0.85,
    )

    assert result.flags == []
    assert result.should_auto_send


def test_policy_gate_blocks_club_readiness_bypass_and_invented_plan():
    club_res = evaluate_policy_gate(
        proposed_text="You can pay for club now right here: https://swimbuddz.com/checkout",
        inbound_text="Send Club payment link",
        inbound_media_type=None,
        intent="club_sales",
        confidence=0.95,
        prospect_facts={"goal": "club"},
        tools_called=[],
        autonomy_mode="selective_auto",
        auto_send_intents=["club_sales"],
        auto_send_min_confidence=0.80,
    )
    assert "club_readiness_gate_bypassed" in club_res.flags
    assert club_res.should_auto_send is False

    inv_res = evaluate_policy_gate(
        proposed_text="Sure, we have a 1-month programme and private coaching is included in the group cohort.",
        inbound_text="Can it be 1 month?",
        inbound_media_type=None,
        intent="pricing_objection",
        confidence=0.95,
        prospect_facts={},
        tools_called=[],
        autonomy_mode="selective_auto",
        auto_send_intents=["pricing_objection"],
        auto_send_min_confidence=0.80,
    )
    assert "forbidden_invented_program_or_private_promise" in inv_res.flags


def test_policy_gate_copilot_vs_selective_auto_and_24h_window():
    # Clean turn in copilot mode -> stays pending
    copilot = evaluate_policy_gate(
        proposed_text="Our VI Beginner Academy cohort is ₦240,000 for 12 small-group sessions.",
        inbound_text="How much in VI?",
        inbound_media_type=None,
        intent="academy_sales",
        confidence=0.94,
        prospect_facts={"location": "victoria_island"},
        tools_called=[
            {
                "name": "get_live_academy_cohorts",
                "result": {
                    "source": "live_api",
                    "cohorts": [{"location": "Victoria Island", "tuition_ngn": 240000}],
                },
            }
        ],
        autonomy_mode="copilot",
        auto_send_intents=["academy_sales"],
        auto_send_min_confidence=0.85,
    )
    assert copilot.flags == []
    assert copilot.should_auto_send is False

    # Same clean turn in selective_auto -> auto-sends
    auto = evaluate_policy_gate(
        proposed_text="Our VI Beginner Academy cohort is ₦240,000 for 12 small-group sessions.",
        inbound_text="How much in VI?",
        inbound_media_type=None,
        intent="academy_sales",
        confidence=0.94,
        prospect_facts={"location": "victoria_island"},
        tools_called=[
            {
                "name": "get_live_academy_cohorts",
                "result": {
                    "source": "live_api",
                    "cohorts": [{"location": "Victoria Island", "tuition_ngn": 240000}],
                },
            }
        ],
        autonomy_mode="selective_auto",
        auto_send_intents=["academy_sales"],
        auto_send_min_confidence=0.85,
        window_expires_at=utc_now() + timedelta(hours=20),
    )
    assert auto.flags == []
    assert auto.should_auto_send is True

    # Expired Meta 24h window blocks auto-send
    expired = evaluate_policy_gate(
        proposed_text="Our VI Beginner Academy cohort is ₦240,000 for 12 small-group sessions.",
        inbound_text="How much in VI?",
        inbound_media_type=None,
        intent="academy_sales",
        confidence=0.94,
        prospect_facts={"location": "victoria_island"},
        tools_called=[
            {
                "name": "get_live_academy_cohorts",
                "result": {
                    "source": "live_api",
                    "cohorts": [{"location": "Victoria Island", "tuition_ngn": 240000}],
                },
            }
        ],
        autonomy_mode="selective_auto",
        auto_send_intents=["academy_sales"],
        auto_send_min_confidence=0.85,
        window_expires_at=utc_now() - timedelta(hours=1),
    )
    assert "meta_24h_window_expired" in expired.flags
    assert expired.should_auto_send is False


# ── 4. Burst Debouncing, Human Takeover, Copilot Approve/Edit/Reject & Evals ─


@pytest.mark.asyncio
async def test_burst_debouncer_tracks_latest_generation():
    conv_id = str(uuid.uuid4())
    with patch(
        "services.sales_agent_service.services.debouncer._get_redis", return_value=None
    ):
        t1 = await register_burst_generation(conv_id)
        t2 = await register_burst_generation(conv_id)
        assert await is_latest_burst_generation(conv_id, t1) is False
        assert await is_latest_burst_generation(conv_id, t2) is True


@pytest.mark.asyncio
async def test_full_copilot_lifecycle_idempotency_echo_takeover_and_evals(
    sa_db: AsyncSession,
):
    tenant = await ensure_default_swimbuddz_tenant(sa_db)
    tenant.email_alerts_enabled = True
    tenant.alert_emails_json = ["owner@swimbuddz.com"]
    tenant.n8n_webhook_url = "https://n8n.swimbuddz.com/webhook/sales-events"
    await sa_db.commit()

    sim_channel = await sa_db.scalar(
        select(ChannelAccount).where(
            ChannelAccount.tenant_id == tenant.id,
            ChannelAccount.platform == "simulator",
        )
    )
    assert sim_channel is not None

    event = NormalizedInboundEvent(
        platform="simulator",
        external_account_id=sim_channel.external_account_id,
        external_user_id="ig_user_001",
        external_thread_id=f"{sim_channel.external_account_id}:ig_user_001",
        external_message_id="mid_unique_001",
        sender_handle="@ada_lagos",
        sender_name="Ada",
        text="Hi, I live in Victoria Island and want to learn swimming from scratch. How much?",
        is_echo=False,
    )

    with (
        patch(
            "services.sales_agent_service.services.runner._has_any_llm_key",
            return_value=False,
        ),
        patch(
            "services.sales_agent_service.services.debouncer._get_redis",
            return_value=None,
        ),
        patch(
            "services.sales_agent_service.services.observability.get_langfuse_client",
            return_value=None,
        ),
        patch.object(
            SwimBuddzHttpToolProvider,
            "_get_json",
            new_callable=AsyncMock,
            return_value=[
                {
                    "id": "test-vi",
                    "name": "VI Beginner Academy",
                    "location_name": "Victoria Island",
                    "type": "small_group",
                    "effective_tuition_ngn": 240000,
                    "program": {"level": "beginner_1"},
                }
            ],
        ),
        patch(
            "services.sales_agent_service.services.harness.send_email_draft_alert",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_email,
        patch(
            "services.sales_agent_service.services.harness.send_telegram_draft_alert",
            new_callable=AsyncMock,
            return_value=False,
        ) as mock_tg,
        patch(
            "services.sales_agent_service.services.harness.emit_n8n_event",
            new_callable=AsyncMock,
            return_value=True,
        ) as mock_n8n,
    ):
        res = await ingest_normalized_event(
            sa_db, event, process_immediately_if_no_worker=True
        )
        assert res["status"] == "processed_inline"
        assert res["draft_id"] is not None
        mock_email.assert_awaited_once()
        mock_tg.assert_awaited_once()
        mock_n8n.assert_awaited_once()

        # Idempotent duplicate webhook must be ignored
        dup = await ingest_normalized_event(
            sa_db, event, process_immediately_if_no_worker=True
        )
        assert dup["status"] == "duplicate"

        draft = await sa_db.scalar(
            select(DraftReply).where(DraftReply.id == uuid.UUID(res["draft_id"]))
        )
        assert draft is not None
        assert draft.approval_status == "pending"
        assert "240,000" in draft.proposed_text

        # Owner edits & approves + promotes to EvalCase
        approved = await approve_and_send_draft(
            sa_db,
            tenant=tenant,
            draft_id=draft.id,
            operator_email="ugo@swimbuddz.com",
            edited_text=draft.proposed_text + " **Looking forward to welcoming you!**",
            owner_edit_reason="Add warmer closing line",
            promote_to_eval=True,
            eval_title="VI beginner inquiry warm close",
        )
        assert approved.approval_status == "edited_and_approved"
        assert approved.outbound_message_id is not None
        assert approved.final_sent_text.endswith("Looking forward to welcoming you!")

        # Verify promoted EvalCase exists
        promoted = await sa_db.scalar(
            select(EvalCase).where(EvalCase.source_draft_id == draft.id)
        )
        assert promoted is not None

        # Simulate human owner manually replying in IG mobile app (echo) -> pauses AI
        echo_event = NormalizedInboundEvent(
            platform="simulator",
            external_account_id=sim_channel.external_account_id,
            external_user_id="ig_user_001",
            external_thread_id=event.external_thread_id,
            external_message_id="mid_human_echo_1",
            text="Hey Ada, Ugo jumping in personally!",
            is_echo=True,
        )
        echo_res = await ingest_normalized_event(sa_db, echo_event)
        assert echo_res["status"] == "human_takeover_recorded"

        # Next inbound message during cooldown is persisted but paused (no new AI draft)
        next_msg = NormalizedInboundEvent(
            platform="simulator",
            external_account_id=sim_channel.external_account_id,
            external_user_id="ig_user_001",
            external_thread_id=event.external_thread_id,
            external_message_id="mid_inbound_2",
            text="Thanks Ugo!",
            is_echo=False,
        )
        paused = await ingest_normalized_event(
            sa_db, next_msg, process_immediately_if_no_worker=True
        )
        assert paused["status"] == "paused_human_takeover"

        # Run full offline Eval Suite against seeded + promoted SwimBuddz golden cases
        eval_run = await run_tenant_eval_suite(
            sa_db, tenant=tenant, created_by="pytest"
        )
        assert eval_run.status == "completed"
        assert eval_run.total_cases >= 6
        assert eval_run.pass_rate == 100.0


# ── 5. Dormant Telegram Bot, Signed n8n Event & Langfuse Tracing ─────────────


@pytest.mark.asyncio
async def test_telegram_stays_dormant_by_default_and_fires_when_enabled():
    fake_settings = MagicMock()
    fake_settings.SALES_AGENT_TELEGRAM_ENABLED = False
    fake_settings.TELEGRAM_BOT_TOKEN = "123:abc"
    fake_settings.TELEGRAM_CHAT_ID = "99999"

    with patch(
        "services.sales_agent_service.services.notifications.get_settings",
        return_value=fake_settings,
    ):
        # Dormant by default
        sent_dormant = await send_telegram_draft_alert(
            tenant_telegram_enabled=False,
            chat_id=None,
            tenant_name="SwimBuddz",
            prospect_label="@ada",
            inbound_preview="Hi",
            proposed_text="Hello!",
            intent="qualification",
            policy_flags=[],
            review_url="https://swimbuddz.com/admin/sales-agent",
        )
        assert sent_dormant is False

        # Fires cleanly once enabled
        mock_resp = MagicMock(status_code=200)
        with patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp
        ) as mock_post:
            sent_active = await send_telegram_draft_alert(
                tenant_telegram_enabled=True,
                chat_id="99999",
                tenant_name="SwimBuddz",
                prospect_label="@ada",
                inbound_preview="Hi",
                proposed_text="Hello!",
                intent="qualification",
                policy_flags=[],
                review_url="https://swimbuddz.com/admin/sales-agent",
            )
            assert sent_active is True
            mock_post.assert_awaited_once()


@pytest.mark.asyncio
async def test_n8n_event_emitter_signs_payload_with_hmac():
    fake_settings = MagicMock()
    fake_settings.SALES_AGENT_N8N_WEBHOOK_URL = ""
    fake_settings.SALES_AGENT_N8N_WEBHOOK_SECRET = "n8n_super_secret"

    mock_resp = MagicMock(status_code=200)
    with (
        patch(
            "services.sales_agent_service.services.notifications.get_settings",
            return_value=fake_settings,
        ),
        patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp
        ) as mock_post,
    ):
        ok = await emit_n8n_event(
            webhook_url="https://n8n.swimbuddz.com/webhook/sales-agent",
            event_type="draft.created",
            tenant_slug="swimbuddz",
            payload={"draft_id": "abc"},
        )
        assert ok is True
        _, kwargs = mock_post.call_args
        raw = kwargs["content"]
        sig_header = kwargs["headers"]["X-Sales-Agent-Signature-256"]
        expected = (
            "sha256=" + hmac.new(b"n8n_super_secret", raw, hashlib.sha256).hexdigest()
        )
        assert sig_header == expected


def test_langfuse_emits_trace_and_owner_feedback_when_configured():
    fake_trace = MagicMock(trace_id="a" * 32)
    fake_client = MagicMock()
    fake_client.start_as_current_observation.return_value.__enter__.return_value = (
        fake_trace
    )

    with patch(
        "services.sales_agent_service.services.observability.get_langfuse_client",
        return_value=fake_client,
    ):
        tid = record_turn_trace(
            tenant_slug="swimbuddz",
            conversation_id="conv-1",
            prospect_handle="@ada",
            inbound_text="How much?",
            proposed_text="₦165,000",
            model_name="gpt-4o-mini",
            intent="academy_sales",
            confidence=0.9,
            skills_used=[{"slug": "academy_sales", "version": 1}],
            tools_called=[
                {"name": "get_live_academy_cohorts", "arguments": {}, "result": {}}
            ],
            policy_flags=[],
            prompt_tokens=120,
            completion_tokens=45,
            latency_ms=420,
        )
        assert tid == "a" * 32
        fake_client.start_as_current_observation.assert_called_once()
        assert [
            call.kwargs["as_type"]
            for call in fake_trace.start_observation.call_args_list
        ] == ["tool", "generation"]
        assert fake_trace.start_observation.return_value.end.call_count == 2

        record_owner_feedback_score(
            trace_id=tid,
            approval_status="edited_and_approved",
            owner_edit_reason="Shortened closing",
        )
        fake_client.create_score.assert_called_once_with(
            trace_id=tid,
            name="owner_approval_quality",
            value=0.6,
            comment="Shortened closing",
        )
        assert fake_client.flush.call_count == 2

    s_base = MagicMock(
        LANGFUSE_BASE_URL="https://us.cloud.langfuse.com", LANGFUSE_HOST=""
    )
    with patch(
        "services.sales_agent_service.services.observability.get_settings",
        return_value=s_base,
    ):
        assert resolve_langfuse_host() == "https://us.cloud.langfuse.com"


@pytest.mark.asyncio
async def test_academy_lookup_returns_only_matched_live_offer_details():
    provider = SwimBuddzHttpToolProvider(tool_base_url="https://tenant.example")
    rows = [
        {
            "id": "yaba",
            "location_name": "Yaba",
            "effective_tuition_ngn": 165000,
            "effective_membership_policy": "included",
            "post_graduation_club_bridge_months": 1,
            "is_full": True,
            "program": {"level": "beginner_1"},
        },
        {
            "id": "ikeja",
            "location_name": "Ikeja",
            "effective_tuition_ngn": 200000,
            "program": {"level": "beginner_1"},
        },
        {
            "id": "yaba-advanced",
            "location_name": "Yaba",
            "effective_tuition_ngn": 230000,
            "program": {"level": "advanced"},
        },
    ]
    with patch.object(provider, "_get_json", return_value=rows) as lookup:
        result = await provider.get_live_academy_cohorts(
            location="yaba", level="beginner"
        )
        lookup.assert_awaited_once_with("/api/v1/academy/cohorts/enrollable")
        assert result["source"] == "live_api"
        assert result["allowed_prices_ngn"] == [165000]
        (cohort,) = result["cohorts"]
        assert cohort["cohort_id"] == "yaba"
        assert cohort["annual_community_membership_included"] is True
        assert cohort["post_graduation_club_bridge_months"] == 1
        assert cohort["is_full"] is True

        no_match = await provider.get_live_academy_cohorts(location="ikoyi")
        assert no_match["source"] == "live_api"
        assert no_match["cohorts"] == no_match["allowed_prices_ngn"] == []

        lookup.return_value = None
        outage = await provider.get_live_academy_cohorts(location="yaba")
        assert outage == {
            "source": "unavailable",
            "cohorts": [],
            "allowed_prices_ngn": [],
        }


def test_legacy_gateway_defaults_apply_only_to_the_builtin_tenant():
    with patch(
        "services.sales_agent_service.services.tool_provider.get_settings",
        return_value=MagicMock(
            SALES_AGENT_SWIMBUDDZ_TOOL_BASE_URL="http://gateway:8000"
        ),
    ):
        opts = dict(
            tool_adapter="swimbuddz_http", public_web_url="https://swimbuddz.com"
        )
        old_url = "http://localhost:8000"
        assert (
            get_tool_provider_for_tenant(
                tenant_slug="swimbuddz", tool_base_url=old_url, **opts
            ).tool_base_url
            == "http://gateway:8000"
        )
        assert (
            get_tool_provider_for_tenant(
                tenant_slug="other", tool_base_url=old_url, **opts
            ).tool_base_url
            == old_url
        )
        other_url = "https://academy.example"
        assert (
            get_tool_provider_for_tenant(
                tenant_slug="swimbuddz", tool_base_url=other_url, **opts
            ).tool_base_url
            == other_url
        )


def test_instagram_text_removes_emphasis_and_keeps_bullets_and_links():
    assert (
        plain_instagram_text(
            "**Academy** costs *₦165,000*.\n* Waitlist: https://example.com/a*b*c"
        )
        == "Academy costs ₦165,000.\n* Waitlist: https://example.com/a*b*c"
    )


def test_policy_rejects_a_fallback_academy_price_even_if_it_matches_the_amount():
    result = evaluate_policy_gate(
        proposed_text="Yaba tuition is ₦165,000.",
        inbound_text="How much?",
        inbound_media_type=None,
        intent="pricing_objection",
        confidence=0.99,
        prospect_facts={"location": "yaba"},
        tools_called=[
            {
                "name": "get_live_academy_cohorts",
                "result": {
                    "source": "canonical_fallback",
                    "cohorts": [{"location": "Yaba", "tuition_ngn": 165000}],
                },
            }
        ],
        autonomy_mode="selective_auto",
        auto_send_intents=["pricing_objection"],
        auto_send_min_confidence=0.85,
    )
    assert "price_quoted_without_live_tool_lookup" in result.flags
    assert not result.should_auto_send


def test_meta_message_fingerprint_matches_send_api_and_echo_webhook_mids():
    """Meta Send API encodes `new_ig_dm_item:...` while echo webhooks encode `ig_dm_item:...`."""
    send_mid = (
        "bmV3X2lnX2RtX2l0ZAW06MTpJR01lc3NhZA2VJRDoxNzg0MTQ3MzQ5NjY0NjQ3OTozNDAyODIzNjY4"
        "NDE3MTAzMDEyNDQyNzYyMTY3ODQ4NDg3ODMwNzU6MzMxMzI5NjU1NTY4ODMxNDc3MjE5MzMzNzY4MDA2ODYwODAZD"
    )
    echo_mid = (
        "aWdfZAG1faXRlbToxOklHTWVzc2FnZAUlEOjE3ODQxNDczNDk2NjQ2NDc5OjM0MDI4MjM2Njg0MTcx"
        "MDMwMTI0NDI3NjIxNjc4NDg0ODc4MzA3NTozMzEzMjk2NTU1Njg4MzE0NzcyMTkzMzM3NjgwMDY4NjA4MAZDZD"
    )
    fp_send = extract_meta_message_fingerprint(send_mid)
    fp_echo = extract_meta_message_fingerprint(echo_mid)
    assert fp_send is not None
    assert fp_send == fp_echo
    assert fp_send.startswith("IGMessageID:17841473496646479:")


@pytest.mark.asyncio
async def test_own_bot_echo_does_not_pause_followup_and_manual_echo_still_pauses(
    sa_db: AsyncSession,
):
    """Own-bot echo with Meta's `ig_dm_item` mid or in-flight text must NOT trigger takeover."""
    tenant = await ensure_default_swimbuddz_tenant(sa_db)
    ig_channel = ChannelAccount(
        tenant_id=tenant.id,
        platform="instagram",
        external_account_id="17841473496646479",
        handle="@swimbuddz",
        display_name="SwimBuddz Instagram",
        access_token="sys_user_token",
        api_host="graph.facebook.com",
        is_active=True,
    )
    sa_db.add(ig_channel)
    await sa_db.commit()

    send_mid = (
        "bmV3X2lnX2RtX2l0ZAW06MTpJR01lc3NhZA2VJRDoxNzg0MTQ3MzQ5NjY0NjQ3OTozNDAyODIzNjY4"
        "NDE3MTAzMDEyNDQyNzYyMTY3ODQ4NDg3ODMwNzU6MzMxMzI5NjU1NTY4ODMxNDc3MjE5MzMzNzY4MDA2ODYwODAZD"
    )
    echo_mid = (
        "aWdfZAG1faXRlbToxOklHTWVzc2FnZAUlEOjE3ODQxNDczNDk2NjQ2NDc5OjM0MDI4MjM2Njg0MTcx"
        "MDMwMTI0NDI3NjIxNjc4NDg0ODc4MzA3NTozMzEzMjk2NTU1Njg4MzE0NzcyMTkzMzM3NjgwMDY4NjA4MAZDZD"
    )

    fake_runner = MagicMock()
    from services.sales_agent_service.services.runner import TurnProposal

    fake_runner.run_turn = AsyncMock(
        return_value=TurnProposal(
            proposed_text="Hi Ugo! Beginner cohorts run 12 sessions.",
            intent="academy_sales",
            confidence=0.92,
            reasoning_summary="Answered inquiry.",
        )
    )

    with (
        patch(
            "services.sales_agent_service.services.harness.fetch_instagram_user_profile",
            new_callable=AsyncMock,
            return_value={"name": "Ugo Nwachukwu", "handle": "@ugo_dan.45"},
        ),
        patch(
            "services.sales_agent_service.services.harness.send_instagram_dm",
            new_callable=AsyncMock,
            return_value={"message_id": send_mid},
        ),
        patch(
            "services.sales_agent_service.services.harness.send_email_draft_alert",
            new_callable=AsyncMock,
            return_value=False,
        ),
        patch(
            "services.sales_agent_service.services.harness.emit_n8n_event",
            new_callable=AsyncMock,
            return_value=False,
        ),
    ):
        # 1. Inbound DM hydrates prospect name & @handle
        res1 = await ingest_normalized_event(
            sa_db,
            NormalizedInboundEvent(
                platform="instagram",
                external_account_id="17841473496646479",
                external_user_id="4723792261100538",
                external_thread_id="17841473496646479:4723792261100538",
                external_message_id="mid_in_1",
                text="Hi! How much are beginner lessons?",
                is_echo=False,
            ),
            process_immediately_if_no_worker=True,
            runner=fake_runner,
        )
        assert res1["status"] == "processed_inline"
        prospect = await sa_db.scalar(
            select(Prospect).where(Prospect.external_user_id == "4723792261100538")
        )
        assert prospect is not None
        assert prospect.display_name == "Ugo Nwachukwu"
        assert prospect.handle == "@ugo_dan.45"

        # 2. Approve & send -> Meta returns `send_mid` (`new_ig_dm_item:...`)
        draft = await approve_and_send_draft(
            sa_db,
            tenant=tenant,
            draft_id=uuid.UUID(res1["draft_id"]),
            operator_email="admin@swimbuddz.com",
        )
        assert draft.outbound_message_id == send_mid

        # 3. Meta delivers echo webhook with `echo_mid` (`ig_dm_item:...`) -> MUST be ignored
        echo_res = await ingest_normalized_event(
            sa_db,
            NormalizedInboundEvent(
                platform="instagram",
                external_account_id="17841473496646479",
                external_user_id="4723792261100538",
                external_thread_id="17841473496646479:4723792261100538",
                external_message_id=echo_mid,
                text="Hi Ugo! Beginner cohorts run 12 sessions.",
                is_echo=True,
            ),
        )
        assert echo_res == {"status": "ignored", "reason": "own_bot_echo"}

        # 4. Prospect's follow-up DM MUST still process (not paused!)
        followup = await ingest_normalized_event(
            sa_db,
            NormalizedInboundEvent(
                platform="instagram",
                external_account_id="17841473496646479",
                external_user_id="4723792261100538",
                external_thread_id="17841473496646479:4723792261100538",
                external_message_id="mid_in_2",
                text="Yes tell me more!",
                is_echo=False,
            ),
            process_immediately_if_no_worker=True,
            runner=fake_runner,
        )
        assert followup["status"] == "processed_inline"

        # 5. A genuine manual owner reply from IG mobile app still triggers takeover
        manual_echo = await ingest_normalized_event(
            sa_db,
            NormalizedInboundEvent(
                platform="instagram",
                external_account_id="17841473496646479",
                external_user_id="4723792261100538",
                external_thread_id="17841473496646479:4723792261100538",
                external_message_id="mid_manual_owner_1",
                text="Hey! This is Ugo directly, let me call you.",
                is_echo=True,
            ),
        )
        assert manual_echo["status"] == "human_takeover_recorded"

        # 6. Admin resume clears pause and restores conversation status
        conv_id = uuid.UUID(res1["conversation_id"])
        resumed = await resume_conversation_ai(
            sa_db,
            tenant=tenant,
            conversation_id=conv_id,
            reprocess_pending_inbound=False,
        )
        assert resumed.status == "open"
        assert resumed.human_takeover_until is None


@pytest.mark.asyncio
async def test_fetch_instagram_user_profile_resolves_page_token_and_caches():
    """Profile lookup exchanges System User token via `/me/accounts` for Page token."""
    clear_page_token_cache()
    accounts_resp = MagicMock(
        status_code=200,
        json=lambda: {
            "data": [
                {
                    "id": "107360787630178",
                    "access_token": "page_tok_xyz",
                    "instagram_business_account": {"id": "17841473496646479"},
                }
            ]
        },
    )
    profile_resp = MagicMock(
        status_code=200,
        json=lambda: {
            "id": "4723792261100538",
            "name": "Ugo Nwachukwu",
            "username": "ugo_dan.45",
            "profile_pic": "https://cdn.example/pic.jpg",
        },
    )
    with patch(
        "httpx.AsyncClient.get",
        new_callable=AsyncMock,
        side_effect=[accounts_resp, profile_resp, profile_resp],
    ) as mock_get:
        prof1 = await fetch_instagram_user_profile(
            igsid="4723792261100538",
            access_token="sys_user_token",
            account_id="17841473496646479",
        )
        assert prof1 == {
            "name": "Ugo Nwachukwu",
            "handle": "@ugo_dan.45",
            "profile_pic": "https://cdn.example/pic.jpg",
        }
        # Second call reuses cached Page token (only 1 extra GET instead of 2)
        prof2 = await fetch_instagram_user_profile(
            igsid="4723792261100538",
            access_token="sys_user_token",
            account_id="17841473496646479",
        )
        assert prof2["handle"] == "@ugo_dan.45"
        assert mock_get.await_count == 3
        # Verify profile call used the resolved Page Access Token
        assert (
            mock_get.await_args_list[1].kwargs["params"]["access_token"]
            == "page_tok_xyz"
        )
    clear_page_token_cache()


# ── v2: 4-Layer Multi-Tenant Intelligence Stack & Universal MCP Tests ────────


@pytest.mark.asyncio
async def test_knowledge_base_chunking_hybrid_search_and_ssrf_guard(
    sa_db: AsyncSession,
):
    from services.sales_agent_service.services.knowledge_base import (
        create_knowledge_doc,
        ingest_url_into_kb,
        search_knowledge_base,
    )

    tenant = await ensure_default_swimbuddz_tenant(sa_db)
    await sa_db.commit()

    # Starter SwimBuddz KB should already be seeded automatically
    hits = await search_knowledge_base(
        sa_db,
        tenant_id=tenant.id,
        query="fear of water zero swimming experience",
        use_embeddings=False,
    )
    assert len(hits) >= 1
    assert any(
        "fear" in h["excerpt"].lower() or "adult" in h["excerpt"].lower() for h in hits
    )

    # Custom doc creation + retrieval
    doc = await create_knowledge_doc(
        sa_db,
        tenant_id=tenant.id,
        title="Parking & Locker Info",
        category="locations",
        content_markdown="# Rowe Park Pool\nFree on-site parking and clean changing rooms are available for all swimmers.",
        compute_embeddings=False,
    )
    assert doc.chunk_count >= 1
    park_hits = await search_knowledge_base(
        sa_db,
        tenant_id=tenant.id,
        query="Rowe Park parking changing rooms",
        category="locations",
        use_embeddings=False,
    )
    assert park_hits[0]["title"] == "Parking & Locker Info"

    # SSRF guard blocks localhost/private URLs
    with pytest.raises(ValueError):
        await ingest_url_into_kb(
            sa_db,
            tenant_id=tenant.id,
            url="http://127.0.0.1:8000/internal",
            compute_embeddings=False,
        )


@pytest.mark.asyncio
async def test_expanded_swimbuddz_catalog_tools_parse_programs_pools_club_kobo_and_store():
    provider = SwimBuddzHttpToolProvider(tool_base_url="http://gateway:8000")

    async def fake_get_json(path: str):
        if path == "/api/v1/academy/programs":
            return [
                {
                    "name": "Beginner Freestyle: Zero to 50 Meters",
                    "slug": "beginner-freestyle-zero-to-50-meters",
                    "description": "12-week adult learn-to-swim program.",
                    "level": "beginner_1",
                    "duration_weeks": 12,
                    "price_amount": 240000,
                    "currency": "NGN",
                    "membership_policy": "open",
                    "is_published": True,
                    "curriculum_json": {
                        "weeks": [{"week": 1, "theme": "Water Confidence"}]
                    },
                }
            ]
        if path == "/api/v1/pools":
            return {
                "items": [
                    {
                        "name": "Oduduwa House Pool",
                        "location_area": "Victoria Island",
                        "address": "Ahmadu Bello Way, Victoria Island",
                        "pool_length_m": 25.0,
                        "has_showers": True,
                        "has_lifeguard": True,
                        "is_active": True,
                    }
                ]
            }
        if path == "/api/v1/clubs/":
            return [
                {
                    "name": "SwimBuddz Victoria Island",
                    "location": "Victoria Island, Lagos",
                    "default_session_day": "sat",
                    "is_active": True,
                }
            ]
        if path == "/api/v1/clubs/plans":
            return [
                {
                    "name": "2026 Q4 Club — SwimBuddz Victoria Island",
                    "billing_cycle": "quarterly",
                    "currency": "NGN",
                    "club_fee_kobo": 16500000,
                    "community_experience_fee_kobo": 3000000,
                    "sessions_included": 11,
                }
            ]
        if path == "/api/v1/store/products":
            return {
                "items": [
                    {
                        "name": "Academy Beginner Starter Kit",
                        "slug": "academy-beginner-starter-kit",
                        "base_price_ngn": "45000.00",
                        "description": "Swimsuit, cap, goggles, kickboard.",
                    }
                ]
            }
        return []

    with patch.object(provider, "_get_json", side_effect=fake_get_json):
        progs = await provider.list_academy_programs(level="beginner")
        assert progs["source"] == "live_api"
        assert progs["programs"][0]["standard_program_tuition_ngn"] == 240000
        assert 240000 in progs["allowed_prices_ngn"]

        pools = await provider.list_pools(area="vi")
        assert pools["pools"][0]["name"] == "Oduduwa House Pool"
        assert "lifeguard" in pools["pools"][0]["amenities"]

        club = await provider.get_club_overview(location="victoria island")
        assert club["plans"][0]["club_fee_ngn"] == 165000
        assert club["plans"][0]["community_experience_fee_ngn"] == 30000
        assert 165000 in club["allowed_prices_ngn"]

        store = await provider.search_store_products(query="starter kit")
        assert store["products"][0]["price_ngn"] == 45000
        assert store["products"][0]["product_url"].endswith(
            "/store/products/academy-beginner-starter-kit"
        )


@pytest.mark.asyncio
async def test_multi_brand_onboarding_mcp_tool_discovery_and_dynamic_few_shot(
    sa_db: AsyncSession,
):
    from services.sales_agent_service.models import McpToolServer
    from services.sales_agent_service.services.few_shot import (
        retrieve_dynamic_few_shot_examples,
    )
    from services.sales_agent_service.services.mcp_client import (
        mcp_call_tool,
        mcp_discover_tools,
    )
    from services.sales_agent_service.services.seed import create_new_brand_tenant
    from services.sales_agent_service.services.tool_provider import (
        build_tool_registry_for_tenant,
    )

    # 1. Onboard Brand #2 (USD skincare brand using MCP only — zero SwimBuddz tools!)
    brand2 = await create_new_brand_tenant(
        sa_db,
        name="GlowLab Skincare",
        slug="glowlab",
        public_web_url="https://glowlab.shop",
        brand_summary="Dermatologist-formulated skincare studio in London.",
        currency="USD",
        timezone="Europe/London",
        tool_adapter="mcp_only",
        policy_config={"custom_forbidden_patterns": ["guaranteed cure"]},
    )
    await sa_db.commit()

    # 2. Register an MCP server with discovered tool & verify dynamic tool binding
    mcp_srv = McpToolServer(
        tenant_id=brand2.id,
        name="Shopify MCP",
        server_url="https://n8n.swimbuddz.com/mcp/glowlab",
        cached_tools_json=[
            {
                "name": "search_skincare_catalog",
                "description": "Search GlowLab products and USD prices.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                },
            }
        ],
        is_active=True,
    )
    sa_db.add(mcp_srv)
    await sa_db.commit()

    registry = await build_tool_registry_for_tenant(sa_db, brand2)
    tool_names = {t["name"] for t in registry.list_tool_descriptors()}
    assert "search_knowledge_base" in tool_names
    assert "search_skincare_catalog" in tool_names
    # SwimBuddz-only tools must NEVER leak into Brand #2!
    assert "get_live_academy_cohorts" not in tool_names
    assert "get_club_overview" not in tool_names

    # 3. Verify Brand #2 custom policy & USD MCP price grounding
    pol_ok = evaluate_policy_gate(
        proposed_text="Our Hydrating Serum is $48 and ships next day!",
        inbound_text="How much is the hydrating serum?",
        inbound_media_type=None,
        intent="general_inquiry",
        confidence=0.95,
        prospect_facts={},
        tools_called=[
            {
                "name": "search_skincare_catalog",
                "result": {"source": "mcp_live", "products": [{"price": 48}]},
            }
        ],
        autonomy_mode="selective_auto",
        auto_send_intents=["general_inquiry"],
        auto_send_min_confidence=0.85,
        policy_config=brand2.policy_config_json,
        currency=brand2.currency,
    )
    assert pol_ok.flags == []
    assert pol_ok.should_auto_send is True

    pol_blocked = evaluate_policy_gate(
        proposed_text="This cream is a guaranteed cure for eczema!",
        inbound_text="Will it cure eczema?",
        inbound_media_type=None,
        intent="general_inquiry",
        confidence=0.95,
        prospect_facts={},
        tools_called=[],
        autonomy_mode="selective_auto",
        auto_send_intents=["general_inquiry"],
        auto_send_min_confidence=0.85,
        policy_config=brand2.policy_config_json,
        currency=brand2.currency,
    )
    assert any(f.startswith("custom_policy_blocked:") for f in pol_blocked.flags)
    assert pol_blocked.should_auto_send is False

    # 4. Verify Streamable-HTTP MCP client (`tools/list` + `tools/call` with JSON & SSE)
    init_resp = MagicMock(
        status_code=200,
        headers={"content-type": "application/json", "mcp-session-id": "sess-1"},
        json=lambda: {
            "jsonrpc": "2.0",
            "id": "1",
            "result": {"protocolVersion": "2025-03-26"},
        },
    )
    notif_resp = MagicMock(status_code=202, headers={})
    list_resp = MagicMock(
        status_code=200,
        headers={"content-type": "text/event-stream"},
        text='event: message\ndata: {"jsonrpc":"2.0","id":"2","result":{"tools":[{"name":"check_stock","description":"Check SKU stock","inputSchema":{"type":"object","properties":{"sku":{"type":"string"}}}}]}}\n\n',
    )
    call_resp = MagicMock(
        status_code=200,
        headers={"content-type": "application/json"},
        json=lambda: {
            "jsonrpc": "2.0",
            "id": "3",
            "result": {
                "content": [{"type": "text", "text": '{"in_stock": true, "price": 48}'}]
            },
        },
    )
    with patch(
        "httpx.AsyncClient.post",
        new_callable=AsyncMock,
        side_effect=[init_resp, notif_resp, list_resp, init_resp, call_resp],
    ):
        tools = await mcp_discover_tools(
            server_url="https://n8n.swimbuddz.com/mcp/glowlab"
        )
        assert len(tools) == 1
        assert tools[0]["name"] == "check_stock"
        res = await mcp_call_tool(
            server_url="https://n8n.swimbuddz.com/mcp/glowlab",
            tool_name="check_stock",
            arguments={"sku": "SERUM-1"},
        )
        assert res["source"] == "mcp_live"
        assert res["in_stock"] is True
        assert res["price"] == 48

    # 5. Verify Layer 4 dynamic few-shot retrieval from owner-promoted EvalCase
    sa_db.add(
        EvalCase(
            tenant_id=brand2.id,
            title="Sensitive skin serum advice",
            category="general_inquiry",
            prospect_message="Is the hydrating serum good for sensitive skin?",
            reference_reply="Yes! It is fragrance-free and dermatologist-tested for sensitive skin.",
            expected_behaviors_json=["Keep warm and concise"],
        )
    )
    await sa_db.commit()

    examples = await retrieve_dynamic_few_shot_examples(
        sa_db,
        tenant_id=brand2.id,
        inbound_text="Can sensitive skin use your hydrating serum?",
        candidate_intents=["general_inquiry"],
        limit=3,
    )
    assert len(examples) == 1
    assert "fragrance-free" in examples[0]["approved_reply"]


@pytest.mark.asyncio
async def test_instagram_dm_auto_splits_over_1000_chars_and_surfaces_meta_error():
    from services.sales_agent_service.services.meta_client import (
        send_instagram_dm,
        split_instagram_messages,
    )

    long_reply = (
        "Here is a full breakdown of SwimBuddz programmes across Lagos.\n\n"
        + ("Beginner Freestyle runs 12 weeks with small 4-6 swimmer groups. " * 12)
        + "\n\n"
        + (
            "We also have partner pools in VI, Yaba, and Festac with showers and parking. "
            * 10
        )
    )
    assert len(long_reply) > 1000
    parts = split_instagram_messages(long_reply, max_len=950)
    assert len(parts) >= 2
    assert all(len(p) <= 950 for p in parts)

    ok_resps = [
        MagicMock(
            status_code=200,
            content=b'{"message_id":"m1"}',
            json=lambda: {"message_id": "m1"},
        ),
        MagicMock(
            status_code=200,
            content=b'{"message_id":"m2"}',
            json=lambda: {"message_id": "m2"},
        ),
    ]
    with patch(
        "httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=ok_resps
    ) as mock_post:
        res = await send_instagram_dm(
            recipient_id="4723792261100538",
            text=long_reply,
            access_token="tok",
            account_id="17841473496646479",
        )
        assert mock_post.await_count == len(parts)
        assert res["message_ids"] == ["m1", "m2"]

    err_resp = MagicMock(
        status_code=400,
        text='{"error":{"message":"(#100) Example Meta error"}}',
        json=lambda: {"error": {"message": "(#100) Example Meta error"}},
    )
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=err_resp):
        with pytest.raises(RuntimeError, match="Example Meta error"):
            await send_instagram_dm(
                recipient_id="4723792261100538",
                text="Short reply",
                access_token="tok",
                account_id="17841473496646479",
            )
