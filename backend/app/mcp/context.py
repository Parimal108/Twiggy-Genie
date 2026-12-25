from __future__ import annotations

from contextvars import ContextVar

from backend.app.core.errors import UnauthorizedError
from backend.app.schemas.auth import AuthenticatedUser

current_mcp_user: ContextVar[AuthenticatedUser | None] = ContextVar(
    "current_mcp_user", default=None
)
current_mcp_request_id: ContextVar[str] = ContextVar(
    "current_mcp_request_id", default="mcp-internal"
)


def get_mcp_user() -> AuthenticatedUser:
    user = current_mcp_user.get()
    if user is None:
        raise UnauthorizedError("MCP request is not authenticated.")
    return user


def get_mcp_request_id() -> str:
    return current_mcp_request_id.get()
