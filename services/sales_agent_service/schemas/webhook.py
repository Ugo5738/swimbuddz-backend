"""Pydantic schemas for Meta webhooks and canonical normalized inbound events."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class NormalizedInboundEvent(BaseModel):
    """Channel-agnostic representation of one inbound social/messaging event."""

    platform: str = "instagram"
    external_account_id: str
    external_user_id: str
    external_thread_id: str
    external_message_id: str
    sender_handle: Optional[str] = None
    sender_name: Optional[str] = None
    text: Optional[str] = None
    media_type: Optional[str] = None
    media_url: Optional[str] = None
    is_echo: bool = False
    timestamp: Optional[datetime] = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)
