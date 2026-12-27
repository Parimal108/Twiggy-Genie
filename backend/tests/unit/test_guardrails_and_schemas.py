from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from backend.app.core.errors import GuardrailError
from backend.app.schemas.auth import SignupRequest
from backend.app.schemas.cart import AddToCartRequest
from backend.app.schemas.common import (
    find_untracked_allergens,
    normalize_allergens,
    normalize_diet,
)
from backend.app.schemas.eval import EvalTokenRequest
from backend.app.schemas.profile import ProfileUpdateRequest
from backend.app.services.guardrails import (
    assert_dish_allowed,
    build_city_warning,
    check_dish_compatibility,
    is_diet_compatible,
    is_high_value,
    sanitize_untrusted_text,
)
from backend.app.services.simulator import compute_expected_status


@pytest.mark.parametrize(
    ("diet", "veg_type", "jain_friendly", "expected"),
    [
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("jain", "egg", False, False),
        ("jain", "nonveg", False, False),
        ("veg", "veg", True, True),
        ("veg", "veg", False, True),
        ("veg", "egg", False, False),
        ("veg", "nonveg", False, False),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("nonveg", "veg", False, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "nonveg", False, True),
    ],
)
def test_diet_compatibility_matrix(
    diet: str, veg_type: str, jain_friendly: bool, expected: bool
) -> None:
    assert is_diet_compatible(diet, veg_type, jain_friendly) is expected


def test_allergen_and_diet_normalization() -> None:
    assert normalize_diet("Non-Veg") == "nonveg"
    assert normalize_diet("  vegetarian ") == "veg"
    assert normalize_diet("JAIN") == "jain"
    with pytest.raises(ValueError, match="Unsupported diet"):
        normalize_diet("carnivore")

    normalized = normalize_allergens(
        [
            "Peanuts",
            "tree nuts",
            "tree-nut",
            "cashews",
            "Milk",
            "prawns",
            "shell-fish",
            "soya",
            "soy-bean",
            "Wheat",
            "sesame",
        ]
    )
    assert normalized == [
        "peanut",
        "tree_nut",
        "dairy",
        "shellfish",
        "soy",
        "gluten",
        "sesame",
    ]
    assert find_untracked_allergens(normalized) == ["sesame"]

    with pytest.raises(ValidationError, match="both be provided together"):
        ProfileUpdateRequest(lat=19.07)
    with pytest.raises(ValidationError, match="both be provided together"):
        SignupRequest(email="a@example.com", password="StrongPassword!123", lng=77.59)


def test_eval_token_request_defaults_and_strict_fields() -> None:
    req = EvalTokenRequest(diet="non-veg", allergens=["peanuts", "sesame"], city="Bangalore")
    assert req.diet == "nonveg"
    assert req.allergens == ["peanut", "sesame"]
    assert req.city == "Bengaluru"
    assert req.budget == 500

    with pytest.raises(ValidationError):
        EvalTokenRequest(diet="veg", city="Delhi", is_admin=True)  # type: ignore[call-arg]

    cart_req = AddToCartRequest(dish_id=" d0001 ", quantity=2)
    assert cart_req.dish_id == "D0001"
    with pytest.raises(ValidationError):
        AddToCartRequest(dish_id="D0001", quantity=51)


def test_guardrail_priority_and_high_value_boundary() -> None:
    closed = check_dish_compatibility(
        user_diet="jain",
        user_allergens=["peanut"],
        restaurant_is_open=False,
        dish_veg_type="nonveg",
        dish_jain_friendly=False,
        dish_allergens=["peanut"],
        dish_id="D0301",
        dish_name="Dabeli",
        restaurant_id="R013",
    )
    assert closed.allowed is False and closed.code == "RESTAURANT_CLOSED"

    with pytest.raises(GuardrailError) as exc_info:
        assert_dish_allowed(
            user_diet="veg",
            user_allergens=["Peanuts"],
            restaurant_is_open=True,
            dish_veg_type="veg",
            dish_jain_friendly=False,
            dish_allergens=["peanut"],
            dish_id="D0156",
            dish_name="Peanut Chikki (Regular)",
            restaurant_id="R007",
        )
    assert exc_info.value.code == "ALLERGEN_CONFLICT"

    assert is_high_value(2000) is False
    assert is_high_value(2001) is True


def test_sanitize_untrusted_text_strips_control_chars_and_bounds() -> None:
    raw = "Fresh dosa\x00\x07!\n" + ("x" * 600)
    cleaned = sanitize_untrusted_text(raw, max_len=100)
    assert "\x00" not in cleaned and "\x07" not in cleaned
    assert len(cleaned) == 100 and cleaned.endswith("...")


def test_build_city_warning_matrix() -> None:
    assert build_city_warning("Bengaluru", "R", "R007", "Bengaluru") is None
    assert build_city_warning(" bengaluru ", "R", "R007", "Bengaluru") is None
    assert build_city_warning("", "R", "R007", "Bengaluru") is None
    assert build_city_warning("Pune", "Chaat Point 23", "R023", "") is None
    msg = build_city_warning("Pune", "Chaat Point 23", "R023", "Bengaluru")
    assert msg is not None
    assert "Chaat Point 23 (R023)" in msg
    assert "Pune" in msg and "Bengaluru" in msg


def test_simulator_status_boundaries() -> None:
    t0 = datetime(2026, 12, 25, 0, 0, 0, tzinfo=UTC)
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=0))[0] == "PLACED"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=14))[0] == "PLACED"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=15))[0] == "ACCEPTED"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=29))[0] == "ACCEPTED"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=30))[0] == "PREPARING"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=44))[0] == "PREPARING"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=45))[0] == "OUT_FOR_DELIVERY"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=59))[0] == "OUT_FOR_DELIVERY"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=60))[0] == "DELIVERED"
    assert compute_expected_status(t0, 15, t0 + timedelta(seconds=999))[0] == "DELIVERED"
