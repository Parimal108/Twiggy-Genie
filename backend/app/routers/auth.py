from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.deps import SESSION_COOKIE_NAME, get_current_user, get_request_id
from backend.app.core.middleware import limiter
from backend.app.db.models import User
from backend.app.db.session import get_db_session
from backend.app.schemas.auth import (
    AuthenticatedUser,
    AuthSessionOut,
    AuthUserOut,
    LoginRequest,
    MeOut,
    SignupRequest,
)
from backend.app.services.auth import login_user, logout_token, signup_user
from backend.app.services.profile import get_profile

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_session_cookie(response: Response, token: str, max_age: int) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=settings.env == "production",
        path="/",
    )


@router.post("/signup", response_model=AuthSessionOut, status_code=201)
@limiter.limit("10/minute")
async def signup(
    request: Request,
    response: Response,
    payload: SignupRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthSessionOut:
    settings = get_settings()
    result = await signup_user(session, payload, request_id=get_request_id(request))
    _set_session_cookie(response, result.token, settings.session_token_ttl_seconds)
    return result


@router.post("/login", response_model=AuthSessionOut, status_code=200)
@limiter.limit("15/minute")
async def login(
    request: Request,
    response: Response,
    payload: LoginRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthSessionOut:
    settings = get_settings()
    result = await login_user(session, payload, request_id=get_request_id(request))
    _set_session_cookie(response, result.token, settings.session_token_ttl_seconds)
    return result


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    await logout_token(session, auth_user, request_id=get_request_id(request))
    settings = get_settings()
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.env == "production",
    )
    response.status_code = 204
    return response


@router.get("/me", response_model=MeOut)
async def me(
    auth_user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MeOut:
    user = (
        await session.execute(select(User).where(User.id == auth_user.user_id))
    ).scalar_one()
    profile = await get_profile(session, auth_user.user_id)
    return MeOut(
        user=AuthUserOut(
            id=user.id,
            email=user.email,
            is_eval_user=user.is_eval_user,
            created_at=user.created_at,
        ),
        profile=profile,
    )
