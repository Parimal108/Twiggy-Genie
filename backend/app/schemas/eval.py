from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.core.geo import normalize_city
from backend.app.schemas.common import Diet, normalize_allergens, normalize_diet


class EvalTokenRequest(BaseModel):
    """Required automated-grader contract for POST /api/eval/token."""

    model_config = ConfigDict(extra="forbid")

    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=20)
    city: str = "Bengaluru"
    budget: int = Field(default=500, ge=1, le=100_000)
    address: str | None = Field(default=None, min_length=3, max_length=300)

    @field_validator("diet", mode="before")
    @classmethod
    def validate_diet(cls, value: str) -> Diet:
        return normalize_diet(str(value))

    @field_validator("city")
    @classmethod
    def validate_city(cls, value: str) -> str:
        return normalize_city(value)

    @field_validator("allergens", mode="before")
    @classmethod
    def validate_allergens(cls, value: list[str] | None) -> list[str]:
        return normalize_allergens(value)


class EvalTokenResponse(BaseModel):
    token: str
