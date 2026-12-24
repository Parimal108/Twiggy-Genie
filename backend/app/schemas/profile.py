from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.geo import normalize_city
from backend.app.schemas.common import Diet, normalize_allergens, normalize_diet


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: str | None = None
    address_text: str | None = Field(default=None, min_length=3, max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: Diet | None = None
    allergens: list[str] | None = Field(default=None, max_length=20)
    default_budget_inr: int | None = Field(default=None, ge=1, le=100_000)

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str | None) -> str | None:
        return normalize_city(value) if value is not None else None

    @field_validator("diet", mode="before")
    @classmethod
    def validate_diet(cls, value: str | None) -> Diet | None:
        return normalize_diet(str(value)) if value is not None else None

    @field_validator("allergens", mode="before")
    @classmethod
    def validate_allergens(cls, value: list[str] | None) -> list[str] | None:
        return normalize_allergens(value) if value is not None else None

    @model_validator(mode="after")
    def validate_coords_pair(self) -> ProfileUpdateRequest:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must both be provided together or both omitted")
        return self


class PreferenceDishOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    price: int
    veg_type: str
    allergens: list[str]
    reorder_safe: bool
    unsafe_reason: str | None = None


class PastOrderUsualOut(BaseModel):
    restaurant_id: str
    restaurant_name: str
    restaurant_is_open: bool
    order_count: int
    last_ordered_at: datetime
    items: list[PreferenceDishOut]
    estimated_total_inr: int
    reorder_safe: bool
    unsafe_reasons: list[str] = Field(default_factory=list)


class PreferencesOut(BaseModel):
    currency: str = "INR"
    usuals: list[PastOrderUsualOut]
    untracked_allergens: list[str] = Field(default_factory=list)
