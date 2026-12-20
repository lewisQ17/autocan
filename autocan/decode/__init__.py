"""Automatic decoding of unknown CAN traffic: bit-flip segmentation, counters, checksums, correlation with OBD, DBC fingerprint.

Wiring (INTEGRATOR): `self.decode = make_manager(self)` in the session, `agg.observers.append(self.decode.on_frame)`,
`await self.decode.start()` when the monitor starts, `await self.decode.stop()` when it stops, `self.decode.reset()` on connecting
to another car, `await self.decode.close()` on shutdown, and `decode.routes.add_routes(app, session)` before the /api catch-all.
"""
# autocan.session first: its package __init__ imports session.core, which may import this package while wiring.
from .. import session as _session  # noqa: F401
from .engine import Engine
from .fingerprint import DbcCatalog
from .manager import DecodeManager, make_manager

__all__ = ["DbcCatalog", "DecodeManager", "Engine", "make_manager"]
