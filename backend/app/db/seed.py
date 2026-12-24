from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging, get_logger
from backend.app.db.models import Dish, Restaurant
from backend.app.db.session import build_async_engine

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
BATCH_SIZE = 500
logger = get_logger(__name__)


def load_json_records(path: Path) -> list[dict[str, Any]]:
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected JSON array in {path}")
    return raw


def _transform_restaurant(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]).strip(),
        "name": str(row["name"]),
        "city": str(row["city"]),
        "cuisine": str(row["cuisine"]),
        "description": str(row["description"]),
        "lat": float(row["lat"]),
        "lng": float(row["lng"]),
        "rating": float(row["rating"]),
        "open_hours": str(row["open_hours"]),
        "is_open": bool(row["is_open"]),
        "price_band": int(row["price_band"]),
    }


def _transform_dish(row: dict[str, Any]) -> dict[str, Any]:
    allergens = [
        str(item).strip().lower() for item in row.get("allergens", []) if str(item).strip()
    ]
    return {
        "id": str(row["id"]).strip(),
        "restaurant_id": str(row["restaurant_id"]).strip(),
        "name": str(row["name"]),
        "veg_type": str(row["veg_type"]).strip().lower(),
        "jain_friendly": bool(row["jain_friendly"]),
        "spice_level": int(row["spice_level"]),
        "allergens": allergens,
        "price": int(row["price"]),
        "prep_minutes": int(row["prep_minutes"]),
        "rating": float(row["rating"]),
    }


async def seed_catalog(session: AsyncSession, data_dir: Path = DATA_DIR) -> dict[str, int]:
    """Idempotently upsert restaurants (R001..R120) and dishes (D0001..D3000)."""
    raw_restaurants = load_json_records(data_dir / "restaurants.json")
    restaurants = [_transform_restaurant(r) for r in raw_restaurants]
    dishes = [_transform_dish(d) for d in load_json_records(data_dir / "dishes.json")]

    rest_stmt = pg_insert(Restaurant).values(restaurants)
    rest_upsert = rest_stmt.on_conflict_do_update(
        index_elements=[Restaurant.id],
        set_={
            "name": rest_stmt.excluded.name,
            "city": rest_stmt.excluded.city,
            "cuisine": rest_stmt.excluded.cuisine,
            "description": rest_stmt.excluded.description,
            "lat": rest_stmt.excluded.lat,
            "lng": rest_stmt.excluded.lng,
            "rating": rest_stmt.excluded.rating,
            "open_hours": rest_stmt.excluded.open_hours,
            "is_open": rest_stmt.excluded.is_open,
            "price_band": rest_stmt.excluded.price_band,
        },
    )
    await session.execute(rest_upsert)

    for start in range(0, len(dishes), BATCH_SIZE):
        batch = dishes[start : start + BATCH_SIZE]
        dish_stmt = pg_insert(Dish).values(batch)
        dish_upsert = dish_stmt.on_conflict_do_update(
            index_elements=[Dish.id],
            set_={
                "restaurant_id": dish_stmt.excluded.restaurant_id,
                "name": dish_stmt.excluded.name,
                "veg_type": dish_stmt.excluded.veg_type,
                "jain_friendly": dish_stmt.excluded.jain_friendly,
                "spice_level": dish_stmt.excluded.spice_level,
                "allergens": dish_stmt.excluded.allergens,
                "price": dish_stmt.excluded.price,
                "prep_minutes": dish_stmt.excluded.prep_minutes,
                "rating": dish_stmt.excluded.rating,
            },
        )
        await session.execute(dish_upsert)

    await session.commit()

    restaurant_count = int((await session.execute(select(func.count(Restaurant.id)))).scalar_one())
    dish_count = int((await session.execute(select(func.count(Dish.id)))).scalar_one())
    closed_count = int(
        (
            await session.execute(
                select(func.count(Restaurant.id)).where(Restaurant.is_open.is_(False))
            )
        ).scalar_one()
    )
    return {
        "restaurants": restaurant_count,
        "dishes": dish_count,
        "closed_restaurants": closed_count,
    }


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json_logs=settings.env == "production")
    engine = build_async_engine(settings, use_direct_url=True)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            counts = await seed_catalog(session)
            logger.info("catalog_seeded", **counts)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
