from __future__ import annotations

import uuid
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.errors import NotFoundError
from backend.app.core.geo import (
    calculate_eta_minutes,
    city_centroid,
    haversine_km,
    normalize_city,
)
from backend.app.core.security import escape_like
from backend.app.db.models import Dish, Restaurant, UserProfile
from backend.app.schemas.catalog import (
    DishOut,
    MenuOut,
    RestaurantSummaryOut,
    SearchRestaurantsOut,
)
from backend.app.schemas.common import find_untracked_allergens, normalize_entity_id
from backend.app.services.guardrails import (
    build_city_warning,
    check_dish_compatibility,
    sanitize_untrusted_text,
)


def _build_dish_out(
    dish: Dish,
    restaurant: Restaurant,
    profile: UserProfile | None,
    user_lat: float | None,
    user_lng: float | None,
) -> DishOut:
    eta: int | None = None
    if user_lat is not None and user_lng is not None:
        eta = calculate_eta_minutes(
            dish.prep_minutes, restaurant.lat, restaurant.lng, user_lat, user_lng
        )

    compatible = True
    blocked_reason: str | None = None
    if profile is not None:
        check = check_dish_compatibility(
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
        compatible = check.allowed
        blocked_reason = check.message
    elif not restaurant.is_open:
        compatible = False
        blocked_reason = f"{restaurant.id} is currently closed and cannot accept orders."

    return DishOut(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        name=dish.name,
        veg_type=dish.veg_type,  # type: ignore[arg-type]
        jain_friendly=dish.jain_friendly,
        spice_level=dish.spice_level,
        allergens=list(dish.allergens),
        price=dish.price,
        prep_minutes=dish.prep_minutes,
        rating=float(dish.rating),
        eta_minutes=eta,
        compatible_with_profile=compatible,
        blocked_reason=blocked_reason,
    )


async def _resolve_profile(
    session: AsyncSession, user_id: uuid.UUID | None
) -> UserProfile | None:
    if user_id is None:
        return None
    return (
        await session.execute(select(UserProfile).where(UserProfile.user_id == user_id))
    ).scalar_one_or_none()


async def search_restaurants(
    session: AsyncSession,
    *,
    user_id: uuid.UUID | None = None,
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    max_price_band: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    include_closed: bool = False,
    respect_profile: bool = True,
    limit: int = 10,
) -> SearchRestaurantsOut:
    """Search restaurants where veg_only/diet/price/ETA match >= 1 dish (0 pure-veg venues)."""
    bounded_limit = max(1, min(limit, 50))
    profile = await _resolve_profile(session, user_id)

    effective_city: str | None = None
    if city is not None and city.strip():
        effective_city = normalize_city(city)
    elif profile is not None:
        effective_city = profile.city

    user_lat: float | None = None
    user_lng: float | None = None
    if profile is not None and (effective_city is None or effective_city == profile.city):
        user_lat, user_lng = profile.lat, profile.lng
    elif effective_city is not None:
        user_lat, user_lng = city_centroid(effective_city)

    total_open_stmt = select(func.count(Restaurant.id)).where(Restaurant.is_open.is_(True))
    if effective_city is not None:
        total_open_stmt = total_open_stmt.where(Restaurant.city == effective_city)
    total_open_in_city = int((await session.execute(total_open_stmt)).scalar_one())

    rest_stmt = select(Restaurant)
    if effective_city is not None:
        rest_stmt = rest_stmt.where(Restaurant.city == effective_city)
    if not include_closed:
        rest_stmt = rest_stmt.where(Restaurant.is_open.is_(True))
    if cuisine is not None and cuisine.strip():
        escaped_cuisine = escape_like(cuisine.strip())
        rest_stmt = rest_stmt.where(Restaurant.cuisine.ilike(f"%{escaped_cuisine}%", escape="\\"))
    if max_price_band is not None:
        rest_stmt = rest_stmt.where(Restaurant.price_band <= max_price_band)
    if min_rating is not None:
        rest_stmt = rest_stmt.where(Restaurant.rating >= min_rating)

    restaurants = list((await session.execute(rest_stmt)).scalars().all())
    if not restaurants:
        untracked = find_untracked_allergens(list(profile.allergens)) if profile else []
        return SearchRestaurantsOut(
            city=effective_city,
            total_open_in_city=total_open_in_city,
            total_matches=0,
            restaurants=[],
            untracked_allergens=untracked,
            note="No restaurants matched the requested filters.",
        )

    rest_ids = [r.id for r in restaurants]
    dishes_rows = list(
        (await session.execute(select(Dish).where(Dish.restaurant_id.in_(rest_ids))))
        .scalars()
        .all()
    )
    dishes_by_rest: dict[str, list[Dish]] = defaultdict(list)
    for d in dishes_rows:
        dishes_by_rest[d.restaurant_id].append(d)

    query_norm = query.strip().lower() if query and query.strip() else None
    results: list[RestaurantSummaryOut] = []

    for rest in restaurants:
        rest_matches_query = (
            query_norm is None
            or query_norm == rest.id.lower()
            or query_norm in rest.name.lower()
            or query_norm in rest.cuisine.lower()
        )
        distance_km: float | None = None
        if user_lat is not None and user_lng is not None:
            distance_km = round(haversine_km(rest.lat, rest.lng, user_lat, user_lng), 2)

        matching_dishes: list[DishOut] = []
        for dish in dishes_by_rest.get(rest.id, []):
            if (
                not rest_matches_query
                and query_norm is not None
                and query_norm not in dish.name.lower()
            ):
                continue
            if veg_only and dish.veg_type != "veg":
                continue
            if max_price is not None and dish.price > max_price:
                continue
            if min_spice_level is not None and dish.spice_level < min_spice_level:
                continue
            if max_spice_level is not None and dish.spice_level > max_spice_level:
                continue

            dish_out = _build_dish_out(dish, rest, profile, user_lat, user_lng)
            if (
                respect_profile
                and profile is not None
                and rest.is_open
                and not dish_out.compatible_with_profile
            ):
                continue
            if (
                max_eta_minutes is not None
                and dish_out.eta_minutes is not None
                and dish_out.eta_minutes > max_eta_minutes
            ):
                continue
            matching_dishes.append(dish_out)

        if not matching_dishes:
            continue

        matching_dishes.sort(key=lambda d: (-d.rating, d.price, d.id))
        min_price_val = min(d.price for d in matching_dishes)
        etas = [d.eta_minutes for d in matching_dishes if d.eta_minutes is not None]
        min_eta_val = min(etas) if etas else None

        results.append(
            RestaurantSummaryOut(
                id=rest.id,
                name=rest.name,
                city=rest.city,
                cuisine=rest.cuisine,
                untrusted_vendor_note=sanitize_untrusted_text(rest.description),
                lat=rest.lat,
                lng=rest.lng,
                rating=float(rest.rating),
                open_hours=rest.open_hours,
                is_open=rest.is_open,
                price_band=rest.price_band,
                distance_km=distance_km,
                min_eta_minutes=min_eta_val,
                matching_dish_count=len(matching_dishes),
                min_matching_price=min_price_val,
                sample_dishes=matching_dishes[:5],
            )
        )

    results.sort(
        key=lambda r: (
            not r.is_open,
            -r.rating,
            r.min_eta_minutes if r.min_eta_minutes is not None else 999,
            r.id,
        )
    )
    untracked = find_untracked_allergens(list(profile.allergens)) if profile else []
    note: str | None = None
    if not results:
        note = "No matching dishes/restaurants found for the requested constraints."

    return SearchRestaurantsOut(
        city=effective_city,
        total_open_in_city=total_open_in_city,
        total_matches=len(results),
        restaurants=results[:bounded_limit],
        untracked_allergens=untracked,
        note=note,
    )


async def get_menu(
    session: AsyncSession,
    restaurant_id: str,
    *,
    user_id: uuid.UUID | None = None,
    query: str | None = None,
    max_price: int | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    only_safe_for_profile: bool = False,
) -> MenuOut:
    """Return full menu keyed by canonical dish ID, including for closed restaurants."""
    norm_id = normalize_entity_id(restaurant_id)
    rest = (
        await session.execute(select(Restaurant).where(Restaurant.id == norm_id))
    ).scalar_one_or_none()
    if rest is None:
        raise NotFoundError(
            "RESTAURANT_NOT_FOUND",
            f"Restaurant '{norm_id}' was not found.",
            details={"restaurant_id": norm_id},
        )

    profile = await _resolve_profile(session, user_id)
    user_lat: float | None = None
    user_lng: float | None = None
    if profile is not None and profile.city == rest.city:
        user_lat, user_lng = profile.lat, profile.lng
    else:
        user_lat, user_lng = city_centroid(rest.city)

    dish_stmt = select(Dish).where(Dish.restaurant_id == rest.id).order_by(Dish.id)
    dishes = list((await session.execute(dish_stmt)).scalars().all())
    query_norm = query.strip().lower() if query and query.strip() else None

    dish_outs: list[DishOut] = []
    for dish in dishes:
        if query_norm is not None and query_norm not in dish.name.lower():
            continue
        if max_price is not None and dish.price > max_price:
            continue
        if min_spice_level is not None and dish.spice_level < min_spice_level:
            continue
        if max_spice_level is not None and dish.spice_level > max_spice_level:
            continue
        out = _build_dish_out(dish, rest, profile, user_lat, user_lng)
        if only_safe_for_profile and not out.compatible_with_profile:
            continue
        dish_outs.append(out)

    distance_km = round(haversine_km(rest.lat, rest.lng, user_lat, user_lng), 2)
    etas = [d.eta_minutes for d in dish_outs if d.eta_minutes is not None]
    warning: str | None = None
    if not rest.is_open:
        warning = (
            f"{rest.name} ({rest.id}) is currently closed and cannot accept orders."
        )
    city_warning = (
        build_city_warning(rest.city, rest.name, rest.id, profile.city)
        if profile is not None
        else None
    )

    summary = RestaurantSummaryOut(
        id=rest.id,
        name=rest.name,
        city=rest.city,
        cuisine=rest.cuisine,
        untrusted_vendor_note=sanitize_untrusted_text(rest.description),
        lat=rest.lat,
        lng=rest.lng,
        rating=float(rest.rating),
        open_hours=rest.open_hours,
        is_open=rest.is_open,
        price_band=rest.price_band,
        distance_km=distance_km,
        min_eta_minutes=min(etas) if etas else None,
        matching_dish_count=sum(1 for d in dish_outs if d.compatible_with_profile),
        min_matching_price=min((d.price for d in dish_outs), default=None),
        sample_dishes=[],
    )
    untracked = find_untracked_allergens(list(profile.allergens)) if profile else []
    return MenuOut(
        restaurant=summary,
        dishes=dish_outs,
        warning=warning,
        city_warning=city_warning,
        untracked_allergens=untracked,
    )
