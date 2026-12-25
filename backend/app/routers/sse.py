from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from backend.app.core.deps import get_current_user
from backend.app.core.logging import get_logger
from backend.app.db.session import get_session_factory
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.schemas.common import TERMINAL_STATUSES
from backend.app.services.orders import track_order

router = APIRouter(prefix="/api/v1/orders", tags=["orders-sse"])
logger = get_logger(__name__)

_POLL_INTERVAL_SECONDS = 2.0
_MAX_STREAM_SECONDS = 90.0


def _sse_event(event_name: str, data: dict[str, object]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, default=str)}\n\n"


@router.get("/{order_id}/stream")
async def stream_order_status(
    request: Request,
    order_id: str,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> StreamingResponse:
    """G3: Stream live order lifecycle updates via SSE without holding an idle DB connection."""
    factory = get_session_factory()
    # Close initial session BEFORE opening the 90s StreamingResponse so zero connections stay idle!
    async with factory() as init_session:
        initial = await track_order(init_session, auth_user.user_id, order_id)
    user_id = auth_user.user_id

    async def _event_generator() -> AsyncGenerator[str, None]:
        yield "retry: 2000\n\n"
        last_status = initial.status
        yield _sse_event("order_status", initial.model_dump(mode="json"))

        if initial.status in TERMINAL_STATUSES:
            yield _sse_event("done", {"order_id": initial.order_id, "status": initial.status})
            return

        started = time.monotonic()
        while (time.monotonic() - started) < _MAX_STREAM_SECONDS:
            if await request.is_disconnected():
                return
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)
            if await request.is_disconnected():
                return

            try:
                async with factory() as tick_session:
                    current = await track_order(tick_session, user_id, initial.order_id)
            except Exception as exc:
                logger.error(
                    "sse_order_poll_failed",
                    order_id=initial.order_id,
                    error_type=type(exc).__name__,
                )
                yield _sse_event(
                    "error",
                    {"order_id": initial.order_id, "code": "STREAM_TEMPORARY_ERROR"},
                )
                return

            if current.status != last_status:
                last_status = current.status
                yield _sse_event("order_status", current.model_dump(mode="json"))

            if current.status in TERMINAL_STATUSES:
                yield _sse_event("done", {"order_id": current.order_id, "status": current.status})
                return

        yield _sse_event(
            "reconnect",
            {"order_id": initial.order_id, "status": last_status},
        )

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
