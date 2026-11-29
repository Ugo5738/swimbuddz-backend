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
)
from services.sales_agent_service.services.meta_client import (
    parse_meta_webhook_payload,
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
        proposed_text="For Victoria Island it is ₦165,000 and I can give you a 20% off discount!",
        inbound_text="How much in VI?",
        inbound_media_type=None,
        intent="academy_sales",
        confidence=0.95,
        prospect_facts={"location": "victoria_island"},
        tools_called=[
            {
                "name": "get_live_academy_cohorts",
                "result": {"allowed_prices_ngn": [240000]},
            }
        ],
        autonomy_mode="selective_auto",
        auto_send_intents=["academy_sales"],
        auto_send_min_confidence=0.80,
    )
    assert "wrong_location_price_mainland_quoted_for_vi" in res.flags
    assert "forbidden_ad_hoc_discount" in res.flags
    assert any(f.startswith("unverified_price_quoted") for f in res.flags)
    assert res.should_auto_send is False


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
                "result": {"allowed_prices_ngn": [240000]},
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
                "result": {"allowed_prices_ngn": [240000]},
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
                "result": {"allowed_prices_ngn": [240000]},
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
    tenant.tool_base_url = ""  # Use canonical fallback offline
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
            edited_text=draft.proposed_text + " Looking forward to welcoming you!",
            owner_edit_reason="Add warmer closing line",
            promote_to_eval=True,
            eval_title="VI beginner inquiry warm close",
        )
        assert approved.approval_status == "edited_and_approved"
        assert approved.outbound_message_id is not None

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
    fake_trace = MagicMock()
    fake_client = MagicMock()
    fake_client.trace.return_value = fake_trace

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
        assert tid is not None and tid.startswith("sa-")
        fake_client.trace.assert_called_once()
        fake_trace.span.assert_called_once()
        fake_trace.generation.assert_called_once()

        record_owner_feedback_score(
            trace_id=tid,
            approval_status="edited_and_approved",
            owner_edit_reason="Shortened closing",
        )
        fake_client.score.assert_called_once_with(
            trace_id=tid,
            name="owner_approval_quality",
            value=0.6,
            comment="Shortened closing",
        )

    s_base = MagicMock(
        LANGFUSE_BASE_URL="https://us.cloud.langfuse.com", LANGFUSE_HOST=""
    )
    with patch(
        "services.sales_agent_service.services.observability.get_settings",
        return_value=s_base,
    ):
        assert resolve_langfuse_host() == "https://us.cloud.langfuse.com"
