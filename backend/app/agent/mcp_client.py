from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from backend.app.agent.llm import ToolSpec


@dataclass(frozen=True, slots=True)
class McpCallOutcome:
    is_error: bool
    payload: dict[str, Any]
    error_code: str | None = None
    error_message: str | None = None


def _extract_payload(result: Any) -> dict[str, Any]:
    if result.structuredContent is not None:
        return dict(result.structuredContent)
    if result.content:
        raw_text = getattr(result.content[0], "text", "")
        if isinstance(raw_text, str) and raw_text.strip():
            try:
                parsed = json.loads(raw_text)
                if isinstance(parsed, dict):
                    return parsed
                return {"result": parsed}
            except json.JSONDecodeError:
                return {"message": raw_text}
    return {}


def build_tool_specs(tools: Sequence[Any]) -> list[ToolSpec]:
    """Convert MCP Tool objects into provider-agnostic ToolSpec schemas."""
    return [
        ToolSpec(
            name=tool.name,
            description=tool.description or "",
            input_schema=dict(tool.inputSchema or {"type": "object", "properties": {}}),
        )
        for tool in tools
    ]


class McpToolClient:
    """Thin client calling the remote /mcp endpoint strictly over Streamable HTTP."""

    def __init__(self, session: ClientSession) -> None:
        self._session = session

    async def list_tool_specs(self) -> list[ToolSpec]:
        listed = await self._session.list_tools()
        return build_tool_specs(listed.tools)

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> McpCallOutcome:
        result = await self._session.call_tool(name, arguments)
        payload = _extract_payload(result)
        if result.isError:
            err = payload.get("error")
            if isinstance(err, dict):
                return McpCallOutcome(
                    is_error=True,
                    payload=payload,
                    error_code=str(err.get("code", "TOOL_ERROR")),
                    error_message=str(err.get("message", "Tool execution failed.")),
                )
            return McpCallOutcome(
                is_error=True,
                payload=payload,
                error_code="TOOL_ERROR",
                error_message=str(payload.get("message", "Tool execution failed.")),
            )
        return McpCallOutcome(is_error=False, payload=payload)


@asynccontextmanager
async def open_mcp_client(
    mcp_url: str,
    bearer_token: str,
    *,
    timeout_seconds: float = 30.0,
) -> AsyncGenerator[McpToolClient, None]:
    """Connect to configured MCP_INTERNAL_URL with the caller's bearer token."""
    headers = {"Authorization": f"Bearer {bearer_token}"}
    async with (
        httpx.AsyncClient(headers=headers, timeout=timeout_seconds) as http_client,
        streamable_http_client(mcp_url, http_client=http_client) as (
            read_stream,
            write_stream,
            _,
        ),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        yield McpToolClient(session)
