"""initial_sales_agent_harness_schema

Hand-written migration — generated as an Alembic-assigned revision stub via
`alembic -c services/sales_agent_service/alembic.ini revision` because offline
initial schema authoring ran without a live remote dev DB connection. Creates
the isolated multi-tenant `sa_*` table namespace (`ADR-027`) with ZERO foreign
keys to any SwimBuddz service table.

Revision ID: 3896224f66ec
Revises:
Create Date: 2026-11-29 10:51:03
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "3896224f66ec"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sa_tenants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("tool_adapter", sa.String(length=64), nullable=False, server_default="swimbuddz_http"),
        sa.Column("tool_base_url", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("public_web_url", sa.String(length=500), nullable=False, server_default="https://swimbuddz.com"),
        sa.Column("tool_config_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("autonomy_mode", sa.String(length=32), nullable=False, server_default="copilot"),
        sa.Column("auto_send_intents_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("auto_send_min_confidence", sa.Float(), nullable=False, server_default="0.88"),
        sa.Column("human_takeover_cooldown_minutes", sa.Integer(), nullable=False, server_default="120"),
        sa.Column("model_name", sa.String(length=120), nullable=False, server_default="gpt-4o-mini"),
        sa.Column("debounce_seconds", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("alert_emails_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("email_alerts_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("telegram_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("telegram_chat_id", sa.String(length=120), nullable=True),
        sa.Column("n8n_webhook_url", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_sa_tenants_slug", "sa_tenants", ["slug"], unique=True)

    op.create_table(
        "sa_operators",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("external_auth_id", sa.String(length=160), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="owner"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("tenant_id", "external_auth_id", name="uq_sa_operator_tenant_auth"),
    )
    op.create_index("ix_sa_operators_tenant_id", "sa_operators", ["tenant_id"])
    op.create_index("ix_sa_operators_external_auth_id", "sa_operators", ["external_auth_id"])

    op.create_table(
        "sa_channel_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("external_account_id", sa.String(length=160), nullable=False),
        sa.Column("handle", sa.String(length=160), nullable=True),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("access_token", sa.Text(), nullable=True),
        sa.Column("api_host", sa.String(length=120), nullable=False, server_default="graph.facebook.com"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("platform", "external_account_id", name="uq_sa_channel_platform_ext"),
    )
    op.create_index("ix_sa_channel_accounts_tenant_id", "sa_channel_accounts", ["tenant_id"])
    op.create_index("ix_sa_channel_accounts_external_account_id", "sa_channel_accounts", ["external_account_id"])

    op.create_table(
        "sa_prospects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("external_user_id", sa.String(length=160), nullable=False),
        sa.Column("handle", sa.String(length=160), nullable=True),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("external_member_id", sa.String(length=120), nullable=True),
        sa.Column("stage", sa.String(length=40), nullable=False, server_default="new"),
        sa.Column("facts_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("tenant_id", "platform", "external_user_id", name="uq_sa_prospect_tenant_ext"),
    )
    op.create_index("ix_sa_prospects_tenant_id", "sa_prospects", ["tenant_id"])
    op.create_index("ix_sa_prospects_external_user_id", "sa_prospects", ["external_user_id"])

    op.create_table(
        "sa_conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel_account_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_channel_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("prospect_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_prospects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("external_thread_id", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="open"),
        sa.Column("last_inbound_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("human_takeover_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_message_preview", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("tenant_id", "channel_account_id", "external_thread_id", name="uq_sa_conv_tenant_channel_thread"),
    )
    op.create_index("ix_sa_conversations_tenant_id", "sa_conversations", ["tenant_id"])
    op.create_index("ix_sa_conversations_prospect_id", "sa_conversations", ["prospect_id"])
    op.create_index("ix_sa_conv_tenant_status", "sa_conversations", ["tenant_id", "status"])

    op.create_table(
        "sa_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("external_message_id", sa.String(length=200), nullable=True),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("sender_type", sa.String(length=32), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("media_type", sa.String(length=40), nullable=True),
        sa.Column("media_url", sa.Text(), nullable=True),
        sa.Column("transcript_text", sa.Text(), nullable=True),
        sa.Column("is_processed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("raw_payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("tenant_id", "external_message_id", name="uq_sa_msg_tenant_external_id"),
    )
    op.create_index("ix_sa_messages_tenant_id", "sa_messages", ["tenant_id"])
    op.create_index("ix_sa_messages_conversation_id", "sa_messages", ["conversation_id"])
    op.create_index("ix_sa_msg_conv_created", "sa_messages", ["conversation_id", "created_at"])

    op.create_table(
        "sa_skills",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("always_include", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("trigger_intents_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("active_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("tenant_id", "slug", name="uq_sa_skill_tenant_slug"),
    )
    op.create_index("ix_sa_skills_tenant_id", "sa_skills", ["tenant_id"])

    op.create_table(
        "sa_skill_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("skill_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_skills.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
        sa.Column("markdown_body", sa.Text(), nullable=False),
        sa.Column("change_summary", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("skill_id", "version", name="uq_sa_skill_ver_number"),
    )
    op.create_index("ix_sa_skill_versions_tenant_id", "sa_skill_versions", ["tenant_id"])
    op.create_index("ix_sa_skill_versions_skill_id", "sa_skill_versions", ["skill_id"])

    op.create_table(
        "sa_drafts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("trigger_message_ids_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("proposed_text", sa.Text(), nullable=False),
        sa.Column("final_sent_text", sa.Text(), nullable=True),
        sa.Column("intent", sa.String(length=64), nullable=False, server_default="general_inquiry"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("reasoning_summary", sa.Text(), nullable=True),
        sa.Column("skills_used_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("tools_called_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("extracted_facts_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("policy_flags_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("approval_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("reviewed_by", sa.String(length=160), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("owner_edit_reason", sa.Text(), nullable=True),
        sa.Column("outbound_message_id", sa.String(length=200), nullable=True),
        sa.Column("send_error", sa.Text(), nullable=True),
        sa.Column("langfuse_trace_id", sa.String(length=120), nullable=True),
        sa.Column("alert_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_sa_drafts_tenant_id", "sa_drafts", ["tenant_id"])
    op.create_index("ix_sa_drafts_conversation_id", "sa_drafts", ["conversation_id"])
    op.create_index("ix_sa_draft_tenant_status", "sa_drafts", ["tenant_id", "approval_status", "created_at"])

    op.create_table(
        "sa_traces",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("draft_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_drafts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("langfuse_trace_id", sa.String(length=120), nullable=True),
        sa.Column("skill_versions_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("trace_payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_sa_traces_tenant_id", "sa_traces", ["tenant_id"])
    op.create_index("ix_sa_traces_draft_id", "sa_traces", ["draft_id"])

    op.create_table(
        "sa_eval_cases",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_draft_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_drafts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False, server_default="general"),
        sa.Column("prospect_message", sa.Text(), nullable=False),
        sa.Column("context_facts_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("conversation_history_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("expected_behaviors_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("forbidden_behaviors_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("reference_reply", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_sa_eval_cases_tenant_id", "sa_eval_cases", ["tenant_id"])

    op.create_table(
        "sa_eval_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="running"),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("skill_versions_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("total_cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("passed_cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pass_rate", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("results_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_by", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_sa_eval_runs_tenant_id", "sa_eval_runs", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("sa_eval_runs")
    op.drop_table("sa_eval_cases")
    op.drop_table("sa_traces")
    op.drop_table("sa_drafts")
    op.drop_table("sa_skill_versions")
    op.drop_table("sa_skills")
    op.drop_table("sa_messages")
    op.drop_table("sa_conversations")
    op.drop_table("sa_prospects")
    op.drop_table("sa_channel_accounts")
    op.drop_table("sa_operators")
    op.drop_table("sa_tenants")
