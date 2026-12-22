"""Wires the v6 engine into the app (docs/V6.md). server/app.py calls add_v6_routes() after add_pro_routes() and before the
/api/{tail} catch-all. Sets session.v6 = SimpleNamespace(engine, modules, udslog, requests, owner), registers the engine
routes, then the tools routes of autocan.service.tools_routes (learn, replace, report, displays) in try/except: a broken
tools package is logged and skipped, it never takes the engine or the app down."""
from __future__ import annotations

from ..i18n import t as _t
import logging
from types import SimpleNamespace
from typing import Any

from aiohttp import web

log = logging.getLogger("autocan.service")


def _key_loader(app: web.Application):
    """The owner's key file through the same trust path as the eigen leesmethode (tune/plugins.load_key_file): eigen
    plug-ins on + sha256 pinned by the human. Which file: recipe.security.key_file, else the one approved key file."""
    def load(recipe: dict) -> Any:
        from ..tune import plugins as plg
        from ..tune.routes import TUNE_KEY
        mgr = app.get(TUNE_KEY)
        if mgr is None:
            raise plg.KeyFileError(_t("Tunen is niet beschikbaar, dus er is geen goedgekeurd sleutelbestand."))
        state = getattr(mgr, "_state", {}) or {}
        enabled, approved = state.get("user_plugins"), state.get("plugin_digests") or {}
        name = (recipe.get("security") or {}).get("key_file")
        if not name:
            ok = [k.split("/", 1)[1] for k, v in plg.plugin_digests(mgr.home).items()
                  if k.startswith(plg.KEY_DIR + "/") and enabled is True and approved.get(k) == v]
            if len(ok) != 1:
                raise plg.KeyFileError(_t("Er is geen (of meer dan één) goedgekeurd sleutelbestand; AutoCAN kiest niet zelf."))
            name = ok[0]
        return plg.load_key_file(mgr.home, name, enabled=enabled, approved=approved)
    return load


def add_v6_routes(app: web.Application, session: Any) -> SimpleNamespace:
    from .engine import ServiceEngine
    from .modules import ModuleService
    from .requests import RequestStore
    from .routes import add_routes
    from .udslog import UdsLog

    base = session.home / "service"
    for sub in ("", "backups", "learned", "traces", "replace", "reports", "displays"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    owner = None
    try:
        from .owner_store import OwnerRecipeStore
        owner = OwnerRecipeStore(session.home)
    except Exception:  # noqa: BLE001 - no owner recipes, the bundled catalogue still works
        log.exception("eigen recepten (owner_store) niet beschikbaar")
    udslog = UdsLog(session.emit)
    v6 = SimpleNamespace(udslog=udslog, owner=owner)
    session.v6 = v6
    v6.modules = ModuleService(session)
    v6.engine = ServiceEngine(session, owner_store=owner, key_loader=_key_loader(app))
    v6.requests = RequestStore(base / "requests.json")
    add_routes(app, session)
    try:
        from .tools_routes import add_routes as add_tools_routes
        add_tools_routes(app, session)
    except Exception:  # noqa: BLE001
        log.exception("v6-gereedschap (leren, vervangen, rapport, displays) kon niet starten")
    try:
        from .recipe_share import add_routes as add_share_routes
        add_share_routes(app, session)
    except Exception:  # noqa: BLE001
        log.exception("recepten delen kon niet starten")
    try:
        from .community import add_routes as add_community_routes
        add_community_routes(app, session)   # v7: deel wat werkt, recepten insturen, opt-in recepten van de gemeenschap
    except Exception:  # noqa: BLE001
        log.exception("gemeenschap (deel wat werkt) kon niet starten")
    try:
        from .contribute import add_routes as add_contribute_routes
        add_contribute_routes(app, session)  # help mee: a list on this computer, off until a human says yes (docs/CONTRIBUTIONS.md)
    except Exception:  # noqa: BLE001
        log.exception("help mee kon niet starten")
    try:
        from .knowledge import add_routes as add_knowledge_routes
        add_knowledge_routes(app, session)   # what others learned, per car: opt-in, information only
    except Exception:  # noqa: BLE001
        log.exception("gedeelde kennis kon niet starten")
    try:
        from .odo_tpms_routes import add_routes as add_v7_routes
        add_v7_routes(app, session)          # v7: read-only kilometer-controle + TPMS
    except Exception:  # noqa: BLE001
        log.exception("v7 (kilometer-controle, TPMS) kon niet starten")
    return v6
