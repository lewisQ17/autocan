"""Second check of "a human in the app itself" for the v8 routes (docs/V8.md); guard_mw in server/app.py is the first."""
from __future__ import annotations

from aiohttp import web

from ..core.model import Blocked
from ..i18n import t as _t


def is_human(request: web.Request) -> bool:
    from .app import ui_token_ok
    if not ui_token_ok(request):
        return False
    return request.method in ("GET", "HEAD") or request.headers.get("Origin") is not None


def need_human(request: web.Request) -> None:
    if not is_human(request):
        raise Blocked(_t("Dit kan alleen een mens vanuit de AutoCAN-app zelf doen."))
