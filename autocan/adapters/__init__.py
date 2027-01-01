"""Adapter registry: importing this package fills autocan.core.adapter.ADAPTERS.

Each module is imported on its own so a missing optional dependency (pyserial, bleak, python-can) or a module that
is not there yet never breaks startup.
"""
from __future__ import annotations

import importlib
import logging

log = logging.getLogger("autocan.adapters")

for _name in ("elm327", "gvret", "pythoncan", "simulator", "j2534", "doip", "kline"):
    try:
        importlib.import_module(f"{__name__}.{_name}")
    except ImportError as _e:
        log.warning("adapter '%s' niet geladen: %s", _name, _e)
    except Exception:  # a broken adapter module must not take the whole app down
        log.exception("adapter '%s' kon niet geladen worden", _name)

del _name
