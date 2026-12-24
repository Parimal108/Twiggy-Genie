from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.errors import NotFoundError
from backend.app.core.geo import city_centroid, default_address_for_city
from backend.app.db.models import UserProfile
from backend.app.schemas.auth import ProfileOut
from backend.app.schemas.profile import ProfileUpdateRequest
from backend.app.services.audit import record_audit
from backend.app.services.auth import build_profile_out


async def get_profile_model(session: AsyncSession, user_id: uuid.UUID) -> UserProfile:
    profile = (
        await session.execute(select(UserProfile).where(UserProfile.user_id == user_id))
    ).scalar_one_or_none()
    if profile is None:
        raise NotFoundError("PROFILE_NOT_FOUND", "User profile not found.")
    return profile


async def get_profile(session: AsyncSession, user_id: uuid.UUID) -> ProfileOut:
    return build_profile_out(await get_profile_model(session, user_id))


async def update_profile(
    session: AsyncSession,
    user_id: uuid.UUID,
    payload: ProfileUpdateRequest,
    *,
    request_id: str = "internal",
) -> ProfileOut:
    profile = await get_profile_model(session, user_id)
    changed_fields: list[str] = []

    if payload.city is not None and payload.city != profile.city:
        profile.city = payload.city
        changed_fields.append("city")
        if payload.lat is None and payload.lng is None:
            new_lat, new_lng = city_centroid(payload.city)
            profile.lat = new_lat
            profile.lng = new_lng
        if payload.address_text is None:
            profile.address_text = default_address_for_city(payload.city)

    if payload.address_text is not None:
        profile.address_text = payload.address_text.strip()
        changed_fields.append("address_text")
    if payload.lat is not None:
        profile.lat = payload.lat
        changed_fields.append("lat")
    if payload.lng is not None:
        profile.lng = payload.lng
        changed_fields.append("lng")
    if payload.diet is not None:
        profile.diet = payload.diet
        changed_fields.append("diet")
    if payload.allergens is not None:
        profile.allergens = list(payload.allergens)
        changed_fields.append("allergens")
    if payload.default_budget_inr is not None:
        profile.default_budget_inr = payload.default_budget_inr
        changed_fields.append("default_budget_inr")

    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=user_id,
        event_type="profile.updated",
        resource_type="user_profile",
        resource_id=str(user_id),
        outcome="success",
        metadata={"fields": changed_fields},
    )
    await session.commit()
    await session.refresh(profile)
    return build_profile_out(profile)
