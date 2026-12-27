from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.agent.mcp_client import build_tool_specs
from backend.app.core.config import Settings, get_settings
from backend.app.core.logging import configure_logging
from backend.app.core.middleware import (
    BodySizeLimitMiddleware,
    RequestIdMiddleware,
    SecurityHeadersMiddleware,
    limiter,
    register_exception_handlers,
)
from backend.app.db.session import dispose_engine
from backend.app.mcp.auth_middleware import McpAuthMiddleware
from backend.app.mcp.server import create_mcp_server
from backend.app.routers import (
    auth,
    cart,
    catalog,
    chat,
    eval_token,
    health,
    mcp_portal,
    orders,
    profile,
    sse,
    voice,
)
from backend.app.schemas.mcp_portal import McpToolInfoOut

_REQUIRED_MCP_TOOLS = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
)
_MUTATING_MCP_TOOLS = frozenset(
    {
        "add_to_cart",
        "preview_order",
        "place_order",
        "cancel_order",
        "update_cart_item",
        "remove_from_cart",
        "clear_cart",
    }
)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    is_prod = cfg.env == "production"
    mcp, mcp_app = create_mcp_server(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        configure_logging(cfg.log_level, json_logs=is_prod)
        live_tools = await mcp.list_tools()
        _app.state.mcp_tools = [
            McpToolInfoOut(
                name=t.name,
                description=t.description or "",
                required_by_spec=(t.name in _REQUIRED_MCP_TOOLS),
                mutates_state=(t.name in _MUTATING_MCP_TOOLS),
            )
            for t in live_tools
        ]
        _app.state.mcp_tool_specs = build_tool_specs(live_tools)
        async with mcp.session_manager.run():
            yield
        await dispose_engine()

    application = FastAPI(
        title="Twiggy Genie API",
        version="0.3.0",
        lifespan=lifespan,
        redirect_slashes=False,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
    )

    application.state.limiter = limiter
    application.state.settings = cfg
    application.state.mcp = mcp
    register_exception_handlers(application, cfg)

    # Middleware order (LIFO): RequestId -> CORS -> SecurityHeaders -> BodyLimit -> McpAuth -> App
    application.add_middleware(McpAuthMiddleware, mcp_app=mcp_app)
    application.add_middleware(BodySizeLimitMiddleware)
    application.add_middleware(SecurityHeadersMiddleware, is_production=is_prod)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Request-Id",
            "Accept",
            "Last-Event-ID",
            "Mcp-Session-Id",
            "Mcp-Protocol-Version",
        ],
        expose_headers=["X-Request-Id", "Mcp-Session-Id"],
    )
    application.add_middleware(RequestIdMiddleware)

    application.include_router(health.router)
    application.include_router(eval_token.router)
    application.include_router(auth.router)
    application.include_router(profile.router)
    application.include_router(catalog.router)
    application.include_router(cart.router)
    application.include_router(orders.router)
    application.include_router(sse.router)
    application.include_router(chat.router)
    application.include_router(voice.router)
    application.include_router(mcp_portal.router)

    return application


app = create_app()
