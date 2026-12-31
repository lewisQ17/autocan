"""HTTP routes of the v8 area analyse: everything under /api/v8/analyse/ (docs/V8.md)."""
from __future__ import annotations

from typing import Any

from aiohttp import web


def add_routes(app: web.Application, session: Any, tune_mgr: Any) -> None:
    return None
