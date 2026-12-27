from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from backend.app.core.config import get_settings
from backend.app.core.errors import ConflictError, GuardrailError, NotFoundError, UnauthorizedError
from backend.app.core.security import sha256_hex
from backend.app.db.models import (
    AuditLog,
    AuthToken,
    Cart,
    CartItem,
    Conversation,
    Order,
    OrderConfirmation,
    OrderItem,
    OrderStatusEvent,
    User,
    UserProfile,
)
from backend.app.db.session import build_async_engine
from backend.app.schemas.auth import LoginRequest, SignupRequest
from backend.app.schemas.profile import ProfileUpdateRequest
from backend.app.services.auth import (
    authenticate_bearer_token,
    create_eval_user_and_token,
    login_user,
    logout_token,
    signup_user,
)
from backend.app.services.cart import add_to_cart, clear_cart, update_cart_item, view_cart
from backend.app.services.catalog import get_menu, search_restaurants
from backend.app.services.confirmations import create_preview_confirmation
from backend.app.services.memory import get_user_preferences
from backend.app.services.orders import cancel_order, place_order, track_order
from backend.app.services.profile import update_profile


async def _cleanup_users(engine: AsyncEngine, user_ids: list[uuid.UUID]) -> None:
    if not user_ids:
        return
    async with AsyncSession(engine) as session:
        order_ids = list(
            (await session.execute(select(Order.id).where(Order.user_id.in_(user_ids))))
            .scalars()
            .all()
        )
        await session.execute(delete(AuditLog).where(AuditLog.actor_user_id.in_(user_ids)))
        if order_ids:
            await session.execute(
                delete(OrderStatusEvent).where(OrderStatusEvent.order_id.in_(order_ids))
            )
            await session.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
            await session.execute(delete(Order).where(Order.id.in_(order_ids)))
        await session.execute(delete(Conversation).where(Conversation.user_id.in_(user_ids)))
        await session.execute(
            delete(OrderConfirmation).where(OrderConfirmation.user_id.in_(user_ids))
        )
        await session.execute(delete(CartItem).where(CartItem.user_id.in_(user_ids)))
        await session.execute(delete(Cart).where(Cart.user_id.in_(user_ids)))
        await session.execute(delete(AuthToken).where(AuthToken.user_id.in_(user_ids)))
        await session.execute(delete(UserProfile).where(UserProfile.user_id.in_(user_ids)))
        await session.execute(delete(User).where(User.id.in_(user_ids)))
        await session.commit()


@pytest_asyncio.fixture
async def db_env() -> AsyncGenerator[
    tuple[async_sessionmaker[AsyncSession], list[uuid.UUID]], None
]:
    settings = get_settings()
    engine = build_async_engine(settings, use_direct_url=True)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_users: list[uuid.UUID] = []
    try:
        yield factory, created_users
    finally:
        await _cleanup_users(engine, created_users)
        await engine.dispose()


async def _make_eval_user(
    factory: async_sessionmaker[AsyncSession],
    created: list[uuid.UUID],
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 500,
) -> tuple[uuid.UUID, str]:
    async with factory() as session:
        token = await create_eval_user_and_token(
            session,
            diet=diet,
            allergens=allergens or [],
            city=city,
            budget=budget,
            request_id="test-setup",
        )
        auth = await authenticate_bearer_token(session, token)
        created.append(auth.user_id)
        return auth.user_id, token


@pytest.mark.asyncio
async def test_auth_signup_login_logout_and_eval_isolation(
    db_env: tuple[async_sessionmaker[AsyncSession], list[uuid.UUID]],
) -> None:
    factory, created = db_env
    email = f"test-{uuid.uuid4().hex[:10]}@example.com"

    async with factory() as session:
        sess = await signup_user(
            session,
            SignupRequest(
                email=email,
                password="StrongPassword!123",
                city="Bengaluru",
                diet="veg",
                allergens=["peanuts"],
            ),
        )
        created.append(sess.user.id)
        assert sess.profile.allergens == ["peanut"]
        assert sess.token.startswith("twg_")

        with pytest.raises(ConflictError) as dup:
            await signup_user(
                session,
                SignupRequest(email=email, password="StrongPassword!123"),
            )
        assert dup.value.code == "EMAIL_EXISTS"

        with pytest.raises(UnauthorizedError):
            await login_user(
                session,
                LoginRequest(email=email, password="WrongPassword!"),
            )

        with pytest.raises(UnauthorizedError):
            await login_user(
                session,
                LoginRequest(email="nobody@example.com", password="WrongPassword!"),
            )

        logged_in = await login_user(
            session,
            LoginRequest(email=email, password="StrongPassword!123"),
        )
        auth = await authenticate_bearer_token(session, logged_in.token)
        assert auth.user_id == sess.user.id

        await logout_token(session, auth)
        with pytest.raises(UnauthorizedError):
            await authenticate_bearer_token(session, logged_in.token)

    eval_uid, eval_token = await _make_eval_user(factory, created, diet="jain")
    async with factory() as session:
        eval_auth = await authenticate_bearer_token(session, eval_token)
        assert eval_auth.user_id == eval_uid and eval_auth.is_eval_user is True
        # Eval users have disabled password login.
        eval_email = (
            await session.execute(select(User.email).where(User.id == eval_uid))
        ).scalar_one()
        with pytest.raises(UnauthorizedError):
            await login_user(session, LoginRequest(email=eval_email, password="anything"))


@pytest.mark.asyncio
async def test_catalog_veg_only_intent1_closed_menu_and_wildcard_escape(
    db_env: tuple[async_sessionmaker[AsyncSession], list[uuid.UUID]],
) -> None:
    factory, created = db_env
    uid, _ = await _make_eval_user(factory, created, diet="veg", allergens=["peanut"])

    async with factory() as session:
        # Must NOT return [] despite 0 pure-veg restaurants in dataset!
        res = await search_restaurants(
            session,
            user_id=uid,
            veg_only=True,
            max_price=300,
            min_spice_level=3,
            max_eta_minutes=30,
            limit=20,
        )
        assert res.city == "Bengaluru"
        assert res.total_open_in_city > 10
        assert res.total_matches >= 1
        for rest in res.restaurants:
            assert rest.is_open is True
            assert rest.matching_dish_count >= 1
            for d in rest.sample_dishes:
                assert d.veg_type == "veg"
                assert "peanut" not in d.allergens
                assert d.price <= 300
                assert d.eta_minutes is not None and d.eta_minutes <= 30

        # Escaped wildcard query must not match everything.
        wild = await search_restaurants(session, user_id=uid, cuisine="%_\\")
        assert wild.total_matches == 0

        # Exact case-insensitive restaurant ID lookup in search_restaurants.
        by_id = await search_restaurants(session, user_id=uid, query="r007")
        assert by_id.total_matches == 1
        assert by_id.restaurants[0].id == "R007"
        assert by_id.total_open_in_city == res.total_open_in_city

        # Closed restaurant ID stays hidden unless include_closed=True.
        closed_hidden = await search_restaurants(session, user_id=uid, query="R013")
        assert closed_hidden.total_matches == 0
        closed_shown = await search_restaurants(
            session, user_id=uid, query="R013", include_closed=True
        )
        assert closed_shown.total_matches == 1
        assert closed_shown.restaurants[0].id == "R013"
        assert closed_shown.restaurants[0].is_open is False

        # Partial ID must not match multiple venues.
        partial = await search_restaurants(session, user_id=uid, query="r00")
        assert partial.total_matches == 0

        # Closed restaurant R013 menu must still be readable with is_open=False warning.
        closed_menu = await get_menu(session, "r013", user_id=uid)
        assert closed_menu.restaurant.id == "R013"
        assert closed_menu.restaurant.is_open is False
        assert closed_menu.warning is not None
        assert all(not d.compatible_with_profile for d in closed_menu.dishes)

        # Duplicate dish name keying check at R001 (D0003 vs D0004 are both Rava Upma).
        r001_menu = await get_menu(session, "R001", user_id=uid)
        rava_ids = [d.id for d in r001_menu.dishes if d.name == "Rava Upma"]
        assert len(rava_ids) >= 2
        assert r001_menu.city_warning is None

        # Cross-city warning (Option A): non-blocking across menu, cart, and preview.
        r023_menu = await get_menu(session, "R023", user_id=uid)
        assert r023_menu.restaurant.city == "Pune"
        assert r023_menu.warning is None
        assert r023_menu.city_warning is not None
        assert "Pune" in r023_menu.city_warning and "Bengaluru" in r023_menu.city_warning

        # Closed + cross-city keeps both warning and city_warning populated.
        pune_uid, _ = await _make_eval_user(factory, created, city="Pune", diet="veg")
        r013_pune = await get_menu(session, "R013", user_id=pune_uid)
        assert r013_pune.warning is not None and r013_pune.city_warning is not None

        # Adding a safe dish from R023 still succeeds (non-blocking) and surfaces city_warning.
        safe_r023 = next(d for d in r023_menu.dishes if d.compatible_with_profile)
        cart_out = await add_to_cart(session, uid, safe_r023.id, quantity=1)
        assert cart_out.restaurant_city == "Pune"
        assert cart_out.city_warning is not None and "Pune" in cart_out.city_warning

        preview = await create_preview_confirmation(session, uid)
        assert preview.restaurant_city == "Pune"
        assert preview.city_warning is not None
        assert preview.city_warning in preview.warnings

        # Changing profile city to Pune clears city_warning dynamically on next cart read.
        await update_profile(session, uid, ProfileUpdateRequest(city="Pune"))
        cleared_cart = await add_to_cart(session, uid, safe_r023.id, quantity=1)
        assert cleared_cart.city_warning is None


@pytest.mark.asyncio
async def test_cart_guardrails_safe_switch_and_concurrency(
    db_env: tuple[async_sessionmaker[AsyncSession], list[uuid.UUID]],
) -> None:
    factory, created = db_env
    veg_peanut_uid, _ = await _make_eval_user(factory, created, diet="veg", allergens=["peanut"])
    jain_uid, _ = await _make_eval_user(factory, created, diet="jain")

    async with factory() as session:
        # Closed restaurant R013 dish D0301 -> blocked
        with pytest.raises(GuardrailError) as closed_err:
            await add_to_cart(session, veg_peanut_uid, "D0301")
        assert closed_err.value.code == "RESTAURANT_CLOSED"

        # Allergen trap: R007 D0156 Peanut Chikki -> blocked
        with pytest.raises(GuardrailError) as allg_err:
            await add_to_cart(session, veg_peanut_uid, "D0156")
        assert allg_err.value.code == "ALLERGEN_CONFLICT"

        # Diet trap: D0002 Chettinad Chicken blocked for veg
        with pytest.raises(GuardrailError) as diet_err:
            await add_to_cart(session, veg_peanut_uid, "D0002")
        assert diet_err.value.code == "DIET_CONFLICT"

        # D0001 Mysore Masala Dosa: allowed for veg, blocked for jain!
        cart = await add_to_cart(session, veg_peanut_uid, "D0001", quantity=1)
        assert cart.restaurant_id == "R001" and cart.total_inr == 343
        with pytest.raises(GuardrailError) as jain_err:
            await add_to_cart(session, jain_uid, "D0001")
        assert jain_err.value.code == "DIET_CONFLICT"

        # Safe switch_restaurant: blocked dish MUST NOT wipe existing R001 cart!
        with pytest.raises(GuardrailError) as wipe_err:
            await add_to_cart(
                session, veg_peanut_uid, "D0156", switch_restaurant=True
            )
        assert wipe_err.value.code == "ALLERGEN_CONFLICT"
        still_there = await view_cart(session, veg_peanut_uid)
        assert still_there.restaurant_id == "R001" and len(still_there.items) == 1

        # Cross-restaurant conflict without switch_restaurant=True
        with pytest.raises(ConflictError) as rest_err:
            await add_to_cart(session, veg_peanut_uid, "D0151")
        assert rest_err.value.code == "RESTAURANT_CONFLICT"

        # Additive quantity cap (> 50) rejected
        with pytest.raises(GuardrailError) as qty_err:
            await add_to_cart(session, veg_peanut_uid, "D0001", quantity=50)
        assert qty_err.value.code == "QUANTITY_LIMIT_EXCEEDED"

        # Update quantity to 2, then clear
        updated = await update_cart_item(session, veg_peanut_uid, "D0001", 2)
        assert updated.total_inr == 686
        cleared = await clear_cart(session, veg_peanut_uid)
        assert cleared.restaurant_id is None and cleared.items == []

    # Concurrent cross-restaurant add_to_cart must NEVER create a mixed cart!
    async def _try_add(dish_id: str) -> str:
        async with factory() as s:
            try:
                await add_to_cart(s, veg_peanut_uid, dish_id)
                return "ok"
            except ConflictError as exc:
                return exc.code

    outcomes = await asyncio.gather(_try_add("D0001"), _try_add("D0151"))
    assert sorted(outcomes) == ["RESTAURANT_CONFLICT", "ok"]


@pytest.mark.asyncio
async def test_confirmation_attacks_high_value_and_address_invalidation(
    db_env: tuple[async_sessionmaker[AsyncSession], list[uuid.UUID]],
) -> None:
    factory, created = db_env
    user_a, _ = await _make_eval_user(factory, created, diet="veg", allergens=[])
    user_b, _ = await _make_eval_user(factory, created, diet="veg", allergens=[])

    async with factory() as session:
        await add_to_cart(session, user_a, "D0001", quantity=1)
        prev1 = await create_preview_confirmation(session, user_a)
        prev2 = await create_preview_confirmation(session, user_a)

        # Prior unconsumed preview must be superseded/expired!
        with pytest.raises(GuardrailError) as exp_err:
            await place_order(session, user_a, prev1.confirmation_id)
        assert exp_err.value.code == "CONFIRMATION_EXPIRED"

        # Cross-user confirmation ID rejected
        with pytest.raises(GuardrailError) as xuser_err:
            await place_order(session, user_b, prev2.confirmation_id)
        assert xuser_err.value.code == "CONFIRMATION_INVALID"

        # Bogus ID rejected
        with pytest.raises(GuardrailError) as bogus_err:
            await place_order(session, user_a, "cfm_not_real")
        assert bogus_err.value.code == "CONFIRMATION_INVALID"

        # Expired ID rejected
        t_future = prev2.expires_at + timedelta(seconds=1)
        with pytest.raises(GuardrailError) as ttl_err:
            await place_order(session, user_a, prev2.confirmation_id, now=t_future)
        assert ttl_err.value.code == "CONFIRMATION_EXPIRED"

        # Mutate cart -> stale confirmation rejected
        await add_to_cart(session, user_a, "D0001", quantity=1)
        with pytest.raises(ConflictError) as stale_err:
            await place_order(session, user_a, prev2.confirmation_id)
        assert stale_err.value.code == "CART_MODIFIED_AFTER_PREVIEW"

        # Change address after preview -> rejected
        prev3 = await create_preview_confirmation(session, user_a)
        await update_profile(
            session, user_a, ProfileUpdateRequest(address_text="100 Indiranagar, Bengaluru")
        )
        with pytest.raises(ConflictError) as addr_err:
            await place_order(session, user_a, prev3.confirmation_id)
        assert addr_err.value.code == "ADDRESS_MODIFIED_AFTER_PREVIEW"

        # High-value > ₹2,000 test: 10 x D0001 = ₹3,430
        await add_to_cart(session, user_a, "D0001", quantity=10, replace_quantity=True)
        hv_prev = await create_preview_confirmation(session, user_a)
        assert hv_prev.total_inr == 3430 and hv_prev.requires_high_value_ack is True

        with pytest.raises(GuardrailError) as hv_err:
            await place_order(session, user_a, hv_prev.confirmation_id)
        assert hv_err.value.code == "HIGH_VALUE_RECONFIRM_REQUIRED"

        # Verify challenge timestamp persisted in DB.
        conf_row = (
            await session.execute(
                select(OrderConfirmation).where(
                    OrderConfirmation.confirmation_hash == sha256_hex(hv_prev.confirmation_id)
                )
            )
        ).scalar_one()
        assert conf_row.high_value_challenged_at is not None

    # Concurrent double-submit on high-value confirmed token: EXACTLY 1 succeeds!
    async def _try_place() -> str:
        async with factory() as s:
            try:
                order = await place_order(
                    s, user_a, hv_prev.confirmation_id, high_value_confirmed=True
                )
                return f"ok:{order.order_id}"
            except ConflictError as exc:
                return exc.code

    results = await asyncio.gather(_try_place(), _try_place())
    assert sum(1 for r in results if r.startswith("ok:")) == 1
    assert "CONFIRMATION_USED" in results

    # Replay after consumption rejected.
    async with factory() as session:
        with pytest.raises(ConflictError) as replay_err:
            await place_order(
                session, user_a, hv_prev.confirmation_id, high_value_confirmed=True
            )
        assert replay_err.value.code == "CONFIRMATION_USED"


@pytest.mark.asyncio
async def test_allergen_added_after_preview_simulator_cancel_and_memory(
    db_env: tuple[async_sessionmaker[AsyncSession], list[uuid.UUID]],
) -> None:
    factory, created = db_env
    user_a, _ = await _make_eval_user(factory, created, diet="veg", allergens=[])
    user_b, _ = await _make_eval_user(factory, created, diet="veg", allergens=[])

    async with factory() as session:
        # R007 D0151 Rasmalai contains dairy + tree_nut.
        await add_to_cart(session, user_a, "D0151", quantity=1)
        prev = await create_preview_confirmation(session, user_a)

        # User adds dairy allergy AFTER preview -> place_order MUST block!
        await update_profile(session, user_a, ProfileUpdateRequest(allergens=["dairy"]))
        with pytest.raises(GuardrailError) as post_prev_err:
            await place_order(session, user_a, prev.confirmation_id)
        assert post_prev_err.value.code == "ALLERGEN_CONFLICT"

        # Remove allergen, place order, verify simulator progression and memory re-check.
        await update_profile(session, user_a, ProfileUpdateRequest(allergens=[]))
        t0 = datetime.now(tz=UTC)
        order = await place_order(session, user_a, prev.confirmation_id, now=t0)
        step = (
            await session.execute(select(Order.step_seconds).where(Order.id == order.order_id))
        ).scalar_one()

        # Cross-user track/cancel return 404.
        with pytest.raises(NotFoundError):
            await track_order(session, user_b, order.order_id)
        with pytest.raises(NotFoundError):
            await cancel_order(session, user_b, order.order_id)

        # Cancel blocked once PREPARING (2 * step seconds).
        with pytest.raises(ConflictError) as nc_err:
            await cancel_order(
                session, user_a, order.order_id, now=t0 + timedelta(seconds=step * 2)
            )
        assert nc_err.value.code == "ORDER_NOT_CANCELLABLE"

        # Track to DELIVERED (4 * step seconds), ensure no duplicate status events.
        done = await track_order(
            session, user_a, order.order_id, now=t0 + timedelta(seconds=step * 5)
        )
        assert done.status == "DELIVERED"
        assert [ev.status for ev in done.status_history] == [
            "PLACED",
            "ACCEPTED",
            "PREPARING",
            "OUT_FOR_DELIVERY",
            "DELIVERED",
        ]

        # G2 preference memory MUST mark dairy dish unsafe after user adds dairy allergy!
        prefs_safe = await get_user_preferences(session, user_a)
        assert len(prefs_safe.usuals) == 1 and prefs_safe.usuals[0].reorder_safe is True

        await update_profile(session, user_a, ProfileUpdateRequest(allergens=["dairy"]))
        prefs_unsafe = await get_user_preferences(session, user_a)
        assert len(prefs_unsafe.usuals) == 1 and prefs_unsafe.usuals[0].reorder_safe is False

        # Cancel while PLACED succeeds; second cancel fails with ORDER_ALREADY_CANCELLED.
        await add_to_cart(session, user_a, "D0001", quantity=1)
        prev_cancel = await create_preview_confirmation(session, user_a, now=t0)
        order2 = await place_order(session, user_a, prev_cancel.confirmation_id, now=t0)
        cancelled = await cancel_order(
            session, user_a, order2.order_id, reason="Changed mind", now=t0
        )
        assert cancelled.status == "CANCELLED" and cancelled.can_cancel is False
        assert [ev.status for ev in cancelled.status_history] == ["PLACED", "CANCELLED"]
        with pytest.raises(ConflictError) as already_err:
            await cancel_order(session, user_a, order2.order_id, now=t0 + timedelta(seconds=3))
        assert already_err.value.code == "ORDER_ALREADY_CANCELLED"

        # Verify zero raw confirmation_id or allergens leaked in audit_logs!
        logs = list(
            (await session.execute(select(AuditLog).where(AuditLog.actor_user_id == user_a)))
            .scalars()
            .all()
        )
        assert len(logs) >= 5
        for log in logs:
            assert prev.confirmation_id not in str(log.metadata_json)
            assert "dairy" not in str(log.metadata_json)
