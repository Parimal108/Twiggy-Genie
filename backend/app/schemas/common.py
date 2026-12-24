from __future__ import annotations

import re
from typing import Literal

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
VegType = Literal["veg", "egg", "nonveg"]
OrderStatus = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]

ORDER_LIFECYCLE: tuple[OrderStatus, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})
TERMINAL_STATUSES: frozenset[str] = frozenset({"DELIVERED", "CANCELLED"})

CANONICAL_ALLERGENS: frozenset[str] = frozenset(
    {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
)

_DIET_ALIASES: dict[str, Diet] = {
    "veg": "veg",
    "vegetarian": "veg",
    "jain": "jain",
    "eggetarian": "eggetarian",
    "egg": "eggetarian",
    "ovo-vegetarian": "eggetarian",
    "nonveg": "nonveg",
    "non-veg": "nonveg",
    "non veg": "nonveg",
    "non_veg": "nonveg",
}

_ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "ground nut": "peanut",
    "ground nuts": "peanut",
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "nuts": "tree_nut",
    "nut": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "cheese": "dairy",
    "ghee": "dairy",
    "butter": "dairy",
    "paneer": "dairy",
    "cream": "dairy",
    "curd": "dairy",
    "yogurt": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "soy bean": "soy",
    "soy beans": "soy",
    "soyabean": "soy",
    "soya bean": "soy",
    "soy sauce": "soy",
    "tofu": "soy",
    "egg": "egg",
    "eggs": "egg",
    "shellfish": "shellfish",
    "shell fish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "seafood": "shellfish",
    "sea food": "shellfish",
}

_ALLERGEN_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_ -]{0,31}$")
MAX_ALLERGENS = 20


def normalize_diet(raw_diet: str) -> Diet:
    cleaned = " ".join(raw_diet.strip().lower().split())
    canonical = _DIET_ALIASES.get(cleaned)
    if canonical is None:
        raise ValueError(
            f"Unsupported diet '{raw_diet}'. Allowed values: veg, jain, eggetarian, nonveg"
        )
    return canonical


def normalize_allergen(raw_allergen: str) -> str:
    cleaned = " ".join(raw_allergen.strip().lower().replace("-", " ").split())
    if not cleaned:
        raise ValueError("Allergen entry cannot be empty")
    if cleaned in _ALLERGEN_ALIASES:
        return _ALLERGEN_ALIASES[cleaned]
    if not _ALLERGEN_PATTERN.match(cleaned):
        raise ValueError(f"Invalid allergen format: '{raw_allergen}'")
    return cleaned.replace(" ", "_")


def normalize_allergens(raw_allergens: list[str] | None) -> list[str]:
    if not raw_allergens:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for raw in raw_allergens:
        norm = normalize_allergen(raw)
        if norm not in seen:
            seen.add(norm)
            result.append(norm)
    if len(result) > MAX_ALLERGENS:
        raise ValueError(f"At most {MAX_ALLERGENS} allergens are supported")
    return result


def find_untracked_allergens(normalized_allergens: list[str]) -> list[str]:
    """Return profile allergens not tracked in the v1 catalog metadata."""
    return [a for a in normalized_allergens if a not in CANONICAL_ALLERGENS]


def normalize_entity_id(raw_id: str) -> str:
    return raw_id.strip().upper()
