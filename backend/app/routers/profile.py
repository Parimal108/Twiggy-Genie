from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.deps import get_current_user, get_request_id
from backend.app.db.session import get_db_session
from backend.app.schemas.auth import AuthenticatedUser, ProfileOut
from backend.app.schemas.profile import PreferencesOut, ProfileUpdateRequest
from backend.app.services.memory import get_user_preferences
from backend.app.services.profile import get_profile, update_profile

router = APIRouter(prefix="/api/v1/profile", tags=["profile"])


@router.get("", response_model=ProfileOut)
async def read_profile(
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProfileOut:
    return await get_profile(session, auth_user.user_id)


@router.patch("", response_model=ProfileOut)
async def patch_profile(
    request: Request,
    payload: ProfileUpdateRequest,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProfileOut:
    return await update_profile(
        session,
        auth_user.user_id,
        payload,
        request_id=get_request_id(request),
    )


@router.get("/preferences", response_model=PreferencesOut)
async def read_preferences(
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: int = Query(default=3, ge=1, le=10),
) -> PreferencesOut:
    return await get_user_preferences(session, auth_user.user_id, limit=limit)
