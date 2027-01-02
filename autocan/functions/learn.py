"""Learn what a proxi/infotainment byte does from the owner's own car.

The owner reads the proxi twice, changing ONE setting in between. This module compares the two
dumps byte for byte and bit for bit, lets the owner name the change and keeps it as a local "learned recipe". Nothing here
talks to the car and nothing here writes: a learned recipe only describes bytes. Writing stays the existing human-only coding
flow. Nothing is invented: a byte number is only shown for a numbering that the dump itself supports (proxi.resolve_index_base),
otherwise both numberings are shown and the base stays "onbekend".

Storage: <home>/functions/learned/<id>.json, one file per recipe (durable write). A recipe holds the provenance ("zelf geleerd"),
the date, the sha256 of both dumps and a hash of the VIN (never the VIN). Export strips the VIN hash and the human flag; an
imported recipe is always labelled "van een andere gebruiker, niet geverifieerd" and can never claim to be verified.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..safejson import loads as safe_loads
from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound
from . import proxi as px

log = logging.getLogger("autocan.functions.learn")

FORMAT = "autocan-learned-recipes"
VERSION = 1
PROV_SELF = "zelf geleerd"
PROV_IMPORTED = "van een andere gebruiker, niet geverifieerd"
STATUS_DRAFT = "concept"
STATUS_CONFIRMED = "bevestigd door de eigenaar"
STATUS_IMPORTED = "niet geverifieerd"
MAX_RECIPES = 300
MAX_IMPORT_RECIPES = 100
MAX_IMPORT_CHARS = 1_000_000
MAX_CHANGES = 32
MANY_CHANGES = 4
ID_RE = re.compile(r"^geleerd-[0-9a-f]{12}$")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SHA = re.compile(r"^[0-9a-f]{64}$")

NO_DIFF_NL = "De twee uitlezingen zijn gelijk: er is niets veranderd. Controleer of je echt de nieuwe uitlezing hebt geplakt."
SAFETY_NOTE_NL = ("Of deze byte veiligheidsrelevant is, weten we niet. Behandel een geleerde byte als onbekend en schrijf er niet "
                  "naartoe zonder de gewone, door een mens bevestigde coderingsstap.")
UNSIGNED_NL = ("Dit recept is buiten AutoCAN gemaakt of gewijzigd (geen geldige handtekening). Het telt niet als door de "
               "eigenaar bevestigd.")
UNVERIFIED_NL = ("Dit recept komt van iemand anders en is niet geverifieerd. Het is een aanwijzing, geen feit: controleer het op "
                 "je eigen auto met twee uitlezingen voor je er iets op baseert.")


def _clean(text: Any, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    return _CTRL.sub("", text).strip()[:limit]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")


def _as_bytes(dump: Any, label: str) -> tuple[bytes, list[str]]:
    if isinstance(dump, dict) and isinstance(dump.get("data"), (bytes, bytearray)):
        return bytes(dump["data"]), []
    try:
        res = px.parse_dump(dump)
    except BadRequest as e:
        raise BadRequest(f"{label}: {e}") from e
    return res["data"], [f"{label}: {w}" for w in res["warnings"]]


def _bit_list(mask: int) -> list[int]:
    return [b for b in range(8) if mask & (1 << b)]


def diff_dumps(before: Any, after: Any, index_base: Any = None, *, from_car: bool = False) -> dict:
    """Compare two proxi dumps (hex text). Byte indexes are 0-based; `byte_no` follows the proven or chosen numbering.

    Returns {identical, length, before_sha256, after_sha256, index_base, changes: [...], warnings: [...], summary_nl}.
    Raises BadRequest (Dutch) for unreadable dumps, dumps of different length, or an invalid index_base.
    """
    a, warn_a = _as_bytes(before, "Uitlezing van voor de wijziging")
    b, warn_b = _as_bytes(after, "Uitlezing van na de wijziging")
    if len(a) != len(b):
        raise BadRequest(f"De uitlezingen zijn niet even lang ({len(a)} en {len(b)} bytes). Dan is het niet hetzelfde blok: "
                         "lees beide opnieuw uit op dezelfde manier.")
    warnings = warn_a + warn_b
    base_a = px.resolve_index_base(a, index_base)
    base_b = px.resolve_index_base(b, index_base)
    base = base_a["base"]
    if from_car and index_base is None and base is None and base_b["base"] is None:
        base = 0                                 # AutoCAN read the block itself: the place is what counts, there is no numbering of somebody else to match
    elif index_base is None and base_a["base"] != base_b["base"]:
        base = None
        warnings.append("De twee uitlezingen geven niet dezelfde aanwijzing voor de bytenummering: AutoCAN kiest er geen.")
    method = base_a["method"] if base is not None else None
    changes = []
    for i, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        xor = x ^ y
        changes.append({
            "index0": i,
            "byte_no": i + base if base is not None else None,
            "byte_no_als_0": i, "byte_no_als_1": i + 1,
            "before": f"{x:02X}", "after": f"{y:02X}",
            "before_bits": px.bits_text(x), "after_bits": px.bits_text(y),
            "changed_bits": _bit_list(xor),
            "bits_set": _bit_list(xor & y), "bits_cleared": _bit_list(xor & x),
        })
    if len(changes) > MANY_CHANGES:
        warnings.append(f"{len(changes)} bytes zijn veranderd. Bij één gewijzigde instelling zijn dat er meestal maar enkele; "
                        "tellers, controlegetallen of een tweede wijziging kunnen meespelen. Controleer welke bytes echt bij jouw "
                        "wijziging horen.")
    if base is None:
        warnings.append("De bytenummering (vanaf 0 of 1) is voor deze uitlezing niet te bewijzen: beide nummers staan erbij. "
                        "Kies zelf een nummering alleen als je die zeker weet.")
    if not changes:
        summary = NO_DIFF_NL
    elif len(changes) == 1:
        c = changes[0]
        where = f"byte {c['byte_no']}" if c["byte_no"] is not None else f"byte {c['byte_no_als_0']} (vanaf 0) of {c['byte_no_als_1']} (vanaf 1)"
        summary = f"Eén byte is veranderd: {where}, van {c['before']} naar {c['after']}."
    else:
        summary = f"{len(changes)} bytes zijn veranderd."
    return {"identical": not changes, "length": len(a), "before_sha256": _sha(a), "after_sha256": _sha(b),
            "index_base": {"base": base, "method": method, "evidence": base_a["evidence"], "conflict": base_a["conflict"]},
            "changes": changes, "warnings": warnings, "summary_nl": summary, "read_only": True}


def _change_key(c: dict) -> tuple:
    return (c["index0"], c["before"], c["after"])


def _valid_change(c: Any) -> dict | None:
    """A change from an imported file, rebuilt from scratch; None when it is not a proper change."""
    if not isinstance(c, dict):
        return None
    i, x, y = c.get("index0"), c.get("before"), c.get("after")
    if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < px.MAX_BYTES:
        return None
    if not (isinstance(x, str) and isinstance(y, str) and re.fullmatch(r"[0-9A-Fa-f]{2}", x) and re.fullmatch(r"[0-9A-Fa-f]{2}", y)):
        return None
    xv, yv = int(x, 16), int(y, 16)
    if xv == yv:
        return None
    xor = xv ^ yv
    return {"index0": i, "byte_no_als_0": i, "byte_no_als_1": i + 1, "before": f"{xv:02X}", "after": f"{yv:02X}",
            "before_bits": px.bits_text(xv), "after_bits": px.bits_text(yv), "changed_bits": _bit_list(xor),
            "bits_set": _bit_list(xor & yv), "bits_cleared": _bit_list(xor & xv)}


def _sound(rec: Any) -> bool:
    """A stored recipe whose parts are what the rest of the program takes them for; a damaged or edited file is left out."""
    return (isinstance(rec, dict) and isinstance(rec.get("name"), str) and isinstance(rec.get("changes"), list) and all(isinstance(c, dict) for c in rec["changes"])
            and all(isinstance(rec.get(k) or {}, dict) for k in ("car", "dumps", "index_base", "where"))
            and isinstance(rec.get("provenance"), str) and isinstance(rec.get("learned_at") or "", str)
            and all(isinstance((rec.get("car") or {}).get(k) or "", str) for k in ("make", "model")))


def clean_where(w: Any) -> dict | None:
    """Which module and which number: an address on the bus, never anything of one particular car. None when a part of it is not right."""
    from ..service.roles import role_of
    if not isinstance(w, dict):
        return None
    ids = [w.get(k) for k in ("tx_id", "rx_id", "did")]
    ext = w.get("extended") is True
    if any(type(v) is not int for v in ids) or not all(0 < v <= (0x1FFFFFFF if ext else 0x7FF) for v in ids[:2]) or not 0 < ids[2] <= 0xFFFF:
        return None
    if 0xF180 <= ids[2] <= 0xF19F:
        return None
    module = _clean(w.get("module"), 60)
    bus = w.get("bus")
    part = w.get("part")
    return {**({"part": part} if isinstance(part, str) and re.fullmatch(r"[A-Z0-9]{4,24}", part) else {}), "module": module, "role": role_of({"name": module, "tx_id": ids[0], "rx_id": ids[1], "extended": ext}), "tx_id": ids[0], "rx_id": ids[1],
            "extended": ext, "bus": bus if type(bus) is int and 0 <= bus <= 15 else 0, "did": ids[2]}


def part_family(number: Any) -> str:
    """5Q0 937 084 AB -> 5Q0937084: the part without its version letters. Says which kind of computer it is, never which copy."""
    s = re.sub(r"[^A-Z0-9]", "", str(number or "").upper())
    return re.sub(r"(?<=\d)[A-Z]{1,3}$", "", s) if 4 <= len(s) <= 24 else ""


def setting_state(changes: list[dict], block: bytes, length: int | None, *, whole: bool = False) -> str:
    """Where the block stands for this setting: "na" (as after the change), "voor" (as before it), or "anders" (not recognised: nothing may be written).
    `whole`: the other bits of a changed byte have to fit as well, for what was learned on another car."""
    if (length is not None and len(block) != length) or any(c["index0"] >= len(block) for c in changes):
        return "anders"
    sides = []
    for c in changes:
        a, b, now = int(c["before"], 16), int(c["after"], 16), block[c["index0"]]
        mask = 0xFF if whole else a ^ b
        sides.append("voor" if now & mask == a & mask else "na" if now & mask == b & mask else "anders")
    return sides[0] if len(set(sides)) == 1 else "anders"


def setting_changes(changes: list[dict], want: str) -> list[dict]:
    """Only the bits that changed, to the side that is wanted: [{index, mask, value}] for CodingManager.plan_critical."""
    out = []
    for c in changes:
        a, b = int(c["before"], 16), int(c["after"], 16)
        mask = a ^ b
        out.append({"index": c["index0"], "mask": mask, "value": (b if want == "na" else a) & mask})
    return out


class LearnStore:
    """Local store of learned recipes. `vin` is a callable returning the current VIN (or None); only its hash is kept."""

    def __init__(self, home: Path | str, clock: Callable[[], float] = time.time, vin: Callable[[], str | None] | None = None):
        self.dir = Path(home) / "functions" / "learned"
        self._home = Path(home)
        self._signer: Any = None
        self._clock = clock
        self._vin = vin

    # ---- helpers ------------------------------------------------------------------------------------------
    def _sig_store(self):
        if self._signer is None:
            from ..tune.image import ImageStore     # same key as sessions and proposals
            self._signer = ImageStore(self._home)
        return self._signer

    def _sign(self, rec: dict) -> str | None:
        try:
            return self._sig_store().sign("learned-recipe", {k: v for k, v in rec.items() if k != "mac"})
        except Exception:  # noqa: BLE001 - no key: the recipe is stored unsigned, i.e. shown as unverified
            return None

    def _check_sig(self, rec: dict) -> dict:
        rec["signature_ok"] = self._signed_ok(rec)
        if not rec["signature_ok"]:             # edited or written outside AutoCAN: never "confirmed by the owner"
            rec["human_confirmed"] = False
            if rec.get("status") == STATUS_CONFIRMED:
                rec["status"] = STATUS_DRAFT
        return rec

    def _signed_ok(self, rec: dict) -> bool:
        try:
            return self._sig_store().check_sig("learned-recipe", {k: v for k, v in rec.items() if k != "mac"}, rec.get("mac"))
        except Exception:  # noqa: BLE001
            return False
    def _vin_hash(self, vin: Any = None) -> str | None:
        v = vin
        if v is None and self._vin is not None:
            try:
                v = self._vin()
            except Exception:  # noqa: BLE001 - an unknown VIN stays unknown
                v = None
        if not isinstance(v, str) or len(v.strip()) < 11:
            return None
        return _sha(v.strip().upper().encode())[:32]

    def _path(self, rid: str) -> Path:
        if not isinstance(rid, str) or not ID_RE.match(rid):
            raise NotFound("Dit geleerde recept bestaat niet.")
        return self.dir / f"{rid}.json"

    def _load_all(self) -> list[dict]:
        out = []
        if not self.dir.is_dir():
            return out
        for p in sorted(self.dir.glob("geleerd-*.json")):
            try:
                rec = safe_loads(p.read_text("utf-8"))
            except (OSError, ValueError):
                log.warning("geleerd recept onleesbaar: %s", p.name)
                continue
            if _sound(rec) and ID_RE.match(str(rec.get("id"))):
                out.append(self._check_sig(rec))
        return out

    def _save(self, rec: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        rec = {k: v for k, v in rec.items() if k not in ("mac", "signature_ok")}
        mac = self._sign(rec)
        if mac is not None:
            rec["mac"] = mac
        write_text_durable(self._path(rec["id"]), json.dumps(rec, ensure_ascii=False, indent=1, sort_keys=True))

    @staticmethod
    def _rec_id(name: str, shas: tuple, changes: list[dict]) -> str:
        key = json.dumps([name.lower(), shas, [_change_key(c) for c in changes]], sort_keys=True)
        return "geleerd-" + hashlib.sha256(key.encode()).hexdigest()[:12]

    def _public(self, rec: dict, car: dict | None = None) -> dict:
        out = {k: v for k, v in rec.items() if k not in ("vin_hash", "mac")}
        mine = rec.get("vin_hash") is not None and rec.get("vin_hash") == self._vin_hash()
        out["fits"] = self._fits(rec, car or {}, mine)
        out["same_vin"] = bool(mine)
        # A recipe that knows its module and number can be put on or back by a person, on the same model (functions/own.py); others only describe bytes.
        trusted = rec.get("signature_ok") is not False and (rec.get("provenance") == PROV_IMPORTED or rec.get("human_confirmed") is True)
        out["can_apply"] = "ja" if trusted and rec.get("where") and out["fits"] != "model_onbekend_of_anders" else "nee"
        out["safety_note_nl"] = SAFETY_NOTE_NL
        if rec.get("provenance") == PROV_IMPORTED:
            out["warning_nl"] = UNVERIFIED_NL
        elif out.get("signature_ok") is False:
            out["warning_nl"] = UNSIGNED_NL
        return out

    @staticmethod
    def _fits(rec: dict, car: dict, mine: bool) -> str:
        if mine:
            return "deze_auto"
        rc = rec.get("car") or {}
        make, model = (car.get("make") or "").lower(), (car.get("model") or "").lower()
        if rc.get("make") and rc.get("model") and make and model and rc["make"].lower() == make and rc["model"].lower() == model:
            return "zelfde_model"
        return "model_onbekend_of_anders"

    # ---- read ---------------------------------------------------------------------------------------------
    def list(self, car: dict | None = None) -> dict:
        recs = [self._public(r, car) for r in self._load_all()]
        order = {"deze_auto": 0, "zelfde_model": 1, "model_onbekend_of_anders": 2}
        recs.sort(key=lambda r: (order[r["fits"]], r.get("learned_at", ""), r["id"]))
        n_imp = sum(1 for r in recs if r["provenance"] == PROV_IMPORTED)
        return {"items": recs, "count": len(recs), "imported": n_imp,
                "summary_nl": (f"{len(recs)} geleerd(e) recept(en), waarvan {n_imp} van anderen (niet geverifieerd)." if recs
                               else "Je hebt nog niets geleerd. Lees een computer twee keer uit, met één gewijzigde instelling ertussen."),
                "note_nl": ("Een geleerd recept beschrijft wat er veranderde. Het schrijft nooit vanzelf iets naar de auto en is niet op een echte auto "
                            "uitgeprobeerd door AutoCAN.")}

    def get(self, rid: str, car: dict | None = None) -> dict:
        p = self._path(rid)
        try:
            rec = safe_loads(p.read_text("utf-8"))
            if not _sound(rec):
                raise ValueError("geen recept")
            return self._public(self._check_sig(rec), car)
        except (OSError, ValueError) as e:
            raise NotFound("Dit geleerde recept bestaat niet.") from e

    # ---- write --------------------------------------------------------------------------------------------
    def raw(self, rid: str) -> dict:
        """One recipe as it is stored, its signature checked."""
        try:
            rec = safe_loads(self._path(rid).read_text("utf-8"))
        except (OSError, ValueError) as e:
            raise NotFound("Dit geleerde recept bestaat niet.") from e
        if not _sound(rec) or not all(_valid_change(c) for c in rec["changes"]):
            raise NotFound("Dit geleerde recept bestaat niet.")
        return self._check_sig(rec)

    def store(self, body: dict, *, human: bool = False, car: dict | None = None, where: dict | None = None) -> dict:
        """Store a learned recipe from two dumps and a name. An agent (human=False) can only leave a draft (status concept);
        a human stores it as confirmed. Both dumps are required again so the hashes and the changes are computed here, not
        trusted from the caller."""
        if not isinstance(body, dict):
            raise BadRequest("Ongeldig verzoek.")
        name = _clean(body.get("name"), 120)
        if len(name) < 3:
            raise BadRequest("Geef de wijziging een naam, bijvoorbeeld 'Achterruitverwarming nazorg aan'. Dat is wat jij zelf veranderde.")
        d = diff_dumps(body.get("before"), body.get("after"), body.get("index_base"), from_car=bool(where))
        changes = d["changes"]
        if not changes:
            raise BadRequest(NO_DIFF_NL)
        only = body.get("indexes")
        if only is not None:
            if not isinstance(only, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in only):
                raise BadRequest("indexes moet een lijst van gehele getallen zijn (0-gebaseerde bytepositie).")
            changes = [c for c in changes if c["index0"] in set(only)]
            if not changes:
                raise BadRequest("Geen van de gekozen bytes is veranderd tussen de twee uitlezingen.")
        if len(changes) > MAX_CHANGES:
            raise BadRequest(f"Er zijn {len(changes)} bytes veranderd. Dat is te veel voor één recept: kies met 'indexes' de bytes die bij jouw wijziging horen.")
        if len(self._load_all()) >= MAX_RECIPES:
            raise BadRequest("Er zijn al veel geleerde recepten. Verwijder eerst een oud recept.")
        shas = (d["before_sha256"], d["after_sha256"])
        rid = self._rec_id(name, shas, changes)
        c = car or {}
        year = body.get("year") if body.get("year") is not None else c.get("year")
        rec = {
            "format": FORMAT, "version": VERSION, "id": rid, "name": name, "note": _clean(body.get("note"), 600),
            "status": STATUS_CONFIRMED if human else STATUS_DRAFT, "human_confirmed": bool(human),
            "provenance": PROV_SELF, "learned_at": _iso(self._clock()),
            "car": {"make": _clean(body.get("make") or c.get("make"), 60) or None,
                    "model": _clean(body.get("model") or c.get("model"), 60) or None,
                    "year": year if isinstance(year, int) and not isinstance(year, bool) and 1950 <= year <= 2100 else None},
            "vin_hash": self._vin_hash(), "dumps": {"before_sha256": shas[0], "after_sha256": shas[1], "length": d["length"]},
            "index_base": {"base": d["index_base"]["base"], "method": d["index_base"]["method"]},
            "changes": [dict(ch) for ch in changes],
            "safety": "onbekend", "apply_mode": "none",
        }
        if human and clean_where(where):         # an agent's draft only describes bytes
            rec["where"] = clean_where(where)
        exists = (self.dir / f"{rid}.json").exists()
        if exists:
            try:
                old = safe_loads((self.dir / f"{rid}.json").read_text("utf-8"))
            except (OSError, ValueError):
                old = {}                     # unreadable file: it is replaced by the new, signed recipe
            if isinstance(old, dict) and old.get("human_confirmed") and self._signed_ok(old) and not human:
                return {"stored": False, "reason_nl": "Dit recept bestaat al en is door jou bevestigd; een concept overschrijft dat niet.",
                        "recipe": self._public(old, car)}
        self._save(rec)
        return {"stored": True, "updated": exists, "recipe": self._public(rec, car),
                "message_nl": ("Opgeslagen als geleerd recept." if human else
                               "Opgeslagen als concept. De eigenaar moet het zelf bevestigen voor het als bevestigd telt.")}

    def delete(self, rid: str, *, human: bool) -> dict:
        if not human:
            raise BadRequest("Alleen een mens kan een geleerd recept verwijderen.")
        p = self._path(rid)
        if not p.exists():
            raise NotFound("Dit geleerde recept bestaat niet.")
        p.unlink()
        return {"deleted": rid}

    # ---- share --------------------------------------------------------------------------------------------
    def export(self, ids: list[str] | None = None) -> dict:
        """JSON to hand to another PCB builder. The VIN hash and the human flag are left out: the receiver cannot verify them."""
        recs = self._load_all()
        if ids is not None:
            recs = [r for r in recs if r["id"] in set(ids)]
        out = []
        for r in recs:
            e = {k: v for k, v in r.items() if k not in ("vin_hash", "human_confirmed", "status", "mac", "signature_ok")}
            e["origin"] = r.get("provenance", PROV_SELF)
            out.append(e)
        return {"format": FORMAT, "version": VERSION, "exported_at": _iso(self._clock()), "count": len(out), "recipes": out,
                "note_nl": "Door de eigenaar zelf geleerd uit twee uitlezingen. Niet geverifieerd door AutoCAN; niet op een echte auto getest."}

    def import_json(self, payload: Any, *, human: bool) -> dict:
        """Import recipes from another user. Every field is rebuilt from a whitelist; the provenance is always the
        'niet geverifieerd' label, whatever the file says. Existing ids are kept (no overwrite)."""
        if not human:
            raise BadRequest("Alleen een mens kan recepten van anderen importeren, in de AutoCAN-app zelf.")
        if isinstance(payload, (str, bytes, bytearray)):
            if len(payload) > MAX_IMPORT_CHARS:
                raise BadRequest("Dit bestand is te groot.")
            try:
                payload = json.loads(payload)
            except ValueError as e:
                raise BadRequest("Dit is geen geldig JSON-bestand.") from e
        if not isinstance(payload, dict) or payload.get("format") != FORMAT or not isinstance(payload.get("recipes"), list):
            raise BadRequest("Dit is geen export van geleerde AutoCAN-recepten.")
        if payload.get("version") != VERSION:
            raise BadRequest("Deze export heeft een versie die deze AutoCAN niet kent.")
        items = payload["recipes"]
        if len(items) > MAX_IMPORT_RECIPES:
            raise BadRequest(f"Te veel recepten in één bestand (maximaal {MAX_IMPORT_RECIPES}).")
        have = {r["id"] for r in self._load_all()}
        added, skipped, rejected = [], 0, []
        for n, raw in enumerate(items, 1):
            rec = self._rebuild_import(raw)
            if rec is None:
                rejected.append(n)
                continue
            if rec["id"] in have:
                skipped += 1
                continue
            if len(have) >= MAX_RECIPES:
                raise BadRequest("Er zijn al veel geleerde recepten. Verwijder eerst een oud recept.")
            self._save(rec)
            have.add(rec["id"])
            added.append(rec["id"])
        return {"added": added, "skipped_existing": skipped, "rejected": rejected,
                "message_nl": (f"{len(added)} recept(en) toegevoegd, gemarkeerd als '{PROV_IMPORTED}'. " + UNVERIFIED_NL)}

    def _rebuild_import(self, raw: Any) -> dict | None:
        if not isinstance(raw, dict):
            return None
        name = _clean(raw.get("name"), 120)
        raw_changes = raw.get("changes")
        if len(name) < 3 or not isinstance(raw_changes, list) or not 1 <= len(raw_changes) <= MAX_CHANGES:
            return None
        changes = [_valid_change(c) for c in raw_changes]
        if any(c is None for c in changes):
            return None
        dumps = raw.get("dumps") if isinstance(raw.get("dumps"), dict) else {}
        shas = (str(dumps.get("before_sha256", "")), str(dumps.get("after_sha256", "")))
        if not all(_SHA.match(s) for s in shas):
            return None
        length = dumps.get("length")
        length = length if isinstance(length, int) and not isinstance(length, bool) and 1 <= length <= px.MAX_BYTES else None
        if length is not None and any(c["index0"] >= length for c in changes):
            return None
        car = raw.get("car") if isinstance(raw.get("car"), dict) else {}
        year = car.get("year")
        ib = raw.get("index_base") if isinstance(raw.get("index_base"), dict) else {}
        base = ib.get("base") if ib.get("base") in (0, 1) and not isinstance(ib.get("base"), bool) else None
        for c in changes:
            c["byte_no"] = None             # a byte number from someone else's file is not proven here: only index0 is kept
        where = clean_where(raw.get("where"))
        return {
            **({"where": where} if where else {}),
            "format": FORMAT, "version": VERSION, "id": self._rec_id(name, shas, changes), "name": name,
            "note": _clean(raw.get("note"), 600), "status": STATUS_IMPORTED, "human_confirmed": False,
            "provenance": PROV_IMPORTED, "learned_at": _iso(self._clock()),
            "originally_learned_at": _clean(raw.get("learned_at"), 10) or None,
            "car": {"make": _clean(car.get("make"), 60) or None, "model": _clean(car.get("model"), 60) or None,
                    "year": year if isinstance(year, int) and not isinstance(year, bool) and 1950 <= year <= 2100 else None},
            "vin_hash": None, "dumps": {"before_sha256": shas[0], "after_sha256": shas[1], "length": length},
            "index_base": {"base": base, "method": "overgenomen uit import, niet gecontroleerd" if base is not None else None},
            "changes": changes, "safety": "onbekend", "apply_mode": "none", "imported": True,
        }
