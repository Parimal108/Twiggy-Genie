from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_AFFIRMATIVE_RE = re.compile(
    r"\b(yes|yep|yeah|yup|ok|okay|sure|confirm|confirmed|proceed|go ahead|"
    r"place it|place order|place the order|order it|approve|approved|"
    r"haan|haa|theek hai|kar do|yes please)\b",
    re.IGNORECASE,
)
_BLOCKING_MODIFIER_RE = re.compile(
    r"\b(no|nope|not|don'?t|do not|never|cancel|wait|stop|hold|change|swap|remove|"
    r"replace|edit|modify|instead|but|actually|maybe|later|add|make it|less)\b",
    re.IGNORECASE,
)

# Dedicated switch/clear predicates so "replace" / "switch" are accepted for cart switching
# while keeping place_order confirmation strictly conservative.
_SWITCH_AFFIRMATIVE_RE = re.compile(
    r"\b(yes|yep|yeah|yup|ok|okay|sure|confirm|confirmed|proceed|go ahead|"
    r"replace(?:\s+(?:my\s+|the\s+)?cart)?|switch(?:\s+(?:my\s+|the\s+)?(?:cart|restaurant))?|"
    r"swap\s+(?:my\s+|the\s+)?(?:cart|restaurant)|haan|haa|theek hai|kar do|yes please)\b",
    re.IGNORECASE,
)
_SWITCH_BLOCKING_RE = re.compile(
    r"\b(no|nope|not|don'?t|do not|never|keep|cancel|wait|stop|hold|"
    r"instead|but|actually|maybe|later|change|remove|edit|modify)\b",
    re.IGNORECASE,
)
_KEEP_CART_RE = re.compile(
    r"\b(keep(?:\s+(?:my|the|current))?(?:\s+cart)?|no|nope|don'?t\s+(?:switch|replace)|"
    r"do\s+not\s+(?:switch|replace)|cancel\s+(?:the\s+)?switch)\b",
    re.IGNORECASE,
)
_KEEP_NEGATION_RE = re.compile(r"\b(don'?t|do\s+not|not|never)\s+keep\b", re.IGNORECASE)
_EXPLICIT_CLEAR_RE = re.compile(
    r"\b(clear(?:\s+(?:my|the))?\s+cart|empty(?:\s+(?:my|the))?\s+cart|"
    r"delete(?:\s+(?:my|the))?\s+cart|reset(?:\s+(?:my|the))?\s+cart|"
    r"remove\s+everything|start\s+over)\b",
    re.IGNORECASE,
)
_CLEAR_BLOCKING_RE = re.compile(
    r"\b(no|nope|not|don'?t|do not|never|wait|stop|hold|maybe|later|keep)\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ConfirmationGateState:
    pending_confirmation_hash: str | None
    pending_confirmation_id: str | None
    pending_requires_high_value: bool
    pending_preview_turn: int | None
    high_value_challenge_turn: int | None


@dataclass(slots=True)
class SwitchGateState:
    dish_id: str | None = None
    quantity: int | None = None
    cart_version: int | None = None
    proposed_turn: int | None = None
    payload: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class GateDecision:
    allowed: bool
    code: str | None = None
    message: str | None = None
    mark_high_value_challenged: bool = False
    force_high_value_confirmed: bool = False


def is_affirmative_reply(user_message: str) -> bool:
    """Conservative explicit-confirmation check rejecting negations, edits, and questions."""
    cleaned = user_message.strip()
    if not cleaned or "?" in cleaned:
        return False
    if _BLOCKING_MODIFIER_RE.search(cleaned):
        return False
    return bool(_AFFIRMATIVE_RE.search(cleaned))


def is_explicit_clear_request(user_message: str) -> bool:
    """Allow clear_cart ONLY when the user unambiguously asked to clear/empty their cart."""
    cleaned = user_message.strip()
    if not cleaned or "?" in cleaned:
        return False
    if _CLEAR_BLOCKING_RE.search(cleaned):
        return False
    return bool(_EXPLICIT_CLEAR_RE.search(cleaned))


def is_switch_affirmative_reply(user_message: str) -> bool:
    """Allow atomic restaurant replacement ONLY on clear user confirmation."""
    cleaned = user_message.strip()
    if not cleaned or "?" in cleaned:
        return False
    if _SWITCH_BLOCKING_RE.search(cleaned):
        return False
    return bool(_SWITCH_AFFIRMATIVE_RE.search(cleaned))


def is_keep_cart_reply(user_message: str) -> bool:
    """Detect when a user opts to retain their existing cart on a restaurant conflict."""
    cleaned = user_message.strip()
    if not cleaned or "?" in cleaned:
        return False
    if _KEEP_NEGATION_RE.search(cleaned):
        return False
    return bool(_KEEP_CART_RE.search(cleaned))


def check_clear_cart_allowed(user_message: str) -> GateDecision:
    """Prevent silent clear_cart calls (e.g., as a shortcut around RESTAURANT_CONFLICT)."""
    if is_explicit_clear_request(user_message):
        return GateDecision(allowed=True)
    return GateDecision(
        allowed=False,
        code="CLEAR_CART_REQUIRES_EXPLICIT_INTENT",
        message=(
            "Never call clear_cart unless the user explicitly asked to clear or empty their cart. "
            "To switch restaurants after RESTAURANT_CONFLICT, ask the user first and then use "
            "add_to_cart(..., switch_restaurant=true) on the next turn."
        ),
    )


def check_switch_restaurant_allowed(
    state: SwitchGateState,
    *,
    current_turn: int,
    user_message: str,
) -> GateDecision:
    """Deterministic 2-turn gate guarding atomic restaurant switches inside Genie."""
    if not state.dish_id or state.quantity is None or state.proposed_turn is None:
        return GateDecision(
            allowed=False,
            code="SWITCH_CONFIRMATION_REQUIRED",
            message=(
                "No pending restaurant switch exists in this conversation. Call add_to_cart "
                "with switch_restaurant=false first, ask the user whether to replace their "
                "current cart, and wait for their explicit reply on the next turn."
            ),
        )

    if current_turn <= state.proposed_turn:
        return GateDecision(
            allowed=False,
            code="SWITCH_CONFIRMATION_REQUIRED",
            message=(
                "A restaurant conflict was detected in this turn. Ask the user once whether to "
                "replace their current cart with the new restaurant or keep their current cart, "
                "and wait for their next turn."
            ),
        )

    if not is_switch_affirmative_reply(user_message):
        return GateDecision(
            allowed=False,
            code="SWITCH_NOT_AFFIRMATIVE",
            message=(
                "The user's latest message did not unambiguously confirm replacing their cart. "
                "Ask clearly whether to replace their current cart or keep it."
            ),
        )

    return GateDecision(allowed=True)


def check_place_order_allowed(
    state: ConfirmationGateState,
    *,
    current_turn: int,
    user_message: str,
) -> GateDecision:
    """Deterministic code-enforced gate blocking same-turn and 1-turn >₹2,000 orders."""
    if not state.pending_confirmation_id or state.pending_preview_turn is None:
        return GateDecision(
            allowed=False,
            code="CONFIRMATION_TURN_REQUIRED",
            message=(
                "No confirmed preview exists yet in this conversation. Call preview_order first, "
                "show the preview to the user, and wait for their explicit confirmation reply."
            ),
        )

    if current_turn <= state.pending_preview_turn:
        return GateDecision(
            allowed=False,
            code="CONFIRMATION_TURN_REQUIRED",
            message=(
                "You just created a preview in this turn. Present the preview details "
                "(items, address, ETA, total) and wait for the user's explicit 'yes' in the next "
                "turn before calling place_order."
            ),
        )

    if not is_affirmative_reply(user_message):
        return GateDecision(
            allowed=False,
            code="CONFIRMATION_NOT_AFFIRMATIVE",
            message=(
                "The user's latest message is not an unambiguous confirmation. Ask the user to "
                "confirm explicitly before placing the order."
            ),
        )

    if state.pending_requires_high_value:
        if (
            state.high_value_challenge_turn is None
            or current_turn <= state.high_value_challenge_turn
        ):
            return GateDecision(
                allowed=False,
                code="HIGH_VALUE_RECONFIRM_REQUIRED",
                message=(
                    "This order exceeds ₹2,000 and requires a SECOND explicit confirmation turn. "
                    "Clearly highlight the high total and ask the user to confirm once more."
                ),
                mark_high_value_challenged=(state.high_value_challenge_turn is None),
            )
        return GateDecision(allowed=True, force_high_value_confirmed=True)

    return GateDecision(allowed=True)
