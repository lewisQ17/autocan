"""TPMS (v7): read the tyre-pressure sensors of the car, READ ONLY, plus the structure of a relearn recipe.

There is no public list of the Giulia's tyre-sensor DIDs and no standard OBD request for them. So on a real car every field is
"leren_nodig" until the owner has learned the numbers (Meekijken en leren) and put them in <home>/service/tpms_learned.json. In the
simulator the sim-only DIDs of autocan/kb/data/odo_tpms.json are used. Nothing is invented. The RF hub (key module) is never read here.

The relearn recipe (`relearn_recipe()`) is only a description with status "leren_nodig" and runnable False: AutoCAN has no way to
start it in v7 (no write path in this file). Nothing here has been tested on a real car.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..safejson import loads as safe_loads
from ..core.model import AdapterError, NoData
from ..protocols.uds import UdsNegative
from . import modules as mods
from .odocheck import NEVER_DIDS, READ_SIDS, load_data
from .roles import role_of

log = logging.getLogger("autocan.service.tpms")

_DID = re.compile(r"^(0[xX])?[0-9a-fA-F]{4}$")
DISCLAIMER_NL = "Niets hiervan is op een echte auto getest. Waar het nummer niet publiek bekend is, staat er 'leren nodig' en geen gok."
SIM_LAYOUT = ("sensor_id", "pressure_kpa", "temperature_c", "battery_pct")      # sim DID: u32 id, u16 kPa, u8 temp+40, u8 battery %


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def load_learned(home: Path | None) -> dict[str, dict]:
    """Owner-learned tyre DIDs: {"vl": {"did": "0x1234", "role": "bcm", "id_bytes": 4, ...}}. Only the fixed sensor layout of
    the simulator is understood; a learned entry must name the same four fields, offsets and scales explicitly."""
    if home is None:
        return {}
    f = Path(home) / "service" / "tpms_learned.json"
    try:
        raw = safe_loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    wheels = {w["id"] for w in load_data()["tpms"]["wheels"]}
    roles = set(load_data()["tpms"]["candidate_roles"])
    out: dict[str, dict] = {}
    for w, e in (raw.items() if isinstance(raw, dict) else []):
        try:
            if w not in wheels or not isinstance(e, dict) or e.get("role") not in roles or not _DID.match(str(e.get("did", ""))):
                continue
            did = int(str(e["did"])[-4:], 16)
            if did in NEVER_DIDS:
                continue
            fields = e.get("fields")
            if not isinstance(fields, dict) or not fields:
                continue
            ok = {}
            for name, fs in fields.items():
                if name in ("sensor_id", "pressure_kpa", "temperature_c", "battery_pct") and isinstance(fs, dict):
                    off, n = int(fs["offset"]), int(fs["bytes"])
                    if 0 <= off <= 16 and 1 <= n <= 4:
                        ok[name] = {"offset": off, "bytes": n, "scale": float(fs.get("scale", 1.0)), "add": float(fs.get("add", 0.0))}
            if ok:
                out[w] = {"did": did, "role": e["role"], "fields": ok}
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _decode(raw: bytes, fields: dict) -> dict:
    out: dict[str, Any] = {}
    for name, fs in fields.items():
        part = raw[fs["offset"]:fs["offset"] + fs["bytes"]]
        if len(part) != fs["bytes"]:
            out[name] = None
            continue
        n = int.from_bytes(part, "big")
        out[name] = f"{n:0{fs['bytes'] * 2}X}" if name == "sensor_id" else round(n * fs["scale"] + fs["add"], 1)
    return out


SIM_FIELDS = {"sensor_id": {"offset": 0, "bytes": 4, "scale": 1.0, "add": 0.0},
              "pressure_kpa": {"offset": 4, "bytes": 2, "scale": 1.0, "add": 0.0},
              "temperature_c": {"offset": 6, "bytes": 1, "scale": 1.0, "add": -40.0},
              "battery_pct": {"offset": 7, "bytes": 1, "scale": 1.0, "add": 0.0}}


def relearn_recipe() -> dict:
    """The generic TPMS relearn recipe structure. Status leren_nodig, never runnable by AutoCAN in v7."""
    r = json.loads(json.dumps(load_data()["tpms_relearn"]))
    r["runnable"] = False
    r["why_not_nl"] = ["Leren nodig: de nummers (of de manier) voor jouw auto zijn niet bevestigd.",
                       "AutoCAN voert dit in v7 niet uit; het recept is een beschrijving."]
    return r


class TpmsReader:
    def __init__(self, session: Any, clock=time.time):
        self.s = session
        self._clock = clock
        self.last: dict | None = None

    def _simulation(self) -> bool:
        try:
            return bool(self.s._is_simulation())
        except Exception:  # noqa: BLE001
            return False

    def _find(self, role: str) -> dict | None:
        for e in (getattr(self.s, "vehicle", None) or {}).get("ecus") or []:
            if isinstance(e, dict) and e.get("tx_id") is not None and role_of(e) == role:
                return e
        return None

    def sources(self) -> dict:
        t = load_data()["tpms"]
        learned = load_learned(getattr(self.s, "home", None))
        sim = self._simulation()
        st = "simulatie" if sim else ("geleerd" if learned else "leren_nodig")
        return {"status": st, "wheels": t["wheels"], "fields": t["fields"], "candidate_roles": t["candidate_roles"],
                "public_source_nl": t["public_source_nl"], "how_to_learn_nl": t["how_to_learn_nl"] if st == "leren_nodig" else None,
                "simulation": sim, "read_only": True, "disclaimer_nl": DISCLAIMER_NL}

    async def read(self) -> dict:
        data = load_data()["tpms"]
        sim = self._simulation()
        learned = load_learned(getattr(self.s, "home", None))
        if sim:
            sd = load_data()["sim"]
            for w, did in sd["tpms_dids"].items():
                learned.setdefault(w, {"did": int(did[-4:], 16), "role": sd["tpms_role"], "fields": SIM_FIELDS})
        sensors = []
        for w in data["wheels"]:
            spec = learned.get(w["id"])
            row = {"wheel": w["id"], "label_nl": w["label_nl"], "status": "leren_nodig", "sensor_id": None, "pressure_kpa": None,
                   "temperature_c": None, "battery_pct": None, "read_at": None,
                   "status_nl": "Leren nodig: het nummer voor deze sensor is niet publiek bekend.",
                   "how_to_learn_nl": data["how_to_learn_nl"]}
            if spec is not None:
                row["how_to_learn_nl"] = None
                ecu = self._find(spec["role"])
                if ecu is None:
                    row.update(status="niet_gevonden", status_nl="Module niet gevonden in de scan.")
                else:
                    row["read_at"] = _iso(self._clock())
                    did = spec["did"]
                    try:
                        if 0x22 not in READ_SIDS:
                            raise AssertionError
                        p = await mods.exchange(self.s, ecu, bytes([0x22, did >> 8, did & 0xFF]), source="module", timeout=1.0)
                        if len(p) < 3 or ((p[1] << 8) | p[2]) != did:
                            row.update(status="ongeldig", status_nl="Antwoord past niet bij de vraag.")
                        else:
                            row.update(_decode(p[3:], spec["fields"]))
                            row.update(status="gelezen", status_nl="Gelezen.")
                    except (UdsNegative, NoData):
                        row.update(status="niet_ondersteund", status_nl="De module beantwoordt dit nummer niet.")
                    except AdapterError as ex:
                        row.update(status="geen_antwoord", status_nl=str(ex)[:120])
            sensors.append(row)
        res = {"ok": True, "at": _iso(self._clock()), "simulation": sim, "read_only": True, "sensors": sensors,
               "disclaimer_nl": DISCLAIMER_NL}
        self.last = res
        return res
