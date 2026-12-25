from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.app.core.geo import normalize_city
from backend.app.schemas.common import Diet, normalize_allergens, normalize_diet


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    """Internal representation of the verified caller for a request."""

    user_id: uuid.UUID
    token_id: uuid.UUID
    token_type: str
    is_eval_user: bool


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    city: str = "Bengaluru"
    address_text: str | None = Field(default=None, min_length=3, max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=20)
    default_budget_inr: int = Field(default=500, ge=1, le=100_000)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[1]:
            raise ValueError("Enter a valid email address")
        return cleaned

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str) -> str:
        return normalize_city(value)

    @field_validator("diet", mode="before")
    @classmethod
    def validate_diet(cls, value: str) -> Diet:
        return normalize_diet(str(value))

    @field_validator("allergens", mode="before")
    @classmethod
    def validate_allergens(cls, value: list[str] | None) -> list[str]:
        return normalize_allergens(value)

    @model_validator(mode="after")
    def validate_coords_pair(self) -> SignupRequest:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must both be provided together or both omitted")
        return self


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return value.strip().lower()


class AuthUserOut(BaseModel):
    id: uuid.UUID
    email: str
    is_eval_user: bool
    created_at: datetime


class ProfileOut(BaseModel):
    user_id: uuid.UUID
    city: str
    address_text: str
    lat: float
    lng: float
    diet: Diet
    allergens: list[str]
    untracked_allergens: list[str] = Field(default_factory=list)
    default_budget_inr: int
    updated_at: datetime


class AuthSessionOut(BaseModel):
    user: AuthUserOut
    profile: ProfileOut
    token: str
    expires_at: datetime


class MeOut(BaseModel):
    user: AuthUserOut
    profile: ProfileOut
