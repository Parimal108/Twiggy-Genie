from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings
from backend.app.core.geo import (
    CITY_CENTROIDS,
    calculate_eta_minutes,
    normalize_city,
)
from backend.app.core.security import (
    compute_address_hash,
    escape_like,
    generate_bearer_token,
    generate_confirmation_id,
    generate_order_id,
    hash_password,
    redact_dict,
    sha256_hex,
    verify_password,
)
from backend.app.db.session import prepare_asyncpg_connection

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def test_production_rejects_default_secret_and_http_mcp() -> None:
    with pytest.raises(ValidationError):
        Settings(env="production", mcp_internal_url="http://127.0.0.1:8000/mcp")

    with pytest.raises(ValidationError):
        Settings(
            env="production",
            app_secret_key="a" * 40,
            allowed_origins="*",
            allowed_hosts="twiggy-genie.vercel.app",
            mcp_internal_url="https://twiggy-genie.vercel.app/mcp",
        )

    with pytest.raises(ValidationError):
        Settings(
            env="production",
            app_secret_key="a" * 40,
            allowed_origins="https://twiggy-genie.vercel.app",
            allowed_hosts="localhost:*,127.0.0.1:*",
            mcp_internal_url="https://twiggy-genie.vercel.app/mcp",
        )

    valid = Settings(
        env="production",
        app_secret_key="s" * 40,
        allowed_origins="https://twiggy-genie.vercel.app",
        allowed_hosts="twiggy-genie.vercel.app,localhost:*",
        mcp_internal_url="https://twiggy-genie.vercel.app/mcp",
    )
    assert valid.allowed_origins_list == ["https://twiggy-genie.vercel.app"]
    assert valid.allowed_hosts_list == ["twiggy-genie.vercel.app", "localhost:*"]


def test_password_and_token_helpers() -> None:
    hashed = hash_password("StrongPass!123")
    assert verify_password(hashed, "StrongPass!123") is True
    assert verify_password(hashed, "WrongPass!123") is False
    assert verify_password("!", "StrongPass!123") is False

    token = generate_bearer_token()
    confirm = generate_confirmation_id()
    order_id = generate_order_id()
    assert token.startswith("twg_") and len(token) > 40
    assert confirm.startswith("cfm_") and len(confirm) > 30
    assert order_id.startswith("ORD-")
    assert len(sha256_hex(token)) == 64


def test_redact_dict_and_escape_like() -> None:
    redacted = redact_dict(
        {
            "event": "guardrail_block",
            "token": "twg_secret",
            "nested": {"allergens": ["peanut"], "dish_id": "D0156"},
        }
    )
    assert redacted["token"] == "[REDACTED]"
    assert redacted["nested"]["allergens"] == "[REDACTED]"
    assert redacted["nested"]["dish_id"] == "D0156"
    assert escape_like(r"100%_off\now") == r"100\%\_off\\now"


def test_address_hash_and_geo_eta() -> None:
    h1 = compute_address_hash("MG Road, Bengaluru", 12.97, 77.59)
    h2 = compute_address_hash("  mg road, bengaluru  ", 12.970001, 77.590001)
    assert h1 == h2
    assert normalize_city("bangalore") == "Bengaluru"
    assert normalize_city("Bombay") == "Mumbai"
    with pytest.raises(ValueError, match="Unsupported city"):
        normalize_city("Atlantis")

    clat, clng = CITY_CENTROIDS["Bengaluru"]
    eta_same = calculate_eta_minutes(15, clat, clng, clat, clng)
    assert eta_same == 15
    assert calculate_eta_minutes(15, 13.04221, 77.61355, clat, clng) > 15


def test_prepare_asyncpg_connection_strips_libpq_params_for_neon() -> None:
    url, args = prepare_asyncpg_connection(
        "postgresql+asyncpg://u:p@ep-abc-pooler.us-east-2.aws.neon.tech/db"
        "?sslmode=require&channel_binding=require&application_name=twiggy"
    )
    assert "sslmode=" not in url
    assert "channel_binding=" not in url
    assert "application_name=twiggy" in url
    assert args["ssl"] == "require"
    assert args["statement_cache_size"] == 0
    assert args["prepared_statement_cache_size"] == 0
    assert args["command_timeout"] == 30


def test_dataset_files_integrity() -> None:
    restaurants = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    intents = json.loads((DATA_DIR / "intents.json").read_text(encoding="utf-8"))

    assert len(restaurants) == 120
    assert len(dishes) == 3000
    assert len(intents) == 40
    assert sum(1 for r in restaurants if not r["is_open"]) == 9
    assert all(1 <= r["price_band"] <= 3 for r in restaurants)
    assert all(0 <= d["spice_level"] <= 5 for d in dishes)
    assert any(r["id"] == "R001" and r["is_open"] for r in restaurants)
    assert any(d["id"] == "D0001" and d["restaurant_id"] == "R001" for d in dishes)
