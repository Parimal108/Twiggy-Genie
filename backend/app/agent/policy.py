from __future__ import annotations

import re
from dataclasses import dataclass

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


@dataclass(slots=True)
class ConfirmationGateState:
    pending_confirmation_hash: str | None
    pending_confirmation_id: str | None
    pending_requires_high_value: bool
    pending_preview_turn: int | None
    high_value_challenge_turn: int | None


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
