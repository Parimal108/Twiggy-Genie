from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.deps import get_request_id
from backend.app.core.middleware import limiter
from backend.app.db.session import get_db_session
from backend.app.schemas.eval import EvalTokenRequest, EvalTokenResponse
from backend.app.services.auth import create_eval_user_and_token

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post("/token", response_model=EvalTokenResponse, status_code=200)
@limiter.limit("60/minute")
async def issue_eval_token(
    request: Request,
    payload: EvalTokenRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> EvalTokenResponse:
    """Required grader contract: provision a fresh isolated user and return a bearer token."""
    token = await create_eval_user_and_token(
        session,
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        budget=payload.budget,
        address=payload.address,
        request_id=get_request_id(request),
    )
    return EvalTokenResponse(token=token)
