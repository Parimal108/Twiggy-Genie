from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.errors import GuardrailError
from backend.app.core.geo import calculate_eta_minutes
from backend.app.core.security import (
    compute_address_hash,
    generate_confirmation_id,
    sha256_hex,
)
from backend.app.db.models import CartItem, Dish, OrderConfirmation, Restaurant
from backend.app.schemas.cart import CartItemOut
from backend.app.schemas.order import DeliveryAddressSnapshot, PreviewOrderOut
from backend.app.services.audit import record_audit
from backend.app.services.cart import lock_or_create_cart
from backend.app.services.guardrails import (
    assert_dish_allowed,
    build_city_warning,
    is_high_value,
)
from backend.app.services.profile import get_profile_model


async def create_preview_confirmation(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    request_id: str = "internal",
    now: datetime | None = None,
) -> PreviewOrderOut:
    """Validate cart, supersede prior active previews, and persist a CSPRNG confirmation hash."""
    settings = get_settings()
    current_time = now or datetime.now(tz=UTC)
    profile = await get_profile_model(session, user_id)
    cart = await lock_or_create_cart(session, user_id)

    if cart.restaurant_id is None:
        raise GuardrailError("CART_EMPTY", "Your cart is empty. Add items before previewing.")

    rows = (
        await session.execute(
            select(CartItem, Dish, Restaurant)
            .join(Dish, Dish.id == CartItem.dish_id)
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(CartItem.user_id == user_id)
            .order_by(CartItem.created_at, Dish.id)
        )
    ).all()
    if not rows:
        raise GuardrailError("CART_EMPTY", "Your cart is empty. Add items before previewing.")

    restaurant = rows[0][2]
    items: list[CartItemOut] = []
    subtotal = 0
    max_prep = 0

    for cart_item, dish, rest in rows:
        assert_dish_allowed(
            user_diet=profile.diet,
            user_allergens=list(profile.allergens),
            restaurant_is_open=rest.is_open,
            dish_veg_type=dish.veg_type,
            dish_jain_friendly=dish.jain_friendly,
            dish_allergens=list(dish.allergens),
            dish_id=dish.id,
            dish_name=dish.name,
            restaurant_id=rest.id,
        )
        line_total = dish.price * cart_item.quantity
        subtotal += line_total
        max_prep = max(max_prep, dish.prep_minutes)
        items.append(
            CartItemOut(
                dish_id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,  # type: ignore[arg-type]
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=list(dish.allergens),
                price=dish.price,
                quantity=cart_item.quantity,
                line_total=line_total,
                prep_minutes=dish.prep_minutes,
            )
        )

    eta = calculate_eta_minutes(max_prep, restaurant.lat, restaurant.lng, profile.lat, profile.lng)
    requires_high_value = is_high_value(subtotal, settings.high_value_threshold_inr)
    city_warning = build_city_warning(
        restaurant.city, restaurant.name, restaurant.id, profile.city
    )
    warnings: list[str] = []
    if city_warning is not None:
        warnings.append(city_warning)
    if subtotal > profile.default_budget_inr:
        warnings.append(
            f"Order total ₹{subtotal} exceeds your default budget of ₹{profile.default_budget_inr}."
        )
    if requires_high_value:
        warnings.append(
            f"High-value order: total ₹{subtotal} exceeds ₹{settings.high_value_threshold_inr}. "
            "Explicit second confirmation is required to place this order."
        )

    # Single active unconsumed confirmation per user reduces replay/confusion surface.
    await session.execute(
        update(OrderConfirmation)
        .where(
            OrderConfirmation.user_id == user_id,
            OrderConfirmation.consumed_at.is_(None),
            OrderConfirmation.expires_at > current_time,
        )
        .values(expires_at=current_time)
    )

    delivery_address = DeliveryAddressSnapshot(
        city=profile.city,
        address_text=profile.address_text,
        lat=profile.lat,
        lng=profile.lng,
    )
    address_hash = compute_address_hash(profile.address_text, profile.lat, profile.lng)
    raw_confirmation_id = generate_confirmation_id()
    expires_at = current_time + timedelta(seconds=settings.confirmation_ttl_seconds)

    snapshot = {
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "delivery_address": delivery_address.model_dump(),
        "items": [item.model_dump() for item in items],
        "subtotal_inr": subtotal,
        "delivery_fee_inr": 0,
        "tax_inr": 0,
        "total_inr": subtotal,
        "eta_minutes": eta,
    }

    session.add(
        OrderConfirmation(
            confirmation_hash=sha256_hex(raw_confirmation_id),
            user_id=user_id,
            cart_version=cart.version,
            address_hash=address_hash,
            preview_snapshot=snapshot,
            total_inr=subtotal,
            requires_high_value_ack=requires_high_value,
            expires_at=expires_at,
        )
    )
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=user_id,
        event_type="order.preview_created",
        resource_type="cart",
        resource_id=restaurant.id,
        outcome="success",
        metadata={
            "total_inr": subtotal,
            "requires_high_value_ack": requires_high_value,
            "cart_version": cart.version,
        },
    )
    await session.commit()

    return PreviewOrderOut(
        confirmation_id=raw_confirmation_id,
        expires_at=expires_at,
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        restaurant_city=restaurant.city,
        delivery_address=delivery_address,
        items=items,
        subtotal_inr=subtotal,
        delivery_fee_inr=0,
        tax_inr=0,
        total_inr=subtotal,
        eta_minutes=eta,
        requires_high_value_ack=requires_high_value,
        city_warning=city_warning,
        warnings=warnings,
    )
