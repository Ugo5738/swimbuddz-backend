"""SQLAlchemy models for the detachable Sales Agent Harness (`sa_*` tables).

All tables are strictly prefixed with `sa_` and scoped by `tenant_id` with
ZERO foreign keys to any SwimBuddz service table so the entire service and DB
can be extracted cleanly into a standalone multi-tenant deployment.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from libs.common.datetime_utils import utc_now
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class SalesAgentBase(DeclarativeBase):
    """Isolated SQLAlchemy declarative base for `sales_agent_service`.

    Keeps the detachable service's mapper registry completely separate from
    SwimBuddz's shared `libs.db.base.Base` so class names (e.g., `Skill`) never
    collide with other services and standalone DB extraction has zero coupling.
    """


JSONType = JSONB().with_variant(JSON(), "sqlite")


class SalesTenant(SalesAgentBase):
    """A business onboarded onto the Sales Agent Harness (SwimBuddz = Tenant #1)."""

    __tablename__ = "sa_tenants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(
        String(80), unique=True, nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Tenant identity & brand-agnostic configuration (v2 4-layer stack)
    currency: Mapped[str] = mapped_column(String(16), nullable=False, default="NGN")
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Africa/Lagos"
    )
    brand_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    link_destinations_json: Mapped[dict[str, str]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    policy_config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )

    # Tenant tool provider config (strictly HTTP/MCP — never direct DB coupling)
    tool_adapter: Mapped[str] = mapped_column(
        String(64), nullable=False, default="swimbuddz_http"
    )
    tool_base_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    public_web_url: Mapped[str] = mapped_column(
        String(500), nullable=False, default="https://swimbuddz.com"
    )
    tool_config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )

    # Autonomy dial
    autonomy_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="copilot"
    )
    auto_send_intents_json: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    auto_send_min_confidence: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.88
    )
    human_takeover_cooldown_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=120
    )

    # Model & debounce settings
    model_name: Mapped[str] = mapped_column(
        String(120), nullable=False, default="gpt-4o-mini"
    )
    debounce_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=5)

    # Operator alerts (Email active in v1, Telegram wired & dormant in v1)
    alert_emails_json: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    email_alerts_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    telegram_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    telegram_chat_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    # Outer integration (self-hosted n8n Community Edition webhook)
    n8n_webhook_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class SalesOperator(SalesAgentBase):
    """Thin operator identity mapped from external auth (Supabase JWT today)."""

    __tablename__ = "sa_operators"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "external_auth_id", name="uq_sa_operator_tenant_auth"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    external_auth_id: Mapped[str] = mapped_column(
        String(160), nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="owner")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ChannelAccount(SalesAgentBase):
    """Connected social/messaging channel account (Instagram, WhatsApp, Simulator)."""

    __tablename__ = "sa_channel_accounts"
    __table_args__ = (
        UniqueConstraint(
            "platform", "external_account_id", name="uq_sa_channel_platform_ext"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    external_account_id: Mapped[str] = mapped_column(
        String(160), nullable=False, index=True
    )
    handle: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    # Optional per-channel token override (falls back to env token for Tenant #1)
    access_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    api_host: Mapped[str] = mapped_column(
        String(120), nullable=False, default="graph.facebook.com"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class Prospect(SalesAgentBase):
    """Structured memory for an external sales prospect (opaque external IDs only)."""

    __tablename__ = "sa_prospects"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "platform",
            "external_user_id",
            name="uq_sa_prospect_tenant_ext",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    external_user_id: Mapped[str] = mapped_column(
        String(160), nullable=False, index=True
    )
    handle: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    external_member_id: Mapped[Optional[str]] = mapped_column(
        String(120), nullable=True
    )
    stage: Mapped[str] = mapped_column(String(40), nullable=False, default="new")
    facts_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class Conversation(SalesAgentBase):
    """A messaging thread with a prospect on a specific channel account."""

    __tablename__ = "sa_conversations"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "channel_account_id",
            "external_thread_id",
            name="uq_sa_conv_tenant_channel_thread",
        ),
        Index("ix_sa_conv_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    channel_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_channel_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    prospect_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_prospects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    external_thread_id: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    last_inbound_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    window_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    human_takeover_until: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_message_preview: Mapped[Optional[str]] = mapped_column(
        String(300), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    prospect: Mapped[Prospect] = relationship("Prospect", lazy="joined")
    channel_account: Mapped[ChannelAccount] = relationship(
        "ChannelAccount", lazy="joined"
    )


class Message(SalesAgentBase):
    """Immutable log of every inbound/outbound message (idempotent on external_message_id)."""

    __tablename__ = "sa_messages"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "external_message_id", name="uq_sa_msg_tenant_external_id"
        ),
        Index("ix_sa_msg_conv_created", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    external_message_id: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True
    )
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    sender_type: Mapped[str] = mapped_column(String(32), nullable=False)
    text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    media_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    media_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    transcript_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    raw_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class Skill(SalesAgentBase):
    """Logical modular skill container (e.g., `pricing_objection`, `academy_sales`)."""

    __tablename__ = "sa_skills"
    __table_args__ = (
        UniqueConstraint("tenant_id", "slug", name="uq_sa_skill_tenant_slug"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    slug: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    always_include: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    trigger_intents_json: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    active_version_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class SkillVersion(SalesAgentBase):
    """Immutable versioned `SKILL.md` snapshot — production only promotes tested versions."""

    __tablename__ = "sa_skill_versions"
    __table_args__ = (
        UniqueConstraint("skill_id", "version", name="uq_sa_skill_ver_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_skills.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    markdown_body: Mapped[str] = mapped_column(Text, nullable=False)
    change_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class DraftReply(SalesAgentBase):
    """Candidate agent response queued for Draft-and-Approve Copilot or auto-dispatched."""

    __tablename__ = "sa_drafts"
    __table_args__ = (
        Index(
            "ix_sa_draft_tenant_status", "tenant_id", "approval_status", "created_at"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    trigger_message_ids_json: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    proposed_text: Mapped[str] = mapped_column(Text, nullable=False)
    final_sent_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    intent: Mapped[str] = mapped_column(
        String(64), nullable=False, default="general_inquiry"
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    reasoning_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    skills_used_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    tools_called_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    extracted_facts_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    policy_flags_json: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    approval_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending"
    )
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    owner_edit_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    outbound_message_id: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True
    )
    send_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    langfuse_trace_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    alert_sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class TurnTrace(SalesAgentBase):
    """Local Postgres telemetry mirror of every agent turn (linked to Langfuse)."""

    __tablename__ = "sa_traces"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    draft_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_drafts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    langfuse_trace_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    skill_versions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    trace_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class EvalCase(SalesAgentBase):
    """Golden sales-conversation test case (from historical IG DMs or owner edits)."""

    __tablename__ = "sa_eval_cases"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_draft_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_drafts.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="general")
    prospect_message: Mapped[str] = mapped_column(Text, nullable=False)
    context_facts_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType, nullable=False, default=dict
    )
    conversation_history_json: Mapped[list[dict[str, str]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    expected_behaviors_json: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    forbidden_behaviors_json: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    reference_reply: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class EvalRun(SalesAgentBase):
    """Versioned offline evaluation run against a tenant's EvalCase corpus."""

    __tablename__ = "sa_eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="running")
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    skill_versions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    total_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pass_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    results_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    created_by: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class KnowledgeDoc(SalesAgentBase):
    """Per-tenant Knowledge Base source document (Markdown FAQ, policy, or web URL)."""

    __tablename__ = "sa_knowledge_docs"
    __table_args__ = (Index("ix_sa_kb_doc_tenant_category", "tenant_id", "category"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="general")
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="markdown"
    )
    source_url: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    content_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class KnowledgeChunk(SalesAgentBase):
    """Indexed searchable chunk belonging to a tenant KnowledgeDoc."""

    __tablename__ = "sa_knowledge_chunks"
    __table_args__ = (Index("ix_sa_kb_chunk_tenant_doc", "tenant_id", "doc_id"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    doc_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_knowledge_docs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    heading: Mapped[Optional[str]] = mapped_column(String(240), nullable=True)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Portable optional dense embedding vector (works on Postgres JSONB & SQLite JSON)
    embedding_json: Mapped[Optional[list[float]]] = mapped_column(
        JSONType, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class McpToolServer(SalesAgentBase):
    """External Streamable-HTTP MCP server connected to a tenant's tool registry."""

    __tablename__ = "sa_mcp_servers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_sa_mcp_tenant_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sa_tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    server_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    auth_header_name: Mapped[str] = mapped_column(
        String(80), nullable=False, default="Authorization"
    )
    auth_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Empty list means allow all discovered tools; non-empty acts as explicit allowlist
    allowed_tools_json: Mapped[list[str]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    cached_tools_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, nullable=False, default=list
    )
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
