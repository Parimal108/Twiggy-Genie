from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.agent.llm import AgentMessage, LLMClient, create_llm_client
from backend.app.agent.mcp_client import open_mcp_client
from backend.app.agent.orchestrator import AgentTurnResult, run_agent_turn
from backend.app.agent.policy import ConfirmationGateState
from backend.app.core.config import get_settings
from backend.app.core.deps import extract_token, get_current_user
from backend.app.core.errors import AppError, NotFoundError
from backend.app.core.logging import get_logger
from backend.app.core.middleware import limiter
from backend.app.core.security import decrypt_ephemeral_token, encrypt_ephemeral_token
from backend.app.db.models import ChatMessage, Conversation
from backend.app.db.session import get_db_session, get_session_factory
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.schemas.chat import (
    ChatMessageOut,
    ChatRequest,
    ConversationDetailOut,
    ConversationSummaryOut,
)
from backend.app.services.memory import get_user_preferences
from backend.app.services.profile import get_profile

router = APIRouter(tags=["chat"])
logger = get_logger(__name__)

_MAX_HISTORY_MESSAGES = 20


def _sse_event(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, default=str)}\n\n"


def _conv_summary(conv: Conversation) -> ConversationSummaryOut:
    return ConversationSummaryOut(
        id=conv.id,
        title=conv.title,
        turn_count=conv.turn_count,
        has_pending_confirmation=bool(conv.pending_confirmation_hash),
        pending_requires_high_value=bool(conv.pending_requires_high_value),
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def get_llm_client() -> LLMClient:
    """Overridable dependency so tests can inject deterministic fake LLM clients."""
    return create_llm_client(get_settings())


@router.get("/api/v1/conversations", response_model=list[ConversationSummaryOut])
async def list_conversations(
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[ConversationSummaryOut]:
    rows = list(
        (
            await session.execute(
                select(Conversation)
                .where(Conversation.user_id == auth_user.user_id)
                .order_by(Conversation.updated_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    return [_conv_summary(row) for row in rows]


@router.get(
    "/api/v1/conversations/{conversation_id}",
    response_model=ConversationDetailOut,
)
async def get_conversation(
    conversation_id: uuid.UUID,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ConversationDetailOut:
    conv = (
        await session.execute(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.user_id == auth_user.user_id,
            )
        )
    ).scalar_one_or_none()
    if conv is None:
        raise NotFoundError("CONVERSATION_NOT_FOUND", "Conversation not found.")

    msgs = list(
        (
            await session.execute(
                select(ChatMessage)
                .where(
                    ChatMessage.conversation_id == conv.id,
                    ChatMessage.user_id == auth_user.user_id,
                )
                .order_by(ChatMessage.turn_number, ChatMessage.created_at)
            )
        )
        .scalars()
        .all()
    )
    return ConversationDetailOut(
        conversation=_conv_summary(conv),
        messages=[
            ChatMessageOut(
                id=m.id,
                turn_number=m.turn_number,
                role=m.role,
                content=m.content,
                tool_trace=list(m.tool_trace),
                token_usage=m.token_usage,
                estimated_cost_usd=m.estimated_cost_usd,
                created_at=m.created_at,
            )
            for m in msgs
        ],
    )


@router.post("/api/chat")
@limiter.limit("20/minute")
async def chat_stream(
    request: Request,
    payload: ChatRequest,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    llm: Annotated[LLMClient, Depends(get_llm_client)],
) -> StreamingResponse:
    """M4 / G1: Streaming Genie agent consuming /mcp exclusively with 2-turn confirmation gate."""
    settings = getattr(request.app.state, "settings", None) or get_settings()
    secret = settings.app_secret_key.get_secret_value()
    raw_token, _source = extract_token(request)
    if not raw_token:
        raise AppError("UNAUTHORIZED", "Authentication required.", http_status=401)

    factory = get_session_factory()
    # Close initial DB session BEFORE opening the SSE stream / calling the LLM!
    async with factory() as init_session:
        if payload.conversation_id is not None:
            conv = (
                await init_session.execute(
                    select(Conversation).where(
                        Conversation.id == payload.conversation_id,
                        Conversation.user_id == auth_user.user_id,
                    )
                )
            ).scalar_one_or_none()
            if conv is None:
                raise NotFoundError("CONVERSATION_NOT_FOUND", "Conversation not found.")
        else:
            conv = Conversation(
                user_id=auth_user.user_id,
                title=payload.message.strip()[:60] or "New order chat",
                turn_count=0,
            )
            init_session.add(conv)
            await init_session.flush()

        conv.turn_count += 1
        current_turn = conv.turn_count
        conv_id = conv.id
        conv.updated_at = datetime.now(tz=UTC)

        history_rows = list(
            (
                await init_session.execute(
                    select(ChatMessage)
                    .where(
                        ChatMessage.conversation_id == conv.id,
                        ChatMessage.user_id == auth_user.user_id,
                    )
                    .order_by(ChatMessage.turn_number.desc(), ChatMessage.created_at.desc())
                    .limit(_MAX_HISTORY_MESSAGES)
                )
            )
            .scalars()
            .all()
        )
        history_rows.reverse()
        history_messages = [
            AgentMessage(role=row.role, content=row.content) for row in history_rows
        ]

        init_session.add(
            ChatMessage(
                conversation_id=conv.id,
                user_id=auth_user.user_id,
                turn_number=current_turn,
                role="user",
                content=payload.message.strip(),
            )
        )

        profile = await get_profile(init_session, auth_user.user_id)
        prefs = await get_user_preferences(init_session, auth_user.user_id, limit=3)

        decrypted_cfm = (
            decrypt_ephemeral_token(conv.pending_confirmation_enc, secret)
            if conv.pending_confirmation_enc
            else None
        )
        gate_state = ConfirmationGateState(
            pending_confirmation_hash=conv.pending_confirmation_hash,
            pending_confirmation_id=decrypted_cfm,
            pending_requires_high_value=bool(conv.pending_requires_high_value),
            pending_preview_turn=conv.pending_preview_turn,
            high_value_challenge_turn=conv.high_value_challenge_turn,
        )
        await init_session.commit()

    profile_data = profile.model_dump(mode="json")
    usuals_data = [u.model_dump(mode="json") for u in prefs.usuals]
    mcp_url = settings.mcp_internal_url
    user_id = auth_user.user_id
    user_message = payload.message.strip()

    async def _event_stream() -> AsyncGenerator[str, None]:
        yield _sse_event(
            "conversation",
            {"conversation_id": str(conv_id), "turn_number": current_turn},
        )
        result_out = AgentTurnResult()
        try:
            async with open_mcp_client(mcp_url, raw_token) as mcp_client:
                async for event_name, data in run_agent_turn(
                    llm=llm,
                    mcp_client=mcp_client,
                    profile_data=profile_data,
                    usuals_data=usuals_data,
                    history_messages=history_messages,
                    user_message=user_message,
                    current_turn=current_turn,
                    gate_state=gate_state,
                    result_out=result_out,
                ):
                    yield _sse_event(event_name, data)
        except Exception as exc:
            logger.error(
                "chat_turn_failed",
                conversation_id=str(conv_id),
                error_type=type(exc).__name__,
            )
            yield _sse_event(
                "error",
                {
                    "code": "AGENT_ERROR",
                    "message": "Genie encountered an error while processing your request.",
                },
            )
            return

        async with factory() as save_session:
            conv_row = (
                await save_session.execute(
                    select(Conversation).where(
                        Conversation.id == conv_id,
                        Conversation.user_id == user_id,
                    )
                )
            ).scalar_one_or_none()
            if conv_row is not None:
                if result_out.gate_state_dirty and result_out.gate_state is not None:
                    if result_out.clear_pending_confirmation:
                        conv_row.pending_confirmation_hash = None
                        conv_row.pending_confirmation_enc = None
                        conv_row.pending_requires_high_value = False
                        conv_row.pending_preview_turn = None
                        conv_row.high_value_challenge_turn = None
                    else:
                        conv_row.pending_confirmation_hash = (
                            result_out.gate_state.pending_confirmation_hash
                        )
                        conv_row.pending_requires_high_value = (
                            result_out.gate_state.pending_requires_high_value
                        )
                        conv_row.pending_preview_turn = result_out.gate_state.pending_preview_turn
                        conv_row.high_value_challenge_turn = (
                            result_out.gate_state.high_value_challenge_turn
                        )
                        if result_out.new_confirmation_id:
                            conv_row.pending_confirmation_enc = encrypt_ephemeral_token(
                                result_out.new_confirmation_id, secret
                            )
                conv_row.updated_at = datetime.now(tz=UTC)

            usage = {
                "prompt_tokens": result_out.prompt_tokens,
                "completion_tokens": result_out.completion_tokens,
                "model": result_out.model,
            }
            save_session.add(
                ChatMessage(
                    conversation_id=conv_id,
                    user_id=user_id,
                    turn_number=current_turn,
                    role="assistant",
                    content=result_out.assistant_text,
                    tool_trace=result_out.tool_trace,
                    token_usage=usage,
                    estimated_cost_usd=result_out.estimated_cost_usd,
                )
            )
            await save_session.commit()

        yield _sse_event(
            "done",
            {
                "conversation_id": str(conv_id),
                "turn_number": current_turn,
                "tool_calls_count": len(result_out.tool_trace),
                "token_usage": usage,
                "estimated_cost_usd": str(result_out.estimated_cost_usd),
            },
        )

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
