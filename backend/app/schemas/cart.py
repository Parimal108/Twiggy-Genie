from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.schemas.common import VegType, normalize_entity_id


class AddToCartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=2, max_length=16)
    quantity: int = Field(default=1, ge=1, le=50)
    replace_quantity: bool = False
    switch_restaurant: bool = False

    @field_validator("dish_id")
    @classmethod
    def validate_dish_id(cls, value: str) -> str:
        return normalize_entity_id(value)


class UpdateCartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=0, le=50)


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int = Field(description="Unit price in INR")
    quantity: int
    line_total: int = Field(description="price * quantity in INR")
    prep_minutes: int


class CartOut(BaseModel):
    currency: str = "INR"
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    restaurant_city: str | None = None
    restaurant_is_open: bool | None = None
    items: list[CartItemOut] = Field(default_factory=list)
    item_count: int = 0
    subtotal_inr: int = 0
    delivery_fee_inr: int = 0
    tax_inr: int = 0
    total_inr: int = 0
    eta_minutes: int | None = None
    version: int = 1
    high_value_order: bool = False
    budget_warning: str | None = None
    city_warning: str | None = None
    untracked_allergens: list[str] = Field(default_factory=list)
