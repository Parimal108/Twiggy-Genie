from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.deps import get_current_user, get_request_id
from backend.app.db.session import get_db_session
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.schemas.order import (
    CancelOrderRequest,
    OrderOut,
    PlaceOrderRequest,
    PreviewOrderOut,
)
from backend.app.services.confirmations import create_preview_confirmation
from backend.app.services.orders import cancel_order, list_orders, place_order, track_order

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])


@router.post("/preview", response_model=PreviewOrderOut)
async def preview_order_route(
    request: Request,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> PreviewOrderOut:
    return await create_preview_confirmation(
        session,
        auth_user.user_id,
        request_id=get_request_id(request),
    )


@router.post("", response_model=OrderOut, status_code=201)
async def place_order_route(
    request: Request,
    payload: PlaceOrderRequest,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderOut:
    return await place_order(
        session,
        auth_user.user_id,
        payload.confirmation_id,
        high_value_confirmed=payload.high_value_confirmed,
        request_id=get_request_id(request),
    )


@router.get("", response_model=list[OrderOut])
async def list_orders_route(
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: int = Query(default=20, ge=1, le=50),
) -> list[OrderOut]:
    return await list_orders(session, auth_user.user_id, limit=limit)


@router.get("/{order_id}", response_model=OrderOut)
async def get_order_route(
    order_id: str,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderOut:
    return await track_order(session, auth_user.user_id, order_id)


@router.post("/{order_id}/cancel", response_model=OrderOut)
async def cancel_order_route(
    request: Request,
    order_id: str,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    payload: CancelOrderRequest | None = None,
) -> OrderOut:
    return await cancel_order(
        session,
        auth_user.user_id,
        order_id,
        reason=payload.reason if payload else None,
        request_id=get_request_id(request),
    )
