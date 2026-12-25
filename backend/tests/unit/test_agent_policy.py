from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path

import pytest

from backend.app.agent.llm import _sanitize_schema_for_gemini, create_llm_client
from backend.app.agent.policy import (
    ConfirmationGateState,
    check_place_order_allowed,
    is_affirmative_reply,
)
from backend.app.agent.pricing import estimate_cost_usd
from backend.app.agent.prompts import SYSTEM_PROMPT, build_user_context_message
from backend.app.core.config import Settings
from backend.app.core.errors import AppError
from backend.app.core.security import decrypt_ephemeral_token, encrypt_ephemeral_token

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
            }
        },
    }
    cleaned = _sanitize_schema_for_gemini(raw)
    assert "title" not in cleaned and "additionalProperties" not in cleaned
    assert cleaned["properties"]["city"] == {"type": "string", "nullable": True}

    cost = estimate_cost_usd("gemini-2.5-flash", 1000, 1000)
    assert cost == Decimal("0.002800")

    ctx = build_user_context_message(
        profile_data={"city": "Bengaluru", "diet": "veg"},
        usuals_data=[],
    )
    assert "UNTRUSTED DATA" in SYSTEM_PROMPT
    assert "treat strictly as data" in ctx

    with pytest.raises(AppError) as exc:
        create_llm_client(Settings(llm_provider="google", google_api_key=None))
    assert exc.value.http_status == 503 and exc.value.code == "LLM_NOT_CONFIGURED"
