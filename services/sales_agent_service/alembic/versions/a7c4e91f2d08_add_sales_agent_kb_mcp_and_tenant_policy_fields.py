"""add_sales_agent_kb_mcp_and_tenant_policy_fields

Adds the v2 4-Layer Multi-Tenant Intelligence Stack tables & columns (`ADR-027`):
- `sa_tenants`: `currency`, `timezone`, `brand_summary`, `link_destinations_json`, `policy_config_json`
- `sa_knowledge_docs` & `sa_knowledge_chunks`: per-tenant Knowledge Base (Markdown + URL RAG)
- `sa_mcp_servers`: per-tenant pluggable Streamable-HTTP MCP tool servers

Revision ID: a7c4e91f2d08
Revises: 3896224f66ec
Create Date: 2026-12-01 19:05:00
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "a7c4e91f2d08"
down_revision = "3896224f66ec"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sa_tenants",
        sa.Column(
            "currency",
            sa.String(length=16),
            nullable=False,
            server_default="NGN",
        ),
    )
    op.add_column(
        "sa_tenants",
        sa.Column(
            "timezone",
            sa.String(length=64),
            nullable=False,
            server_default="Africa/Lagos",
        ),
    )
    op.add_column(
        "sa_tenants",
        sa.Column("brand_summary", sa.Text(), nullable=True),
    )
    op.add_column(
        "sa_tenants",
        sa.Column(
            "link_destinations_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "sa_tenants",
        sa.Column(
            "policy_config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )

    op.create_table(
        "sa_knowledge_docs",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column(
            "category", sa.String(length=64), nullable=False, server_default="general"
        ),
        sa.Column(
            "source_type",
            sa.String(length=32),
            nullable=False,
            server_default="markdown",
        ),
        sa.Column("source_url", sa.String(length=1000), nullable=True),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column("created_by", sa.String(length=160), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_sa_knowledge_docs_tenant_id", "sa_knowledge_docs", ["tenant_id"])
    op.create_index(
        "ix_sa_kb_doc_tenant_category",
        "sa_knowledge_docs",
        ["tenant_id", "category"],
    )

    op.create_table(
        "sa_knowledge_chunks",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "doc_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sa_knowledge_docs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("heading", sa.String(length=240), nullable=True),
        sa.Column("content_text", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "embedding_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_sa_knowledge_chunks_tenant_id", "sa_knowledge_chunks", ["tenant_id"]
    )
    op.create_index("ix_sa_knowledge_chunks_doc_id", "sa_knowledge_chunks", ["doc_id"])
    op.create_index(
        "ix_sa_kb_chunk_tenant_doc", "sa_knowledge_chunks", ["tenant_id", "doc_id"]
    )

    op.create_table(
        "sa_mcp_servers",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("sa_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("server_url", sa.String(length=1000), nullable=False),
        sa.Column(
            "auth_header_name",
            sa.String(length=80),
            nullable=False,
            server_default="Authorization",
        ),
        sa.Column("auth_token", sa.Text(), nullable=True),
        sa.Column(
            "allowed_tools_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "cached_tools_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "name", name="uq_sa_mcp_tenant_name"),
    )
    op.create_index("ix_sa_mcp_servers_tenant_id", "sa_mcp_servers", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("sa_mcp_servers")
    op.drop_table("sa_knowledge_chunks")
    op.drop_table("sa_knowledge_docs")
    op.drop_column("sa_tenants", "policy_config_json")
    op.drop_column("sa_tenants", "link_destinations_json")
    op.drop_column("sa_tenants", "brand_summary")
    op.drop_column("sa_tenants", "timezone")
    op.drop_column("sa_tenants", "currency")
