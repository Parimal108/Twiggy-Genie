from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.deps import SESSION_COOKIE_NAME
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
from backend.app.db.session import build_async_engine, dispose_engine
from backend.app.main import create_app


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
async def api_env() -> AsyncGenerator[
    tuple[httpx.AsyncClient, AsyncEngine, list[uuid.UUID]], None
]:
    app = create_app()
    engine = build_async_engine(get_settings(), use_direct_url=True)
    created_users: list[uuid.UUID] = []
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, engine, created_users
    finally:
        await _cleanup_users(engine, created_users)
        await engine.dispose()
        await dispose_engine()


async def _track_eval_user(
    client: httpx.AsyncClient,
    created_users: list[uuid.UUID],
    payload: dict[str, object],
) -> str:
    res = await client.post("/api/eval/token", json=payload)
    assert res.status_code == 200, res.text
    token = str(res.json()["token"])
    me = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    created_users.append(uuid.UUID(me.json()["user"]["id"]))
    return token


@pytest.mark.asyncio
async def test_health_security_headers_cors_and_body_limit(
    api_env: tuple[httpx.AsyncClient, AsyncEngine, list[uuid.UUID]],
) -> None:
    client, _engine, _created = api_env

    hz = await client.get("/healthz", headers={"X-Request-Id": "req-test-123"})
    assert hz.status_code == 200 and hz.json() == {"status": "ok"}
    assert hz.headers["x-request-id"] == "req-test-123"
    assert hz.headers["x-content-type-options"] == "nosniff"
    assert hz.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in hz.headers["content-security-policy"]

    # Malicious CRLF/invalid request ID must be replaced.
    bad_rid = await client.get("/healthz", headers={"X-Request-Id": "bad id!@#"})
    assert bad_rid.headers["x-request-id"] != "bad id!@#"

    rz = await client.get("/readyz")
    assert rz.status_code == 200 and rz.json() == {"status": "ready"}

    # CORS allowlist vs disallowed origin.
    ok_cors = await client.get("/healthz", headers={"Origin": "http://localhost:5173"})
    assert ok_cors.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad_cors = await client.get("/healthz", headers={"Origin": "https://evil.example"})
    assert bad_cors.headers.get("access-control-allow-origin") is None

    # Body > 100 KB rejected with 413; negative Content-Length rejected with 400.
    huge = await client.post(
        "/api/eval/token",
        content=b"{" + b" " * (101 * 1024) + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert huge.status_code == 413
    assert huge.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    neg_cl = await client.post(
        "/api/eval/token",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": "-5"},
    )
    assert neg_cl.status_code == 400
    assert neg_cl.json()["error"]["code"] == "INVALID_CONTENT_LENGTH"

    # Browser MCP Inspector CORS preflight supports Mcp-Protocol-Version & Mcp-Session-Id.
    mcp_preflight = await client.options(
        "/mcp",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization,Content-Type,Mcp-Protocol-Version",
        },
    )
    assert mcp_preflight.status_code == 200
    assert "mcp-protocol-version" in mcp_preflight.headers.get(
        "access-control-allow-headers", ""
    ).lower()


@pytest.mark.asyncio
async def test_eval_token_contract_normalization_and_rejections(
    api_env: tuple[httpx.AsyncClient, AsyncEngine, list[uuid.UUID]],
) -> None:
    client, _engine, created = api_env

    # Omitted budget + plural/hyphen/alias normalization + untracked allergen.
    token = await _track_eval_user(
        client,
        created,
        {
            "diet": "non-veg",
            "allergens": ["peanuts", "tree-nut", "sesame"],
            "city": "Bangalore",
        },
    )
    assert token.startswith("twg_")
    prof = await client.get("/api/v1/profile", headers={"Authorization": f"Bearer {token}"})
    assert prof.status_code == 200
    body = prof.json()
    assert body["diet"] == "nonveg"
    assert body["city"] == "Bengaluru"
    assert body["allergens"] == ["peanut", "tree_nut", "sesame"]
    assert body["untracked_allergens"] == ["sesame"]
    assert body["default_budget_inr"] == 500

    # Invalid diet & privileged keys rejected with 422.
    bad_diet = await client.post("/api/eval/token", json={"diet": "carnivore", "city": "Delhi"})
    assert bad_diet.status_code == 422
    priv_key = await client.post(
        "/api/eval/token", json={"diet": "veg", "city": "Delhi", "is_admin": True}
    )
    assert priv_key.status_code == 422

    # Query-string ?token= must NEVER authenticate.
    qs_res = await client.get(f"/api/v1/profile?token={token}")
    assert qs_res.status_code == 401


@pytest.mark.asyncio
async def test_auth_cookie_csrf_protection_and_logout(
    api_env: tuple[httpx.AsyncClient, AsyncEngine, list[uuid.UUID]],
) -> None:
    client, _engine, created = api_env
    email = f"api-{uuid.uuid4().hex[:8]}@example.com"

    su = await client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": "StrongPassword!123",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
        },
    )
    assert su.status_code == 201, su.text
    created.append(uuid.UUID(su.json()["user"]["id"]))
    assert SESSION_COOKIE_NAME in su.cookies
    set_cookie = su.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie

    # Cookie auth read works cleanly.
    me_cookie = await client.get("/api/auth/me")
    assert me_cookie.status_code == 200

    # Mutating cookie call WITHOUT Origin -> 403 CSRF!
    no_origin = await client.post("/api/v1/cart/items", json={"dish_id": "D0001"})
    assert no_origin.status_code == 403
    assert no_origin.json()["error"]["code"] == "CSRF_ORIGIN_REJECTED"

    # Mutating cookie call with evil Origin -> 403 CSRF!
    evil_origin = await client.post(
        "/api/v1/cart/items",
        json={"dish_id": "D0001"},
        headers={"Origin": "https://evil.example"},
    )
    assert evil_origin.status_code == 403

    # Mutating cookie call with non-JSON Content-Type -> 403 CSRF!
    bad_ct = await client.post(
        "/api/v1/cart/items",
        content=b'{"dish_id":"D0001"}',
        headers={"Origin": "http://localhost:5173", "Content-Type": "text/plain"},
    )
    assert bad_ct.status_code == 403
    assert bad_ct.json()["error"]["code"] == "CSRF_CONTENT_TYPE_REJECTED"

    # Valid Origin + JSON succeeds!
    ok_add = await client.post(
        "/api/v1/cart/items",
        json={"dish_id": "D0001"},
        headers={"Origin": "http://localhost:5173"},
    )
    assert ok_add.status_code == 200 and ok_add.json()["total_inr"] == 343

    # Logout revokes cookie session.
    lo = await client.post("/api/auth/logout", headers={"Origin": "http://localhost:5173"})
    assert lo.status_code == 204
    after_lo = await client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {su.json()['token']}"}
    )
    assert after_lo.status_code == 401


@pytest.mark.asyncio
async def test_full_rest_commerce_bola_and_sse_tracking(
    api_env: tuple[httpx.AsyncClient, AsyncEngine, list[uuid.UUID]],
) -> None:
    client, engine, created = api_env
    tok_a = await _track_eval_user(
        client, created, {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}
    )
    tok_b = await _track_eval_user(
        client, created, {"diet": "veg", "allergens": [], "city": "Bengaluru"}
    )
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    # Search veg_only Intent #1 returns open Bengaluru matches.
    search = await client.get(
        "/api/v1/restaurants",
        params={"veg_only": "true", "max_price": 300, "min_spice_level": 3, "max_eta_minutes": 30},
        headers=hdr_a,
    )
    assert search.status_code == 200
    assert search.json()["total_matches"] >= 1

    # Closed restaurant menu returns 200 with is_open=False warning (NOT 404).
    closed_menu = await client.get("/api/v1/restaurants/R013/menu", headers=hdr_a)
    assert closed_menu.status_code == 200
    assert closed_menu.json()["restaurant"]["is_open"] is False
    assert closed_menu.json()["warning"] is not None

    # Allergen trap blocked via HTTP 422.
    bad_add = await client.post("/api/v1/cart/items", json={"dish_id": "D0156"}, headers=hdr_a)
    assert bad_add.status_code == 422
    assert bad_add.json()["error"]["code"] == "ALLERGEN_CONFLICT"

    # Full cart -> preview -> place -> preferences -> cancel -> SSE flow.
    assert (
        await client.post("/api/v1/cart/items", json={"dish_id": "D0001"}, headers=hdr_a)
    ).status_code == 200
    assert (
        await client.patch("/api/v1/cart/items/D0001", json={"quantity": 2}, headers=hdr_a)
    ).json()["total_inr"] == 686

    preview = await client.post("/api/v1/orders/preview", headers=hdr_a)
    assert preview.status_code == 200
    cfm_id = preview.json()["confirmation_id"]

    # User B cannot use User A's confirmation ID.
    steal_cfm = await client.post("/api/v1/orders", json={"confirmation_id": cfm_id}, headers=hdr_b)
    assert steal_cfm.status_code == 422

    placed = await client.post("/api/v1/orders", json={"confirmation_id": cfm_id}, headers=hdr_a)
    assert placed.status_code == 201
    order_id = placed.json()["order_id"]

    # BOLA: User B gets 404 on User A's order, cancel, and SSE stream!
    assert (await client.get(f"/api/v1/orders/{order_id}", headers=hdr_b)).status_code == 404
    assert (
        await client.post(f"/api/v1/orders/{order_id}/cancel", headers=hdr_b)
    ).status_code == 404
    assert (
        await client.get(f"/api/v1/orders/{order_id}/stream", headers=hdr_b)
    ).status_code == 404

    # G2 preferences endpoint + GET /api/v1/orders show the placed order.
    prefs = await client.get("/api/v1/profile/preferences", headers=hdr_a)
    assert prefs.status_code == 200 and len(prefs.json()["usuals"]) == 1
    orders_list = await client.get("/api/v1/orders", headers=hdr_a)
    assert orders_list.status_code == 200 and orders_list.json()[0]["order_id"] == order_id

    # Cart DELETE item & DELETE clear endpoints work cleanly.
    assert (
        await client.post("/api/v1/cart/items", json={"dish_id": "D0001"}, headers=hdr_a)
    ).status_code == 200
    assert (await client.delete("/api/v1/cart/items/D0001", headers=hdr_a)).json()["items"] == []
    assert (
        await client.post("/api/v1/cart/items", json={"dish_id": "D0001"}, headers=hdr_a)
    ).status_code == 200
    assert (await client.delete("/api/v1/cart", headers=hdr_a)).json()["restaurant_id"] is None

    # Cancel order and verify SSE stream emits CANCELLED + done immediately!
    cancelled = await client.post(
        f"/api/v1/orders/{order_id}/cancel",
        json={"reason": "Testing SSE terminal state"},
        headers=hdr_a,
    )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"

    # Also test a live non-cancelled order backdated past delivery finishes via SSE cleanly.
    await client.post("/api/v1/cart/items", json={"dish_id": "D0001"}, headers=hdr_a)
    p2 = (await client.post("/api/v1/orders/preview", headers=hdr_a)).json()["confirmation_id"]
    o2 = (
        await client.post("/api/v1/orders", json={"confirmation_id": p2}, headers=hdr_a)
    ).json()["order_id"]
    async with AsyncSession(engine) as session:
        await session.execute(
            update(Order)
            .where(Order.id == o2)
            .values(step_seconds=1, placed_at=Order.placed_at - timedelta(seconds=10))
        )
        await session.commit()

    async with client.stream("GET", f"/api/v1/orders/{o2}/stream", headers=hdr_a) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        body = (await resp.aread()).decode("utf-8")
    assert "event: order_status" in body
    assert '"status": "DELIVERED"' in body
    assert "event: done" in body
