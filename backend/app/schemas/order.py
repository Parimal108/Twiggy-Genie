from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.cart import CartItemOut
from backend.app.schemas.common import OrderStatus, VegType


class DeliveryAddressSnapshot(BaseModel):
    city: str
    address_text: str
    lat: float
    lng: float


class PreviewOrderOut(BaseModel):
    currency: str = "INR"
    confirmation_id: str
    expires_at: datetime
    restaurant_id: str
    restaurant_name: str
    restaurant_city: str = ""
    delivery_address: DeliveryAddressSnapshot
    items: list[CartItemOut]
    subtotal_inr: int
    delivery_fee_inr: int = 0
    tax_inr: int = 0
    total_inr: int
    eta_minutes: int
    requires_high_value_ack: bool
    city_warning: str | None = None
    warnings: list[str] = Field(default_factory=list)


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=4, max_length=128)
    high_value_confirmed: bool = False


class CancelOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=200)


class OrderItemOut(BaseModel):
    dish_id: str
    name: str
    price: int
    quantity: int
    line_total: int
    veg_type: VegType
    jain_friendly: bool
    spice_level: int
    allergens: list[str]


class OrderStatusEventOut(BaseModel):
    status: OrderStatus
    source: str
    occurred_at: datetime


class OrderOut(BaseModel):
    currency: str = "INR"
    order_id: str
    restaurant_id: str
    restaurant_name: str
    status: OrderStatus
    delivery_address: DeliveryAddressSnapshot
    items: list[OrderItemOut]
    subtotal_inr: int
    delivery_fee_inr: int
    tax_inr: int
    total_inr: int
    eta_minutes: int
    can_cancel: bool
    placed_at: datetime
    delivered_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    status_history: list[OrderStatusEventOut]
