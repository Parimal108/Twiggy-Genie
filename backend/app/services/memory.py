from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models import Dish, Order, OrderItem, Restaurant
from backend.app.schemas.common import find_untracked_allergens
from backend.app.schemas.profile import PastOrderUsualOut, PreferenceDishOut, PreferencesOut
from backend.app.services.guardrails import check_dish_compatibility
from backend.app.services.profile import get_profile_model


@dataclass(slots=True)
class _UsualGroup:
    count: int
    last_ordered_at: datetime
    restaurant_id: str
    items: list[tuple[str, int]]


async def get_user_preferences(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    limit: int = 3,
) -> PreferencesOut:
    """Compute top past orders ('your usual') and RE-CHECK every dish against current profile."""
    profile = await get_profile_model(session, user_id)
    untracked = find_untracked_allergens(list(profile.allergens))

    orders = list(
        (
            await session.execute(
                select(Order)
                .where(Order.user_id == user_id, Order.status != "CANCELLED")
                .order_by(Order.placed_at.desc())
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    if not orders:
        return PreferencesOut(usuals=[], untracked_allergens=untracked)

    order_ids = [o.id for o in orders]
    item_rows = list(
        (await session.execute(select(OrderItem).where(OrderItem.order_id.in_(order_ids))))
        .scalars()
        .all()
    )
    items_by_order: dict[str, list[OrderItem]] = defaultdict(list)
    for item in item_rows:
        items_by_order[item.order_id].append(item)

    groups: dict[tuple[str, tuple[tuple[str, int], ...]], _UsualGroup] = {}
    for order in orders:
        o_items = sorted(items_by_order.get(order.id, []), key=lambda i: i.dish_id)
        if not o_items:
            continue
        signature = (order.restaurant_id, tuple((i.dish_id, i.quantity) for i in o_items))
        existing = groups.get(signature)
        if existing is None:
            groups[signature] = _UsualGroup(
                count=1,
                last_ordered_at=order.placed_at,
                restaurant_id=order.restaurant_id,
                items=[(i.dish_id, i.quantity) for i in o_items],
            )
        else:
            existing.count += 1

    sorted_groups = sorted(
        groups.values(),
        key=lambda g: (-g.count, -g.last_ordered_at.timestamp()),
    )[: max(1, min(limit, 10))]

    all_rest_ids = {g.restaurant_id for g in sorted_groups}
    all_dish_ids = {dish_id for g in sorted_groups for dish_id, _qty in g.items}
    rest_map = {
        r.id: r
        for r in (
            await session.execute(select(Restaurant).where(Restaurant.id.in_(all_rest_ids)))
        )
        .scalars()
        .all()
    }
    dish_map = {
        d.id: d
        for d in (await session.execute(select(Dish).where(Dish.id.in_(all_dish_ids))))
        .scalars()
        .all()
    }

    usuals: list[PastOrderUsualOut] = []
    for group in sorted_groups:
        rest = rest_map.get(group.restaurant_id)
        if rest is None:
            continue
        pref_items: list[PreferenceDishOut] = []
        unsafe_reasons: list[str] = []
        estimated_total = 0

        for dish_id, qty in group.items:
            dish = dish_map.get(dish_id)
            if dish is None:
                continue
            check = check_dish_compatibility(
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
            if not check.allowed and check.message:
                unsafe_reasons.append(check.message)
            estimated_total += dish.price * qty
            pref_items.append(
                PreferenceDishOut(
                    dish_id=dish.id,
                    name=dish.name,
                    quantity=qty,
                    price=dish.price,
                    veg_type=dish.veg_type,
                    allergens=list(dish.allergens),
                    reorder_safe=check.allowed,
                    unsafe_reason=check.message,
                )
            )

        if not pref_items:
            continue

        usuals.append(
            PastOrderUsualOut(
                restaurant_id=rest.id,
                restaurant_name=rest.name,
                restaurant_is_open=rest.is_open,
                order_count=group.count,
                last_ordered_at=group.last_ordered_at,
                items=pref_items,
                estimated_total_inr=estimated_total,
                reorder_safe=rest.is_open and all(item.reorder_safe for item in pref_items),
                unsafe_reasons=unsafe_reasons,
            )
        )

    return PreferencesOut(usuals=usuals, untracked_allergens=untracked)
