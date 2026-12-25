from __future__ import annotations

import uuid

import structlog
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.core.errors import UnauthorizedError
from backend.app.db.session import get_session_factory
from backend.app.mcp.context import current_mcp_request_id, current_mcp_user
from backend.app.services.auth import authenticate_bearer_token

_MCP_PATHS = frozenset({"/mcp", "/mcp/"})


async def _empty_receive() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}


def _extract_bearer(headers: dict[bytes, bytes]) -> str | None:
    raw_auth = headers.get(b"authorization")
    if not raw_auth:
        return None
    try:
        text = raw_auth.decode("ascii").strip()
    except UnicodeDecodeError:
        return None
    parts = text.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    return parts[1].strip()


class McpAuthMiddleware:
    """Authenticate /mcp requests via Bearer token and rewrite path to '/' with zero 307s."""

    def __init__(self, app: ASGIApp, mcp_app: ASGIApp) -> None:
        self._app = app
        self._mcp_app = mcp_app

    async def _send_unauthorized(self, send: Send, message: str) -> None:
        resp = JSONResponse(
            status_code=401,
            headers={"WWW-Authenticate": 'Bearer realm="twiggy-mcp"'},
            content={
                "jsonrpc": "2.0",
                "error": {"code": -32001, "message": message},
                "id": None,
            },
        )
        await resp(scope={"type": "http"}, receive=_empty_receive, send=send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") not in _MCP_PATHS:
            await self._app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        raw_token = _extract_bearer(headers)
        if not raw_token:
            await self._send_unauthorized(
                send, "Missing or malformed Authorization Bearer token."
            )
            return

        # Open a short-lived DB session strictly for auth, closing it before running mcp_app.
        factory = get_session_factory()
        try:
            async with factory() as session:
                auth_user = await authenticate_bearer_token(session, raw_token)
        except UnauthorizedError as exc:
            await self._send_unauthorized(send, exc.message)
            return

        ctx_rid = structlog.contextvars.get_contextvars().get("request_id")
        if isinstance(ctx_rid, str) and ctx_rid:
            request_id = ctx_rid
        else:
            raw_rid = headers.get(b"x-request-id")
            request_id = raw_rid.decode("ascii", errors="ignore").strip() if raw_rid else ""
            if not request_id:
                request_id = uuid.uuid4().hex

        # Rewrite /mcp and /mcp/ directly to / so FastMCP never emits a 307 redirect.
        rewritten_scope: Scope = {
            **scope,
            "path": "/",
            "raw_path": b"/",
            "root_path": "",
        }
        tok_user = current_mcp_user.set(auth_user)
        tok_rid = current_mcp_request_id.set(request_id)
        try:
            await self._mcp_app(rewritten_scope, receive, send)
        finally:
            current_mcp_user.reset(tok_user)
            current_mcp_request_id.reset(tok_rid)
