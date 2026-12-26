from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.deps import get_current_user, get_request_id
from backend.app.core.middleware import limiter
from backend.app.db.session import get_db_session
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.schemas.mcp_portal import (
    CreateMcpTokenRequest,
    McpInfoOut,
    McpTokenCreatedOut,
    McpTokenSummaryOut,
    McpToolInfoOut,
)
from backend.app.services.mcp_tokens import (
    MAX_ACTIVE_MCP_TOKENS,
    create_mcp_token,
    list_mcp_tokens,
    revoke_mcp_token,
)

router = APIRouter(prefix="/api/v1/mcp", tags=["mcp-portal"])


_REQUIRED_MCP_TOOLS = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
)
_MUTATING_MCP_TOOLS = frozenset(
    {
        "add_to_cart",
        "preview_order",
        "place_order",
        "cancel_order",
        "update_cart_item",
        "remove_from_cart",
        "clear_cart",
    }
)


@router.get("/info", response_model=McpInfoOut)
async def get_mcp_info(
    request: Request,
    _auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> McpInfoOut:
    """Return live MCP transport metadata and tools introspected directly from FastMCP."""
    tools: list[McpToolInfoOut] | None = getattr(request.app.state, "mcp_tools", None)
    if not tools:
        mcp = getattr(request.app.state, "mcp", None)
        if mcp is not None:
            live_tools = await mcp.list_tools()
            tools = [
                McpToolInfoOut(
                    name=t.name,
                    description=t.description or "",
                    required_by_spec=(t.name in _REQUIRED_MCP_TOOLS),
                    mutates_state=(t.name in _MUTATING_MCP_TOOLS),
                )
                for t in live_tools
            ]
            request.app.state.mcp_tools = tools
        else:
            tools = []
    return McpInfoOut(max_active_tokens=MAX_ACTIVE_MCP_TOKENS, tools=tools)


@router.get("/tokens", response_model=list[McpTokenSummaryOut])
async def get_my_mcp_tokens(
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[McpTokenSummaryOut]:
    return await list_mcp_tokens(session, auth_user.user_id)


@router.post("/tokens", response_model=McpTokenCreatedOut, status_code=201)
@limiter.limit("10/minute")
async def issue_my_mcp_token(
    request: Request,
    payload: CreateMcpTokenRequest,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> McpTokenCreatedOut:
    settings = getattr(request.app.state, "settings", None) or get_settings()
    return await create_mcp_token(
        session,
        auth_user,
        payload,
        settings=settings,
        request_id=get_request_id(request),
    )


@router.delete("/tokens/{token_id}", status_code=204)
async def delete_my_mcp_token(
    request: Request,
    token_id: uuid.UUID,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    await revoke_mcp_token(session, auth_user, token_id, request_id=get_request_id(request))
    return Response(status_code=204)
