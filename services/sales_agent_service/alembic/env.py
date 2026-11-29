"""Alembic configuration entrypoint for the detachable Sales Agent Harness Service."""

# ruff: noqa: F401

import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.append(str(PROJECT_ROOT))

from libs.common.config import get_settings
from services.sales_agent_service.models import (  # noqa: F401
    ChannelAccount,
    Conversation,
    DraftReply,
    EvalCase,
    EvalRun,
    Message,
    Prospect,
    SalesAgentBase,
    SalesOperator,
    SalesTenant,
    Skill,
    SkillVersion,
    TurnTrace,
)

settings = get_settings()
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = SalesAgentBase.metadata

# Strictly isolated `sa_*` table namespace with ZERO cross-service foreign keys
# (`ADR-027`). Extracting into a standalone Postgres DB later is one `pg_dump`.
SERVICE_TABLES: set[str] = {
    "sa_tenants",
    "sa_operators",
    "sa_channel_accounts",
    "sa_prospects",
    "sa_conversations",
    "sa_messages",
    "sa_skills",
    "sa_skill_versions",
    "sa_drafts",
    "sa_traces",
    "sa_eval_cases",
    "sa_eval_runs",
}

raw_url = (
    getattr(settings, "SALES_AGENT_DATABASE_URL", "") or settings.DATABASE_URL
).strip()
url = raw_url.replace("%", "%%")
config.set_main_option("sqlalchemy.url", url)


def include_object(obj, name, type_, reflected, compare_to):
    if type_ == "table":
        return name in SERVICE_TABLES
    if type_ in ("index", "column", "foreign_key_constraint"):
        return obj.table.name in SERVICE_TABLES
    return True


def run_migrations_offline() -> None:
    url_opt = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url_opt,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table="alembic_version_sales_agent",
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table="alembic_version_sales_agent",
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args={"prepare_threshold": None},
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
