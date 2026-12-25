"""Thin ASGI entrypoint for Vercel Python runtime."""

from __future__ import annotations

from backend.app.main import app

__all__ = ["app"]
