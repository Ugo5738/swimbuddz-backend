"""Enums for the detachable Sales Agent Harness (`sales_agent_service`)."""

from __future__ import annotations

from enum import Enum


class AutonomyMode(str, Enum):
    """Per-tenant dispatch autonomy dial."""

    COPILOT = "copilot"  # 100% owner review & approval before sending (v1 default)
    SELECTIVE_AUTO = (
        "selective_auto"  # Auto-send allowlisted intents when policy passes
    )


class ChannelPlatform(str, Enum):
    """Supported messaging channels."""

    INSTAGRAM = "instagram"
    WHATSAPP = "whatsapp"
    SIMULATOR = "simulator"


class MessageDirection(str, Enum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class SenderType(str, Enum):
    PROSPECT = "prospect"
    AGENT = "agent"
    HUMAN_OWNER = "human_owner"
    SYSTEM = "system"


class ConversationStatus(str, Enum):
    OPEN = "open"
    WAITING_APPROVAL = "waiting_approval"
    HUMAN_TAKEOVER = "human_takeover"
    RESOLVED = "resolved"
    ARCHIVED = "archived"


class LeadStage(str, Enum):
    NEW = "new"
    QUALIFYING = "qualifying"
    RECOMMENDED = "recommended"
    OBJECTION_HANDLING = "objection_handling"
    LINK_SENT = "link_sent"
    CONVERTED = "converted"
    LOST = "lost"


class DraftStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    EDITED_AND_APPROVED = "edited_and_approved"
    AUTO_SENT = "auto_sent"
    REJECTED = "rejected"
    EXPIRED = "expired"
    SEND_FAILED = "send_failed"


class SkillStatus(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    ARCHIVED = "archived"


class OperatorRole(str, Enum):
    VIEWER = "viewer"
    REVIEWER = "reviewer"
    OWNER = "owner"


class EvalRunStatus(str, Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
