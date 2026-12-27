from __future__ import annotations

import re
from dataclasses import dataclass

from backend.app.core.errors import GuardrailError
from backend.app.schemas.common import normalize_allergens, normalize_diet

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MAX_VENDOR_NOTE_LEN = 500


@dataclass(frozen=True, slots=True)
class DishCheckResult:
    allowed: bool
    code: str | None = None
    message: str | None = None
    conflicting_allergens: tuple[str, ...] = ()


def is_diet_compatible(user_diet: str, dish_veg_type: str, dish_jain_friendly: bool) -> bool:
    """Deterministic 4-diet compatibility matrix (enforced in code, never prompt-only)."""
    diet = normalize_diet(user_diet)
    veg_type = dish_veg_type.strip().lower()
    if diet == "jain":
        return veg_type == "veg" and bool(dish_jain_friendly)
    if diet == "veg":
        return veg_type == "veg"
    if diet == "eggetarian":
        return veg_type in {"veg", "egg"}
    return True  # nonveg


def find_allergen_conflicts(user_allergens: list[str], dish_allergens: list[str]) -> list[str]:
    user_set = set(normalize_allergens(user_allergens))
    if not user_set or not dish_allergens:
        return []
    dish_set = set(normalize_allergens(dish_allergens))
    return sorted(user_set.intersection(dish_set))


def check_dish_compatibility(
    *,
    user_diet: str,
    user_allergens: list[str],
    restaurant_is_open: bool,
    dish_veg_type: str,
    dish_jain_friendly: bool,
    dish_allergens: list[str],
    dish_id: str | None = None,
    dish_name: str | None = None,
    restaurant_id: str | None = None,
) -> DishCheckResult:
    """Check closed status, diet, and allergens deterministically in priority order."""
    label = f"{dish_name} ({dish_id})" if dish_name and dish_id else (dish_id or "dish")

    if not restaurant_is_open:
        rest_label = restaurant_id or "This restaurant"
        return DishCheckResult(
            allowed=False,
            code="RESTAURANT_CLOSED",
            message=f"{rest_label} is currently closed and cannot accept orders.",
        )

    conflicts = find_allergen_conflicts(user_allergens, dish_allergens)
    if conflicts:
        joined = ", ".join(conflicts)
        return DishCheckResult(
            allowed=False,
            code="ALLERGEN_CONFLICT",
            message=f"Blocked {label}: contains allergen(s) in your profile ({joined}).",
            conflicting_allergens=tuple(conflicts),
        )

    if not is_diet_compatible(user_diet, dish_veg_type, dish_jain_friendly):
        diet = normalize_diet(user_diet)
        return DishCheckResult(
            allowed=False,
            code="DIET_CONFLICT",
            message=(
                f"Blocked {label}: incompatible with your '{diet}' diet "
                f"(dish is '{dish_veg_type}', jain_friendly={bool(dish_jain_friendly)})."
            ),
        )

    return DishCheckResult(allowed=True)


def assert_dish_allowed(
    *,
    user_diet: str,
    user_allergens: list[str],
    restaurant_is_open: bool,
    dish_veg_type: str,
    dish_jain_friendly: bool,
    dish_allergens: list[str],
    dish_id: str,
    dish_name: str,
    restaurant_id: str,
) -> None:
    result = check_dish_compatibility(
        user_diet=user_diet,
        user_allergens=user_allergens,
        restaurant_is_open=restaurant_is_open,
        dish_veg_type=dish_veg_type,
        dish_jain_friendly=dish_jain_friendly,
        dish_allergens=dish_allergens,
        dish_id=dish_id,
        dish_name=dish_name,
        restaurant_id=restaurant_id,
    )
    if not result.allowed and result.code and result.message:
        details: dict[str, object] = {
            "dish_id": dish_id,
            "restaurant_id": restaurant_id,
        }
        if result.conflicting_allergens:
            details["conflicting_allergens"] = list(result.conflicting_allergens)
        raise GuardrailError(result.code, result.message, details=details)


def is_high_value(total_inr: int, threshold_inr: int = 2000) -> bool:
    """Strictly greater than ₹2,000 triggers double confirmation."""
    return total_inr > threshold_inr


def build_city_warning(
    restaurant_city: str,
    restaurant_name: str,
    restaurant_id: str,
    profile_city: str,
) -> str | None:
    """Return a non-blocking warning when restaurant city differs from delivery city."""
    rest_c = restaurant_city.strip()
    prof_c = profile_city.strip()
    if not rest_c or not prof_c or rest_c.casefold() == prof_c.casefold():
        return None
    return (
        f"{restaurant_name} ({restaurant_id}) is in {rest_c}, not your delivery city "
        f"({prof_c}). Cross-city delivery may not be serviceable."
    )


def sanitize_untrusted_text(raw_text: str, *, max_len: int = _MAX_VENDOR_NOTE_LEN) -> str:
    """Strip control characters and bound length for untrusted vendor catalog fields."""
    cleaned = _CONTROL_CHAR_RE.sub("", raw_text).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3].rstrip() + "..."
    return cleaned
