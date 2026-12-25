from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.deps import get_current_user, get_request_id
from backend.app.db.session import get_db_session
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.schemas.cart import AddToCartRequest, CartOut, UpdateCartItemRequest
from backend.app.services.cart import (
    add_to_cart,
    clear_cart,
    remove_from_cart,
    update_cart_item,
    view_cart,
)

router = APIRouter(prefix="/api/v1/cart", tags=["cart"])


@router.get("", response_model=CartOut)
async def read_cart(
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartOut:
    return await view_cart(session, auth_user.user_id)


@router.post("/items", response_model=CartOut)
async def add_cart_item(
    request: Request,
    payload: AddToCartRequest,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartOut:
    return await add_to_cart(
        session,
        auth_user.user_id,
        payload.dish_id,
        quantity=payload.quantity,
        replace_quantity=payload.replace_quantity,
        switch_restaurant=payload.switch_restaurant,
        request_id=get_request_id(request),
    )


@router.patch("/items/{dish_id}", response_model=CartOut)
async def patch_cart_item(
    request: Request,
    dish_id: str,
    payload: UpdateCartItemRequest,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartOut:
    return await update_cart_item(
        session,
        auth_user.user_id,
        dish_id,
        payload.quantity,
        request_id=get_request_id(request),
    )


@router.delete("/items/{dish_id}", response_model=CartOut)
async def delete_cart_item(
    request: Request,
    dish_id: str,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartOut:
    return await remove_from_cart(
        session,
        auth_user.user_id,
        dish_id,
        request_id=get_request_id(request),
    )


@router.delete("", response_model=CartOut)
async def empty_cart(
    request: Request,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CartOut:
    return await clear_cart(session, auth_user.user_id, request_id=get_request_id(request))
