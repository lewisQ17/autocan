"""Car packs: one JSON file with everything known about one car, installed by the user.

`{id, name, match:{make, model, years, engines}, pids:[], dtcs:{}, recipes:[], actions:[], scripts:[]}`. Every entry in every
list must carry `source` and `confidence` (verified | answered | likely | uncertain | unverified): a pack without them is refused,
because an unlabelled claim about a car is exactly what this app must not store. Packs are data: installing one transmits
nothing, `actions` are only stored for the Functions and Agent modules (which run them through the guard and a human
confirmation), and PIDs still need a successful probe before they count as "answered".
Stored as <home>/packs/<id>.json.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from ..safejson import loads as safe_loads
from .. import ownfiles
from ..core.model import AdapterError
from ..session.durable import quarantine, write_text_durable
from ..session.errors import BadRequest, NotFound
from .commands import CONFIDENCES, Command
from .custom_pids import entry_to_command
from .obdb import norm

log = logging.getLogger("autocan.vehicles.packs")

MAX_PACK_BYTES = 2 * 1024 * 1024
MAX_PIDS = 3000
MAX_DTCS = 5000
MAX_LIST = 500
_ID = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,63}$")
_DTC = re.compile(r"^[PBCU][0-9A-F]{4}$")
EXAMPLE = Path(__file__).resolve().parent / "data" / "packs" / "voorbeeld-pack.json"
BUILTIN = EXAMPLE.parent / "ingebouwd"
_RANK = {"ja": 2, "misschien": 1, "nee": 0}


def _need_label(item: Any, where: str) -> None:
    if not isinstance(item, dict):
        raise BadRequest(f"{where}: verwacht een object.")
    if not str(item.get("source") or "").strip():
        raise BadRequest(f"{where}: 'source' ontbreekt. Elk onderdeel van een pakket moet zeggen waar het vandaan komt.")
    if item.get("confidence") not in CONFIDENCES:
        raise BadRequest(f"{where}: 'confidence' ontbreekt of is onbekend (kies uit: {', '.join(CONFIDENCES)}).")


def _years(v: Any) -> list[int] | None:
    if v in (None, [], ""):
        return None
    if isinstance(v, dict):
        v = [v.get("from"), v.get("to")]
    if isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in v) and v[0] <= v[1]:
        return [int(v[0]), int(v[1])]
    raise BadRequest("match.years moet [van, tot] zijn, bijvoorbeeld [2017, 2024].")


def validate_pack(pack: Any) -> dict:
    """Return a clean copy or raise BadRequest (Dutch)."""
    if not isinstance(pack, dict):
        raise BadRequest("Een autopakket moet een JSON-object zijn.")
    if len(json.dumps(pack)) > MAX_PACK_BYTES:
        raise BadRequest("Dit pakket is groter dan 2 MB.")
    pid = str(pack.get("id") or "")
    if not _ID.match(pid):
        raise BadRequest("Het pakket heeft een 'id' nodig van kleine letters, cijfers, _ en - (hoogstens 64 tekens).")
    name = str(pack.get("name") or "").strip()
    if not name or len(name) > 120:
        raise BadRequest("Het pakket heeft een naam nodig (hoogstens 120 tekens).")
    m = pack.get("match")
    if not isinstance(m, dict) or not str(m.get("make") or "").strip():
        raise BadRequest("'match.make' ontbreekt: zeg voor welk merk dit pakket bedoeld is.")
    engines = m.get("engines") or []
    if not isinstance(engines, list) or not all(isinstance(e, str) for e in engines):
        raise BadRequest("match.engines moet een lijst met tekst zijn.")
    clean = {"id": pid, "name": name, "description": str(pack.get("description") or "")[:1000],
             "version": str(pack.get("version") or "1")[:20], "license": str(pack.get("license") or "")[:60],
             "match": {"make": str(m["make"]).strip(), "model": (str(m["model"]).strip() or None) if m.get("model") else None,
                       "years": _years(m.get("years")), "engines": [e.strip() for e in engines if e.strip()]}}
    pids = pack.get("pids") or []
    if not isinstance(pids, list) or len(pids) > MAX_PIDS:
        raise BadRequest(f"'pids' moet een lijst zijn van hoogstens {MAX_PIDS} items.")
    for i, e in enumerate(pids):
        _need_label(e, f"pids[{i}]")
        try:
            entry_to_command(e, layer="pack")
        except BadRequest as err:
            raise BadRequest(f"pids[{i}] ({e.get('name', '?')}): {err}") from err
    clean["pids"] = pids
    dtcs = pack.get("dtcs") or {}
    if not isinstance(dtcs, dict) or len(dtcs) > MAX_DTCS:
        raise BadRequest(f"'dtcs' moet een object zijn met hoogstens {MAX_DTCS} codes.")
    for code, d in dtcs.items():
        if not _DTC.match(str(code)):
            raise BadRequest(f"dtcs: '{code}' is geen geldige foutcode (bijvoorbeeld P0420).")
        _need_label(d, f"dtcs.{code}")
    clean["dtcs"] = dtcs
    for key in ("recipes", "actions", "scripts"):
        items = pack.get(key) or []
        if not isinstance(items, list) or len(items) > MAX_LIST:
            raise BadRequest(f"'{key}' moet een lijst zijn van hoogstens {MAX_LIST} items.")
        for i, it in enumerate(items):
            _need_label(it, f"{key}[{i}]")
        clean[key] = items
    return clean


def _entry_make_key(text: str, find_make) -> str:
    return (find_make(text) if find_make else None) or norm(text)


def pack_match(pack: dict, make: str | None, model: str | None, year: int | None, engine: str | None, find_make=None) -> str:
    """'ja' | 'misschien' | 'nee' for one pack and this car (unknown facts give 'misschien', never 'ja')."""
    m = pack["match"]
    if not make:
        return "misschien"
    if _entry_make_key(m["make"], find_make) != _entry_make_key(make, find_make):
        return "nee"
    verdicts = ["ja"]
    if m.get("model"):
        if not model:
            verdicts.append("misschien")
        else:
            a, b = norm(m["model"]), norm(model)
            verdicts.append("ja" if a == b or a.startswith(b) or b.startswith(a) else "nee")
    if m.get("years"):
        if year is None:
            verdicts.append("misschien")
        else:
            verdicts.append("ja" if m["years"][0] <= year <= m["years"][1] else "nee")
    if m.get("engines"):
        if not engine:
            verdicts.append("misschien")
        else:
            e = engine.lower()
            verdicts.append("ja" if any(x.lower() in e or e in x.lower() for x in m["engines"]) else "nee")
    return min(verdicts, key=lambda v: _RANK[v])


def builtin_packs() -> list[dict]:
    """The packs AutoCAN brings itself (data/packs/ingebouwd): formulas that belong to one engine. Besides the usual fields they name the
    `models`, the `fuel` and how that engine is recognised (`engine_is`, `engine_not`); they are only used for those cars."""
    out = []
    for p in ownfiles.files(BUILTIN, "*.json"):
        raw = safe_loads(p.read_text(encoding="utf-8"))
        out.append({**validate_pack(raw), **{k: raw[k] for k in ("models", "fuel", "engine_is", "engine_not")}})
    return out


def builtin_for(packs: list[dict], make: str | None, model: str | None, fuel: str | None) -> list[dict]:
    return [p for p in packs if make and model and fuel == p["fuel"] and norm(p["match"]["make"]) == norm(make) and norm(model) in {norm(m) for m in p["models"]}]


class PackStore:
    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self._packs: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.dir.is_dir():
            return
        for p in sorted(self.dir.glob("*.json")):
            try:
                pack = validate_pack(safe_loads(p.read_text(encoding="utf-8")))
                pack["installed"] = pack.get("installed") or time.strftime("%Y-%m-%d")
                self._packs[pack["id"]] = pack
            except (OSError, ValueError, ArithmeticError, TypeError, BadRequest) as e:
                log.warning("Pakket %s genegeerd: %s", p.name, e)
                quarantine(p)

    def add(self, pack: Any) -> dict:
        clean = validate_pack(pack)
        clean["installed"] = time.strftime("%Y-%m-%d")
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text_durable(self.dir / f"{clean['id']}.json", json.dumps(clean, ensure_ascii=False, indent=1))
        except OSError as e:
            log.error("Pakket bewaren mislukt: %s", e)
            raise AdapterError("Het pakket kon niet bewaard worden (schijf vol of niet beschrijfbaar).") from e
        self._packs[clean["id"]] = clean
        return clean

    def get(self, pack_id: str) -> dict:
        p = self._packs.get(pack_id)
        if p is None:
            raise NotFound("Dit pakket bestaat niet (meer).")
        return p

    def delete(self, pack_id: str) -> None:
        self.get(pack_id)
        try:
            (self.dir / f"{pack_id}.json").unlink(missing_ok=True)
        except OSError as e:
            raise AdapterError("Het pakket kon niet verwijderd worden.") from e
        self._packs.pop(pack_id, None)

    def all(self) -> list[dict]:
        return sorted(self._packs.values(), key=lambda p: p["name"].lower())

    def summary(self, pack: dict, make=None, model=None, year=None, engine=None, find_make=None) -> dict:
        return {"id": pack["id"], "name": pack["name"], "description": pack.get("description", ""), "version": pack.get("version"),
                "license": pack.get("license"), "match": pack["match"], "installed": pack.get("installed"),
                "counts": {k: len(pack.get(k) or []) for k in ("pids", "dtcs", "recipes", "actions", "scripts")},
                "matches": pack_match(pack, make, model, year, engine, find_make)}

    def matching(self, make, model, year, engine, find_make=None, minimum: str = "misschien") -> list[tuple[dict, str]]:
        out = []
        for p in self.all():
            v = pack_match(p, make, model, year, engine, find_make)
            if _RANK[v] >= _RANK[minimum]:
                out.append((p, v))
        return out

    def commands(self, pack: dict, verdict: str) -> list[Command]:
        """The pack's PIDs as commands; when the match is only 'misschien' every confidence is capped at 'uncertain'."""
        out = []
        for i, e in enumerate(pack.get("pids", [])):
            try:
                c = entry_to_command(e, layer="pack", source_default=f"pakket:{pack['id']}")
            except BadRequest as err:
                log.warning("Pakket %s: PID %d overgeslagen: %s", pack["id"], i, err)
                continue
            for s in c.signals:
                s.id = f"{pack['id'].replace('-', '_')}_{s.id}"
                if verdict != "ja" and s.confidence in ("verified", "answered", "likely"):
                    s.confidence = "uncertain"
                    s.reason = "Het pakket past misschien niet bij deze auto (merk, model, jaar of motor onbekend)."
            out.append(c)
        return out
