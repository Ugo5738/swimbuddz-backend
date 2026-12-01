"""Pydantic request/response schemas for the Admin Copilot Inbox & Management API."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class TenantOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    is_active: bool
    currency: str = "NGN"
    timezone: str = "Africa/Lagos"
    brand_summary: Optional[str] = None
    link_destinations_json: dict[str, str] = Field(default_factory=dict)
    policy_config_json: dict[str, Any] = Field(default_factory=dict)
    tool_adapter: str
    tool_base_url: str
    public_web_url: str
    autonomy_mode: str
    auto_send_intents_json: list[str]
    auto_send_min_confidence: float
    human_takeover_cooldown_minutes: int
    model_name: str
    debounce_seconds: int
    alert_emails_json: list[str]
    email_alerts_enabled: bool
    telegram_enabled: bool
    telegram_chat_id: Optional[str] = None
    n8n_webhook_url: Optional[str] = None
    # Effective integration readiness flags (computed from settings + tenant config)
    langfuse_configured: bool = False
    meta_configured: bool = False
    brevo_configured: bool = False
    telegram_token_configured: bool = False

    model_config = {"from_attributes": True}


class TenantCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str = Field(min_length=2, max_length=80)
    public_web_url: str = Field(default="https://example.com", max_length=500)
    brand_summary: Optional[str] = None
    currency: str = Field(default="NGN", max_length=16)
    timezone: str = Field(default="Africa/Lagos", max_length=64)
    tool_adapter: str = Field(
        default="mcp_only", pattern="^(mcp_only|knowledge_only|swimbuddz_http)$"
    )
    alert_emails_json: list[str] = Field(default_factory=list)
    link_destinations_json: dict[str, str] = Field(default_factory=dict)
    policy_config_json: dict[str, Any] = Field(default_factory=dict)


class TenantSettingsUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=160)
    currency: Optional[str] = Field(default=None, max_length=16)
    timezone: Optional[str] = Field(default=None, max_length=64)
    brand_summary: Optional[str] = None
    link_destinations_json: Optional[dict[str, str]] = None
    policy_config_json: Optional[dict[str, Any]] = None
    tool_adapter: Optional[str] = Field(
        default=None, pattern="^(mcp_only|knowledge_only|swimbuddz_http)$"
    )
    autonomy_mode: Optional[str] = Field(
        default=None, pattern="^(copilot|selective_auto)$"
    )
    auto_send_intents_json: Optional[list[str]] = None
    auto_send_min_confidence: Optional[float] = Field(default=None, ge=0.5, le=1.0)
    human_takeover_cooldown_minutes: Optional[int] = Field(default=None, ge=5, le=1440)
    model_name: Optional[str] = None
    debounce_seconds: Optional[int] = Field(default=None, ge=0, le=30)
    alert_emails_json: Optional[list[str]] = None
    email_alerts_enabled: Optional[bool] = None
    telegram_enabled: Optional[bool] = None
    telegram_chat_id: Optional[str] = None
    n8n_webhook_url: Optional[str] = None
    tool_base_url: Optional[str] = None
    public_web_url: Optional[str] = None


class ChannelAccountCreate(BaseModel):
    platform: str = Field(
        default="instagram", pattern="^(instagram|whatsapp|simulator)$"
    )
    external_account_id: str = Field(min_length=1, max_length=160)
    handle: Optional[str] = None
    display_name: Optional[str] = None
    access_token: Optional[str] = None
    api_host: str = "graph.facebook.com"
    is_active: bool = True


class ChannelAccountOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    platform: str
    external_account_id: str
    handle: Optional[str] = None
    display_name: Optional[str] = None
    has_access_token: bool = False
    api_host: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class ProspectOut(BaseModel):
    id: uuid.UUID
    platform: str
    external_user_id: str
    handle: Optional[str] = None
    display_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    stage: str
    facts_json: dict[str, Any]

    model_config = {"from_attributes": True}


class MessageOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    external_message_id: Optional[str] = None
    direction: str
    sender_type: str
    text: Optional[str] = None
    media_type: Optional[str] = None
    media_url: Optional[str] = None
    transcript_text: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class DraftOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    conversation_id: uuid.UUID
    proposed_text: str
    final_sent_text: Optional[str] = None
    intent: str
    confidence: float
    reasoning_summary: Optional[str] = None
    skills_used_json: list[dict[str, Any]]
    tools_called_json: list[dict[str, Any]]
    extracted_facts_json: dict[str, Any]
    policy_flags_json: list[str]
    approval_status: str
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    owner_edit_reason: Optional[str] = None
    outbound_message_id: Optional[str] = None
    send_error: Optional[str] = None
    langfuse_trace_id: Optional[str] = None
    alert_sent_at: Optional[datetime] = None
    created_at: datetime
    # Enriched conversation/prospect summary for Inbox queue cards
    prospect_external_user_id: Optional[str] = None
    prospect_handle: Optional[str] = None
    prospect_name: Optional[str] = None
    prospect_stage: Optional[str] = None
    prospect_facts: dict[str, Any] = Field(default_factory=dict)
    channel_platform: Optional[str] = None
    last_inbound_preview: Optional[str] = None
    window_expires_at: Optional[datetime] = None
    human_takeover_until: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ConversationDetailOut(BaseModel):
    id: uuid.UUID
    status: str
    external_thread_id: str
    last_inbound_at: Optional[datetime] = None
    window_expires_at: Optional[datetime] = None
    human_takeover_until: Optional[datetime] = None
    prospect: ProspectOut
    messages: list[MessageOut]
    drafts: list[DraftOut]


class ApproveDraftRequest(BaseModel):
    edited_text: Optional[str] = None
    owner_edit_reason: Optional[str] = None
    promote_to_eval: bool = False
    eval_title: Optional[str] = None


class RejectDraftRequest(BaseModel):
    reason: Optional[str] = None
    pause_ai_minutes: Optional[int] = Field(default=None, ge=0, le=1440)


class SkillVersionOut(BaseModel):
    id: uuid.UUID
    skill_id: uuid.UUID
    version: int
    status: str
    markdown_body: str
    change_summary: Optional[str] = None
    created_by: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class SkillOut(BaseModel):
    id: uuid.UUID
    slug: str
    title: str
    description: Optional[str] = None
    always_include: bool
    trigger_intents_json: list[str]
    active_version_id: Optional[uuid.UUID] = None
    active_version: Optional[SkillVersionOut] = None
    versions: list[SkillVersionOut] = Field(default_factory=list)


class SkillVersionCreate(BaseModel):
    markdown_body: str = Field(min_length=10)
    change_summary: Optional[str] = None
    activate_immediately: bool = False


class SimulateTurnRequest(BaseModel):
    prospect_handle: str = "@test_prospect"
    prospect_name: str = "Test Prospect"
    message_text: str = Field(min_length=1)
    media_type: Optional[str] = None
    external_thread_id: Optional[str] = None


class EvalCaseCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    category: str = "general"
    prospect_message: str = Field(min_length=1)
    context_facts_json: dict[str, Any] = Field(default_factory=dict)
    conversation_history_json: list[dict[str, str]] = Field(default_factory=list)
    expected_behaviors_json: list[str] = Field(default_factory=list)
    forbidden_behaviors_json: list[str] = Field(default_factory=list)
    reference_reply: Optional[str] = None


class EvalCaseOut(BaseModel):
    id: uuid.UUID
    title: str
    category: str
    prospect_message: str
    context_facts_json: dict[str, Any]
    expected_behaviors_json: list[str]
    forbidden_behaviors_json: list[str]
    reference_reply: Optional[str] = None
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class EvalRunOut(BaseModel):
    id: uuid.UUID
    status: str
    model_name: str
    skill_versions_json: list[dict[str, Any]]
    total_cases: int
    passed_cases: int
    pass_rate: float
    results_json: list[dict[str, Any]]
    created_by: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


# ── Knowledge Base (Layer 1) ─────────────────────────────────────────────────


class KnowledgeDocCreate(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    category: str = Field(default="general", max_length=64)
    content_markdown: str = Field(min_length=10)


class KnowledgeDocUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=2, max_length=200)
    category: Optional[str] = Field(default=None, max_length=64)
    content_markdown: Optional[str] = Field(default=None, min_length=10)
    is_active: Optional[bool] = None


class KnowledgeUrlImportRequest(BaseModel):
    url: str = Field(min_length=8, max_length=1000)
    title: Optional[str] = Field(default=None, max_length=200)
    category: str = Field(default="website", max_length=64)


class KnowledgeDocOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    title: str
    category: str
    source_type: str
    source_url: Optional[str] = None
    content_markdown: str
    chunk_count: int
    is_active: bool
    created_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    category: Optional[str] = None
    limit: int = Field(default=5, ge=1, le=10)


class KnowledgeSearchHitOut(BaseModel):
    doc_id: str
    title: str
    category: str
    heading: Optional[str] = None
    source_url: Optional[str] = None
    excerpt: str
    score: float


# ── Universal MCP Tool Servers (Layer 2) ─────────────────────────────────────


class McpServerCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    server_url: str = Field(min_length=8, max_length=1000)
    auth_header_name: str = Field(default="Authorization", max_length=80)
    auth_token: Optional[str] = None
    allowed_tools_json: list[str] = Field(default_factory=list)
    is_active: bool = True


class McpServerOut(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    server_url: str
    auth_header_name: str
    has_auth_token: bool = False
    allowed_tools_json: list[str] = Field(default_factory=list)
    cached_tools_json: list[dict[str, Any]] = Field(default_factory=list)
    last_synced_at: Optional[datetime] = None
    last_error: Optional[str] = None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ResolvedToolOut(BaseModel):
    name: str
    description: str
    source: str
    server_name: Optional[str] = None
    parameters: dict[str, Any] = Field(default_factory=dict)
