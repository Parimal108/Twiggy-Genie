from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.app.core.config import Settings, get_settings
from backend.app.core.errors import AppError
from backend.app.core.logging import get_logger

MAX_REQUEST_BODY_BYTES = 100 * 1024  # 100 KB for REST routes
MAX_MCP_BODY_BYTES = 1024 * 1024  # 1 MB ceiling for /mcp JSON-RPC payloads
MAX_VOICE_BODY_BYTES = 4 * 1024 * 1024  # 4 MB ceiling (< Vercel 4.5 MB cap) for STT uploads
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

logger = get_logger(__name__)


def _client_ip_key(request: Request) -> str:
    """Use proxy-provided real client IP in production (Vercel/reverse proxy), else socket IP."""
    if get_settings().env == "production":
        vercel_fwd = request.headers.get("x-vercel-forwarded-for")
        if vercel_fwd:
            first_ip = vercel_fwd.split(",", 1)[0].strip()
            if first_ip:
                return first_ip
        real_ip = request.headers.get("x-real-ip")
        if real_ip and real_ip.strip():
            return real_ip.strip()
    return get_remote_address(request)


limiter = Limiter(key_func=_client_ip_key, default_limits=["240/minute"])


def _sanitize_request_id(raw_value: str | None) -> str:
    if raw_value and _REQUEST_ID_RE.match(raw_value.strip()):
        return raw_value.strip()
    return uuid.uuid4().hex


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _sanitize_request_id(request.headers.get("x-request-id"))
        request.state.request_id = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)
        try:
            response = await call_next(request)
            response.headers["x-request-id"] = request_id
            return response
        finally:
            structlog.contextvars.clear_contextvars()


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, *, is_production: bool) -> None:
        super().__init__(app)
        self._is_production = is_production

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        # Keep strict API CSP except on local Swagger /docs pages.
        if not request.url.path.startswith(("/docs", "/redoc")):
            response.headers.setdefault(
                "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
            )
        if self._is_production:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


class BodySizeLimitMiddleware:
    """Raw ASGI body-size cap avoiding unbounded buffering on chunked uploads & SSE streams."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def _send_json_error(
        self, send: Send, status_code: int, code: str, message: str
    ) -> None:
        resp = JSONResponse(
            status_code=status_code,
            content={"error": {"code": code, "message": message}},
        )
        await resp(scope={"type": "http"}, receive=_empty_receive, send=send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in {"POST", "PUT", "PATCH"}:
            await self._app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if path.startswith("/mcp"):
            limit = MAX_MCP_BODY_BYTES
        elif path == "/api/v1/voice/transcribe":
            limit = MAX_VOICE_BODY_BYTES
        else:
            limit = MAX_REQUEST_BODY_BYTES
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        raw_cl = headers.get(b"content-length")

        if raw_cl is not None:
            try:
                content_length = int(raw_cl.decode("ascii"))
            except ValueError:
                await self._send_json_error(
                    send, 400, "INVALID_CONTENT_LENGTH", "Invalid Content-Length header."
                )
                return
            if content_length < 0:
                await self._send_json_error(
                    send, 400, "INVALID_CONTENT_LENGTH", "Invalid Content-Length header."
                )
                return
            if content_length > limit:
                await self._send_json_error(
                    send,
                    413,
                    "PAYLOAD_TOO_LARGE",
                    "Request body exceeds maximum allowed size.",
                )
                return
            await self._app(scope, receive, send)
            return

        # Chunked / missing Content-Length: count bytes incrementally before forwarding.
        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body = message.get("body", b"")
            total += len(body)
            if total > limit:
                await self._send_json_error(
                    send,
                    413,
                    "PAYLOAD_TOO_LARGE",
                    "Request body exceeds maximum allowed size.",
                )
                return
            chunks.append(body)
            if not message.get("more_body", False):
                break

        full_body = b"".join(chunks)
        sent = False

        async def _replay_receive() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": full_body, "more_body": False}
            return {"type": "http.disconnect"}

        await self._app(scope, _replay_receive, send)


async def _empty_receive() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}


def register_exception_handlers(app: FastAPI, settings: Settings) -> None:
    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_payload())

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        safe_errors = [
            {
                "field": ".".join(str(part) for part in err.get("loc", ())),
                "message": str(err.get("msg", "Invalid value")),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "Request validation failed.",
                    "details": {"fields": safe_errors},
                }
            },
        )

    @app.exception_handler(RateLimitExceeded)
    async def _handle_rate_limit(_request: Request, _exc: RateLimitExceeded) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            content={
                "error": {
                    "code": "RATE_LIMITED",
                    "message": "Too many requests. Please slow down and try again.",
                }
            },
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_exception",
            path=request.url.path,
            method=request.method,
            error_type=type(exc).__name__,
            exc_info=settings.env != "production",
        )
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected error occurred.",
                }
            },
        )
