"""Bundled DBC files (CAN databases) and helpers to find and load them.

`available()` feeds GET /api/dbc ("available"); `load(name)` returns a cantools database. See SOURCES.md for
where every file comes from.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .. import ownfiles

log = logging.getLogger("autocan.dbc")

DBC_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True, slots=True)
class BundledDbc:
    name: str          # stable id used by the API, e.g. "fca_giorgio"
    file: str          # file name inside autocan/dbc/
    description: str   # Dutch, shown in the UI
    source: str        # "opendbc" | "autocan"
    buses: tuple[int, ...] = (0,)   # buses of the simulated Giulia where these messages appear

    @property
    def path(self) -> Path:
        return ownfiles.path(DBC_DIR / self.file)

    def to_json(self) -> dict:
        return {"name": self.name, "description": self.description, "source": self.source,
                "file": self.file, "buses": list(self.buses)}


BUNDLED: dict[str, BundledDbc] = {d.name: d for d in (
    BundledDbc("fca_giorgio", "fca_giorgio.dbc",
               "Alfa Romeo Giulia/Stelvio (FCA Giorgio-platform): aandrijf-CAN met toerental, snelheid, "
               "stuurhoek, remmen. Uit opendbc (MIT).", "opendbc", (0,)),
    BundledDbc("obd2_responses", "obd2_responses.dbc",
               "Algemene OBD-II-antwoorden (mode 01) op 7E8/7E9. Werkt op elke auto met CAN-OBD.",
               "autocan", (0,)),
    BundledDbc("autocan_giulia_body_sim", "autocan_giulia_body_sim.dbc",
               "Simulatie: comfort-CAN (bus 1) van de virtuele Giulia. Bestaat niet in een echte auto.",
               "autocan", (1,)),
)}


def available() -> list[dict]:
    """[{name, description, source, file, buses}] for every bundled DBC that exists on disk."""
    out = []
    for d in BUNDLED.values():
        if d.path.is_file():
            out.append(d.to_json())
        else:
            log.error("meegeleverde DBC ontbreekt: %s", d.path)
    return out


def path(name: str) -> Path:
    """Path of a bundled DBC. Raises KeyError for an unknown name."""
    return BUNDLED[name].path


@lru_cache(maxsize=8)
def load(name: str):
    """Load a bundled DBC with cantools (strict=False: tolerate overlapping/unused bits in community DBCs).

    Raises KeyError for an unknown name and cantools' errors for a broken file (callers turn those into a
    Dutch message). The result is cached; treat it as read-only.
    """
    import cantools  # local import: keeps `import autocan.dbc` cheap

    return cantools.database.load_file(str(path(name)), strict=False)
