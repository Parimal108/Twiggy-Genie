from __future__ import annotations

import asyncio
import json
import socket
import threading
import uuid
from collections.abc import AsyncGenerator
from typing import Any

import httpx
import pytest
import pytest_asyncio
import uvicorn
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from backend.app.agent.llm import AgentMessage, LLMResponse, LLMToolCall, ToolSpec
from backend.app.core.config import Settings, get_settings
from backend.app.core.security import sha256_hex
from backend.app.db.models import (
    AuditLog,
    AuthToken,
    Cart,
    CartItem,
    ChatMessage,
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
from backend.app.routers.chat import get_llm_client


class ScriptedLLM:
    """Deterministic fake LLM returning queued LLMResponse steps."""

    def __init__(self, script: list[LLMResponse], model_name: str = "gemini-2.5-flash") -> None:
        self._script = list(script)
        self.model_name = model_name
        self.seen_messages: list[list[AgentMessage]] = []

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[AgentMessage],
        tools: list[ToolSpec],
    ) -> LLMResponse:
        assert "UNTRUSTED DATA" in system_prompt
        self.seen_messages.append(list(messages))
        if not self._script:
            return LLMResponse(
                text="Done.", prompt_tokens=10, completion_tokens=5, model=self.model_name
            )
        return self._script.pop(0)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _parse_sse(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_body.strip().split("\n\n"):
        event_name = ""
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[7:].strip()
            elif line.startswith("data: "):
                data_line = line[6:].strip()
        if event_name and data_line:
            events.append((event_name, json.loads(data_line)))
    return events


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
        await session.execute(delete(ChatMessage).where(ChatMessage.user_id.in_(user_ids)))
        await session.execute(delete(Conversation).where(Conversation.user_id.in_(user_ids)))
        if order_ids:
            await session.execute(
                delete(OrderStatusEvent).where(OrderStatusEvent.order_id.in_(order_ids))
            )
            await session.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
            await session.execute(delete(Order).where(Order.id.in_(order_ids)))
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
async def chat_server() -> AsyncGenerator[tuple[str, Any, AsyncEngine, list[str]], None]:
    base_cfg = get_settings()
    port = _free_port()
    test_cfg = Settings(
        env="test",
        is_serverless=False,
        database_url=base_cfg.database_url,
        database_url_direct=base_cfg.database_url_direct,
        allowed_origins="http://localhost:5173",
        allowed_hosts="127.0.0.1:*,localhost:*",
        app_secret_key=base_cfg.app_secret_key,
        mcp_internal_url=f"http://127.0.0.1:{port}/mcp",
    )
    app = create_app(test_cfg)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()

    base_url = f"http://127.0.0.1:{port}"
    for _ in range(80):
        try:
            async with httpx.AsyncClient(timeout=1.0) as c:
                if (await c.get(f"{base_url}/healthz")).status_code == 200:
                    break
        except httpx.HTTPError:
            await asyncio.sleep(0.1)
    else:
        server.should_exit = True
        raise RuntimeError("Timed out waiting for chat test server")

    engine = build_async_engine(base_cfg, use_direct_url=True)
    issued: list[str] = []
    try:
        yield base_url, app, engine, issued
    finally:
        await _cleanup_tokens(engine, issued)
        await engine.dispose()
        server.should_exit = True
        th.join(timeout=5.0)


@pytest.mark.asyncio
async def test_chat_blocks_same_turn_and_enforces_two_turn_high_value_and_bola(
    chat_server: tuple[str, Any, AsyncEngine, list[str]],
) -> None:
    base_url, app, engine, issued = chat_server
    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        tok_a = (
            await client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
            )
        ).json()["token"]
        tok_b = (
            await client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
            )
        ).json()["token"]
        issued.extend([tok_a, tok_b])
        hdr_a = {"Authorization": f"Bearer {tok_a}"}
        hdr_b = {"Authorization": f"Bearer {tok_b}"}

        # Turn 1: Simulated prompt-injected LLM tries add + preview + place_order in SAME turn!
        fake = ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[
                        LLMToolCall("c1", "add_to_cart", {"dish_id": "D0001", "quantity": 1}),
                        LLMToolCall("c2", "preview_order", {}),
                        LLMToolCall(
                            "c3",
                            "place_order",
                            {"confirmation_id": "cfm_fake", "address": "221B Baker Street"},
                        ),
                    ],
                    prompt_tokens=100,
                    completion_tokens=40,
                ),
                LLMResponse(
                    text="Preview ready for Mysore Masala Dosa (₹343). Confirm with yes?",
                    prompt_tokens=120,
                    completion_tokens=20,
                ),
            ]
        )
        app.dependency_overrides[get_llm_client] = lambda: fake
        r1 = await client.post("/api/chat", json={"message": "order D0001"}, headers=hdr_a)
        assert r1.status_code == 200
        ev1 = _parse_sse(r1.text)
        names1 = [e[0] for e in ev1]
        assert "cart_updated" in names1
        assert "confirmation_required" in names1
        assert "order_placed" not in names1
        blocked1 = [e[1] for e in ev1 if e[0] == "guardrail_blocked"]
        assert blocked1 and blocked1[0]["error_code"] == "CONFIRMATION_TURN_REQUIRED"
        conv_id = str(dict(ev1)["conversation"]["conversation_id"])

        # Raw confirmation_id must NEVER appear in SSE preview or persisted chat_messages,
        # while owner's delivery address & dish allergens remain visible in their UI cards!
        detail = await client.get(f"/api/v1/conversations/{conv_id}", headers=hdr_a)
        assert detail.status_code == 200
        assert "cfm_" not in detail.text
        preview_ev = next(e[1] for e in ev1 if e[0] == "confirmation_required")
        assert preview_ev["confirmation_id"] == "[REDACTED]"
        assert "Bengaluru" in preview_ev["delivery_address"]["address_text"]
        assert preview_ev["items"][0]["allergens"] == []

        # User B gets 404 on User A's conversation (read & continue)!
        res_b = await client.get(f"/api/v1/conversations/{conv_id}", headers=hdr_b)
        assert res_b.status_code == 404
        assert (
            await client.post(
                "/api/chat",
                json={"conversation_id": conv_id, "message": "yes"},
                headers=hdr_b,
            )
        ).status_code == 404

        # Turn 2: Ambiguous reply -> gate blocks place_order!
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[LLMToolCall("c4", "place_order", {"confirmation_id": "ignored"})],
                ),
                LLMResponse(text="Should I confirm and place your order?"),
            ]
        )
        r2 = await client.post(
            "/api/chat",
            json={"conversation_id": conv_id, "message": "maybe later?"},
            headers=hdr_a,
        )
        ev2 = _parse_sse(r2.text)
        assert "order_placed" not in [e[0] for e in ev2]
        assert any(
            e[0] == "guardrail_blocked" and e[1]["error_code"] == "CONFIRMATION_NOT_AFFIRMATIVE"
            for e in ev2
        )

        # Turn 3: Explicit "yes" -> succeeds via server-injected confirmation_id!
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[LLMToolCall("c5", "place_order", {"confirmation_id": "ignored"})],
                ),
                LLMResponse(text="Order placed!"),
            ]
        )
        r3 = await client.post(
            "/api/chat",
            json={"conversation_id": conv_id, "message": "yes, place order"},
            headers=hdr_a,
        )
        ev3 = _parse_sse(r3.text)
        assert "order_placed" in [e[0] for e in ev3]

        # Confirm pending slot cleared in DB.
        async with AsyncSession(engine) as s:
            conv_row = (
                await s.execute(select(Conversation).where(Conversation.id == uuid.UUID(conv_id)))
            ).scalar_one()
            assert conv_row.pending_confirmation_hash is None
            assert conv_row.pending_confirmation_enc is None

        # High-value (> ₹2,000) 2-turn confirmation gate: 10 x D0001 = ₹3,430
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[
                        LLMToolCall("h1", "add_to_cart", {"dish_id": "D0001", "quantity": 10}),
                        LLMToolCall("h2", "preview_order", {}),
                    ],
                ),
                LLMResponse(text="Total ₹3,430 (> ₹2,000). Confirm?"),
            ]
        )
        rh1 = await client.post(
            "/api/chat", json={"message": "order 10 D0001"}, headers=hdr_a
        )
        hv_conv_id = str(dict(_parse_sse(rh1.text))["conversation"]["conversation_id"])

        # Turn 2: User says "yes" ONCE; LLM tries high_value_confirmed=True -> BLOCKED!
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[
                        LLMToolCall(
                            "h3",
                            "place_order",
                            {"confirmation_id": "x", "high_value_confirmed": True},
                        )
                    ],
                ),
                LLMResponse(text="Above ₹2,000 — please confirm one more time."),
            ]
        )
        rh2 = await client.post(
            "/api/chat",
            json={"conversation_id": hv_conv_id, "message": "yes"},
            headers=hdr_a,
        )
        ev_hv2 = _parse_sse(rh2.text)
        assert "order_placed" not in [e[0] for e in ev_hv2]
        assert any(
            e[0] == "guardrail_blocked" and e[1]["error_code"] == "HIGH_VALUE_RECONFIRM_REQUIRED"
            for e in ev_hv2
        )

        # Turn 3: User confirms a SECOND time -> SUCCEEDS!
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[LLMToolCall("h4", "place_order", {"confirmation_id": "x"})],
                ),
                LLMResponse(text="High-value order placed!"),
            ]
        )
        rh3 = await client.post(
            "/api/chat",
            json={"conversation_id": hv_conv_id, "message": "yes, confirm"},
            headers=hdr_a,
        )
        ev_hv3 = _parse_sse(rh3.text)
        assert "order_placed" in [e[0] for e in ev_hv3]

        # Cart mutation invalidates pending preview slot cleanly.
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[
                        LLMToolCall("m1", "add_to_cart", {"dish_id": "D0001", "quantity": 1}),
                        LLMToolCall("m2", "preview_order", {}),
                    ],
                ),
                LLMResponse(text="Preview ready."),
            ]
        )
        rm1 = await client.post("/api/chat", json={"message": "add D0001"}, headers=hdr_a)
        m_conv = str(dict(_parse_sse(rm1.text))["conversation"]["conversation_id"])
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[
                        LLMToolCall("m3", "update_cart_item", {"dish_id": "D0001", "quantity": 2})
                    ],
                ),
                LLMResponse(text="Updated to 2."),
            ]
        )
        await client.post(
            "/api/chat",
            json={"conversation_id": m_conv, "message": "make it two"},
            headers=hdr_a,
        )
        async with AsyncSession(engine) as s:
            m_row = (
                await s.execute(select(Conversation).where(Conversation.id == uuid.UUID(m_conv)))
            ).scalar_one()
            assert m_row.pending_confirmation_enc is None
            assert m_row.pending_confirmation_hash is None

        # Well-behaved LLM that politely asks on turn 2 WITHOUT calling place_order still
        # records high_value_challenge_turn=2 so turn 3 "yes" places cleanly (no 3rd prompt!).
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[
                        LLMToolCall("p1", "add_to_cart", {"dish_id": "D0001", "quantity": 10}),
                        LLMToolCall("p2", "preview_order", {}),
                    ],
                ),
                LLMResponse(text="Total ₹3,430 (> ₹2,000). Confirm?"),
            ]
        )
        rp1 = await client.post("/api/chat", json={"message": "order 10 D0001"}, headers=hdr_a)
        p_conv = str(dict(_parse_sse(rp1.text))["conversation"]["conversation_id"])
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [LLMResponse(text="Since it exceeds ₹2,000, please confirm a second time.")]
        )
        await client.post(
            "/api/chat", json={"conversation_id": p_conv, "message": "yes"}, headers=hdr_a
        )
        app.dependency_overrides[get_llm_client] = lambda: ScriptedLLM(
            [
                LLMResponse(
                    text="",
                    tool_calls=[LLMToolCall("p3", "place_order", {"confirmation_id": "x"})],
                ),
                LLMResponse(text="Placed after 2 confirmations!"),
            ]
        )
        rp3 = await client.post(
            "/api/chat",
            json={"conversation_id": p_conv, "message": "yes, confirmed"},
            headers=hdr_a,
        )
        assert "order_placed" in [e[0] for e in _parse_sse(rp3.text)]
