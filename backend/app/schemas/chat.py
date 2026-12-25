from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    conversation_id: uuid.UUID | None = None


class ConversationSummaryOut(BaseModel):
    id: uuid.UUID
    title: str
    turn_count: int
    has_pending_confirmation: bool
    pending_requires_high_value: bool
    created_at: datetime
    updated_at: datetime


class ChatMessageOut(BaseModel):
    id: uuid.UUID
    turn_number: int
    role: str
    content: str
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    token_usage: dict[str, Any] | None = None
    estimated_cost_usd: Decimal | None = None
    created_at: datetime


class ConversationDetailOut(BaseModel):
    conversation: ConversationSummaryOut
    messages: list[ChatMessageOut]
