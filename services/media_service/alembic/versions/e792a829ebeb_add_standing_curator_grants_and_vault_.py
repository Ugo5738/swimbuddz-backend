"""add_standing_curator_grants_and_vault_clips

Hand-written migration — generated via `./scripts/db/migrate.sh --manual`
because the local dev Supabase pooler is unreachable from this environment.
Matches `MediaVaultStandingGrant` and `MediaVaultClip` in
`services/media_service/models/vault.py`.

Revision ID: e792a829ebeb
Revises: a16f4b92c817
Create Date: 2026-12-01 13:24:12.715748
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = "e792a829ebeb"
down_revision = "a16f4b92c817"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "media_vault_standing_grants",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("member_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "role", sa.String(length=24), nullable=False, server_default="curator"
        ),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "can_download_originals",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "member_id", "role", name="uq_media_vault_standing_grant_role"
        ),
    )
    op.create_index(
        "ix_media_vault_standing_grants_member_id",
        "media_vault_standing_grants",
        ["member_id"],
        unique=False,
    )
    op.create_index(
        "ix_media_vault_standing_grants_expires_at",
        "media_vault_standing_grants",
        ["expires_at"],
        unique=False,
    )

    op.add_column(
        "media_vault_clips",
        sa.Column(
            "requested_by_role",
            sa.String(length=24),
            nullable=False,
            server_default="member",
        ),
    )
    op.add_column(
        "media_vault_clips",
        sa.Column(
            "save_to_vault",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "media_vault_clips",
        sa.Column(
            "saved_media_item_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
    )
    op.add_column(
        "media_vault_clips",
        sa.Column("clip_title", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "media_vault_clips",
        sa.Column(
            "clip_labels",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.create_index(
        "ix_media_vault_clips_saved_media_item_id",
        "media_vault_clips",
        ["saved_media_item_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_media_vault_clips_saved_media_item_id",
        "media_vault_clips",
        "media_items",
        ["saved_media_item_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_media_vault_clips_saved_media_item_id",
        "media_vault_clips",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_media_vault_clips_saved_media_item_id", table_name="media_vault_clips"
    )
    op.drop_column("media_vault_clips", "clip_labels")
    op.drop_column("media_vault_clips", "clip_title")
    op.drop_column("media_vault_clips", "saved_media_item_id")
    op.drop_column("media_vault_clips", "save_to_vault")
    op.drop_column("media_vault_clips", "requested_by_role")

    op.drop_index(
        "ix_media_vault_standing_grants_expires_at",
        table_name="media_vault_standing_grants",
    )
    op.drop_index(
        "ix_media_vault_standing_grants_member_id",
        table_name="media_vault_standing_grants",
    )
    op.drop_table("media_vault_standing_grants")
