from __future__ import annotations

import math

# Verified centroids of the 20 seeded restaurants per city in backend/data/restaurants.json
CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.96801, 77.58710),
    "Chennai": (13.06893, 80.27467),
    "Delhi": (28.62248, 77.21457),
    "Hyderabad": (17.38923, 78.48036),
    "Mumbai": (19.05897, 72.87822),
    "Pune": (18.51159, 73.87447),
}

SUPPORTED_CITIES: frozenset[str] = frozenset(CITY_CENTROIDS.keys())

_CITY_ALIASES: dict[str, str] = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "chennai": "Chennai",
    "madras": "Chennai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "ncr": "Delhi",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "pune": "Pune",
}

DEFAULT_DELIVERY_SPEED_KMH = 25.0


def normalize_city(raw_city: str) -> str:
    cleaned = " ".join(raw_city.strip().lower().split())
    canonical = _CITY_ALIASES.get(cleaned)
    if not canonical:
        supported = ", ".join(sorted(SUPPORTED_CITIES))
        raise ValueError(f"Unsupported city '{raw_city}'. Supported cities: {supported}")
    return canonical


def city_centroid(city: str) -> tuple[float, float]:
    canonical = normalize_city(city)
    return CITY_CENTROIDS[canonical]


def default_address_for_city(city: str) -> str:
    canonical = normalize_city(city)
    return f"City Center, {canonical}"


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    earth_radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return earth_radius_km * c


def calculate_eta_minutes(
    prep_minutes: int,
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: float,
    user_lng: float,
    *,
    speed_kmh: float = DEFAULT_DELIVERY_SPEED_KMH,
) -> int:
    distance_km = haversine_km(restaurant_lat, restaurant_lng, user_lat, user_lng)
    travel_minutes = math.ceil((distance_km / speed_kmh) * 60.0) if distance_km > 0 else 0
    return prep_minutes + travel_minutes
