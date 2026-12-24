from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from backend.app.core.config import Settings, get_settings


def prepare_asyncpg_connection(raw_url: str) -> tuple[str, dict[str, Any]]:
    """Strip libpq-only query params unsupported by asyncpg and map SSL flags properly."""
    parts = urlsplit(raw_url)
    query_items = parse_qsl(parts.query, keep_blank_values=True)
    filtered: list[tuple[str, str]] = []
    use_ssl = False

    for key, value in query_items:
        lower_key = key.lower()
        lower_val = value.lower()
        if lower_key == "sslmode":
            if lower_val in {"require", "verify-ca", "verify-full"}:
                use_ssl = True
            continue
        if lower_key == "ssl":
            if lower_val in {"true", "1", "require"}:
                use_ssl = True
            continue
        if lower_key == "channel_binding":
            continue
        filtered.append((key, value))

    if parts.hostname and "neon.tech" in parts.hostname.lower():
        use_ssl = True

    clean_url = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(filtered), parts.fragment)
    )

    connect_args: dict[str, Any] = {
        "statement_cache_size": 0,
        "prepared_statement_cache_size": 0,
        "command_timeout": 30,
    }
    if use_ssl:
        connect_args["ssl"] = "require"

    return clean_url, connect_args


def build_async_engine(
    settings: Settings | None = None,
    *,
    use_direct_url: bool = False,
) -> AsyncEngine:
    cfg = settings or get_settings()
    raw_url = cfg.database_url_direct if use_direct_url else cfg.database_url
    clean_url, connect_args = prepare_asyncpg_connection(raw_url)

    if cfg.is_serverless:
        return create_async_engine(
            clean_url,
            poolclass=NullPool,
            pool_pre_ping=True,
            connect_args=connect_args,
        )

    return create_async_engine(
        clean_url,
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = build_async_engine()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _session_factory


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session
