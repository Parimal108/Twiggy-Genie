from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.errors import ConflictError, GuardrailError, NotFoundError
from backend.app.core.geo import calculate_eta_minutes
from backend.app.db.models import Cart, CartItem, Dish, Restaurant, UserProfile
from backend.app.schemas.cart import CartItemOut, CartOut
from backend.app.schemas.common import find_untracked_allergens, normalize_entity_id
from backend.app.services.audit import record_audit
from backend.app.services.guardrails import (
    assert_dish_allowed,
    build_city_warning,
    is_high_value,
)
from backend.app.services.profile import get_profile_model

MAX_ITEM_QUANTITY = 50


async def lock_or_create_cart(session: AsyncSession, user_id: uuid.UUID) -> Cart:
    """Atomically ensure a carts row exists and acquire a FOR UPDATE row lock."""
    await session.execute(
        pg_insert(Cart)
        .values(user_id=user_id, restaurant_id=None, version=1)
        .on_conflict_do_nothing(index_elements=[Cart.user_id])
    )
    cart = (
        await session.execute(select(Cart).where(Cart.user_id == user_id).with_for_update())
    ).scalar_one()
    return cart


async def build_cart_out(
    session: AsyncSession,
    cart: Cart,
    profile: UserProfile,
) -> CartOut:
    untracked = find_untracked_allergens(list(profile.allergens))
    if cart.restaurant_id is None:
        return CartOut(version=cart.version, untracked_allergens=untracked)

    rest = (
        await session.execute(select(Restaurant).where(Restaurant.id == cart.restaurant_id))
    ).scalar_one()

    rows = (
        await session.execute(
            select(CartItem, Dish)
            .join(Dish, Dish.id == CartItem.dish_id)
            .where(CartItem.user_id == cart.user_id)
            .order_by(CartItem.created_at, Dish.id)
        )
    ).all()

    if not rows:
        return CartOut(
            restaurant_id=None,
            version=cart.version,
            untracked_allergens=untracked,
        )

    items: list[CartItemOut] = []
    subtotal = 0
    max_prep = 0
    total_qty = 0
    for cart_item, dish in rows:
        line_total = dish.price * cart_item.quantity
        subtotal += line_total
        total_qty += cart_item.quantity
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

    eta = calculate_eta_minutes(max_prep, rest.lat, rest.lng, profile.lat, profile.lng)
    settings = get_settings()
    high_value = is_high_value(subtotal, settings.high_value_threshold_inr)
    budget_warning: str | None = None
    if subtotal > profile.default_budget_inr:
        budget_warning = (
            f"Cart total ₹{subtotal} exceeds your default profile budget of "
            f"₹{profile.default_budget_inr}."
        )
    city_warning = build_city_warning(rest.city, rest.name, rest.id, profile.city)

    return CartOut(
        restaurant_id=rest.id,
        restaurant_name=rest.name,
        restaurant_city=rest.city,
        restaurant_is_open=rest.is_open,
        items=items,
        item_count=total_qty,
        subtotal_inr=subtotal,
        delivery_fee_inr=0,
        tax_inr=0,
        total_inr=subtotal,
        eta_minutes=eta,
        version=cart.version,
        high_value_order=high_value,
        budget_warning=budget_warning,
        city_warning=city_warning,
        untracked_allergens=untracked,
    )


async def view_cart(session: AsyncSession, user_id: uuid.UUID) -> CartOut:
    profile = await get_profile_model(session, user_id)
    cart = (
        await session.execute(select(Cart).where(Cart.user_id == user_id))
    ).scalar_one_or_none()
    if cart is None:
        return CartOut(
            version=1,
            untracked_allergens=find_untracked_allergens(list(profile.allergens)),
        )
    return await build_cart_out(session, cart, profile)


async def add_to_cart(
    session: AsyncSession,
    user_id: uuid.UUID,
    dish_id: str,
    *,
    quantity: int = 1,
    replace_quantity: bool = False,
    switch_restaurant: bool = False,
    request_id: str = "internal",
) -> CartOut:
    """Validate guardrails BEFORE any cart mutation or restaurant switch."""
    if not (1 <= quantity <= MAX_ITEM_QUANTITY):
        raise GuardrailError(
            "QUANTITY_LIMIT_EXCEEDED",
            f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.",
        )

    norm_dish_id = normalize_entity_id(dish_id)
    dish_row = (
        await session.execute(
            select(Dish, Restaurant)
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(Dish.id == norm_dish_id)
        )
    ).one_or_none()
    if dish_row is None:
        raise NotFoundError(
            "DISH_NOT_FOUND",
            f"Dish '{norm_dish_id}' was not found.",
            details={"dish_id": norm_dish_id},
        )

    dish, restaurant = dish_row
    profile = await get_profile_model(session, user_id)

    # Mandatory code-enforced guardrails run BEFORE touching or clearing existing cart!
    try:
        assert_dish_allowed(
            user_diet=profile.diet,
            user_allergens=list(profile.allergens),
            restaurant_is_open=restaurant.is_open,
            dish_veg_type=dish.veg_type,
            dish_jain_friendly=dish.jain_friendly,
            dish_allergens=list(dish.allergens),
            dish_id=dish.id,
            dish_name=dish.name,
            restaurant_id=restaurant.id,
        )
    except GuardrailError as exc:
        await record_audit(
            session,
            request_id=request_id,
            actor_user_id=user_id,
            event_type="cart.guardrail_blocked",
            resource_type="dish",
            resource_id=dish.id,
            outcome="deny",
            reason_code=exc.code,
            metadata={"restaurant_id": restaurant.id},
        )
        await session.commit()
        raise

    cart = await lock_or_create_cart(session, user_id)

    if cart.restaurant_id is not None and cart.restaurant_id != restaurant.id:
        curr_rows = (
            await session.execute(
                select(CartItem, Dish)
                .join(Dish, Dish.id == CartItem.dish_id)
                .where(CartItem.user_id == user_id)
            )
        ).all()
        curr_item_count = sum(ci.quantity for ci, _d in curr_rows)
        curr_total_inr = sum(d.price * ci.quantity for ci, d in curr_rows)
        if curr_item_count == 0:
            # Defensive recovery if carts.restaurant_id stayed populated with 0 items.
            cart.restaurant_id = restaurant.id
        elif not switch_restaurant:
            curr_rest_name = (
                await session.execute(
                    select(Restaurant.name).where(Restaurant.id == cart.restaurant_id)
                )
            ).scalar_one_or_none() or cart.restaurant_id
            raise ConflictError(
                "RESTAURANT_CONFLICT",
                f"Your cart currently contains {curr_item_count} item(s) (₹{curr_total_inr}) "
                f"from {curr_rest_name} ({cart.restaurant_id}). Ask the user before switching, "
                f"then pass switch_restaurant=true to atomically switch to "
                f"{restaurant.name} ({restaurant.id}).",
                details={
                    "current_restaurant_id": cart.restaurant_id,
                    "current_restaurant_name": curr_rest_name,
                    "current_item_count": curr_item_count,
                    "current_total_inr": curr_total_inr,
                    "current_cart_version": cart.version,
                    "requested_restaurant_id": restaurant.id,
                    "requested_restaurant_name": restaurant.name,
                    "requested_dish_id": dish.id,
                    "requested_dish_name": dish.name,
                    "requested_unit_price_inr": dish.price,
                    "requested_quantity": quantity,
                },
            )
        else:
            await session.execute(delete(CartItem).where(CartItem.user_id == user_id))
            cart.restaurant_id = restaurant.id
    elif cart.restaurant_id is None:
        cart.restaurant_id = restaurant.id

    # Flush restaurant_id change before inserting CartItem so composite FK succeeds.
    await session.flush()

    existing_item = (
        await session.execute(
            select(CartItem).where(CartItem.user_id == user_id, CartItem.dish_id == dish.id)
        )
    ).scalar_one_or_none()

    if existing_item is None:
        new_qty = quantity
        session.add(
            CartItem(
                user_id=user_id,
                restaurant_id=restaurant.id,
                dish_id=dish.id,
                quantity=new_qty,
            )
        )
    else:
        new_qty = quantity if replace_quantity else existing_item.quantity + quantity
        if new_qty > MAX_ITEM_QUANTITY:
            raise GuardrailError(
                "QUANTITY_LIMIT_EXCEEDED",
                f"Maximum quantity per dish is {MAX_ITEM_QUANTITY} (requested total: {new_qty}).",
                details={"dish_id": dish.id, "max_quantity": MAX_ITEM_QUANTITY},
            )
        existing_item.quantity = new_qty

    cart.version += 1
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=user_id,
        event_type="cart.item_added",
        resource_type="dish",
        resource_id=dish.id,
        outcome="allow",
        metadata={
            "restaurant_id": restaurant.id,
            "quantity": new_qty,
            "switched_restaurant": switch_restaurant,
        },
    )
    await session.commit()
    await session.refresh(cart)
    return await build_cart_out(session, cart, profile)


async def update_cart_item(
    session: AsyncSession,
    user_id: uuid.UUID,
    dish_id: str,
    quantity: int,
    *,
    request_id: str = "internal",
) -> CartOut:
    if not (0 <= quantity <= MAX_ITEM_QUANTITY):
        raise GuardrailError(
            "QUANTITY_LIMIT_EXCEEDED",
            f"Quantity must be between 0 and {MAX_ITEM_QUANTITY}.",
        )
    norm_dish_id = normalize_entity_id(dish_id)
    profile = await get_profile_model(session, user_id)
    cart = await lock_or_create_cart(session, user_id)

    item = (
        await session.execute(
            select(CartItem).where(CartItem.user_id == user_id, CartItem.dish_id == norm_dish_id)
        )
    ).scalar_one_or_none()
    if item is None:
        raise NotFoundError(
            "CART_ITEM_NOT_FOUND",
            f"Dish '{norm_dish_id}' is not in your cart.",
            details={"dish_id": norm_dish_id},
        )

    if quantity == 0:
        await session.delete(item)
        await session.flush()
        remaining = (
            await session.execute(select(CartItem.id).where(CartItem.user_id == user_id).limit(1))
        ).scalar_one_or_none()
        if remaining is None:
            cart.restaurant_id = None
    else:
        dish, restaurant = (
            await session.execute(
                select(Dish, Restaurant)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(Dish.id == norm_dish_id)
            )
        ).one()
        try:
            assert_dish_allowed(
                user_diet=profile.diet,
                user_allergens=list(profile.allergens),
                restaurant_is_open=restaurant.is_open,
                dish_veg_type=dish.veg_type,
                dish_jain_friendly=dish.jain_friendly,
                dish_allergens=list(dish.allergens),
                dish_id=dish.id,
                dish_name=dish.name,
                restaurant_id=restaurant.id,
            )
        except GuardrailError as exc:
            await record_audit(
                session,
                request_id=request_id,
                actor_user_id=user_id,
                event_type="cart.guardrail_blocked",
                resource_type="dish",
                resource_id=dish.id,
                outcome="deny",
                reason_code=exc.code,
                metadata={"restaurant_id": restaurant.id, "action": "update_quantity"},
            )
            await session.commit()
            raise
        item.quantity = quantity

    cart.version += 1
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=user_id,
        event_type="cart.item_updated",
        resource_type="dish",
        resource_id=norm_dish_id,
        outcome="success",
        metadata={"quantity": quantity},
    )
    await session.commit()
    await session.refresh(cart)
    return await build_cart_out(session, cart, profile)


async def remove_from_cart(
    session: AsyncSession,
    user_id: uuid.UUID,
    dish_id: str,
    *,
    request_id: str = "internal",
) -> CartOut:
    return await update_cart_item(session, user_id, dish_id, 0, request_id=request_id)


async def clear_cart(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    request_id: str = "internal",
) -> CartOut:
    profile = await get_profile_model(session, user_id)
    cart = await lock_or_create_cart(session, user_id)
    await session.execute(delete(CartItem).where(CartItem.user_id == user_id))
    cart.restaurant_id = None
    cart.version += 1
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=user_id,
        event_type="cart.cleared",
        resource_type="cart",
        resource_id=str(user_id),
        outcome="success",
    )
    await session.commit()
    await session.refresh(cart)
    return await build_cart_out(session, cart, profile)
