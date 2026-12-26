from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.errors import ConflictError, UnauthorizedError
from backend.app.core.geo import city_centroid, default_address_for_city
from backend.app.core.security import (
    DISABLED_PASSWORD_SENTINEL,
    generate_bearer_token,
    hash_password,
    sha256_hex,
    verify_dummy_password,
    verify_password,
)
from backend.app.db.models import AuthToken, Cart, User, UserProfile
from backend.app.schemas.auth import (
    AuthenticatedUser,
    AuthSessionOut,
    AuthUserOut,
    LoginRequest,
    ProfileOut,
    SignupRequest,
)
from backend.app.schemas.common import find_untracked_allergens
from backend.app.services.audit import record_audit

_LAST_USED_UPDATE_INTERVAL = timedelta(minutes=5)


def build_profile_out(profile: UserProfile) -> ProfileOut:
    return ProfileOut(
        user_id=profile.user_id,
        city=profile.city,
        address_text=profile.address_text,
        lat=profile.lat,
        lng=profile.lng,
        diet=profile.diet,  # type: ignore[arg-type]
        allergens=list(profile.allergens),
        untracked_allergens=find_untracked_allergens(list(profile.allergens)),
        default_budget_inr=profile.default_budget_inr,
        updated_at=profile.updated_at,
    )


def _build_user_out(user: User) -> AuthUserOut:
    return AuthUserOut(
        id=user.id,
        email=user.email,
        is_eval_user=user.is_eval_user,
        created_at=user.created_at,
    )


async def issue_token(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    token_type: str,
    ttl_seconds: int,
    label: str | None = None,
) -> tuple[str, AuthToken]:
    raw_token = generate_bearer_token()
    expires_at = datetime.now(tz=UTC) + timedelta(seconds=ttl_seconds)
    token_row = AuthToken(
        user_id=user_id,
        token_hash=sha256_hex(raw_token),
        token_type=token_type,
        label=label,
        expires_at=expires_at,
    )
    session.add(token_row)
    return raw_token, token_row


async def _issue_token(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    token_type: str,
    ttl_seconds: int,
) -> tuple[str, datetime]:
    raw_token, token_row = await issue_token(
        session,
        user_id=user_id,
        token_type=token_type,
        ttl_seconds=ttl_seconds,
    )
    return raw_token, token_row.expires_at


async def signup_user(
    session: AsyncSession,
    payload: SignupRequest,
    *,
    request_id: str = "internal",
) -> AuthSessionOut:
    settings = get_settings()
    existing = await session.execute(select(User.id).where(User.email == payload.email))
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("EMAIL_EXISTS", "An account with this email already exists.")

    default_lat, default_lng = city_centroid(payload.city)
    lat = payload.lat if payload.lat is not None else default_lat
    lng = payload.lng if payload.lng is not None else default_lng
    address_text = payload.address_text or default_address_for_city(payload.city)

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        is_eval_user=False,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError(
            "EMAIL_EXISTS", "An account with this email already exists."
        ) from exc

    profile = UserProfile(
        user_id=user.id,
        city=payload.city,
        address_text=address_text,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=list(payload.allergens),
        default_budget_inr=payload.default_budget_inr,
    )
    cart = Cart(user_id=user.id, restaurant_id=None, version=1)
    session.add_all([profile, cart])

    raw_token, expires_at = await _issue_token(
        session,
        user_id=user.id,
        token_type="session",  # noqa: S106
        ttl_seconds=settings.session_token_ttl_seconds,
    )
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=user.id,
        event_type="auth.signup",
        resource_type="user",
        resource_id=str(user.id),
        outcome="success",
    )
    await session.commit()
    await session.refresh(user)
    await session.refresh(profile)

    return AuthSessionOut(
        user=_build_user_out(user),
        profile=build_profile_out(profile),
        token=raw_token,
        expires_at=expires_at,
    )


async def login_user(
    session: AsyncSession,
    payload: LoginRequest,
    *,
    request_id: str = "internal",
) -> AuthSessionOut:
    settings = get_settings()
    row = (
        await session.execute(select(User).where(User.email == payload.email))
    ).scalar_one_or_none()

    if row is None:
        verify_dummy_password(payload.password)
        await record_audit(
            session,
            request_id=request_id,
            event_type="auth.login",
            resource_type="user",
            outcome="deny",
            reason_code="INVALID_CREDENTIALS",
        )
        await session.commit()
        raise UnauthorizedError("Invalid email or password.")

    if not verify_password(row.password_hash, payload.password):
        await record_audit(
            session,
            request_id=request_id,
            actor_user_id=row.id,
            event_type="auth.login",
            resource_type="user",
            resource_id=str(row.id),
            outcome="deny",
            reason_code="INVALID_CREDENTIALS",
        )
        await session.commit()
        raise UnauthorizedError("Invalid email or password.")

    profile = (
        await session.execute(select(UserProfile).where(UserProfile.user_id == row.id))
    ).scalar_one()

    raw_token, expires_at = await _issue_token(
        session,
        user_id=row.id,
        token_type="session",  # noqa: S106
        ttl_seconds=settings.session_token_ttl_seconds,
    )
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=row.id,
        event_type="auth.login",
        resource_type="user",
        resource_id=str(row.id),
        outcome="success",
    )
    await session.commit()

    return AuthSessionOut(
        user=_build_user_out(row),
        profile=build_profile_out(profile),
        token=raw_token,
        expires_at=expires_at,
    )


async def logout_token(
    session: AsyncSession,
    auth_user: AuthenticatedUser,
    *,
    request_id: str = "internal",
) -> None:
    token_row = (
        await session.execute(
            select(AuthToken).where(
                AuthToken.id == auth_user.token_id,
                AuthToken.user_id == auth_user.user_id,
            )
        )
    ).scalar_one_or_none()
    if token_row is not None and token_row.revoked_at is None:
        token_row.revoked_at = datetime.now(tz=UTC)
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=auth_user.user_id,
        event_type="auth.logout",
        resource_type="auth_token",
        resource_id=str(auth_user.token_id),
        outcome="success",
    )
    await session.commit()


async def authenticate_bearer_token(
    session: AsyncSession,
    raw_token: str,
) -> AuthenticatedUser:
    cleaned = raw_token.strip()
    if not cleaned:
        raise UnauthorizedError("Missing bearer token.")

    token_hash = sha256_hex(cleaned)
    now = datetime.now(tz=UTC)
    row = (
        await session.execute(
            select(AuthToken, User.is_eval_user)
            .join(User, User.id == AuthToken.user_id)
            .where(AuthToken.token_hash == token_hash)
        )
    ).one_or_none()

    if row is None:
        raise UnauthorizedError("Invalid authentication token.")

    token_obj, is_eval_user = row
    if token_obj.revoked_at is not None:
        raise UnauthorizedError("Authentication token has been revoked.")
    if token_obj.expires_at <= now:
        raise UnauthorizedError("Authentication token has expired.")

    # Throttle last_used_at writes so read-heavy endpoints stay fast.
    if (
        token_obj.last_used_at is None
        or (now - token_obj.last_used_at) > _LAST_USED_UPDATE_INTERVAL
    ):
        token_obj.last_used_at = now
        await session.commit()

    return AuthenticatedUser(
        user_id=token_obj.user_id,
        token_id=token_obj.id,
        token_type=token_obj.token_type,
        is_eval_user=bool(is_eval_user),
    )


async def create_eval_user_and_token(
    session: AsyncSession,
    *,
    diet: str,
    allergens: list[str],
    city: str,
    budget: int,
    address: str | None = None,
    request_id: str = "internal",
) -> str:
    """Provision a fresh isolated eval user with the supplied profile and return its bearer."""
    settings = get_settings()
    lat, lng = city_centroid(city)
    eval_user = User(
        email=f"eval-{uuid.uuid4().hex}@eval.twiggy.local",
        password_hash=DISABLED_PASSWORD_SENTINEL,
        is_eval_user=True,
    )
    session.add(eval_user)
    await session.flush()

    profile = UserProfile(
        user_id=eval_user.id,
        city=city,
        address_text=address or default_address_for_city(city),
        lat=lat,
        lng=lng,
        diet=diet,
        allergens=list(allergens),
        default_budget_inr=budget,
    )
    cart = Cart(user_id=eval_user.id, restaurant_id=None, version=1)
    session.add_all([profile, cart])

    raw_token, _expires_at = await _issue_token(
        session,
        user_id=eval_user.id,
        token_type="eval",  # noqa: S106
        ttl_seconds=settings.eval_token_ttl_seconds,
    )
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=eval_user.id,
        event_type="eval.token_created",
        resource_type="user",
        resource_id=str(eval_user.id),
        outcome="success",
        metadata={"city": city, "diet": diet, "allergen_count": len(allergens)},
    )
    await session.commit()
    return raw_token
