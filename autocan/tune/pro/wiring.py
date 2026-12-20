"""One place that wires every pro area of Tunen into the app (docs/V5.md). server/app.py calls add_pro_routes() right after
tune/routes.add_routes() and before the /api/{tail} catch-all.

Each area owns its module and its routes file; this file only calls them in a fixed order and keeps their services on the
TuneManager (`mgr.pro`), so the v4.2 request flow (tune/requests.py: mapfind_save, checksum_fix) can reach them after a human
approved a request. A broken area is logged and skipped: it can never take the rest of Tunen or the app down.
"""
from __future__ import annotations

import importlib
import logging
from typing import Any

from aiohttp import web

log = logging.getLogger("autocan.tune.pro")

# (key on mgr.pro, routes module). The order does not matter for the router: every path is distinct.
AREAS: tuple[tuple[str, str], ...] = (
    ("firsttest", "firsttest_routes"),
    ("mapfind", "mapfind_routes"),
    ("editor", "editor_routes"),
    ("formats", "formats_routes"),
    ("checksums", "checksums_routes"),
    ("sensors", "sensors_routes"),
    ("dyno", "dyno_routes"),
    ("discover", "discover_routes"),
    ("workshop", "workshop_routes"),
    ("extwrite", "extwrite_routes"),
    ("ownread", "ownread_routes"),
    ("owner", "owner_routes"),              # v7: eigen methode-plug-in, sleutelbestand, checksumdefinities (/api/v7/owner)
)


def add_pro_routes(app: web.Application, session: Any, mgr: Any) -> dict[str, Any]:
    """Register every pro area. Returns {area: service, True (wired, no service) or None (failed)}; also `mgr.pro`."""
    out: dict[str, Any] = {}
    for key, mod_name in AREAS:
        try:
            mod = importlib.import_module(f"{__package__}.{mod_name}")
            svc = mod.add_routes(app, session, mgr)
            out[key] = svc if svc is not None else True       # True: wired, the area keeps no service object
        except Exception:  # noqa: BLE001 - one area failing must not stop the app; the area's screen shows its 404
            log.exception("tune: pro-onderdeel %s kon niet starten", key)
            out[key] = None
    try:
        mgr.pro = out
    except AttributeError:          # a manager with __slots__ (tests): the request kinds then answer "niet beschikbaar"
        pass
    return out
