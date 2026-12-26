from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import Settings
from backend.app.core.errors import ConflictError, NotFoundError
from backend.app.db.models import AuthToken, User
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.schemas.mcp_portal import (
    CreateMcpTokenRequest,
    McpTokenCreatedOut,
    McpTokenSummaryOut,
)
from backend.app.services.audit import record_audit
from backend.app.services.auth import issue_token

MAX_ACTIVE_MCP_TOKENS = 25
_MCP_TOKEN_TYPE = "mcp"  # noqa: S105


def _to_summary(row: AuthToken, *, now: datetime) -> McpTokenSummaryOut:
    return McpTokenSummaryOut(
        id=row.id,
        label=row.label,
        created_at=row.created_at,
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
        is_active=(row.revoked_at is None and row.expires_at > now),
    )


async def list_mcp_tokens(
    session: AsyncSession,
    user_id: uuid.UUID,
) -> list[McpTokenSummaryOut]:
    now = datetime.now(tz=UTC)
    rows = list(
        (
            await session.execute(
                select(AuthToken)
                .where(
                    AuthToken.user_id == user_id,
                    AuthToken.token_type == _MCP_TOKEN_TYPE,
                    AuthToken.revoked_at.is_(None),
                    AuthToken.expires_at > now,
                )
                .order_by(AuthToken.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_to_summary(row, now=now) for row in rows]


async def create_mcp_token(
    session: AsyncSession,
    auth_user: AuthenticatedUser,
    payload: CreateMcpTokenRequest,
    *,
    settings: Settings,
    request_id: str = "internal",
) -> McpTokenCreatedOut:
    # Lock the user row so concurrent creations serialize cleanly at MAX_ACTIVE_MCP_TOKENS.
    await session.execute(select(User.id).where(User.id == auth_user.user_id).with_for_update())
    now = datetime.now(tz=UTC)
    active_count = int(
        (
            await session.execute(
                select(func.count(AuthToken.id)).where(
                    AuthToken.user_id == auth_user.user_id,
                    AuthToken.token_type == _MCP_TOKEN_TYPE,
                    AuthToken.revoked_at.is_(None),
                    AuthToken.expires_at > now,
                )
            )
        ).scalar_one()
    )
    if active_count >= MAX_ACTIVE_MCP_TOKENS:
        raise ConflictError(
            "TOO_MANY_MCP_TOKENS",
            f"You already have {MAX_ACTIVE_MCP_TOKENS} active MCP tokens. "
            "Revoke an unused token before creating a new one.",
            details={"max_active_tokens": MAX_ACTIVE_MCP_TOKENS},
        )

    requested_ttl = payload.expires_in_days * 86_400
    ttl_seconds = (
        min(requested_ttl, settings.eval_token_ttl_seconds)
        if auth_user.is_eval_user
        else requested_ttl
    )

    raw_token, token_row = await issue_token(
        session,
        user_id=auth_user.user_id,
        token_type=_MCP_TOKEN_TYPE,
        ttl_seconds=ttl_seconds,
        label=payload.label,
    )
    await session.flush()
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=auth_user.user_id,
        event_type="mcp_token.created",
        resource_type="auth_token",
        resource_id=str(token_row.id),
        outcome="success",
        metadata={"label": payload.label, "ttl_seconds": ttl_seconds},
    )
    await session.commit()
    await session.refresh(token_row)
    return McpTokenCreatedOut(
        token=raw_token,
        metadata=_to_summary(token_row, now=now),
    )


async def revoke_mcp_token(
    session: AsyncSession,
    auth_user: AuthenticatedUser,
    token_id: uuid.UUID,
    *,
    request_id: str = "internal",
) -> None:
    row = (
        await session.execute(
            select(AuthToken).where(
                AuthToken.id == token_id,
                AuthToken.user_id == auth_user.user_id,
                AuthToken.token_type == _MCP_TOKEN_TYPE,
            )
        )
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        raise NotFoundError("MCP_TOKEN_NOT_FOUND", "MCP token not found.")

    row.revoked_at = datetime.now(tz=UTC)
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=auth_user.user_id,
        event_type="mcp_token.revoked",
        resource_type="auth_token",
        resource_id=str(row.id),
        outcome="success",
    )
    await session.commit()
