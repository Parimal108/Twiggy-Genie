from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy.pool import AsyncAdaptedQueuePool, NullPool

from backend.app.agent.llm import LLMResponse, ToolSpec
from backend.app.agent.mcp_client import build_tool_specs
from backend.app.agent.orchestrator import AgentTurnResult, run_agent_turn
from backend.app.agent.policy import ConfirmationGateState
from backend.app.core.config import Settings
from backend.app.db import session as db_session
from backend.app.routers.chat import _is_local_mcp_url

_POOLER_NEON_URL = (
    "postgresql+asyncpg://u:p@ep-sample-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
)
_DIRECT_NEON_URL = (
    "postgresql+asyncpg://u:p@ep-sample.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
)


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "env": "test",
        "database_url": _POOLER_NEON_URL,
        "database_url_direct": _DIRECT_NEON_URL,
        "is_serverless": True,
        "db_serverless_null_pool": False,
    }
    base.update(overrides)
    return Settings(**base)


@pytest.mark.parametrize(
    ("cfg_kwargs", "use_direct", "expected_null", "expected_size", "expected_overflow"),
    [
        ({"is_serverless": True}, True, True, None, None),
        ({"is_serverless": True, "db_serverless_null_pool": True}, False, True, None, None),
        (
            {"is_serverless": True, "database_url": _DIRECT_NEON_URL},
            False,
            True,
            None,
            None,
        ),
        ({"is_serverless": True}, False, False, 1, 3),
        ({"is_serverless": False}, False, False, 5, 10),
    ],
)
def test_build_async_engine_pool_matrix(
    cfg_kwargs: dict[str, Any],
    use_direct: bool,
    expected_null: bool,
    expected_size: int | None,
    expected_overflow: int | None,
) -> None:
    cfg = _settings(**cfg_kwargs)
    engine = db_session.build_async_engine(cfg, use_direct_url=use_direct)
    pool = engine.sync_engine.pool
    if expected_null:
        assert isinstance(pool, NullPool)
        assert pool._pre_ping is False
    else:
        assert isinstance(pool, AsyncAdaptedQueuePool)
        assert pool._pre_ping is True
        assert pool.size() == expected_size
        assert pool._max_overflow == expected_overflow
        if cfg.is_serverless:
            assert pool._recycle == 300
            assert pool._timeout == 15
    engine.sync_engine.dispose(close=False)


def test_should_use_null_pool_logs_warning_for_direct_neon_serverless() -> None:
    cfg = _settings(is_serverless=True, database_url=_DIRECT_NEON_URL)
    with patch.object(db_session.logger, "warning") as mock_warn:
        assert db_session._should_use_null_pool(
            cfg, cfg.database_url, use_direct_url=False
        ) is True
        mock_warn.assert_called_once()


def test_get_engine_rebuilds_safely_on_new_event_loop() -> None:
    cfg = _settings(is_serverless=True, database_url=_POOLER_NEON_URL)
    db_session._engine = None
    db_session._engine_loop = None
    db_session._session_factory = None
    try:
        with patch.object(db_session, "get_settings", return_value=cfg):
            async def _fetch_engine() -> Any:
                return db_session.get_engine()

            first = asyncio.run(_fetch_engine())
            second = asyncio.run(_fetch_engine())
            assert first is not second
            second.sync_engine.dispose(close=False)
    finally:
        db_session._engine = None
        db_session._engine_loop = None
        db_session._session_factory = None


class _CountingFakeMcp:
    def __init__(self) -> None:
        self.list_calls = 0

    async def list_tool_specs(self) -> list[ToolSpec]:
        self.list_calls += 1
        return [ToolSpec(name="search_restaurants", description="Search", input_schema={})]

    async def call_tool(self, _name: str, _args: dict[str, Any]) -> Any:
        raise AssertionError("No tool calls expected")


class _StaticLLM:
    model_name = "fake-model"

    def __init__(self) -> None:
        self.seen_tools: list[ToolSpec] = []

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[Any],
        tools: list[ToolSpec],
    ) -> LLMResponse:
        del system_prompt, messages
        self.seen_tools = list(tools)
        return LLMResponse(text="Hi!", tool_calls=[], prompt_tokens=1, completion_tokens=1)


def _empty_gate() -> ConfirmationGateState:
    return ConfirmationGateState(
        pending_confirmation_hash=None,
        pending_confirmation_id=None,
        pending_requires_high_value=False,
        pending_preview_turn=None,
        high_value_challenge_turn=None,
    )


@pytest.mark.asyncio
async def test_run_agent_turn_uses_cached_tool_specs_when_provided() -> None:
    cached = [ToolSpec(name="cached_tool", description="Cached", input_schema={"type": "object"})]
    mcp = _CountingFakeMcp()
    llm = _StaticLLM()
    events = [
        ev
        async for ev in run_agent_turn(
            llm=llm,
            mcp_client=mcp,  # type: ignore[arg-type]
            profile_data={"city": "Bengaluru", "diet": "veg"},
            usuals_data=[],
            history_messages=[],
            user_message="hi",
            current_turn=1,
            gate_state=_empty_gate(),
            tool_specs=cached,
            result_out=AgentTurnResult(),
        )
    ]
    assert mcp.list_calls == 0
    assert [t.name for t in llm.seen_tools] == ["cached_tool"]
    assert any(name == "text_delta" for name, _ in events)


@pytest.mark.asyncio
async def test_run_agent_turn_falls_back_to_live_list_tools_when_none() -> None:
    mcp = _CountingFakeMcp()
    llm = _StaticLLM()
    _ = [
        ev
        async for ev in run_agent_turn(
            llm=llm,
            mcp_client=mcp,  # type: ignore[arg-type]
            profile_data={"city": "Bengaluru", "diet": "veg"},
            usuals_data=[],
            history_messages=[],
            user_message="hi",
            current_turn=1,
            gate_state=_empty_gate(),
            result_out=AgentTurnResult(),
        )
    ]
    assert mcp.list_calls == 1
    assert [t.name for t in llm.seen_tools] == ["search_restaurants"]


@pytest.mark.parametrize(
    ("mcp_url", "allowed_hosts", "expected"),
    [
        (
            "https://twiggy-genie-gold-five.vercel.app/mcp",
            ["twiggy-genie-gold-five.vercel.app"],
            True,
        ),
        (
            "https://twiggy-genie-gold-five.vercel.app/mcp/",
            ["twiggy-genie-gold-five.vercel.app"],
            True,
        ),
        (
            "https://twiggy-genie-gold-five.vercel.app/mcp",
            ["twiggy-genie-gold-five.vercel.app:443"],
            True,
        ),
        ("http://127.0.0.1:8000/mcp", ["127.0.0.1:*", "localhost:*"], True),
        ("https://other.example.com/mcp", ["twiggy-genie-gold-five.vercel.app"], False),
        (
            "https://twiggy-genie-gold-five.vercel.app/other",
            ["twiggy-genie-gold-five.vercel.app"],
            False,
        ),
        ("https://twiggy-genie-gold-five.vercel.app/mcp", ["*"], False),
        ("http://localhost:5173/mcp", ["127.0.0.1:8000"], False),
    ],
)
def test_is_local_mcp_url(mcp_url: str, allowed_hosts: list[str], expected: bool) -> None:
    assert _is_local_mcp_url(mcp_url, allowed_hosts) is expected


def test_build_tool_specs_handles_missing_fields() -> None:
    specs = build_tool_specs(
        [
            SimpleNamespace(name="t1", description=None, inputSchema=None),
            SimpleNamespace(name="t2", description="Desc", inputSchema={"type": "object"}),
        ]
    )
    assert specs == [
        ToolSpec(name="t1", description="", input_schema={"type": "object", "properties": {}}),
        ToolSpec(name="t2", description="Desc", input_schema={"type": "object"}),
    ]
