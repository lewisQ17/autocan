"""Kilometer-controle (v7): compare the km values the car stores in several modules. READ ONLY, there is no write path.

Why: a changed dashboard counter is fraud, and the other modules often still hold the old number. Comparing them is how a buyer (or the
owner of a car) can notice. This module only reads; changing a counter is forbidden (docs/V7.md, README "Veiligheid").

Sources, in this order:
* OBD mode 01 PID A6 (odometer), PID 31 (distance since codes cleared), mode 02 PID A6 (freeze frame): public (SAE J1979).
* Module storage (ECM, IPC, BCM, ABS, TCM, airbag crash record): the FCA Giorgio DIDs are NOT public. Status "leren_nodig" with the
  way to learn them (Meekijken en leren). A DID the owner learned is read from <home>/service/odo_learned.json. In the simulator the
  sim-only DIDs of autocan/kb/data/odo_tpms.json are used. A number is never invented.

Verdict: "klopt" (at least two independent readings agree within the tolerance and nothing contradicts), "wijkt_af" (they differ more
than the tolerance, or a stored value is impossible), "onbekend" (too little to compare). It never says "veilig": all modules can be
changed together, so agreement is no proof. Nothing here has been tested on a real car.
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
from .roles import role_of

log = logging.getLogger("autocan.service.odocheck")

DATA = Path(__file__).resolve().parent.parent / "kb" / "data" / "odo_tpms.json"
READ_SIDS = frozenset({0x01, 0x02, 0x22})        # the only services this package ever sends
NEVER_DIDS = frozenset({0xF190, 0xF18C, 0xF1A0})  # VIN / serial: not a km value, never touched here
OBD_ROLE = "ecm"
PID31_MAX = 65535.0
LEARNED_ROLES = ("ecm", "ipc", "bcm", "abs", "tcm", "orc")
_DID = re.compile(r"^(0[xX])?[0-9a-fA-F]{4}$")

DISCLAIMER_NL = ("Dit is een hulpmiddel en geen bewijs. AutoCAN leest alleen. Dezelfde kilometerstand in meerdere modules betekent niet "
                 "zeker dat er niets aangepast is. Niets hiervan is op een echte auto getest.")
CANNOT_SEE_NL = [
    "Of de teller op alle modules tegelijk is aangepast. Dan staat overal hetzelfde getal.",
    "Modules waarvan het nummer voor de kilometerstand niet publiek is. Die staan op 'leren nodig' tot jij ze zelf hebt geleerd.",
    "In België helpt het Car-Pass-document: dat is verplicht bij de verkoop van een tweedehandsauto.",
]


def load_data() -> dict:
    return safe_loads(DATA.read_text(encoding="utf-8"))


def tolerance(kms: list[float], data: dict | None = None) -> float:
    d = (data or load_data())["odometer"]
    return max(float(d["tolerance_km"]), float(d["tolerance_rel"]) * (max(kms) if kms else 0.0))


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def _km_text(v: float) -> str:
    return f"{int(round(v)):,}".replace(",", ".") + " km"


def load_learned(home: Path | None) -> dict[str, dict]:
    """Owner-learned km DIDs: {"ipc": {"did": "0x1234", "bytes": 3, "scale": 1.0}}. Invalid entries are dropped, never repaired."""
    if home is None:
        return {}
    f = Path(home) / "service" / "odo_learned.json"
    try:
        raw = safe_loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, dict] = {}
    for role, e in (raw.items() if isinstance(raw, dict) else []):
        try:
            if role not in LEARNED_ROLES or not isinstance(e, dict) or not _DID.match(str(e.get("did", ""))):
                continue
            did, n, scale = int(str(e["did"])[-4:], 16), int(e.get("bytes", 0)), float(e.get("scale", 1.0))
            if did in NEVER_DIDS or not 1 <= n <= 4 or not 0 < scale <= 1000:
                continue
            out[role] = {"did": did, "bytes": n, "scale": scale}
        except (TypeError, ValueError):
            continue
    return out


def _reading(rid: str, kind: str, label: str, role: str, source_nl: str, *, status: str, status_nl: str, km: float | None = None,
             key: str | None = None, t: float | None = None, learn_nl: str | None = None) -> dict:
    return {"id": rid, "kind": kind, "label_nl": label, "role": role, "module_key": key, "km": km, "status": status,
            "status_nl": status_nl, "source_nl": source_nl, "read_at": _iso(t) if t is not None else None, "how_to_learn_nl": learn_nl}


def evaluate(readings: list[dict], data: dict | None = None) -> dict:
    """The verdict from the readings (pure function, no I/O). Only readings with status 'gelezen' count."""
    got = [r for r in readings if r.get("status") == "gelezen" and isinstance(r.get("km"), (int, float))]
    odo = [r for r in got if r["kind"] == "kilometerstand"]
    after_clear = [r for r in got if r["kind"] == "afstand_na_wissen"]
    frozen = [r for r in got if r["kind"] == "vriesbeeld"]
    kms = [r["km"] for r in odo]
    tol = tolerance(kms, data)
    problems: list[str] = []
    notes: list[str] = []
    spread = None
    if len(odo) >= 2:
        lo, hi = min(odo, key=lambda r: r["km"]), max(odo, key=lambda r: r["km"])
        spread = hi["km"] - lo["km"]
        if spread > tol:
            problems.append(f"{lo['label_nl']} zegt {_km_text(lo['km'])}, {hi['label_nl']} zegt {_km_text(hi['km'])}: "
                            f"{_km_text(spread)} verschil, meer dan de marge van {_km_text(tol)}.")
    if kms:
        top = max(kms)
        for r in frozen:
            if r["km"] > top + tol:
                problems.append(f"{r['label_nl']} is {_km_text(r['km'])}: meer dan de huidige stand ({_km_text(top)}). "
                                "Een stand uit het verleden kan niet hoger zijn dan nu.")
        for r in after_clear:
            if r["km"] < PID31_MAX and r["km"] > top + tol:
                problems.append(f"{r['label_nl']} is {_km_text(r['km'])}: meer dan de kilometerstand ({_km_text(top)}).")
    if problems:
        state, text = "wijkt_af", "De kilometerstanden wijken af. Vraag uitleg aan de verkoper of laat het nakijken."
    elif len(odo) >= 2:
        state, text = "klopt", (f"{len(odo)} bronnen geven dezelfde kilometerstand (binnen {_km_text(tol)}). "
                                "Dat is geen bewijs dat er niets is aangepast.")
    else:
        state = "onbekend"
        text = "Te weinig om te vergelijken: er is minder dan twee kilometerstanden gelezen."
        notes.append("Eén stand kan niets vergelijken. Leer de kilometerstand van meer modules met Meekijken en leren.")
    if state == "klopt" and any(r["km"] >= PID31_MAX for r in after_clear):
        notes.append("De afstand sinds het wissen zit op zijn maximum (65535 km) en is niet vergeleken.")
    return {"state": state, "label_nl": {"klopt": "Klopt", "wijkt_af": "Wijkt af", "onbekend": "Onbekend"}[state], "text_nl": text,
            "compared": len(odo), "spread_km": spread, "tolerance_km": tol,
            "tolerance_nl": "Marge: 100 km of 1 % van de stand, welke groter is. Modules ronden en lezen niet op hetzelfde moment af.",
            "problems_nl": problems, "notes_nl": notes}


class OdoCheck:
    def __init__(self, session: Any, clock=time.time):
        self.s = session
        self._clock = clock
        self.last: dict | None = None

    # ---- the only way to the car: read services only
    async def _ask(self, ecu: dict, payload: bytes) -> bytes:
        if not payload or payload[0] not in READ_SIDS:
            raise AssertionError("odocheck leest alleen")
        return await mods.exchange(self.s, ecu, payload, source="module", timeout=1.0)

    def _simulation(self) -> bool:
        try:
            return bool(self.s._is_simulation())
        except Exception:  # noqa: BLE001
            return False

    def _ecus(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for e in (getattr(self.s, "vehicle", None) or {}).get("ecus") or []:
            if isinstance(e, dict) and e.get("tx_id") is not None:
                role = role_of(e)
                if role and role not in out:
                    out[role] = e
        return out

    async def _obd(self, rid: str, kind: str, label: str, src: str, ecu: dict | None, payload: bytes, offset: int, size: int,
                   scale: float) -> dict:
        if ecu is None:
            return _reading(rid, kind, label, OBD_ROLE, src, status="niet_gevonden", status_nl="Motorcomputer niet gevonden in de scan.")
        t = self._clock()
        try:
            p = await self._ask(ecu, payload)
        except (UdsNegative, NoData):
            return _reading(rid, kind, label, OBD_ROLE, src, key=ecu.get("key"), t=t, status="niet_ondersteund",
                            status_nl="Deze auto beantwoordt deze vraag niet.")
        except AdapterError as ex:
            return _reading(rid, kind, label, OBD_ROLE, src, key=ecu.get("key"), t=t, status="geen_antwoord", status_nl=str(ex)[:120])
        raw = p[offset:offset + size]
        if len(raw) != size:
            return _reading(rid, kind, label, OBD_ROLE, src, key=ecu.get("key"), t=t, status="ongeldig", status_nl="Antwoord te kort.")
        n = int.from_bytes(raw, "big")
        if n == (1 << (8 * size)) - 1 and size == 4:
            return _reading(rid, kind, label, OBD_ROLE, src, key=ecu.get("key"), t=t, status="ongeldig",
                            status_nl="De module meldt 'geen waarde' (alles op maximum).")
        return _reading(rid, kind, label, OBD_ROLE, src, key=ecu.get("key"), km=n * scale, t=t, status="gelezen", status_nl="Gelezen.")

    async def _did(self, src: dict, ecu: dict | None, spec: dict | None, sim: bool) -> dict:
        rid, role, label = src["id"], src["role"], src["label_nl"]
        learn = load_data()["odometer"]["how_to_learn_nl"]
        if spec is None:
            return _reading(rid, "kilometerstand", label, role, "Nummer niet publiek bekend.", status="leren_nodig",
                            status_nl="Leren nodig: het nummer is niet publiek bekend.", learn_nl=learn)
        src_nl = "Simulatie: nummer door de simulator gekozen." if sim else "Door jou geleerd (odo_learned.json)."
        if ecu is None:
            return _reading(rid, "kilometerstand", label, role, src_nl, status="niet_gevonden",
                            status_nl="Module niet gevonden in de scan.")
        t = self._clock()
        did = spec["did"]
        try:
            p = await self._ask(ecu, bytes([0x22, did >> 8, did & 0xFF]))
        except (UdsNegative, NoData):
            return _reading(rid, "kilometerstand", label, role, src_nl, key=ecu.get("key"), t=t, status="niet_ondersteund",
                            status_nl="De module beantwoordt dit nummer niet.")
        except AdapterError as ex:
            return _reading(rid, "kilometerstand", label, role, src_nl, key=ecu.get("key"), t=t, status="geen_antwoord",
                            status_nl=str(ex)[:120])
        raw = p[3:]
        if len(p) < 3 or ((p[1] << 8) | p[2]) != did or len(raw) != spec["bytes"]:
            return _reading(rid, "kilometerstand", label, role, src_nl, key=ecu.get("key"), t=t, status="ongeldig",
                            status_nl="Antwoord past niet bij wat geleerd is.")
        return _reading(rid, "kilometerstand", label, role, src_nl, key=ecu.get("key"), t=t,
                        km=int.from_bytes(raw, "big") * spec["scale"], status="gelezen", status_nl="Gelezen.")

    def sources(self) -> dict:
        d = load_data()["odometer"]
        learned = load_learned(getattr(self.s, "home", None))
        sim = self._simulation()
        items = [{"id": s["id"], "kind": s["kind"], "role": s["role"], "label_nl": s["label_nl"], "source_nl": s["source_nl"],
                  "status": "publiek"} for s in d["public_sources"]]
        for s in d["module_sources"]:
            st = "geleerd" if s["role"] in learned else ("simulatie" if sim and s["role"] in load_data()["sim"]["odometer_roles"]
                                                         else "leren_nodig")
            items.append({"id": s["id"], "kind": "kilometerstand", "role": s["role"], "label_nl": s["label_nl"], "status": st,
                          "how_to_learn_nl": d["how_to_learn_nl"] if st == "leren_nodig" else None})
        return {"items": items, "simulation": sim, "read_only": True, "disclaimer_nl": DISCLAIMER_NL}

    async def run(self) -> dict:
        data = load_data()
        d = data["odometer"]
        sim = self._simulation()
        learned = load_learned(getattr(self.s, "home", None))
        if sim:
            sd = data["sim"]
            did = int(sd["odometer_did"][-4:], 16)
            for role in sd["odometer_roles"]:
                learned.setdefault(role, {"did": did, "bytes": 4, "scale": 1.0})
        ecus = self._ecus()
        ecm = ecus.get(OBD_ROLE)
        pub = {s["id"]: s for s in d["public_sources"]}
        readings = [
            await self._obd("obd_a6", "kilometerstand", pub["obd_a6"]["label_nl"], pub["obd_a6"]["source_nl"], ecm, b"\x01\xa6", 2, 4, 0.1),
            await self._obd("obd_31", "afstand_na_wissen", pub["obd_31"]["label_nl"], pub["obd_31"]["source_nl"], ecm, b"\x01\x31",
                            2, 2, 1.0),
            await self._obd("obd_02_a6", "vriesbeeld", pub["obd_02_a6"]["label_nl"], pub["obd_02_a6"]["source_nl"], ecm,
                            b"\x02\xa6\x00", 3, 4, 0.1),
        ]
        for src in d["module_sources"]:
            readings.append(await self._did(src, ecus.get(src["role"]), learned.get(src["role"]), sim))
        res = {"ok": True, "at": _iso(self._clock()), "simulation": sim, "read_only": True, "readings": readings,
               "verdict": evaluate(readings, data), "cannot_see_nl": CANNOT_SEE_NL, "disclaimer_nl": DISCLAIMER_NL}
        self.last = res
        return res
