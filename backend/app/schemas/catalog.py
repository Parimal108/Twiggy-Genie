from __future__ import annotations

from pydantic import BaseModel, Field

from backend.app.schemas.common import VegType


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str]
    price: int = Field(gt=0, description="Dish price in INR")
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0, le=5)
    eta_minutes: int | None = None
    compatible_with_profile: bool = True
    blocked_reason: str | None = None


class RestaurantSummaryOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    untrusted_vendor_note: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int = Field(ge=1, le=3)
    distance_km: float | None = None
    min_eta_minutes: int | None = None
    matching_dish_count: int = 0
    min_matching_price: int | None = None
    sample_dishes: list[DishOut] = Field(default_factory=list)


class SearchRestaurantsOut(BaseModel):
    currency: str = "INR"
    city: str | None = None
    total_open_in_city: int
    total_matches: int
    restaurants: list[RestaurantSummaryOut]
    untracked_allergens: list[str] = Field(default_factory=list)
    note: str | None = None


class MenuOut(BaseModel):
    currency: str = "INR"
    restaurant: RestaurantSummaryOut
    dishes: list[DishOut]
    warning: str | None = None
    city_warning: str | None = None
    untracked_allergens: list[str] = Field(default_factory=list)
