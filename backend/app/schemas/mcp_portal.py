from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreateMcpTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(default="MCP Client", min_length=1, max_length=60)
    expires_in_days: int = Field(default=30, ge=1, le=90)

    @field_validator("label", mode="before")
    @classmethod
    def _clean_label(cls, value: object) -> str:
        raw = str(value).strip() if value is not None else ""
        return raw or "MCP Client"


class McpTokenSummaryOut(BaseModel):
    id: uuid.UUID
    label: str | None = None
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None = None
    is_active: bool = True


class McpTokenCreatedOut(BaseModel):
    token: str
    metadata: McpTokenSummaryOut


class McpToolInfoOut(BaseModel):
    name: str
    description: str
    required_by_spec: bool
    mutates_state: bool


class McpInfoOut(BaseModel):
    mcp_path: str = "/mcp"
    protocol_version: str = "2025-11-25"
    transport: str = "streamable-http"
    max_active_tokens: int = 25
    tools: list[McpToolInfoOut]
