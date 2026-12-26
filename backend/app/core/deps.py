from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.errors import ForbiddenError, UnauthorizedError
from backend.app.db.session import get_db_session
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.services.auth import authenticate_bearer_token

SESSION_COOKIE_NAME = "twiggy_session"
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    return str(rid) if rid else "internal"


def extract_token(request: Request) -> tuple[str | None, str | None]:
    """Read token strictly from Authorization Bearer header or HttpOnly cookie (never query)."""
    auth_header = request.headers.get("authorization")
    if auth_header is not None:
        parts = auth_header.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise UnauthorizedError("Malformed Authorization header. Expected 'Bearer <token>'.")
        return parts[1].strip(), "bearer"

    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token and cookie_token.strip():
        return cookie_token.strip(), "cookie"

    return None, None


def _origin_from_url(raw_url: str) -> str | None:
    parsed = urlsplit(raw_url.strip())
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def verify_csrf_if_cookie(request: Request, token_source: str | None) -> None:
    """Enforce Origin allowlist and JSON content-type for mutating cookie-authenticated calls."""
    if token_source != "cookie" or request.method not in _MUTATING_METHODS:  # noqa: S105
        return

    settings = get_settings()
    allowed = {origin.lower() for origin in settings.allowed_origins_list}
    # Same-origin single-domain deployments (e.g., Vercel) always trust their own exact origin.
    self_origin = _origin_from_url(f"{request.url.scheme}://{request.url.netloc}")
    if self_origin:
        allowed.add(self_origin)

    raw_origin = request.headers.get("origin")
    candidate = _origin_from_url(raw_origin) if raw_origin else None
    if candidate is None:
        raw_referer = request.headers.get("referer")
        candidate = _origin_from_url(raw_referer) if raw_referer else None

    if candidate is None or candidate not in allowed:
        raise ForbiddenError(
            "CSRF_ORIGIN_REJECTED",
            "Request origin is missing or not allowed for cookie-authenticated mutation.",
        )

    has_body = False
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            has_body = int(content_length) > 0
        except ValueError:
            has_body = True
    elif request.headers.get("transfer-encoding"):
        has_body = True

    if has_body:
        content_type = request.headers.get("content-type", "").lower()
        allow_multipart = request.url.path == "/api/v1/voice/transcribe"
        valid_json = content_type.startswith("application/json")
        valid_multipart = allow_multipart and content_type.startswith("multipart/form-data")
        if not (valid_json or valid_multipart):
            raise ForbiddenError(
                "CSRF_CONTENT_TYPE_REJECTED",
                "JSON Content-Type is required for cookie-authenticated mutations.",
            )


async def get_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthenticatedUser:
    raw_token, source = extract_token(request)
    if raw_token is None:
        raise UnauthorizedError("Authentication required.")
    verify_csrf_if_cookie(request, source)
    return await authenticate_bearer_token(session, raw_token)


async def get_optional_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthenticatedUser | None:
    raw_token, _source = extract_token(request)
    if raw_token is None:
        return None
    return await authenticate_bearer_token(session, raw_token)
