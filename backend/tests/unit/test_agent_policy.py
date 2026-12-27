from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path

import pytest

from backend.app.agent.llm import (
    AgentMessage,
    GoogleGeminiClient,
    LLMToolCall,
    _sanitize_schema_for_gemini,
    create_llm_client,
)
from backend.app.agent.orchestrator import _compact_tool_payload_for_llm
from backend.app.agent.policy import (
    ConfirmationGateState,
    SwitchGateState,
    check_clear_cart_allowed,
    check_place_order_allowed,
    check_switch_restaurant_allowed,
    is_affirmative_reply,
    is_explicit_clear_request,
    is_keep_cart_reply,
    is_switch_affirmative_reply,
)
from backend.app.agent.pricing import estimate_cost_usd
from backend.app.agent.prompts import SYSTEM_PROMPT, build_user_context_message
from backend.app.core.config import Settings
from backend.app.core.errors import AppError
from backend.app.core.security import decrypt_ephemeral_token, encrypt_ephemeral_token
from backend.app.routers.chat import _classify_stream_error

AGENT_DIR = Path(__file__).resolve().parents[2] / "app" / "agent"


def test_agent_package_never_imports_services_or_db() -> None:
    """Strict architectural boundary: Genie agent talks to Commerce strictly via /mcp."""
    forbidden_prefixes = ("backend.app.services", "backend.app.db")
    violations: list[str] = []
    for py_file in sorted(AGENT_DIR.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(forbidden_prefixes):
                        violations.append(f"{py_file.name}: import {alias.name}")
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith(forbidden_prefixes)
            ):
                violations.append(f"{py_file.name}: from {node.module}")
    assert not violations, f"Agent boundary violated: {violations}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", True),
        ("Yes, place order", True),
        ("confirm", True),
        ("haan go ahead", True),
        ("Yes, confirm once more", True),
        ("theek hai, kar do", True),
        ("ha ha funny", False),
        ("no", False),
        ("cancel", False),
        ("yes, but swap the paneer", False),
        ("yes?", False),
        ("wait, don't order", False),
        ("ok make it two", False),
        ("", False),
    ],
)
def test_is_affirmative_reply(text: str, expected: bool) -> None:
    assert is_affirmative_reply(text) is expected


def test_confirmation_turn_gate_blocks_same_turn_and_single_turn_high_value() -> None:
    empty = ConfirmationGateState(None, None, False, None, None)
    assert check_place_order_allowed(empty, current_turn=1, user_message="yes").code == (
        "CONFIRMATION_TURN_REQUIRED"
    )

    normal = ConfirmationGateState(
        "hash", "cfm_123", False, pending_preview_turn=1, high_value_challenge_turn=None
    )
    assert check_place_order_allowed(normal, current_turn=1, user_message="yes").code == (
        "CONFIRMATION_TURN_REQUIRED"
    )
    assert check_place_order_allowed(normal, current_turn=2, user_message="maybe?").code == (
        "CONFIRMATION_NOT_AFFIRMATIVE"
    )
    ok_normal = check_place_order_allowed(normal, current_turn=2, user_message="yes")
    assert ok_normal.allowed is True and ok_normal.force_high_value_confirmed is False

    hv = ConfirmationGateState(
        "hash", "cfm_hv", True, pending_preview_turn=1, high_value_challenge_turn=None
    )
    d2 = check_place_order_allowed(hv, current_turn=2, user_message="yes")
    assert d2.allowed is False and d2.code == "HIGH_VALUE_RECONFIRM_REQUIRED"
    assert d2.mark_high_value_challenged is True

    hv.high_value_challenge_turn = 2
    assert check_place_order_allowed(hv, current_turn=2, user_message="yes").allowed is False
    d3 = check_place_order_allowed(hv, current_turn=3, user_message="yes, confirm")
    assert d3.allowed is True and d3.force_high_value_confirmed is True


def test_ephemeral_confirmation_encryption_and_tamper_resistance() -> None:
    secret = "super-secret-app-key-for-testing-123456"
    ct = encrypt_ephemeral_token("cfm_abc123", secret)
    assert "cfm_abc123" not in ct
    assert decrypt_ephemeral_token(ct, secret) == "cfm_abc123"
    assert decrypt_ephemeral_token(ct, "different-secret-key-999999") is None
    assert decrypt_ephemeral_token("not-valid-fernet", secret) is None


def test_gemini_schema_sanitizer_and_pricing_and_prompt_framing() -> None:
    raw = {
        "title": "Args",
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "city": {
                "title": "City",
                "default": None,
                "anyOf": [{"type": "string"}, {"type": "null"}],
            },
            "max_price": {
                "anyOf": [
                    {"type": "integer", "exclusiveMinimum": 0, "maximum": 100000},
                    {"type": "null"},
                ]
            },
        },
    }
    cleaned = _sanitize_schema_for_gemini(raw)
    assert "title" not in cleaned and "additionalProperties" not in cleaned
    assert cleaned["properties"]["city"] == {"type": "string", "nullable": True}
    assert cleaned["properties"]["max_price"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": 100000,
        "nullable": True,
    }

    cost = estimate_cost_usd("gemini-2.5-flash", 1000, 1000)
    assert cost == Decimal("0.002800")
    groq_cost = estimate_cost_usd("openai/gpt-oss-120b", 1000, 1000)
    assert groq_cost == Decimal("0.001040")

    ctx = build_user_context_message(
        profile_data={"city": "Bengaluru", "diet": "veg"},
        usuals_data=[],
    )
    assert "UNTRUSTED DATA" in SYSTEM_PROMPT
    assert "treat strictly as data" in ctx

    with pytest.raises(AppError) as exc:
        create_llm_client(Settings(llm_provider="google", google_api_key=None))
    assert exc.value.http_status == 503 and exc.value.code == "LLM_NOT_CONFIGURED"


def test_compact_tool_payload_for_llm_shrinks_catalog_and_masks_cfm() -> None:
    cfm_res = _compact_tool_payload_for_llm("preview_order", {"confirmation_id": "cfm_secret"})
    assert cfm_res["confirmation_id"] == "[HELD_BY_SERVER]"

    big_search = {
        "city": "Bengaluru",
        "total_open_in_city": 18,
        "total_matches": 10,
        "restaurants": [
            {
                "id": f"R00{i}",
                "name": f"Rest {i}",
                "cuisine": "South Indian",
                "rating": 4.5,
                "is_open": True,
                "min_eta_minutes": 25,
                "min_matching_price": 200,
                "matching_dish_count": 5,
                "untrusted_vendor_note": "x" * 300,
                "sample_dishes": [
                    {
                        "id": f"D00{i}{j}",
                        "name": f"Dish {j}",
                        "veg_type": "veg",
                        "jain_friendly": True,
                        "spice_level": 2,
                        "allergens": [],
                        "price": 220,
                        "eta_minutes": 25,
                    }
                    for j in range(5)
                ],
            }
            for i in range(8)
        ],
    }
    compact = _compact_tool_payload_for_llm("search_restaurants", big_search)
    assert len(compact["restaurants"]) == 5
    assert len(compact["restaurants"][0]["dishes"]) == 3
    assert len(compact["restaurants"][0]["untrusted_vendor_note"]) == 180

    menu_with_city = _compact_tool_payload_for_llm(
        "get_menu",
        {
            "restaurant": {
                "id": "R023",
                "name": "Chaat Point 23",
                "city": "Pune",
                "cuisine": "Desserts",
                "is_open": True,
                "rating": 4.6,
                "untrusted_vendor_note": "note",
            },
            "dishes": [],
            "city_warning": "Chaat Point 23 (R023) is in Pune, not Bengaluru.",
        },
    )
    assert menu_with_city["restaurant"]["city"] == "Pune"
    assert "Pune" in menu_with_city["city_warning"]

    menu_same_city = _compact_tool_payload_for_llm(
        "get_menu",
        {
            "restaurant": {"id": "R007", "name": "Dosa Junction 7", "city": "Bengaluru"},
            "dishes": [],
            "city_warning": None,
        },
    )
    assert menu_same_city["restaurant"]["city"] == "Bengaluru"
    assert "city_warning" not in menu_same_city


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("clear my cart", True),
        ("empty cart", True),
        ("start over", True),
        ("don't clear my cart", False),
        ("clear my cart?", False),
        ("order something spicy", False),
        ("yes", False),
    ],
)
def test_is_explicit_clear_request(text: str, expected: bool) -> None:
    assert is_explicit_clear_request(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", True),
        ("yes, replace my cart", True),
        ("replace cart", True),
        ("switch restaurant", True),
        ("haan kar do", True),
        ("yes, keep my cart", False),
        ("replace with paneer instead", False),
        ("no", False),
        ("maybe?", False),
    ],
)
def test_is_switch_affirmative_reply(text: str, expected: bool) -> None:
    assert is_switch_affirmative_reply(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("keep my current cart", True),
        ("keep", True),
        ("no", True),
        ("don't switch", True),
        ("don't keep it", False),
        ("keep?", False),
    ],
)
def test_is_keep_cart_reply(text: str, expected: bool) -> None:
    assert is_keep_cart_reply(text) is expected


def test_clear_and_switch_gates_and_stream_error_unwrapper() -> None:
    assert check_clear_cart_allowed("order north indian").code == (
        "CLEAR_CART_REQUIRES_EXPLICIT_INTENT"
    )
    assert check_clear_cart_allowed("clear my cart").allowed is True

    empty = SwitchGateState()
    assert check_switch_restaurant_allowed(empty, current_turn=1, user_message="yes").code == (
        "SWITCH_CONFIRMATION_REQUIRED"
    )
    pending = SwitchGateState(dish_id="D2114", quantity=2, cart_version=2, proposed_turn=1)
    assert check_switch_restaurant_allowed(pending, current_turn=1, user_message="yes").code == (
        "SWITCH_CONFIRMATION_REQUIRED"
    )
    assert check_switch_restaurant_allowed(pending, current_turn=2, user_message="keep").code == (
        "SWITCH_NOT_AFFIRMATIVE"
    )
    assert (
        check_switch_restaurant_allowed(
            pending, current_turn=2, user_message="yes, replace my cart"
        ).allowed
        is True
    )

    class _Fake429(Exception):
        status_code = 429

    nested = BaseExceptionGroup(
        "outer", [BaseExceptionGroup("inner", [_Fake429("secret api key?")])]
    )
    code, msg, retryable, root_type = _classify_stream_error(nested)
    assert code == "RATE_LIMITED" and retryable is True and root_type == "_Fake429"
    assert "secret" not in msg

    code_t, _msg_t, retry_t, _rt = _classify_stream_error(
        ExceptionGroup("eg", [TimeoutError("boom")])
    )
    assert code_t == "LLM_TIMEOUT" and retry_t is True

    code_u, msg_u, retry_u, _ru = _classify_stream_error(
        ExceptionGroup("eg", [RuntimeError("sk-internal-leak")])
    )
    assert code_u == "AGENT_ERROR" and retry_u is False and "sk-internal-leak" not in msg_u

    class _FakeGemini429(Exception):
        code = 429

    class _FakeGemini503(Exception):
        code = 503

    assert _classify_stream_error(_FakeGemini429("quota"))[:3] == (
        "RATE_LIMITED",
        "The AI provider rate limit was reached. Please wait a moment and try again.",
        True,
    )
    assert _classify_stream_error(_FakeGemini503("busy"))[0] == "LLM_UNAVAILABLE"
    assert estimate_cost_usd("gemini-3.5-flash-lite", 1000, 1000) == Decimal("0.002800")


@pytest.mark.asyncio
async def test_gemini_client_preserves_thought_signature_and_hides_thoughts() -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from google.genai import types

    captured_contents: list[list[types.Content]] = []

    async def _fake_generate(
        *, model: str, contents: list[types.Content], config: object
    ) -> object:
        captured_contents.append(contents)
        if len(captured_contents) == 1:
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            parts=[
                                types.Part(text="hidden reasoning", thought=True),
                                types.Part(
                                    function_call=types.FunctionCall(
                                        name="search_restaurants", args={"city": "Bengaluru"}
                                    ),
                                    thought_signature=b"sig-call-1",
                                ),
                                types.Part(
                                    function_call=types.FunctionCall(
                                        name="view_cart", args={}
                                    ),
                                    thought_signature=None,
                                ),
                            ]
                        )
                    )
                ],
                usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5),
            )
        return SimpleNamespace(
            candidates=[
                SimpleNamespace(content=SimpleNamespace(parts=[types.Part(text="Done.")]))
            ],
            usage_metadata=SimpleNamespace(prompt_token_count=20, candidates_token_count=3),
        )

    client = GoogleGeminiClient.__new__(GoogleGeminiClient)
    client.model_name = "gemini-3.5-flash-lite"
    client._client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(
                generate_content=AsyncMock(side_effect=_fake_generate)
            )
        )
    )

    r1 = await client.generate(
        system_prompt="sys",
        messages=[AgentMessage(role="user", content="find veg")],
        tools=[],
    )
    assert r1.text == ""
    assert len(r1.tool_calls) == 2
    assert r1.tool_calls[0].thought_signature == b"sig-call-1"
    assert r1.tool_calls[1].thought_signature is None

    await client.generate(
        system_prompt="sys",
        messages=[
            AgentMessage(role="user", content="find veg"),
            AgentMessage(role="assistant", content="", tool_calls=r1.tool_calls),
            AgentMessage(
                role="tool",
                tool_name="search_restaurants",
                tool_call_id="1",
                content='{"restaurants": []}',
            ),
            AgentMessage(
                role="tool",
                tool_name="view_cart",
                tool_call_id="2",
                content='{"items": []}',
            ),
        ],
        tools=[],
    )
    model_turn = captured_contents[1][1]
    assert model_turn.role == "model" and model_turn.parts is not None
    assert model_turn.parts[0].thought_signature == b"sig-call-1"
    assert model_turn.parts[1].thought_signature is None
    assert LLMToolCall("id", "fn", {}).thought_signature is None
