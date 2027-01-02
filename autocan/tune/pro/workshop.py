"""Workshop ("werkplaats"): customers, vehicles, per-vehicle file history, job cards, printable report, search, GDPR.

Everything is local JSON, one file per record under <home>/tune/workshop/<kind>/<id>.json, each with an HMAC under the image
store key (purpose "tune-workshop", like sessions.py). A file without a valid signature is shown as untrusted and refused for
writes. The module links to images, logs and werkboeken by id only; it never copies them and never decides anything about
them. Customer data never leaves this machine: the only way out is a human-triggered per-customer export (GDPR).

Honesty: the report lists what the workshop typed in. AutoCAN measured nothing on a car and says so on the report.
"""
from __future__ import annotations

from ...safejson import loads as safe_loads
from ...i18n import t as _t
import html
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any, Callable

from ...session.durable import write_text_durable
from ...session.errors import BadRequest, NotFound
from ..image import ImageError, ImageStore

PURPOSE = "tune-workshop"
KINDS = {"customer": "wc", "vehicle": "wv", "job": "wj"}
ID_RE = re.compile(r"^w[cvj]_[0-9a-f]{12}$")
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}$")
VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
PLATE_RE = re.compile(r"^[A-Z0-9][A-Z0-9 \-]{0,19}$")
FILE_KINDS = ("image", "log", "session", "proposal", "other")
FILE_LABELS = ("ori", "stage1", "stage2", "stage3", "aangepast")
JOB_STATUS = ("open", "klaar", "geannuleerd")
MAX_PER_KIND = 5000
MAX_FILES = 500
MAX_LINKS = 50

LEGAL_NL = (
    "Meld elke wijziging aan de motorsoftware bij je verzekeraar. Zonder melding kan de dekking vervallen.",
    "Wijzigingen die de uitlaatemissies beinvloeden, of de kilometerstand of het voertuigidentiteitsnummer, zijn verboden. "
    "AutoCAN biedt die niet aan en deze opdracht bevat ze niet.",
    "Fabrieksgarantie en typegoedkeuring kunnen door software-aanpassingen vervallen of anders beoordeeld worden; vraag "
    "dat na bij fabrikant en keuringsinstantie.",
    "Dit rapport is geen keuring, geen homologatie en geen garantie op vermogen, verbruik of betrouwbaarheid.",
    "AutoCAN Tunen is niet op een echte auto getest. Alle cijfers in dit rapport zijn wat de werkplaats zelf heeft ingevoerd "
    "of gemeten; AutoCAN heeft ze niet gecontroleerd.",
)
GDPR_NL = ("Deze klantgegevens staan alleen op deze computer. Dit bestand bevat alles wat AutoCAN over deze klant bewaart: "
           "klant, voertuigen en opdrachten. Beelden, logs en werkboeken zelf zijn geen klantgegevens en blijven staan; "
           "verwijder ze apart als de klant dat vraagt.")


def _s(v: Any, n: int, what: str, *, required: bool = False) -> str:
    if v is None:
        v = ""
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        raise BadRequest(_t("Ongeldige waarde voor {what}.", what=what))
    t = " ".join(str(v).split()) if n <= 200 else str(v).strip()
    if len(t) > n:
        raise BadRequest(_t("{v} is te lang (max {n} tekens).", v=what.capitalize(), n=n))
    if required and not t:
        raise BadRequest(_t("Vul {what} in.", what=what))
    return t


def _num(v: Any, what: str, lo: float, hi: float) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise BadRequest(_t("Ongeldig getal voor {what}.", what=what))
    try:
        x = float(str(v).replace(",", ".")) if isinstance(v, str) else float(v)
    except ValueError:
        raise BadRequest(_t("Ongeldig getal voor {what}.", what=what)) from None
    if x != x or x < lo or x > hi:
        raise BadRequest(_t("{v} moet tussen {lo} en {hi} liggen.", v=what.capitalize(), lo=format(lo, "g"), hi=format(hi, "g")))
    return x


def _refs(v: Any, what: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > MAX_LINKS:
        raise BadRequest(_t("{v} moet een lijst zijn (max {MAX_LINKS}).", v=what.capitalize(), MAX_LINKS=MAX_LINKS))
    out = []
    for r in v:
        if not isinstance(r, str) or not REF_RE.match(r):
            raise BadRequest(_t("Ongeldige verwijzing in {what}: gebruik een log- of beeld-id.", what=what))
        if r not in out:
            out.append(r)
    return out


class WorkshopStore:
    def __init__(self, home: Path, images: ImageStore, clock: Callable[[], float] = time.time,
                 resolve: Callable[[str, str], bool | None] | None = None):
        self.dir = Path(home) / "tune" / "workshop"
        self._images = images
        self._clock = clock
        self._resolve = resolve        # (kind, ref) -> exists? None = cannot tell

    # ---- files ----
    def _path(self, rid: str) -> Path:
        if not isinstance(rid, str) or not ID_RE.match(rid):
            raise BadRequest(_t("Ongeldige id."))
        kind = next(k for k, p in KINDS.items() if rid.startswith(p + "_"))
        return self.dir / kind / f"{rid}.json"

    def _read(self, rid: str) -> tuple[dict, bool]:
        p = self._path(rid)
        try:
            raw = safe_loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotFound(_t("Dit bestaat niet (meer).")) from None
        except (OSError, ValueError):
            raise BadRequest(_t("Dit bestand is niet leesbaar.")) from None
        if not isinstance(raw, dict):
            raise BadRequest(_t("Dit bestand is niet leesbaar."))
        body = {k: v for k, v in raw.items() if k != "mac"}
        return body, self._images.check_sig(PURPOSE, body, raw.get("mac"))

    def _write(self, rec: dict) -> None:
        p = self._path(rec["id"])
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            mac = self._images.sign(PURPOSE, rec)
        except ImageError as e:
            raise BadRequest(str(e)) from None
        write_text_durable(p, json.dumps({**rec, "mac": mac}, ensure_ascii=False, indent=1))

    def _get_ok(self, rid: str) -> dict:
        rec, signed = self._read(rid)
        if not signed:
            raise BadRequest(_t("Dit bestand heeft geen geldige handtekening; het is buiten AutoCAN gewijzigd. Maak het opnieuw aan."))
        return rec

    def _all(self, kind: str) -> list[tuple[dict, bool]]:
        d = self.dir / kind
        out = []
        if d.exists():
            for p in sorted(d.glob(f"{KINDS[kind]}_*.json")):
                try:
                    out.append(self._read(p.stem))
                except (BadRequest, NotFound):
                    continue
        return out

    def _new_id(self, kind: str) -> str:
        d = self.dir / kind
        if d.exists() and len(list(d.glob("*.json"))) >= MAX_PER_KIND:
            raise BadRequest(_t("Er zijn al {MAX_PER_KIND} van dit soort gegevens.", MAX_PER_KIND=MAX_PER_KIND))
        return f"{KINDS[kind]}_{secrets.token_hex(6)}"

    @staticmethod
    def _out(rec: dict, signed: bool) -> dict:
        out = dict(rec)
        out["trusted"] = signed
        if not signed:
            out["warning"] = "Geen geldige handtekening: dit bestand is buiten AutoCAN gewijzigd. Vertrouw de inhoud niet."
        return out

    # ---- customers ----
    def _customer_fields(self, b: dict, rec: dict | None) -> dict:
        def pick(k: str, n: int, what: str, req: bool = False) -> str:
            return _s(b[k], n, what, required=req) if k in b else (rec or {}).get(k, "")
        return {"name": pick("name", 120, "de naam", True), "phone": pick("phone", 40, "het telefoonnummer"),
                "email": pick("email", 120, "het e-mailadres"), "note": pick("note", 2000, "de notitie")}

    def customer_create(self, b: dict) -> dict:
        now = self._clock()
        rec = {"id": self._new_id("customer"), "created": now, "updated": now, **self._customer_fields(b, None)}
        self._write(rec)
        return self._out(rec, True)

    def customer_update(self, cid: str, b: dict) -> dict:
        rec = self._get_ok(self._need(cid, "wc"))
        rec.update(self._customer_fields(b, rec))
        rec["updated"] = self._clock()
        self._write(rec)
        return self._out(rec, True)

    def customer_get(self, cid: str) -> dict:
        rec, signed = self._read(self._need(cid, "wc"))
        out = self._out(rec, signed)
        out["vehicles"] = [self._vsum(v) for v, _ in self._all("vehicle") if v.get("customer_id") == cid]
        return out

    def customers(self) -> list[dict]:
        veh = [v for v, _ in self._all("vehicle")]
        out = []
        for c, signed in self._all("customer"):
            o = self._out(c, signed)
            o["vehicles"] = sum(1 for v in veh if v.get("customer_id") == c.get("id"))
            out.append(o)
        out.sort(key=lambda x: (x.get("name") or "").lower())
        return out

    @staticmethod
    def _need(rid: Any, prefix: str) -> str:
        if not isinstance(rid, str) or not rid.startswith(prefix + "_"):
            raise BadRequest(_t("Ongeldige id."))
        return rid

    # ---- vehicles ----
    @staticmethod
    def _vsum(v: dict) -> dict:
        return {k: v.get(k) for k in ("id", "customer_id", "vin", "plate", "make", "model", "year", "km", "ecu_ident", "ecu_key")} \
            | {"files": len(v.get("files") or [])}

    def _vehicle_fields(self, b: dict, rec: dict | None) -> dict:
        r = rec or {}
        out: dict[str, Any] = {"vin": r.get("vin", ""), "plate": r.get("plate", "")}
        if "vin" in b or rec is None:
            vin = _s(b.get("vin"), 40, "het chassisnummer").upper().replace(" ", "")
            if vin and not VIN_RE.match(vin):
                raise BadRequest(_t("Een chassisnummer (VIN) heeft 17 tekens: cijfers en letters, zonder I, O en Q."))
            out["vin"] = vin
        if "plate" in b or rec is None:
            plate = _s(b.get("plate"), 30, "de nummerplaat").upper()
            if plate and not PLATE_RE.match(plate):
                raise BadRequest(_t("Een nummerplaat bestaat uit letters, cijfers, spatie of streepje (max 20 tekens)."))
            out["plate"] = plate
        for k, n, w in (("make", 60, "het merk"), ("model", 80, "het model"), ("ecu_ident", 200, "de ECU-identificatie"),
                        ("ecu_key", 200, "de ECU-sleutel"), ("notes", 2000, "de notities")):
            if k in b or rec is None:
                out[k] = _s(b.get(k), n, w)
            else:
                out[k] = r.get(k, "")
        if "year" in b or rec is None:
            y = _num(b.get("year"), "het bouwjaar", 1950, 2100)
            out["year"] = int(y) if y is not None else None
        else:
            out["year"] = r.get("year")
        return out

    def vehicle_create(self, b: dict) -> dict:
        cid = self._need(b.get("customer_id"), "wc")
        self._get_ok(cid)
        fields = self._vehicle_fields(b, None)
        self._check_vin_free(fields["vin"], None)
        now = self._clock()
        rec = {"id": self._new_id("vehicle"), "customer_id": cid, "created": now, "updated": now, **fields,
               "km": None, "km_log": [], "files": []}
        warns = self._set_km(rec, b.get("km"), "mens") if b.get("km") not in (None, "") else []
        self._write(rec)
        return {**self._out(rec, True), "warnings": warns}

    def _check_vin_free(self, vin: str, own: str | None) -> None:
        if vin:
            for v, _ in self._all("vehicle"):
                if v.get("vin") == vin and v.get("id") != own:
                    raise BadRequest(_t("Dit chassisnummer staat al bij een ander voertuig."))

    def _set_km(self, rec: dict, v: Any, by: str) -> list[str]:
        km = _num(v, "de kilometerstand", 0, 5_000_000)
        if km is None:
            return []
        km = int(km)
        warns = []
        if rec.get("km") is not None and km < rec["km"]:
            warns.append(f"De kilometerstand ({km}) is lager dan eerder genoteerd ({rec['km']}). Controleer dit met de klant.")
        rec["km"] = km
        rec.setdefault("km_log", []).append({"at": self._clock(), "km": km, "by": by})
        del rec["km_log"][:-100]
        return warns

    def vehicle_update(self, vid: str, b: dict) -> dict:
        rec = self._get_ok(self._need(vid, "wv"))
        fields = self._vehicle_fields(b, rec)
        self._check_vin_free(fields["vin"], vid)
        rec.update(fields)
        warns = self._set_km(rec, b["km"], "mens") if "km" in b else []
        rec["updated"] = self._clock()
        self._write(rec)
        return {**self._out(rec, True), "warnings": warns}

    def vehicle_get(self, vid: str) -> dict:
        rec, signed = self._read(self._need(vid, "wv"))
        out = self._out(rec, signed)
        for f in out.get("files") or []:
            f["exists"] = self._exists(f.get("kind"), f.get("ref"))
        out["jobs"] = [self._jsum(j) for j, _ in self._all("job") if j.get("vehicle_id") == vid]
        return out

    def _exists(self, kind: Any, ref: Any) -> bool | None:
        if self._resolve is None or not isinstance(kind, str) or not isinstance(ref, str):
            return None
        try:
            return self._resolve(kind, ref)
        except Exception:  # noqa: BLE001 - a resolver problem must not break the history
            return None

    def vehicles(self, customer: str | None = None) -> list[dict]:
        out = [self._vsum(v) | {"trusted": s} for v, s in self._all("vehicle") if not customer or v.get("customer_id") == customer]
        out.sort(key=lambda x: (x.get("plate") or x.get("vin") or "zzz"))
        return out

    def vehicle_add_file(self, vid: str, b: dict, *, author: str) -> dict:
        """Append a file version (append-only: a correction is a new entry). Links by id; the content stays where it is."""
        rec = self._get_ok(self._need(vid, "wv"))
        files = rec.setdefault("files", [])
        if len(files) >= MAX_FILES:
            raise BadRequest(_t("Dit voertuig heeft al {MAX_FILES} bestandsversies.", MAX_FILES=MAX_FILES))
        kind = b.get("kind")
        if kind not in FILE_KINDS:
            raise BadRequest(_t("Soort moet een van deze zijn: {v}.", v=', '.join(FILE_KINDS)))
        ref = b.get("ref")
        if not isinstance(ref, str) or not REF_RE.match(ref):
            raise BadRequest(_t("Geef de id van het beeld, de log of het werkboek."))
        label = b.get("label")
        if label not in FILE_LABELS:
            raise BadRequest(_t("Label moet een van deze zijn: {v}.", v=', '.join(FILE_LABELS)))
        parent = b.get("parent_n")
        if parent is not None and (not isinstance(parent, int) or isinstance(parent, bool)
                                   or not any(f["n"] == parent for f in files)):
            raise BadRequest(_t("De bovenliggende versie (parent_n) bestaat niet bij dit voertuig."))
        entry = {"n": (files[-1]["n"] + 1) if files else 1, "at": self._clock(), "kind": kind, "ref": ref, "label": label,
                 "note": _s(b.get("note"), 500, "de notitie"), "parent_n": parent, "by": str(author)[:80]}
        files.append(entry)
        rec["updated"] = entry["at"]
        self._write(rec)
        return entry

    def history_anonymous(self, vid: str) -> dict:
        """What an agent may read: the version tree without customer, VIN, plate or free-text notes."""
        rec, signed = self._read(self._need(vid, "wv"))
        return {"vehicle": rec["id"], "trusted": signed, "make": rec.get("make"), "model": rec.get("model"),
                "year": rec.get("year"), "ecu_key": rec.get("ecu_key"),
                "files": [{k: f.get(k) for k in ("n", "kind", "ref", "label", "parent_n", "at")} for f in rec.get("files") or []]}

    # ---- jobs ----
    @staticmethod
    def _jsum(j: dict) -> dict:
        return {k: j.get(k) for k in ("id", "vehicle_id", "customer_id", "title", "status", "created", "updated", "closed")}

    @staticmethod
    def _dyno(v: Any, old: dict | None) -> dict:
        if v is None:
            return old or {}
        if not isinstance(v, dict):
            raise BadRequest(_t("De rollenbankgegevens moeten een object zijn."))
        out: dict[str, Any] = {}
        for side in ("before", "after"):
            s = v.get(side)
            if s in (None, {}):
                continue
            if not isinstance(s, dict):
                raise BadRequest(_t("Voor/na-gegevens moeten een object zijn."))
            item = {"power_kw": _num(s.get("power_kw"), "het vermogen (kW)", 0, 3000),
                    "torque_nm": _num(s.get("torque_nm"), "het koppel (Nm)", 0, 10000),
                    "rpm_power": _num(s.get("rpm_power"), "het toerental bij vermogen", 0, 20000),
                    "rpm_torque": _num(s.get("rpm_torque"), "het toerental bij koppel", 0, 20000),
                    "ref": s.get("ref")}
            if item["ref"] is not None and not (isinstance(item["ref"], str) and REF_RE.match(item["ref"])):
                raise BadRequest(_t("Ongeldige verwijzing bij de rollenbankmeting."))
            if all(x is None for x in (item["power_kw"], item["torque_nm"])):
                raise BadRequest(_t("Vul bij een rollenbankmeting minstens vermogen of koppel in."))
            out[side] = item
        out["note"] = _s(v.get("note"), 500, "de rollenbanknotitie")
        out["source_nl"] = "Door de werkplaats ingevoerd; niet door AutoCAN gemeten."
        return out

    def _job_fields(self, b: dict, rec: dict | None) -> dict:
        r = rec or {}
        out = {
            "title": _s(b["title"], 120, "de titel", required=True) if "title" in b else r.get("title", ""),
            "work_done": _s(b["work_done"], 4000, "het uitgevoerde werk") if "work_done" in b else r.get("work_done", ""),
            "price_note": _s(b["price_note"], 500, "de prijsnotitie") if "price_note" in b else r.get("price_note", ""),
            "before_logs": _refs(b["before_logs"], "de logs voor") if "before_logs" in b else r.get("before_logs", []),
            "after_logs": _refs(b["after_logs"], "de logs na") if "after_logs" in b else r.get("after_logs", []),
            "images": _refs(b["images"], "de beelden") if "images" in b else r.get("images", []),
            "session_id": r.get("session_id"),
            "dyno": self._dyno(b["dyno"], r.get("dyno")) if "dyno" in b else r.get("dyno", {}),
        }
        if "session_id" in b:
            sid = b["session_id"]
            if sid is not None and (not isinstance(sid, str) or not REF_RE.match(sid)):
                raise BadRequest(_t("Ongeldige werkboek-id."))
            out["session_id"] = sid
        if not out["title"]:
            raise BadRequest(_t("Geef de opdracht een titel."))
        return out

    def job_create(self, b: dict) -> dict:
        vid = self._need(b.get("vehicle_id"), "wv")
        veh = self._get_ok(vid)
        fields = self._job_fields({**b, "title": b.get("title")}, None)
        now = self._clock()
        rec = {"id": self._new_id("job"), "vehicle_id": vid, "customer_id": veh["customer_id"], "status": "open",
               "created": now, "updated": now, "closed": None, **fields}
        self._write(rec)
        return self._out(rec, True)

    def job_update(self, jid: str, b: dict) -> dict:
        rec = self._get_ok(self._need(jid, "wj"))
        if rec.get("status") != "open":
            raise BadRequest(_t("Een afgesloten opdracht wijzig je niet meer. Leg een correctie vast in een nieuwe opdracht."))
        rec.update(self._job_fields(b, rec))
        rec["updated"] = self._clock()
        self._write(rec)
        return self._out(rec, True)

    def job_close(self, jid: str, status: str = "klaar") -> dict:
        rec = self._get_ok(self._need(jid, "wj"))
        if status not in ("klaar", "geannuleerd"):
            raise BadRequest(_t("Een opdracht sluit je als 'klaar' of 'geannuleerd'."))
        if rec.get("status") != "open":
            raise BadRequest(_t("Deze opdracht is al afgesloten."))
        rec["status"] = status
        rec["closed"] = rec["updated"] = self._clock()
        self._write(rec)
        return self._out(rec, True)

    def job_get(self, jid: str) -> dict:
        rec, signed = self._read(self._need(jid, "wj"))
        return self._out(rec, signed)

    def jobs(self, vehicle: str | None = None) -> list[dict]:
        out = [self._jsum(j) | {"trusted": s} for j, s in self._all("job") if not vehicle or j.get("vehicle_id") == vehicle]
        out.sort(key=lambda x: x.get("created") or 0, reverse=True)
        return out

    # ---- GDPR ----
    def customer_export(self, cid: str) -> tuple[str, bytes]:
        c, _ = self._read(self._need(cid, "wc"))
        vs = [v for v, _ in self._all("vehicle") if v.get("customer_id") == cid]
        vids = {v["id"] for v in vs}
        js = [j for j, _ in self._all("job") if j.get("vehicle_id") in vids]
        doc = {"format": "autocan-workshop-customer", "version": 1, "exported": self._clock(), "customer": c,
               "vehicles": vs, "jobs": js, "gdpr_nl": GDPR_NL}
        return f"klant-{cid}.json", json.dumps(doc, ensure_ascii=False, indent=1, default=str).encode()

    def customer_delete(self, cid: str) -> dict:
        self._need(cid, "wc")
        if not self._path(cid).exists():      # a corrupt file must still be erasable
            raise NotFound(_t("Deze klant bestaat niet (meer)."))
        vs = [v for v, _ in self._all("vehicle") if v.get("customer_id") == cid]
        nj = 0
        for v in vs:
            nj += self._drop_vehicle(v["id"])
        nj += self._purge_unreadable(cid)
        self._path(cid).unlink(missing_ok=True)
        return {"deleted": {"customer": 1, "vehicles": len(vs), "jobs": nj}, "note_nl": GDPR_NL.split("; ")[0]}

    def vehicle_delete(self, vid: str) -> dict:
        self._need(vid, "wv")
        self._read(vid)
        nj = self._drop_vehicle(vid)
        return {"deleted": {"vehicles": 1, "jobs": nj}}

    def _purge_unreadable(self, needle: str) -> int:
        """Delete vehicle/job files that no longer parse but still mention `needle` (an id): they may hold personal data."""
        n = 0
        for kind in ("vehicle", "job"):
            d = self.dir / kind
            if not d.exists():
                continue
            for p in d.glob(f"{KINDS[kind]}_*.json"):
                try:
                    self._read(p.stem)
                    continue
                except (BadRequest, NotFound):
                    pass
                try:
                    if needle in p.read_text("utf-8", errors="replace"):
                        p.unlink(missing_ok=True)
                        n += 1
                except OSError:
                    pass
        return n

    def _drop_vehicle(self, vid: str) -> int:
        n = 0
        for j, _ in self._all("job"):
            if j.get("vehicle_id") == vid:
                self._path(j["id"]).unlink(missing_ok=True)
                n += 1
        n += self._purge_unreadable(vid)
        self._path(vid).unlink(missing_ok=True)
        return n

    # ---- search ----
    def search(self, q: Any, limit: int = 100) -> list[dict]:
        if not isinstance(q, str) or len(q.strip()) < 2:
            raise BadRequest(_t("Typ minstens 2 tekens om te zoeken."))
        needle = q.strip().lower()[:100]
        hits: list[dict] = []

        def add(typ: str, rid: str, title: str, field: str, text: Any, **extra: Any) -> None:
            if isinstance(text, str) and needle in text.lower() and len(hits) < limit:
                i = text.lower().index(needle)
                hits.append({"type": typ, "id": rid, "title": title, "field": field,
                             "snippet": text[max(0, i - 30):i + len(needle) + 50], **extra})

        cust = {c["id"]: c for c, _ in self._all("customer")}
        for c in cust.values():
            for f in ("name", "phone", "email", "note"):
                add("klant", c["id"], c.get("name", ""), f, c.get(f), customer_id=c["id"])
        for v, _ in self._all("vehicle"):
            t = " ".join(x for x in (v.get("plate"), v.get("make"), v.get("model")) if x) or v["id"]
            for f in ("vin", "plate", "make", "model", "ecu_ident", "ecu_key", "notes"):
                add("voertuig", v["id"], t, f, v.get(f), customer_id=v.get("customer_id"), vehicle_id=v["id"])
            for fe in v.get("files") or []:
                add("bestand", v["id"], t, f"versie {fe['n']} ({fe.get('label')})", f"{fe.get('ref')} {fe.get('note', '')}",
                    customer_id=v.get("customer_id"), vehicle_id=v["id"])
        for j, _ in self._all("job"):
            for f in ("title", "work_done", "price_note"):
                add("opdracht", j["id"], j.get("title", ""), f, j.get(f), vehicle_id=j.get("vehicle_id"),
                    customer_id=j.get("customer_id"))
            for f in ("before_logs", "after_logs", "images"):
                add("opdracht", j["id"], j.get("title", ""), f, " ".join(j.get(f) or []), vehicle_id=j.get("vehicle_id"),
                    customer_id=j.get("customer_id"))
        return hits

    # ---- printable report ----
    def report_html(self, jid: str, *, workshop: str = "") -> str:
        job, _ = self._read(self._need(jid, "wj"))
        cust, _ = self._read(job["customer_id"])
        veh, _ = self._read(job["vehicle_id"])
        e = lambda x: html.escape("" if x is None else str(x), quote=True)  # noqa: E731
        d = job.get("dyno") or {}

        def row(k: str, v: Any) -> str:
            return f"<tr><th>{e(k)}</th><td>{e(v) if v not in (None, '') else 'onbekend'}</td></tr>"

        def dyno_row(lbl: str, key: str, unit: str) -> str:
            b = (d.get("before") or {}).get(key)
            a = (d.get("after") or {}).get(key)
            delta = ""
            if isinstance(b, (int, float)) and isinstance(a, (int, float)):
                delta = f"{a - b:+.1f} {unit}" + (f" ({(a - b) / b * 100:+.1f}%)" if b else "")
            fmt = lambda x: "niet gemeten" if x is None else f"{x:g} {unit}"  # noqa: E731
            return f"<tr><th>{e(lbl)}</th><td>{e(fmt(b))}</td><td>{e(fmt(a))}</td><td>{e(delta) or '&mdash;'}</td></tr>"

        files = "".join(
            f"<tr><td>{e(f['n'])}</td><td>{e(f.get('label'))}</td><td>{e(f.get('kind'))}</td><td><code>{e(f.get('ref'))}</code></td>"
            f"<td>{e(_ts(f.get('at')))}</td><td>{e(f.get('note'))}</td></tr>" for f in veh.get("files") or [])
        used = ", ".join(e(x) for x in (job.get("images") or [])) or "geen gekoppeld"
        legal = "".join(f"<li>{e(x)}</li>" for x in LEGAL_NL)
        css = ("body{font:14px/1.45 -apple-system,Helvetica,Arial,sans-serif;max-width:780px;margin:24px auto;color:#111;padding:0 16px}"
               "h1{font-size:22px;margin:0 0 4px}h2{font-size:15px;margin:20px 0 6px;border-bottom:1px solid #999}"
               "table{border-collapse:collapse;width:100%}th,td{border:1px solid #bbb;padding:4px 8px;text-align:left;"
               "vertical-align:top}th{background:#f2f2f2;width:34%}.legal{border:2px solid #444;padding:8px 12px}"
               ".sig{margin-top:32px;display:flex;gap:40px}.sig div{flex:1;border-top:1px solid #000;padding-top:4px}"
               "code{font-size:11px}@media print{body{margin:0}.noprint{display:none}}")
        return (
            f"<!DOCTYPE html><html lang=\"nl\"><head><meta charset=\"utf-8\"><title>Opdrachtrapport {e(job.get('title'))}</title>"
            f"<style>{css}</style></head><body>"
            f"<p class=\"noprint\"><button onclick=\"window.print()\">Afdrukken of opslaan als PDF</button></p>"
            f"<h1>Opdrachtrapport: {e(job.get('title'))}</h1>"
            f"<div>{e(workshop[:80]) + ' &middot; ' if workshop else ''}{e(_ts(self._clock()))} &middot; status: {e(job.get('status'))}</div>"
            f"<h2>Klant</h2><table>{row('Naam', cust.get('name'))}{row('Telefoon', cust.get('phone'))}{row('E-mail', cust.get('email'))}</table>"
            f"<h2>Voertuig</h2><table>{row('Merk en model', ' '.join(x for x in (veh.get('make'), veh.get('model')) if x))}"
            f"{row('Bouwjaar', veh.get('year'))}{row('Chassisnummer (VIN)', veh.get('vin'))}{row('Nummerplaat', veh.get('plate'))}"
            f"{row('Kilometerstand (door werkplaats genoteerd)', veh.get('km'))}{row('Motorcomputer (ECU)', veh.get('ecu_ident') or veh.get('ecu_key'))}</table>"
            f"<h2>Uitgevoerd werk</h2><p style=\"white-space:pre-wrap\">{e(job.get('work_done')) or 'Niets ingevuld.'}</p>"
            f"<h2>Rollenbank</h2><table><tr><th></th><th>Voor</th><th>Na</th><th>Verschil</th></tr>"
            f"{dyno_row('Vermogen', 'power_kw', 'kW')}{dyno_row('Koppel', 'torque_nm', 'Nm')}</table>"
            f"<p>{e(d.get('note'))}<br><small>{e(d.get('source_nl') or 'Geen rollenbankmeting ingevoerd.')}</small></p>"
            f"<h2>Logs en beelden</h2><table>{row('Logs voor', ', '.join(job.get('before_logs') or []))}"
            f"{row('Logs na', ', '.join(job.get('after_logs') or []))}{row('Gebruikte beelden', used)}</table>"
            f"<h2>Bestandsgeschiedenis van dit voertuig</h2>"
            + (f"<table><tr><th>#</th><th>Label</th><th>Soort</th><th>Id</th><th>Datum</th><th>Notitie</th></tr>{files}</table>"
               if files else "<p>Geen versies vastgelegd.</p>")
            + f"<h2>Prijs</h2><p>{e(job.get('price_note')) or 'Geen prijsnotitie.'}</p>"
            f"<h2>Belangrijk om te weten</h2><div class=\"legal\"><ul>{legal}</ul></div>"
            f"<div class=\"sig\"><div>Handtekening werkplaats</div><div>Handtekening klant (gelezen en akkoord)</div></div>"
            f"</body></html>")


def _ts(t: Any) -> str:
    if not isinstance(t, (int, float)):
        return "onbekend"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
