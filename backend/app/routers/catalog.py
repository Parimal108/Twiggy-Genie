from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.deps import get_optional_user
from backend.app.core.errors import AppError
from backend.app.core.middleware import limiter
from backend.app.db.session import get_db_session
from backend.app.schemas.auth import AuthenticatedUser
from backend.app.schemas.catalog import MenuOut, SearchRestaurantsOut
from backend.app.services.catalog import get_menu, search_restaurants

router = APIRouter(prefix="/api/v1/restaurants", tags=["catalog"])


@router.get("", response_model=SearchRestaurantsOut)
@limiter.limit("120/minute")
async def list_restaurants(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    auth_user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    query: str | None = Query(default=None, max_length=100),
    city: str | None = Query(default=None, max_length=40),
    cuisine: str | None = Query(default=None, max_length=50),
    veg_only: bool = False,
    max_price: int | None = Query(default=None, gt=0, le=100_000),
    max_price_band: int | None = Query(default=None, ge=1, le=3),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, gt=0, le=240),
    min_spice_level: int | None = Query(default=None, ge=0, le=5),
    max_spice_level: int | None = Query(default=None, ge=0, le=5),
    include_closed: bool = False,
    limit: int = Query(default=10, ge=1, le=50),
) -> SearchRestaurantsOut:
    try:
        return await search_restaurants(
            session,
            user_id=auth_user.user_id if auth_user else None,
            query=query,
            city=city,
            cuisine=cuisine,
            veg_only=veg_only,
            max_price=max_price,
            max_price_band=max_price_band,
            min_rating=min_rating,
            max_eta_minutes=max_eta_minutes,
            min_spice_level=min_spice_level,
            max_spice_level=max_spice_level,
            include_closed=include_closed,
            limit=limit,
        )
    except ValueError as exc:
        raise AppError("VALIDATION_ERROR", str(exc), http_status=422) from exc


@router.get("/{restaurant_id}/menu", response_model=MenuOut)
@limiter.limit("120/minute")
async def read_menu(
    request: Request,
    restaurant_id: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    auth_user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    query: str | None = Query(default=None, max_length=100),
    max_price: int | None = Query(default=None, gt=0, le=100_000),
    min_spice_level: int | None = Query(default=None, ge=0, le=5),
    max_spice_level: int | None = Query(default=None, ge=0, le=5),
    only_safe_for_profile: bool = False,
) -> MenuOut:
    return await get_menu(
        session,
        restaurant_id,
        user_id=auth_user.user_id if auth_user else None,
        query=query,
        max_price=max_price,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        only_safe_for_profile=only_safe_for_profile,
    )
