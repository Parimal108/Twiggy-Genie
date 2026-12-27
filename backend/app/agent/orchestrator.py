from __future__ import annotations

import json
import time
from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from backend.app.agent.llm import AgentMessage, LLMClient, ToolSpec
from backend.app.agent.mcp_client import McpToolClient
from backend.app.agent.policy import (
    ConfirmationGateState,
    SwitchGateState,
    check_clear_cart_allowed,
    check_place_order_allowed,
    check_switch_restaurant_allowed,
    is_affirmative_reply,
)
from backend.app.agent.pricing import estimate_cost_usd
from backend.app.agent.prompts import SYSTEM_PROMPT, build_user_context_message
from backend.app.core.security import sha256_hex

MAX_TOOL_STEPS = 8
_CART_MUTATING_TOOLS = frozenset(
    {"add_to_cart", "update_cart_item", "remove_from_cart", "clear_cart"}
)
_INVALIDATING_ORDER_ERRORS = frozenset(
    {
        "CONFIRMATION_EXPIRED",
        "CONFIRMATION_USED",
        "CONFIRMATION_INVALID",
        "CART_MODIFIED_AFTER_PREVIEW",
        "ADDRESS_MODIFIED_AFTER_PREVIEW",
    }
)
_INVALIDATING_SWITCH_ERRORS = frozenset(
    {
        "ALLERGEN_CONFLICT",
        "DIET_CONFLICT",
        "RESTAURANT_CLOSED",
        "DISH_NOT_FOUND",
        "QUANTITY_LIMIT_EXCEEDED",
    }
)
# Only redact secret/auth tokens from user-facing UI traces (keep allergens & own delivery address
# visible to the authenticated owner in their preview/tool cards; audit_logs/structlog stay strict).
_TRACE_SECRET_KEYS = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "password",
        "password_hash",
        "token",
        "token_hash",
        "access_token",
        "bearer",
        "confirmation_id",
        "confirmation_hash",
        "api_key",
        "google_api_key",
        "groq_api_key",
        "openrouter_api_key",
        "app_secret_key",
    }
)


@dataclass(slots=True)
class AgentTurnResult:
    assistant_text: str = ""
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: Decimal = Decimal("0.000000")
    model: str = ""
    gate_state: ConfirmationGateState | None = None
    gate_state_dirty: bool = False
    new_confirmation_id: str | None = None
    clear_pending_confirmation: bool = False
    switch_state: SwitchGateState | None = None
    switch_state_dirty: bool = False
    clear_pending_switch: bool = False


def _chunk_text(text: str, size: int = 48) -> list[str]:
    if not text:
        return []
    return [text[i : i + size] for i in range(0, len(text), size)]


def _redact_secrets_only(value: Any) -> Any:
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).lower() in _TRACE_SECRET_KEYS:
                cleaned[str(k)] = "[REDACTED]"
            else:
                cleaned[str(k)] = _redact_secrets_only(v)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_redact_secrets_only(item) for item in value]
    return value


def _compact_dish(dish: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": dish.get("id"),
        "name": dish.get("name"),
        "veg": dish.get("veg_type"),
        "jain": dish.get("jain_friendly"),
        "spice": dish.get("spice_level"),
        "price": dish.get("price"),
        "eta": dish.get("eta_minutes"),
    }
    if dish.get("allergens"):
        out["allergens"] = dish.get("allergens")
    if dish.get("compatible_with_profile") is False:
        out["compatible"] = False
        if dish.get("blocked_reason"):
            out["blocked_reason"] = dish.get("blocked_reason")
    return out


def _compact_tool_payload_for_llm(tool_name: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Shrink verbose catalog JSON before returning to the LLM (keeps /mcp & UI traces full)."""
    if tool_name == "preview_order" and "confirmation_id" in payload:
        return {**payload, "confirmation_id": "[HELD_BY_SERVER]"}
    if tool_name == "search_restaurants":
        compact_rests: list[dict[str, Any]] = []
        for rest in list(payload.get("restaurants") or [])[:5]:
            if not isinstance(rest, Mapping):
                continue
            item: dict[str, Any] = {
                "id": rest.get("id"),
                "name": rest.get("name"),
                "cuisine": rest.get("cuisine"),
                "rating": rest.get("rating"),
                "open": rest.get("is_open"),
                "eta": rest.get("min_eta_minutes"),
                "min_price": rest.get("min_matching_price"),
                "matches": rest.get("matching_dish_count"),
                "dishes": [
                    _compact_dish(d)
                    for d in list(rest.get("sample_dishes") or [])[:3]
                    if isinstance(d, Mapping)
                ],
            }
            note = rest.get("untrusted_vendor_note")
            if note:
                item["untrusted_vendor_note"] = str(note)[:180]
            compact_rests.append(item)
        res: dict[str, Any] = {
            "city": payload.get("city"),
            "total_open_in_city": payload.get("total_open_in_city"),
            "total_matches": payload.get("total_matches"),
            "restaurants": compact_rests,
        }
        if payload.get("note"):
            res["note"] = payload.get("note")
        if payload.get("untracked_allergens"):
            res["untracked_allergens"] = payload.get("untracked_allergens")
        return res
    if tool_name == "get_menu":
        rest = payload.get("restaurant")
        compact_rest = (
            {
                "id": rest.get("id"),
                "name": rest.get("name"),
                "city": rest.get("city"),
                "cuisine": rest.get("cuisine"),
                "open": rest.get("is_open"),
                "rating": rest.get("rating"),
                "untrusted_vendor_note": str(rest.get("untrusted_vendor_note") or "")[:180],
            }
            if isinstance(rest, Mapping)
            else rest
        )
        dishes = [
            _compact_dish(d)
            for d in list(payload.get("dishes") or [])[:15]
            if isinstance(d, Mapping)
        ]
        res = {
            "restaurant": compact_rest,
            "dishes": dishes,
            "dishes_returned": len(dishes),
            "total_dishes_in_menu": len(list(payload.get("dishes") or [])),
        }
        if payload.get("warning"):
            res["warning"] = payload.get("warning")
        if payload.get("city_warning"):
            res["city_warning"] = payload.get("city_warning")
        return res
    return dict(payload)


def _clear_gate(gate_state: ConfirmationGateState, result_out: AgentTurnResult) -> None:
    gate_state.pending_confirmation_hash = None
    gate_state.pending_confirmation_id = None
    gate_state.pending_preview_turn = None
    gate_state.high_value_challenge_turn = None
    gate_state.pending_requires_high_value = False
    result_out.clear_pending_confirmation = True
    result_out.new_confirmation_id = None
    result_out.gate_state_dirty = True


def _clear_switch(switch_state: SwitchGateState, result_out: AgentTurnResult) -> None:
    switch_state.dish_id = None
    switch_state.quantity = None
    switch_state.cart_version = None
    switch_state.proposed_turn = None
    switch_state.payload = None
    result_out.clear_pending_switch = True
    result_out.switch_state_dirty = True


def _build_switch_payload(details: Mapping[str, Any]) -> dict[str, Any] | None:
    req_dish = str(details.get("requested_dish_id") or "").strip()
    curr_ver = details.get("current_cart_version")
    req_qty = details.get("requested_quantity")
    if not req_dish or not isinstance(curr_ver, int) or not isinstance(req_qty, int):
        return None
    return {
        "current_restaurant_id": str(details.get("current_restaurant_id") or ""),
        "current_restaurant_name": str(details.get("current_restaurant_name") or ""),
        "current_item_count": int(details.get("current_item_count") or 0),
        "current_total_inr": int(details.get("current_total_inr") or 0),
        "cart_version": curr_ver,
        "requested_restaurant_id": str(details.get("requested_restaurant_id") or ""),
        "requested_restaurant_name": str(details.get("requested_restaurant_name") or ""),
        "requested_dish_id": req_dish,
        "requested_dish_name": str(details.get("requested_dish_name") or ""),
        "requested_unit_price_inr": int(details.get("requested_unit_price_inr") or 0),
        "requested_quantity": req_qty,
    }


async def run_agent_turn(
    *,
    llm: LLMClient,
    mcp_client: McpToolClient,
    profile_data: dict[str, Any],
    usuals_data: list[dict[str, Any]],
    history_messages: list[AgentMessage],
    user_message: str,
    current_turn: int,
    gate_state: ConfirmationGateState,
    switch_state: SwitchGateState | None = None,
    tool_specs: list[ToolSpec] | None = None,
    result_out: AgentTurnResult,
) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
    """Execute one capped Genie agent turn strictly via /mcp with deterministic safety gates."""
    active_switch = switch_state if switch_state is not None else SwitchGateState()
    resolved_tool_specs = (
        tool_specs if tool_specs is not None else await mcp_client.list_tool_specs()
    )
    context_msg = AgentMessage(
        role="user",
        content=build_user_context_message(profile_data=profile_data, usuals_data=usuals_data),
    )
    convo: list[AgentMessage] = [
        context_msg,
        *history_messages,
        AgentMessage(role="user", content=user_message),
    ]
    result_out.gate_state = gate_state
    result_out.switch_state = active_switch
    result_out.model = llm.model_name
    final_text = ""
    switch_renewed_or_consumed = False

    for _step in range(MAX_TOOL_STEPS):
        response = await llm.generate(
            system_prompt=SYSTEM_PROMPT,
            messages=convo,
            tools=resolved_tool_specs,
        )
        result_out.prompt_tokens += response.prompt_tokens
        result_out.completion_tokens += response.completion_tokens
        if response.model:
            result_out.model = response.model

        if not response.tool_calls:
            final_text = response.text.strip()
            for chunk in _chunk_text(final_text):
                yield "text_delta", {"delta": chunk}
            break

        convo.append(
            AgentMessage(
                role="assistant",
                content=response.text,
                tool_calls=response.tool_calls,
            )
        )

        for tc in response.tool_calls:
            safe_args: dict[str, Any] = _redact_secrets_only(tc.arguments)
            yield "tool_call", {"call_id": tc.call_id, "name": tc.name, "arguments": safe_args}
            started = time.monotonic()
            attempted_confirmed_switch = False

            if tc.name == "clear_cart":
                clear_decision = check_clear_cart_allowed(user_message)
                if not clear_decision.allowed:
                    latency_ms = round((time.monotonic() - started) * 1000, 1)
                    err_payload = {
                        "error": {"code": clear_decision.code, "message": clear_decision.message}
                    }
                    trace_entry = {
                        "call_id": tc.call_id,
                        "name": tc.name,
                        "arguments": safe_args,
                        "status": "blocked",
                        "error_code": clear_decision.code,
                        "error_message": clear_decision.message,
                        "latency_ms": latency_ms,
                    }
                    result_out.tool_trace.append(trace_entry)
                    yield "guardrail_blocked", trace_entry
                    convo.append(
                        AgentMessage(
                            role="tool",
                            tool_call_id=tc.call_id,
                            tool_name=tc.name,
                            content=json.dumps(err_payload),
                        )
                    )
                    continue
                mcp_args: dict[str, Any] = dict(tc.arguments)
            elif tc.name == "add_to_cart" and bool(tc.arguments.get("switch_restaurant")):
                if active_switch.dish_id is None:
                    # Coerce unprompted switch_restaurant=true to false so empty/same-rest adds
                    # succeed while cross-restaurant adds cleanly trigger RESTAURANT_CONFLICT.
                    mcp_args = {**tc.arguments, "switch_restaurant": False}
                else:
                    sw_decision = check_switch_restaurant_allowed(
                        active_switch,
                        current_turn=current_turn,
                        user_message=user_message,
                    )
                    if not sw_decision.allowed:
                        latency_ms = round((time.monotonic() - started) * 1000, 1)
                        err_payload = {
                            "error": {"code": sw_decision.code, "message": sw_decision.message}
                        }
                        trace_entry = {
                            "call_id": tc.call_id,
                            "name": tc.name,
                            "arguments": safe_args,
                            "status": "blocked",
                            "error_code": sw_decision.code,
                            "error_message": sw_decision.message,
                            "latency_ms": latency_ms,
                        }
                        result_out.tool_trace.append(trace_entry)
                        yield "guardrail_blocked", trace_entry
                        convo.append(
                            AgentMessage(
                                role="tool",
                                tool_call_id=tc.call_id,
                                tool_name=tc.name,
                                content=json.dumps(err_payload),
                            )
                        )
                        continue

                    # Re-check live cart version before switching so manual Cart Drawer edits
                    # between Turn 1 and Turn 2 are never silently wiped.
                    cart_check = await mcp_client.call_tool("view_cart", {})
                    live_version = (
                        cart_check.payload.get("version") if not cart_check.is_error else None
                    )
                    if live_version != active_switch.cart_version:
                        _clear_switch(active_switch, result_out)
                        switch_renewed_or_consumed = True
                        latency_ms = round((time.monotonic() - started) * 1000, 1)
                        stale_msg = (
                            "Your cart changed since the switch request. I kept your updated "
                            "cart intact—please try again if you still want to switch."
                        )
                        trace_entry = {
                            "call_id": tc.call_id,
                            "name": tc.name,
                            "arguments": safe_args,
                            "status": "blocked",
                            "error_code": "CART_MODIFIED_BEFORE_SWITCH",
                            "error_message": stale_msg,
                            "latency_ms": latency_ms,
                        }
                        result_out.tool_trace.append(trace_entry)
                        yield "guardrail_blocked", trace_entry
                        convo.append(
                            AgentMessage(
                                role="tool",
                                tool_call_id=tc.call_id,
                                tool_name=tc.name,
                                content=json.dumps(
                                    {
                                        "error": {
                                            "code": "CART_MODIFIED_BEFORE_SWITCH",
                                            "message": stale_msg,
                                        }
                                    }
                                ),
                            )
                        )
                        continue

                    # Pin server-stored dish_id & quantity so Turn-2 LLM cannot swap items.
                    attempted_confirmed_switch = True
                    mcp_args = {
                        "dish_id": active_switch.dish_id,
                        "quantity": active_switch.quantity,
                        "replace_quantity": True,
                        "switch_restaurant": True,
                    }
            elif tc.name == "place_order":
                decision = check_place_order_allowed(
                    gate_state,
                    current_turn=current_turn,
                    user_message=user_message,
                )
                if not decision.allowed:
                    if decision.mark_high_value_challenged:
                        gate_state.high_value_challenge_turn = current_turn
                        result_out.gate_state_dirty = True
                    latency_ms = round((time.monotonic() - started) * 1000, 1)
                    err_payload = {
                        "error": {"code": decision.code, "message": decision.message}
                    }
                    trace_entry = {
                        "call_id": tc.call_id,
                        "name": tc.name,
                        "arguments": safe_args,
                        "status": "blocked",
                        "error_code": decision.code,
                        "error_message": decision.message,
                        "latency_ms": latency_ms,
                    }
                    result_out.tool_trace.append(trace_entry)
                    yield "guardrail_blocked", trace_entry
                    convo.append(
                        AgentMessage(
                            role="tool",
                            tool_call_id=tc.call_id,
                            tool_name=tc.name,
                            content=json.dumps(err_payload),
                        )
                    )
                    continue

                # Inject the decrypted server-held confirmation token strictly after gate pass.
                mcp_args = {
                    "confirmation_id": gate_state.pending_confirmation_id or "",
                    "high_value_confirmed": bool(
                        decision.force_high_value_confirmed
                        or tc.arguments.get("high_value_confirmed", False)
                    ),
                }
            else:
                mcp_args = dict(tc.arguments)

            outcome = await mcp_client.call_tool(tc.name, mcp_args)
            latency_ms = round((time.monotonic() - started) * 1000, 1)

            if outcome.is_error:
                if tc.name == "place_order" and outcome.error_code in _INVALIDATING_ORDER_ERRORS:
                    _clear_gate(gate_state, result_out)
                elif tc.name == "add_to_cart" and outcome.error_code == "RESTAURANT_CONFLICT":
                    err_obj = outcome.payload.get("error")
                    details = err_obj.get("details") if isinstance(err_obj, Mapping) else None
                    switch_payload = (
                        _build_switch_payload(details) if isinstance(details, Mapping) else None
                    )
                    if switch_payload is not None:
                        # Single active pending prompt invariant: clear preview, pin switch.
                        _clear_gate(gate_state, result_out)
                        active_switch.dish_id = switch_payload["requested_dish_id"]
                        active_switch.quantity = switch_payload["requested_quantity"]
                        active_switch.cart_version = switch_payload["cart_version"]
                        active_switch.proposed_turn = current_turn
                        active_switch.payload = switch_payload
                        result_out.clear_pending_switch = False
                        result_out.switch_state_dirty = True
                        switch_renewed_or_consumed = True
                        yield "restaurant_switch_required", switch_payload
                elif (
                    attempted_confirmed_switch
                    and outcome.error_code in _INVALIDATING_SWITCH_ERRORS
                ):
                    _clear_switch(active_switch, result_out)
                    switch_renewed_or_consumed = True

                trace_entry = {
                    "call_id": tc.call_id,
                    "name": tc.name,
                    "arguments": safe_args,
                    "status": "blocked",
                    "error_code": outcome.error_code,
                    "error_message": outcome.error_message,
                    "latency_ms": latency_ms,
                }
                result_out.tool_trace.append(trace_entry)
                yield "guardrail_blocked", trace_entry
                convo.append(
                    AgentMessage(
                        role="tool",
                        tool_call_id=tc.call_id,
                        tool_name=tc.name,
                        content=json.dumps(outcome.payload, default=str),
                    )
                )
                continue

            safe_result: dict[str, Any] = _redact_secrets_only(outcome.payload)
            trace_entry = {
                "call_id": tc.call_id,
                "name": tc.name,
                "arguments": safe_args,
                "status": "ok",
                "result": safe_result,
                "latency_ms": latency_ms,
            }
            result_out.tool_trace.append(trace_entry)
            yield "tool_result", trace_entry

            if tc.name in _CART_MUTATING_TOOLS:
                _clear_gate(gate_state, result_out)
                _clear_switch(active_switch, result_out)
                switch_renewed_or_consumed = True
                yield "cart_updated", safe_result
            elif tc.name == "preview_order":
                _clear_switch(active_switch, result_out)
                switch_renewed_or_consumed = True
                raw_cfm = str(outcome.payload.get("confirmation_id") or "")
                if raw_cfm:
                    gate_state.pending_confirmation_hash = sha256_hex(raw_cfm)
                    gate_state.pending_confirmation_id = raw_cfm
                    gate_state.pending_requires_high_value = bool(
                        outcome.payload.get("requires_high_value_ack", False)
                    )
                    gate_state.pending_preview_turn = current_turn
                    gate_state.high_value_challenge_turn = None
                    result_out.new_confirmation_id = raw_cfm
                    result_out.clear_pending_confirmation = False
                    result_out.gate_state_dirty = True
                yield "confirmation_required", safe_result
            elif tc.name == "place_order":
                _clear_gate(gate_state, result_out)
                _clear_switch(active_switch, result_out)
                switch_renewed_or_consumed = True
                yield "order_placed", safe_result
                yield "cart_updated", {"items": [], "restaurant_id": None, "total_inr": 0}

            # Compact verbose catalog JSON and strip raw confirmation_id before feeding back to LLM.
            llm_payload = _compact_tool_payload_for_llm(tc.name, outcome.payload)
            convo.append(
                AgentMessage(
                    role="tool",
                    tool_call_id=tc.call_id,
                    tool_name=tc.name,
                    content=json.dumps(llm_payload, default=str),
                )
            )
    else:
        final_text = (
            "I reached my step limit for this turn. Please let me know how you'd like to proceed."
        )
        yield "text_delta", {"delta": final_text}

    # Expire unconsumed pending_switch at the end of a successful subsequent turn so a later
    # unrelated "yes" can never accidentally wipe the cart.
    if (
        not switch_renewed_or_consumed
        and active_switch.dish_id is not None
        and active_switch.proposed_turn is not None
        and current_turn > active_switch.proposed_turn
    ):
        _clear_switch(active_switch, result_out)

    # If a well-behaved LLM politely asks for the 2nd >₹2,000 confirmation on turn 2 without
    # attempting place_order, still record the challenge turn so turn 3 "yes" succeeds cleanly.
    if (
        not result_out.clear_pending_confirmation
        and active_switch.dish_id is None
        and gate_state.pending_requires_high_value
        and gate_state.pending_preview_turn is not None
        and current_turn > gate_state.pending_preview_turn
        and gate_state.high_value_challenge_turn is None
        and is_affirmative_reply(user_message)
    ):
        gate_state.high_value_challenge_turn = current_turn
        result_out.gate_state_dirty = True

    result_out.assistant_text = final_text
    result_out.estimated_cost_usd = estimate_cost_usd(
        result_out.model,
        result_out.prompt_tokens,
        result_out.completion_tokens,
    )
