from __future__ import annotations

import asyncio
import socket
import threading
import time
import uuid
from collections.abc import AsyncGenerator

import httpx
import pytest
import pytest_asyncio
import uvicorn
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from backend.app.core.config import Settings, get_settings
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
from backend.app.main import create_app
from backend.evals.adversarial import run_adversarial_suite


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _cleanup_tokens(engine: AsyncEngine, tokens: list[str]) -> None:
    if not tokens:
        return
    hashes = [sha256_hex(t) for t in tokens]
    async with AsyncSession(engine) as session:
        user_ids = list(
            (
                await session.execute(
                    select(AuthToken.user_id).where(AuthToken.token_hash.in_(hashes))
                )
            )
            .scalars()
            .all()
        )
        if not user_ids:
            return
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
async def live_mcp_server() -> AsyncGenerator[tuple[str, AsyncEngine, list[str]], None]:
    base_cfg = get_settings()
    port = _free_port()
    test_cfg = Settings(
        env="test",
        is_serverless=False,
        database_url=base_cfg.database_url,
        database_url_direct=base_cfg.database_url_direct,
        allowed_origins="http://localhost:5173,https://twiggy-genie.vercel.app",
        allowed_hosts="127.0.0.1:*,localhost:*,twiggy-genie.vercel.app",
        app_secret_key=base_cfg.app_secret_key,
        mcp_internal_url=f"http://127.0.0.1:{port}/mcp",
    )
    app = create_app(test_cfg)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            async with httpx.AsyncClient(timeout=1.0) as client:
                r = await client.get(f"{base_url}/healthz")
                if r.status_code == 200:
                    break
        except httpx.HTTPError:
            await asyncio.sleep(0.1)
    else:
        server.should_exit = True
        raise RuntimeError("Timed out waiting for ephemeral uvicorn MCP server")

    engine = build_async_engine(base_cfg, use_direct_url=True)
    issued_tokens: list[str] = []
    try:
        yield base_url, engine, issued_tokens
    finally:
        await _cleanup_tokens(engine, issued_tokens)
        await engine.dispose()
        server.should_exit = True
        thread.join(timeout=5.0)


@pytest.mark.asyncio
async def test_mcp_host_allowlist_and_trailing_slash(
    live_mcp_server: tuple[str, AsyncEngine, list[str]],
) -> None:
    base_url, _engine, issued = live_mcp_server
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        tok_resp = await client.post(
            f"{base_url}/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
        )
        assert tok_resp.status_code == 200
        token = str(tok_resp.json()["token"])
        issued.append(token)

        init_body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-mcp", "version": "1.0.0"},
            },
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }

        # No trailing slash -> 200 (never 307!).
        r_no_slash = await client.post(f"{base_url}/mcp", json=init_body, headers=headers)
        assert r_no_slash.status_code == 200, r_no_slash.text

        # With trailing slash -> 200 (never 307!).
        r_slash = await client.post(f"{base_url}/mcp/", json=init_body, headers=headers)
        assert r_slash.status_code == 200, r_slash.text

        # Configured Vercel public host accepted (no HTTP 421!).
        r_vercel_host = await client.post(
            f"{base_url}/mcp",
            json=init_body,
            headers={**headers, "Host": "twiggy-genie.vercel.app"},
        )
        assert r_vercel_host.status_code == 200, r_vercel_host.text

        # Unknown host blocked by DNS rebinding protection (421).
        r_evil_host = await client.post(
            f"{base_url}/mcp",
            json=init_body,
            headers={**headers, "Host": f"evil-{uuid.uuid4().hex[:6]}.example"},
        )
        assert r_evil_host.status_code == 421, r_evil_host.text


@pytest.mark.asyncio
async def test_mcp_full_18_check_adversarial_suite(
    live_mcp_server: tuple[str, AsyncEngine, list[str]],
) -> None:
    base_url, _engine, issued = live_mcp_server
    results, _tokens = await run_adversarial_suite(base_url, issued_tokens=issued)
    failures = [r for r in results if not r.passed]
    assert not failures, f"Adversarial checks failed: {failures}"
    assert len(results) >= 18
