from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.errors import ConflictError, GuardrailError, NotFoundError
from backend.app.core.geo import calculate_eta_minutes
from backend.app.core.security import (
    compute_address_hash,
    generate_order_id,
    sha256_hex,
)
from backend.app.db.models import (
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    OrderStatusEvent,
    Restaurant,
)
from backend.app.schemas.common import CANCELLABLE_STATUSES, ORDER_LIFECYCLE, normalize_entity_id
from backend.app.schemas.order import (
    DeliveryAddressSnapshot,
    OrderItemOut,
    OrderOut,
    OrderStatusEventOut,
)
from backend.app.services.audit import record_audit
from backend.app.services.cart import lock_or_create_cart
from backend.app.services.guardrails import assert_dish_allowed
from backend.app.services.profile import get_profile_model
from backend.app.services.simulator import advance_order_if_due

_STATUS_SORT_RANK: dict[str, int] = {
    status: idx for idx, status in enumerate(ORDER_LIFECYCLE)
}
_STATUS_SORT_RANK["CANCELLED"] = len(ORDER_LIFECYCLE)


async def _build_order_out(session: AsyncSession, order: Order) -> OrderOut:
    restaurant = (
        await session.execute(select(Restaurant.name).where(Restaurant.id == order.restaurant_id))
    ).scalar_one()
    item_rows = list(
        (
            await session.execute(
                select(OrderItem)
                .where(OrderItem.order_id == order.id)
                .order_by(OrderItem.dish_id)
            )
        )
        .scalars()
        .all()
    )
    event_rows = list(
        (
            await session.execute(
                select(OrderStatusEvent)
                .where(OrderStatusEvent.order_id == order.id)
                .order_by(OrderStatusEvent.occurred_at)
            )
        )
        .scalars()
        .all()
    )
    event_rows.sort(key=lambda ev: (ev.occurred_at, _STATUS_SORT_RANK.get(ev.status, 99)))

    items = [
        OrderItemOut(
            dish_id=it.dish_id,
            name=it.dish_name_snapshot,
            price=it.unit_price_inr,
            quantity=it.quantity,
            line_total=it.unit_price_inr * it.quantity,
            veg_type=it.veg_type_snapshot,  # type: ignore[arg-type]
            jain_friendly=it.jain_friendly_snapshot,
            spice_level=it.spice_level_snapshot,
            allergens=list(it.allergens_snapshot),
        )
        for it in item_rows
    ]
    events = [
        OrderStatusEventOut(
            status=ev.status,  # type: ignore[arg-type]
            source=ev.source,
            occurred_at=ev.occurred_at,
        )
        for ev in event_rows
    ]
    address = DeliveryAddressSnapshot.model_validate(order.address_snapshot)

    return OrderOut(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=restaurant,
        status=order.status,  # type: ignore[arg-type]
        delivery_address=address,
        items=items,
        subtotal_inr=order.subtotal_inr,
        delivery_fee_inr=order.delivery_fee_inr,
        tax_inr=order.tax_inr,
        total_inr=order.total_inr,
        eta_minutes=order.eta_minutes,
        can_cancel=order.status in CANCELLABLE_STATUSES,
        placed_at=order.placed_at,
        delivered_at=order.delivered_at,
        cancelled_at=order.cancelled_at,
        cancel_reason=order.cancel_reason,
        status_history=events,
    )


async def place_order(
    session: AsyncSession,
    user_id: uuid.UUID,
    confirmation_id: str,
    *,
    high_value_confirmed: bool = False,
    request_id: str = "internal",
    now: datetime | None = None,
) -> OrderOut:
    """Atomically verify confirmation, re-check all guardrails, consume token, and create order."""
    settings = get_settings()
    current_time = now or datetime.now(tz=UTC)
    cleaned_id = confirmation_id.strip()
    if not cleaned_id:
        raise GuardrailError("CONFIRMATION_INVALID", "A valid confirmation_id is required.")

    conf_hash = sha256_hex(cleaned_id)
    profile = await get_profile_model(session, user_id)

    # Consistent lock ordering: always lock carts row first, then order_confirmations row.
    cart = await lock_or_create_cart(session, user_id)
    confirmation = (
        await session.execute(
            select(OrderConfirmation)
            .where(OrderConfirmation.confirmation_hash == conf_hash)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if confirmation is None or confirmation.user_id != user_id:
        await record_audit(
            session,
            request_id=request_id,
            actor_user_id=user_id,
            event_type="order.place_denied",
            resource_type="order_confirmation",
            outcome="deny",
            reason_code="CONFIRMATION_INVALID",
        )
        await session.commit()
        raise GuardrailError(
            "CONFIRMATION_INVALID",
            "Confirmation ID is invalid or does not belong to this user.",
        )

    if confirmation.consumed_at is not None:
        raise ConflictError(
            "CONFIRMATION_USED",
            "This confirmation ID has already been used. Run preview_order again.",
        )

    if confirmation.expires_at <= current_time:
        raise GuardrailError(
            "CONFIRMATION_EXPIRED",
            "This confirmation ID has expired. Run preview_order again.",
        )

    if cart.version != confirmation.cart_version:
        raise ConflictError(
            "CART_MODIFIED_AFTER_PREVIEW",
            "Your cart changed after preview_order. Run preview_order again to confirm.",
        )

    current_address_hash = compute_address_hash(profile.address_text, profile.lat, profile.lng)
    if current_address_hash != confirmation.address_hash:
        raise ConflictError(
            "ADDRESS_MODIFIED_AFTER_PREVIEW",
            "Your delivery address changed after preview_order. Run preview_order again.",
        )

    if cart.restaurant_id is None:
        raise GuardrailError("CART_EMPTY", "Your cart is empty.")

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
        raise GuardrailError("CART_EMPTY", "Your cart is empty.")

    restaurant = rows[0][2]
    subtotal = 0
    max_prep = 0
    for cart_item, dish, rest in rows:
        try:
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
        except GuardrailError as exc:
            await record_audit(
                session,
                request_id=request_id,
                actor_user_id=user_id,
                event_type="order.place_denied",
                resource_type="dish",
                resource_id=dish.id,
                outcome="deny",
                reason_code=exc.code,
                metadata={"restaurant_id": rest.id},
            )
            await session.commit()
            raise
        subtotal += dish.price * cart_item.quantity
        max_prep = max(max_prep, dish.prep_minutes)

    if subtotal != confirmation.total_inr:
        raise ConflictError(
            "CART_MODIFIED_AFTER_PREVIEW",
            "Menu prices or cart totals changed after preview_order. Run preview_order again.",
        )

    if confirmation.requires_high_value_ack and not high_value_confirmed:
        confirmation.high_value_challenged_at = current_time
        await record_audit(
            session,
            request_id=request_id,
            actor_user_id=user_id,
            event_type="order.high_value_challenged",
            resource_type="order_confirmation",
            outcome="deny",
            reason_code="HIGH_VALUE_RECONFIRM_REQUIRED",
            metadata={"total_inr": subtotal},
        )
        await session.commit()
        raise GuardrailError(
            "HIGH_VALUE_RECONFIRM_REQUIRED",
            f"Order total ₹{subtotal} exceeds ₹{settings.high_value_threshold_inr}. "
            "Ask the user to confirm explicitly, then call place_order with "
            "high_value_confirmed=true.",
            details={
                "total_inr": subtotal,
                "threshold_inr": settings.high_value_threshold_inr,
            },
        )

    eta = calculate_eta_minutes(max_prep, restaurant.lat, restaurant.lng, profile.lat, profile.lng)
    confirmation.consumed_at = current_time
    if confirmation.requires_high_value_ack:
        confirmation.high_value_ack_at = current_time

    order_id = generate_order_id()
    address_snapshot = DeliveryAddressSnapshot(
        city=profile.city,
        address_text=profile.address_text,
        lat=profile.lat,
        lng=profile.lng,
    ).model_dump()

    order = Order(
        id=order_id,
        user_id=user_id,
        restaurant_id=restaurant.id,
        confirmation_hash=conf_hash,
        address_snapshot=address_snapshot,
        status="PLACED",
        subtotal_inr=subtotal,
        delivery_fee_inr=0,
        tax_inr=0,
        total_inr=subtotal,
        eta_minutes=eta,
        step_seconds=settings.simulator_step_seconds,
        placed_at=current_time,
        updated_at=current_time,
    )
    session.add(order)
    await session.flush()

    for cart_item, dish, _rest in rows:
        session.add(
            OrderItem(
                order_id=order_id,
                dish_id=dish.id,
                dish_name_snapshot=dish.name,
                unit_price_inr=dish.price,
                quantity=cart_item.quantity,
                veg_type_snapshot=dish.veg_type,
                jain_friendly_snapshot=dish.jain_friendly,
                spice_level_snapshot=dish.spice_level,
                allergens_snapshot=list(dish.allergens),
            )
        )

    session.add(
        OrderStatusEvent(
            order_id=order_id,
            status="PLACED",
            source="system",
            occurred_at=current_time,
        )
    )

    await session.execute(delete(CartItem).where(CartItem.user_id == user_id))
    cart.restaurant_id = None
    cart.version += 1

    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=user_id,
        event_type="order.placed",
        resource_type="order",
        resource_id=order_id,
        outcome="success",
        metadata={
            "restaurant_id": restaurant.id,
            "total_inr": subtotal,
            "high_value": confirmation.requires_high_value_ack,
        },
    )
    await session.commit()
    return await _build_order_out(session, order)


async def track_order(
    session: AsyncSession,
    user_id: uuid.UUID,
    order_id: str | None = None,
    *,
    now: datetime | None = None,
) -> OrderOut:
    """Lock the user's order, advance any due simulator steps, and return full status."""
    if order_id is None or not order_id.strip():
        order = (
            await session.execute(
                select(Order)
                .where(Order.user_id == user_id)
                .order_by(Order.placed_at.desc(), Order.id.desc())
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError("NO_ORDERS_FOUND", "You have not placed any orders yet.")
    else:
        norm_order_id = normalize_entity_id(order_id)
        order = (
            await session.execute(
                select(Order)
                .where(Order.id == norm_order_id, Order.user_id == user_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError("ORDER_NOT_FOUND", f"Order '{norm_order_id}' was not found.")

    changed = await advance_order_if_due(session, order, now=now)
    if changed:
        await session.commit()
    return await _build_order_out(session, order)


async def list_orders(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    limit: int = 20,
    now: datetime | None = None,
) -> list[OrderOut]:
    bounded = max(1, min(limit, 50))
    orders = list(
        (
            await session.execute(
                select(Order)
                .where(Order.user_id == user_id)
                .order_by(Order.placed_at.desc(), Order.id.desc())
                .limit(bounded)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    any_changed = False
    for order in orders:
        if await advance_order_if_due(session, order, now=now):
            any_changed = True
    if any_changed:
        await session.commit()

    return [await _build_order_out(session, order) for order in orders]


async def cancel_order(
    session: AsyncSession,
    user_id: uuid.UUID,
    order_id: str,
    *,
    reason: str | None = None,
    request_id: str = "internal",
    now: datetime | None = None,
) -> OrderOut:
    """Advance simulator state under FOR UPDATE lock first, then cancel if PLACED/ACCEPTED."""
    current_time = now or datetime.now(tz=UTC)
    norm_order_id = normalize_entity_id(order_id)
    order = (
        await session.execute(
            select(Order)
            .where(Order.id == norm_order_id, Order.user_id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if order is None:
        raise NotFoundError("ORDER_NOT_FOUND", f"Order '{norm_order_id}' was not found.")

    advanced = await advance_order_if_due(session, order, now=current_time)

    if order.status == "CANCELLED":
        if advanced:
            await session.commit()
        raise ConflictError("ORDER_ALREADY_CANCELLED", f"Order '{norm_order_id}' is cancelled.")

    if order.status not in CANCELLABLE_STATUSES:
        if advanced:
            await session.commit()
        raise ConflictError(
            "ORDER_NOT_CANCELLABLE",
            f"Order '{norm_order_id}' cannot be cancelled because it is already {order.status}.",
            details={"status": order.status},
        )

    cleaned_reason = reason.strip()[:200] if reason and reason.strip() else "Cancelled by user"
    order.status = "CANCELLED"
    order.cancelled_at = current_time
    order.cancel_reason = cleaned_reason
    order.updated_at = current_time

    await session.execute(
        pg_insert(OrderStatusEvent)
        .values(
            order_id=order.id,
            status="CANCELLED",
            source="user",
            occurred_at=current_time,
        )
        .on_conflict_do_nothing(constraint="uq_order_status_events_order_status")
    )
    await record_audit(
        session,
        request_id=request_id,
        actor_user_id=user_id,
        event_type="order.cancelled",
        resource_type="order",
        resource_id=order.id,
        outcome="success",
    )
    await session.commit()
    return await _build_order_out(session, order)
