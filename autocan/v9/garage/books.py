"""The administration of a garage: customers, their cars, job cards, and the finished documents made from them.

Two stores under <home>/garagewerk/: `werk.json` holds everything that may change (own details, customers, cars, jobs, payments);
`documenten/<number>.json` holds one finished estimate, invoice or credit note each. A finished document is never changed or deleted:
it is written once, read-only, with a fingerprint over its own text and the fingerprint of the one before it, so a missing or edited file
is seen (`Ledger.check`). An invoice number is handed out at the moment the file is written, never earlier, so the row has no holes.

Customers' cars live here and not in the normal garage list: that list may be read by scripts and agents, this one only by the human.
Scans and before/after reports are linked by reference (chassis number and time, report id) and looked up when shown, never copied.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from ...safejson import loads as safe_loads
from ...extras.common import JsonStore, find, iso_date, new_id, num
from ...extras.garage import VIN_RE
from ...i18n import t as _t
from ...session.durable import write_text_durable
from ...session.errors import BadRequest, NotFound
from . import money
from .money import whole, words

STATUS = ("open", "bezig", "klaar", "geannuleerd")
SERIES = {"offerte": "O", "factuur": "F", "credit": "C"}
NO_RE = re.compile(r"^([OFC])(\d{4})-(\d{4,6})$")
REPORT_RE = re.compile(r"^[a-f0-9]{12}$")
MAX_ROWS, MAX_LINES = 20_000, 200
COUNTRY = re.compile(r"^[A-Z]{2}$")
HOW = ("overschrijving", "kaart", "contant", "andere")
AGREED_HOW = ("handtekening", "mail", "telefoon", "mondeling")
PRIVATE_NOTE = ("Deze gegevens staan alleen op deze computer. Dit bestand bevat alles wat AutoCAN over deze klant bewaart: naam en adres, "
                "auto's, werkkaarten, offertes, facturen en betalingen.")


def _fingerprint(doc: dict) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in doc.items() if k != "hash"}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class Ledger:
    """Finished documents. Only `add` writes, only once per number."""

    def __init__(self, folder: Path, seen: Callable[[], dict], first: Callable[[str], int] = lambda _key: 1):
        self.dir = Path(folder)
        self._seen = seen                       # highest number per row that was ever handed out (kept in the other file)
        self._first = first                     # the number a row starts with
        self._docs: dict[str, dict] | None = None
        self._index: tuple[dict[str, int], set[str]] | None = None
        self.unreadable: list[str] = []

    def all(self) -> dict[str, dict]:
        if self._docs is None:
            self._docs, self.unreadable = {}, []
            for f in sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []:
                try:
                    doc = safe_loads(f.read_text("utf-8"))
                    if not NO_RE.match(doc["no"]) or doc["no"] != f.stem:
                        raise ValueError("nummer")
                    self._docs[doc["no"]] = doc
                except (OSError, ValueError, KeyError, TypeError):
                    self.unreadable.append(f.stem)
        return self._docs

    def get(self, no: Any) -> dict:
        doc = self.all().get(no) if isinstance(no, str) else None
        if doc is None:
            raise NotFound(_t("Dit document bestaat niet."))
        return doc

    def index(self) -> tuple[dict[str, int], set[str]]:
        """(cents credited per invoice, jobs with an invoice that is not credited in full)."""
        if self._index is None:
            back: dict[str, int] = {}
            taken: dict[str, int] = {}                          # quantities: cents can differ by the rounding of each note
            for d in self.all().values():
                if d["kind"] == "credit":
                    back[d["of"]] = back.get(d["of"], 0) + d["totals"]["total"]
                    taken[d["of"]] = taken.get(d["of"], 0) + sum(ln["qty"] for ln in d["lines"])
            self._index = back, {d["job"] for d in self.all().values()
                                 if d["kind"] == "factuur" and d.get("job") and taken.get(d["no"], 0) < sum(ln["qty"] for ln in d["lines"])}
        return self._index

    def row(self, prefix: str, year: int) -> list[dict]:
        return sorted((d for d in self.all().values() if d["no"].startswith(f"{prefix}{year}-")), key=lambda d: d["seq"])

    def next_seq(self, prefix: str, year: int, first: int) -> int:
        key = f"{prefix}{year}"
        found = [int(n.rsplit("-", 1)[1]) for n in [*self.all(), *self.unreadable] if n.startswith(key + "-") and NO_RE.match(n)]
        return max([first - 1, self._seen().get(key, 0), *found]) + 1

    def add(self, prefix: str, year: int, first: int, doc: dict) -> dict:
        row = self.row(prefix, year)
        seq = self.next_seq(prefix, year, first)
        doc = {**doc, "no": f"{prefix}{year}-{seq:04d}", "seq": seq, "prev": row[-1]["hash"] if row else None}
        doc["hash"] = _fingerprint(doc)
        path = self.dir / f"{doc['no']}.json"
        if path.exists():
            raise BadRequest(_t("Nummer {no} bestaat al. Er is niets veranderd.", no=doc["no"]))
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text_durable(path, json.dumps(doc, ensure_ascii=False, indent=1))
        except OSError as e:
            raise BadRequest(_t("Het document kon niet bewaard worden: {why}. Het nummer is niet gebruikt.", why=e.strerror or str(e))) from None
        try:
            os.chmod(path, 0o444)
        except OSError:
            pass                                # a disk without permissions: the fingerprint still shows a change
        self.all()[doc["no"]] = doc
        self._index = None
        return doc

    def drop_estimates(self, customer: str) -> int:
        """Erasing a customer: estimates are not bookkeeping and go too. Invoices and credit notes have no way out of this class."""
        gone = [d["no"] for d in self.all().values() if d["kind"] == "offerte" and d["customer"].get("id") == customer]
        for no in gone:
            p = self.dir / f"{no}.json"
            try:
                if p.exists():
                    os.chmod(p, 0o600)                          # Windows does not delete a read-only file
                p.unlink(missing_ok=True)
            except OSError as e:
                raise BadRequest(_t("{no} kon niet gewist worden: {why}. Er is verder niets veranderd.", no=no, why=e.strerror or type(e).__name__)) from None
            self._docs.pop(no, None)
        return len(gone)

    def check(self) -> list[str]:
        """What is wrong with the rows of invoices and credit notes, in plain words. Empty = every number is there and unchanged."""
        bad = [_t("{no} is onleesbaar.", no=n) for n in self.unreadable if n[:1] in "FC"]
        rows: dict[str, list[dict]] = {}
        for d in self.all().values():
            if d["kind"] != "offerte":
                rows.setdefault(d["no"].split("-")[0], []).append(d)
        for key in sorted({*rows, *(k for k in self._seen() if k[0] in "FC")}):
            row = sorted(rows.get(key, []), key=lambda d: d["seq"])
            prev: dict | None = None
            for d in row:
                if d.get("hash") != _fingerprint(d):
                    bad.append(_t("{no} is buiten AutoCAN veranderd.", no=d["no"]))
                elif prev is not None and d["seq"] == prev["seq"] + 1 and d.get("prev") != prev.get("hash"):
                    bad.append(_t("{no} past niet meer bij {prev}: een van beide is buiten AutoCAN veranderd.", no=d["no"], prev=prev["no"]))
                if prev is not None:
                    for s in range(prev["seq"] + 1, d["seq"]):
                        bad.append(_t("{no} ontbreekt.", no=f"{key}-{s:04d}"))
                prev = d
            for s in range(row[-1]["seq"] + 1 if row else self._first(key), self._seen().get(key, 0) + 1):
                bad.append(_t("{no} ontbreekt.", no=f"{key}-{s:04d}"))
        return bad


class Work:
    def __init__(self, home: Path, clock: Callable[[], float] = time.time):
        self.dir = Path(home) / "garagewerk"
        self._clock = clock
        self.lock = threading.RLock()
        self._store = JsonStore(self.dir / "werk.json", self._empty)
        d = self._store.data
        if not isinstance(d, dict) or not isinstance(d.get("customers"), list):
            self._store.data = self._empty()
        self.ledger = Ledger(self.dir / "documenten", lambda: self.d["seen"], lambda key: self.company().get("first", {}).get(key, 1))

    @staticmethod
    def _empty() -> dict:
        return {"v": 1, "enabled": False, "company": {}, "customers": [], "cars": [], "jobs": [], "payments": {}, "seen": {}, "job_no": 0}

    @property
    def d(self) -> dict:
        return self._store.data

    def save(self) -> None:
        self._store.save()

    def today(self) -> date:
        return date.fromtimestamp(self._clock())

    # ---- own details -------------------------------------------------------------------------------------------
    def enable(self, on: bool) -> dict:
        self.d["enabled"] = bool(on)
        self.save()
        return self.overview()

    def company(self, b: dict | None = None) -> dict:
        if b is None:
            return {"country": "BE", "vat_rate": 2100, "due_days": 30, "rate": None, **self.d["company"]}
        c = dict(self.d["company"])
        c.update(self._address(b, c, _t("De naam van je zaak")))
        if "vat" in b:
            c["vat"] = money.clean_vat_no(b["vat"])
        if "iban" in b:
            c["iban"] = money.clean_iban(b["iban"])
        for k, what, n in (("reg", _t("Het ondernemingsnummer"), 40), ("peppol", _t("Het Peppol-adres"), 60)):
            if k in b:
                c[k] = _peppol(b[k]) if k == "peppol" else words(b[k], what, n)
        for k, what, n in (("terms", _t("De voorwaarden"), 1500), ("no_vat_text", _t("De tekst bij geen btw"), 300)):
            if k in b:
                c[k] = words(b[k], what, n, lines=k == "terms")
        if "rate" in b:
            c["rate"] = None if b["rate"] is None else whole(b["rate"], _t("Het uurtarief"), 0, money.MAX_CENTS)
        if "vat_rate" in b:
            c["vat_rate"] = whole(b["vat_rate"], _t("Het btw-tarief"), 0, 3000)
        if "due_days" in b:
            c["due_days"] = whole(b["due_days"], _t("De betaaltermijn"), 0, 365)
        if b.get("first_invoice") is not None:
            key = f"F{self.today().year}"
            n = whole(b["first_invoice"], _t("Het eerste factuurnummer"), 1, 999_999)
            if self.ledger.row("F", self.today().year) and n != c.get("first", {}).get(key, 1):
                raise BadRequest(_t("Er zijn dit jaar al facturen gemaakt. Het eerste nummer ligt dan vast."))
            c["first"] = {**c.get("first", {}), key: n}
        self.d["company"] = c
        self.save()
        return self.company()

    @staticmethod
    def _address(b: dict, old: dict, name_label: str) -> dict:
        out = {"name": words(b.get("name", old.get("name")), name_label, 120, need=True)}
        for k, what, n in (("street", _t("De straat"), 120), ("zip", _t("De postcode"), 12), ("city", _t("De gemeente"), 80),
                           ("email", _t("Het e-mailadres"), 120), ("phone", _t("Het telefoonnummer"), 40)):
            out[k] = words(b.get(k, old.get(k)), what, n)
        out["country"] = words(b.get("country", old.get("country")), _t("Het land"), 2).upper() or "BE"
        if not COUNTRY.match(out["country"]):
            raise BadRequest(_t("Het land is een code van twee letters, bijvoorbeeld BE of NL."))
        return out

    # ---- customers and cars ------------------------------------------------------------------------------------
    def _add(self, what: str, rec: dict) -> dict:
        if len(self.d[what]) >= MAX_ROWS:
            raise BadRequest(_t("De lijst is vol."))
        rec = {"id": new_id(), "created": self._clock(), **rec}
        self.d[what].append(rec)
        return rec

    def customer_save(self, b: dict, cid: str | None = None) -> dict:
        cur = find(self.d["customers"], cid, "Deze klant") if cid else {}
        new = self._address(b, cur, _t("De naam van de klant"))
        new["vat"] = money.clean_vat_no(b["vat"]) if "vat" in b else cur.get("vat", "")
        new["ref"] = words(b.get("ref", cur.get("ref")), _t("De referentie"), 60)
        new["peppol"] = _peppol(b["peppol"]) if "peppol" in b else cur.get("peppol", "")
        new["note"] = words(b.get("note", cur.get("note")), _t("De notitie"), 1000, lines=True)
        if cid:
            cur.update(new)
        else:
            cur = self._add("customers", new)
        self.save()
        return dict(cur)

    def customer(self, cid: str) -> dict:
        c = find(self.d["customers"], cid, "Deze klant")
        docs = [d for d in self.ledger.all().values() if d["customer"].get("id") == cid]
        return {**c, "cars": [dict(x) for x in self.d["cars"] if x["customer"] == cid],
                "jobs": [self._job_row(j) for j in reversed(self.d["jobs"]) if j["customer"] == cid],
                "documents": [self.doc_row(d) for d in sorted(docs, key=lambda d: d["created"], reverse=True)]}

    def customers(self, q: str = "") -> list[dict]:
        q = q.strip().lower()
        cars: dict[str, list[dict]] = {}
        for x in self.d["cars"]:
            cars.setdefault(x["customer"], []).append(x)
        out = []
        for c in self.d["customers"]:
            mine = cars.get(c["id"], [])
            hay = " ".join([c["name"], c["email"], c["phone"], c["city"], *(f"{x['plate']} {x['plate'].replace('-', '')} {x['vin']} {x['name']}" for x in mine)]).lower()
            if not q or q in hay:
                out.append({"id": c["id"], "name": c["name"], "phone": c["phone"], "city": c["city"],
                            "cars": [{"id": x["id"], "name": x["name"], "plate": x["plate"]} for x in mine]})
        return sorted(out, key=lambda c: c["name"].lower())

    def customer_export(self, cid: str) -> dict:
        c = find(self.d["customers"], cid, "Deze klant")
        docs = [d for d in self.ledger.all().values() if d["customer"].get("id") == cid]
        return {"note": _t(PRIVATE_NOTE), "customer": c, "cars": [x for x in self.d["cars"] if x["customer"] == cid],
                "jobs": [j for j in self.d["jobs"] if j["customer"] == cid], "documents": docs,
                "payments": {d["no"]: self.d["payments"][d["no"]] for d in docs if d["no"] in self.d["payments"]}}

    def customer_erase(self, cid: str) -> dict:
        """Everything of this customer goes, except finished invoices and credit notes: those cannot change, and that is said."""
        find(self.d["customers"], cid, "Deze klant")
        counts = {k: len(self.d[k]) for k in ("cars", "jobs")}
        estimates = self.ledger.drop_estimates(cid)              # the files first: when that fails the customer is still there to try again
        self.d["customers"] = [c for c in self.d["customers"] if c["id"] != cid]
        for k in counts:
            self.d[k] = [x for x in self.d[k] if x["customer"] != cid]
        kept = sorted(d["no"] for d in self.ledger.all().values() if d["customer"].get("id") == cid)
        self.save()
        return {"ok": True, "cars": counts["cars"] - len(self.d["cars"]), "jobs": counts["jobs"] - len(self.d["jobs"]),
                "estimates": estimates, "kept": kept}

    def car_save(self, b: dict, car_id: str | None = None) -> dict:
        cur = find(self.d["cars"], car_id, "Deze auto") if car_id else {}
        new: dict[str, Any] = {"customer": find(self.d["customers"], b.get("customer", cur.get("customer")), "Deze klant")["id"],
                               "name": words(b.get("name", cur.get("name")), _t("De naam van de auto"), 80, need=True)}
        for k, what, n in (("plate", _t("De nummerplaat"), 16), ("vin", _t("Het chassisnummer"), 40), ("note", _t("De notitie"), 500)):
            new[k] = words(b.get(k, cur.get(k)), what, n)
        new["plate"] = new["plate"].upper()
        new["vin"] = re.sub(r"[\s\-]", "", new["vin"]).upper()
        if new["vin"] and not VIN_RE.match(new["vin"]):
            raise BadRequest(_t("Een chassisnummer (VIN) heeft 17 tekens; de letters I, O en Q komen niet voor."))
        twin = next((x for x in self.d["cars"] if new["vin"] and x["vin"] == new["vin"] and x["id"] != car_id), None)
        if twin:
            raise BadRequest(_t("Dit chassisnummer staat al bij {name}.", name=find(self.d["customers"], twin["customer"])["name"]))
        new["year"] = num(b.get("year", cur.get("year")), _t("Het bouwjaar"), 1950, 2100, integer=True)
        new["km"] = num(b.get("km", cur.get("km")), _t("De kilometerstand"), 0, 5_000_000, integer=True)
        new["inspection"] = iso_date(b.get("inspection", cur.get("inspection")), _t("De keuringsdatum"))
        if car_id:
            cur.update(new)
        else:
            cur = self._add("cars", new)
        self.save()
        return dict(cur)

    def car_delete(self, car_id: str) -> dict:
        find(self.d["cars"], car_id, "Deze auto")
        if any(j["car"] == car_id for j in self.d["jobs"]):
            raise BadRequest(_t("Bij deze auto horen werkkaarten. Verwijder die eerst, of verwijder de klant."))
        self.d["cars"] = [x for x in self.d["cars"] if x["id"] != car_id]
        self.save()
        return {"ok": True}

    def owner_of(self, vin: Any) -> dict | None:
        """The customer whose car is connected now, by chassis number."""
        car = next((x for x in self.d["cars"] if vin and x["vin"] == vin), None)
        if car is None:
            return None
        return {"car": dict(car), "customer": find(self.d["customers"], car["customer"])["name"]}

    def take_over(self, others: list[dict]) -> int:
        """Customers typed in earlier at Tunen: name, phone, mail and note; a customer with the same name and mail is skipped."""
        have = {(c["name"].lower(), c["email"].lower()) for c in self.d["customers"]}
        n = 0
        for o in others:
            key = (str(o.get("name") or "").lower(), str(o.get("email") or "").lower())
            if not key[0] or key in have:
                continue
            have.add(key)
            self._add("customers", {**self._address({"name": o["name"][:120], "email": o.get("email") or "", "phone": o.get("phone") or ""}, {}, ""),
                                    "vat": "", "ref": "", "peppol": "", "note": str(o.get("note") or "")[:1000]})
            n += 1
        if n:
            self.save()
        return n

    # ---- job cards ---------------------------------------------------------------------------------------------
    def job_save(self, b: dict, jid: str | None = None) -> dict:
        cur = find(self.d["jobs"], jid, "Deze werkkaart") if jid else {"lines": [], "links": {"reports": [], "scans": []}, "agreed": None,
                                                                       "status": "open"}
        new: dict[str, Any] = {}
        new["customer"] = find(self.d["customers"], b.get("customer", cur.get("customer")), "Deze klant")["id"]
        car = b.get("car", cur.get("car")) or None
        if car and find(self.d["cars"], car, "Deze auto")["customer"] != new["customer"]:
            raise BadRequest(_t("Deze auto is van een andere klant."))
        new["car"] = car
        new["title"] = words(b.get("title", cur.get("title")), _t("Wat er moet gebeuren"), 160, need=True)
        new["work"] = words(b.get("work", cur.get("work")), _t("De notitie"), 4000, lines=True)
        new["status"] = b.get("status", cur["status"])
        if new["status"] not in STATUS:
            raise BadRequest(_t("Kies open, bezig, klaar of geannuleerd."))
        new["planned"] = iso_date(b.get("planned", cur.get("planned")), _t("De geplande dag"))
        new["km"] = num(b.get("km", cur.get("km")), _t("De kilometerstand"), 0, 5_000_000, integer=True)
        lines = b.get("lines", cur["lines"])
        if not isinstance(lines, list) or len(lines) > MAX_LINES:
            raise BadRequest(_t("Een werkkaart heeft hoogstens {n} regels.", n=MAX_LINES))
        new["lines"] = [money.clean_line(x) for x in lines]
        new["links"] = self._links(b["links"]) if "links" in b else cur["links"]
        if "agreed" in b:
            new["agreed"] = self._agreed(b["agreed"])
        new["updated"] = self._clock()
        if jid:
            cur.update(new)
        else:
            self.d["job_no"] += 1
            cur = self._add("jobs", {**cur, **new, "no": f"W{self.d['job_no']:05d}"})
        if car and new["km"] is not None:
            x = find(self.d["cars"], car)
            if x.get("km") is None or new["km"] > x["km"]:
                x["km"] = new["km"]
        self.save()
        return self.job(cur["id"])

    @staticmethod
    def _links(v: Any) -> dict:
        v = v if isinstance(v, dict) else {}
        reports = [r for r in v.get("reports") or [] if isinstance(r, str) and REPORT_RE.match(r)]
        scans = [{"vin": s["vin"], "t": float(s["t"])} for s in v.get("scans") or []
                 if isinstance(s, dict) and isinstance(s.get("vin"), str) and VIN_RE.match(s["vin"])
                 and isinstance(s.get("t"), (int, float)) and not isinstance(s["t"], bool)]
        return {"reports": reports[:20], "scans": scans[:20]}

    def _agreed(self, v: Any) -> dict | None:
        """The customer said yes: who, when, how and up to which amount. Written down by the garage, not proof by itself."""
        if not v:
            return None
        if not isinstance(v, dict) or v.get("how") not in AGREED_HOW:
            raise BadRequest(_t("Kies hoe de klant akkoord gaf."))
        return {"by": words(v.get("by"), _t("Wie akkoord gaf"), 120, need=True), "how": v["how"],
                "date": iso_date(v.get("date"), _t("De datum")) or self.today().isoformat(),
                "total": whole(v["total"], _t("Het bedrag"), 0, 10 * money.MAX_CENTS) if v.get("total") is not None else None}

    def job(self, jid: str) -> dict:
        j = find(self.d["jobs"], jid, "Deze werkkaart")
        cust = find(self.d["customers"], j["customer"], "Deze klant")
        car = next((x for x in self.d["cars"] if x["id"] == j["car"]), None)
        docs = [self.doc_row(d) for d in sorted(self.ledger.all().values(), key=lambda d: d["created"]) if d.get("job") == jid]
        try:
            self._from_job("factuur", {"job": jid})
            why = None
        except BadRequest as e:
            why = str(e)
        return {**j, "why_no_invoice": why, "customer_name": cust["name"], "car_info": dict(car) if car else None, "totals": money.totals(j["lines"]),
                "documents": docs, "invoiced": self._invoiced(jid)}

    def _invoiced(self, jid: str) -> bool:
        return jid in self.ledger.index()[1]

    def _job_row(self, j: dict) -> dict:
        car = next((x for x in self.d["cars"] if x["id"] == j["car"]), None)
        cust = next((c for c in self.d["customers"] if c["id"] == j["customer"]), None)
        return {"id": j["id"], "no": j["no"], "title": j["title"], "status": j["status"], "planned": j.get("planned"), "created": j["created"],
                "customer": (cust or {}).get("name", ""), "car": " ".join(x for x in ((car or {}).get("name"), (car or {}).get("plate")) if x),
                "total": money.totals(j["lines"])["total"], "invoiced": self._invoiced(j["id"])}

    def job_delete(self, jid: str) -> dict:
        find(self.d["jobs"], jid, "Deze werkkaart")
        self.d["jobs"] = [j for j in self.d["jobs"] if j["id"] != jid]      # its invoices stay: they stand on their own
        self.save()
        return {"ok": True}

    def known_lines(self, limit: int = 200) -> list[dict]:
        """Texts used before with their last price, to fill in a new line."""
        out: dict[str, dict] = {}
        for j in reversed(self.d["jobs"]):
            for ln in reversed(j["lines"]):
                out.setdefault(ln["text"].lower(), {k: ln[k] for k in ("text", "art", "kind", "price", "vat")})
                if len(out) >= limit:
                    return list(out.values())
        return list(out.values())

    # ---- documents ---------------------------------------------------------------------------------------------
    def issue(self, kind: str, b: dict) -> dict:
        """Make a finished estimate or invoice from a job, or a credit note on an invoice."""
        with self.lock:
            if kind == "credit":
                doc = self._credit(b)
            elif kind in SERIES:
                doc = self._from_job(kind, b)
            else:
                raise BadRequest(_t("Kies offerte, factuur of creditnota."))
            day = iso_date(b.get("date"), _t("De datum")) or self.today().isoformat()
            year = int(day[:4])
            if kind != "offerte":
                if day > self.today().isoformat():
                    raise BadRequest(_t("Een factuur kan geen datum in de toekomst hebben."))
                last = max((d["date"] for d in self.ledger.all().values() if d["no"][0] == SERIES[kind]), default="")
                if day < last:
                    raise BadRequest(_t("De laatste is van {day}. Een volgende kan niet ouder zijn, anders klopt de nummering niet meer.", day=last))
            if kind == "factuur":
                doc["due"] = iso_date(b.get("due"), _t("De vervaldag")) or (date.fromisoformat(day) + timedelta(days=self.company()["due_days"])).isoformat()
                if doc["due"] < day:
                    raise BadRequest(_t("De vervaldag ligt voor de factuurdatum."))
            if kind == "offerte":
                doc["due"] = iso_date(b.get("due"), _t("De geldigheid")) or (date.fromisoformat(day) + timedelta(days=30)).isoformat()
            prefix = SERIES[kind]
            first = self.company().get("first", {}).get(f"{prefix}{year}", 1)
            if kind == "factuur" and doc["company"]["country"] == "BE":
                doc["pay_ref"] = money.payment_ref(year, self.ledger.next_seq(prefix, year, first))
            doc = self.ledger.add(prefix, year, first, {"v": 1, "kind": kind, "date": day, "created": self._clock(), **doc})
            self.d["seen"][f"{prefix}{year}"] = doc["seq"]
            if kind == "factuur" and doc.get("job"):
                job = next((j for j in self.d["jobs"] if j["id"] == doc["job"]), None)
                if job is not None:
                    job["status"] = "klaar"
            self.save()
            return self.document(doc["no"])

    def _from_job(self, kind: str, b: dict) -> dict:
        j = find(self.d["jobs"], b.get("job"), "Deze werkkaart")
        me = self.company()
        missing = [lbl for k, lbl in (("name", _t("naam")), ("street", _t("straat")), ("zip", _t("postcode")), ("city", _t("gemeente"))) if not me.get(k)]
        if missing:
            raise BadRequest(_t("Vul eerst bij Mijn zaak in: {what}.", what=", ".join(missing)))
        if not j["lines"]:
            raise BadRequest(_t("Zet eerst minstens één regel op de werkkaart."))
        if kind == "factuur" and self._invoiced(j["id"]):
            raise BadRequest(_t("Deze werkkaart is al gefactureerd. Maak eerst een creditnota als er iets niet klopt."))
        cust = find(self.d["customers"], j["customer"], "Deze klant")
        if kind == "factuur" and not (cust["street"] and cust["zip"] and cust["city"]):
            raise BadRequest(_t("Vul eerst het adres van de klant in."))
        if any(ln["cat"] in ("AE", "K") for ln in j["lines"]) and not (cust["vat"] and me.get("vat")):
            raise BadRequest(_t("Btw verlegd of levering binnen de EU kan alleen als jij en de klant een btw-nummer hebben."))
        car = next((x for x in self.d["cars"] if x["id"] == j["car"]), None)
        keep = ("name", "street", "zip", "city", "country", "email", "phone", "vat", "reg", "iban", "peppol", "terms", "no_vat_text")
        return {"job": j["id"], "job_no": j["no"], "title": j["title"], "company": {k: me.get(k, "") for k in keep},
                "customer": {k: cust.get(k, "") for k in ("id", "name", "street", "zip", "city", "country", "email", "vat", "ref", "peppol")},
                "car": {"name": car["name"], "plate": car["plate"], "vin": car["vin"], "km": j.get("km")} if car else None,
                "lines": [dict(ln) for ln in j["lines"]], "totals": money.totals(j["lines"]), "note": words(b.get("note"), _t("De opmerking"), 500)}

    def _credit(self, b: dict) -> dict:
        inv = self.ledger.get(b.get("of"))
        if inv["kind"] != "factuur":
            raise BadRequest(_t("Een creditnota hoort bij een factuur."))
        left = self._left(inv)
        want = b.get("lines")
        if want is None:
            want = [{"i": i, "qty": q} for i, q in enumerate(left) if q]
        if not isinstance(want, list):
            raise BadRequest(_t("Kies welke regels je terugneemt."))
        lines = []
        for w in want:
            i = whole((w or {}).get("i"), _t("De regel"), 0, len(left) - 1)
            q = whole(w.get("qty"), _t("Het aantal"), 1, money.MAX_QTY)
            if q > left[i] or any(x["of"] == i for x in lines):
                raise BadRequest(_t("Van '{what}' kan je niet meer terugnemen dan er nog staat.", what=inv["lines"][i]["text"]))
            lines.append({**inv["lines"][i], "qty": q, "of": i})
        if not lines:
            raise BadRequest(_t("Deze factuur is al volledig teruggenomen."))
        return {"job": inv.get("job"), "job_no": inv.get("job_no"), "title": inv["title"], "of": inv["no"], "of_date": inv["date"],
                "company": inv["company"], "customer": inv["customer"], "car": inv["car"], "lines": lines, "totals": self._rest(inv, left, lines),
                "note": words(b.get("note"), _t("De reden"), 500, need=True)}

    def _rest(self, inv: dict, left: list[int], lines: list[dict]) -> dict:
        """Totals of a credit note. Every note rounds on its own, so the note that takes back the last of a VAT rate books what is still open of
        that rate: then all notes together are exactly the invoice."""
        now = {ln["of"]: ln["qty"] for ln in lines}
        before = [d["totals"] for d in self.ledger.all().values() if d["kind"] == "credit" and d["of"] == inv["no"]]
        tax_of = {}
        for g in inv["totals"]["vat"]:
            key = (g["vat"], g["cat"])
            mine = [ln for ln in lines if (ln["vat"], ln["cat"]) == key]
            if not mine or any(left[i] - now.get(i, 0) for i, ln in enumerate(inv["lines"]) if (ln["vat"], ln["cat"]) == key):
                continue
            old = [x for t in before for x in t["vat"] if (x["vat"], x["cat"]) == key]
            base, tax = g["base"] - sum(x["base"] for x in old), g["tax"] - sum(x["tax"] for x in old)
            off = base - sum(money.net(ln) for ln in mine)
            if base < 0 or tax < 0 or money.net(mine[-1]) + off < 0:
                continue                                        # nothing sensible to book: the ordinary sum stays
            if off:
                mine[-1]["net"] = money.net(mine[-1]) + off
            tax_of[key] = tax
        return money.totals(lines, tax_of)

    def _left(self, inv: dict) -> list[int]:
        left = [ln["qty"] for ln in inv["lines"]]
        for d in self.ledger.all().values():
            if d["kind"] == "credit" and d["of"] == inv["no"]:
                for ln in d["lines"]:
                    left[ln["of"]] -= ln["qty"]
        return left

    def credited(self, no: str) -> int:
        return self.ledger.index()[0].get(no, 0)

    def doc_row(self, d: dict) -> dict:
        out = {"no": d["no"], "kind": d["kind"], "date": d["date"], "due": d.get("due"), "customer": d["customer"]["name"],
               "total": d["totals"]["total"], "title": d["title"]}
        if d["kind"] == "factuur":
            paid = sum(p["cents"] for p in self.d["payments"].get(d["no"], []))
            out["credited"] = self.credited(d["no"])
            out["paid"] = paid
            out["left"] = d["totals"]["total"] - out["credited"] - paid
            out["late"] = out["left"] > 0 and d["due"] < self.today().isoformat()
        return out

    def document(self, no: str) -> dict:
        d = self.ledger.get(no)
        return {**d, **self.doc_row(d), "customer": d["customer"], "payments": self.d["payments"].get(no, []),
                "can_credit": self._left(d) if d["kind"] == "factuur" else None,
                "credits": [x["no"] for x in self.ledger.all().values() if x.get("of") == no]}

    def documents(self, kind: str | None = None, year: int | None = None) -> list[dict]:
        return [self.doc_row(d) for d in sorted(self.ledger.all().values(), key=lambda d: (d["date"], d["created"], d["no"]), reverse=True)
                if (kind is None or d["kind"] == kind) and (year is None or d["date"].startswith(f"{year}-"))]

    def pay(self, no: str, b: dict) -> dict:
        d = self.ledger.get(no)
        if d["kind"] != "factuur":
            raise BadRequest(_t("Een betaling hoort bij een factuur."))
        left = self.doc_row(d)["left"]
        if left <= 0:
            raise BadRequest(_t("Deze factuur is al helemaal betaald."))
        how = b.get("how", "overschrijving")
        if how not in HOW:
            raise BadRequest(_t("Kies hoe er betaald is."))
        cents = whole(b.get("cents", left), _t("Het bedrag"), 1, left)
        self.d["payments"].setdefault(no, []).append({"id": new_id(), "cents": cents, "how": how,
                                                      "date": iso_date(b.get("date"), _t("De datum")) or self.today().isoformat()})
        self.save()
        return self.document(no)

    def unpay(self, no: str, pid: str) -> dict:
        rows = self.d["payments"].get(no, [])
        rows.remove(find(rows, pid, "Deze betaling"))
        self.save()
        return self.document(no)

    def overview(self) -> dict:
        if not self.d["enabled"]:
            return {"enabled": False}
        inv = self.documents("factuur")
        return {"enabled": True, "company": self.company(), "ready": bool(self.company().get("street")), "jobs": [self._job_row(j) for j in reversed(self.d["jobs"])],
                "customers": len(self.d["customers"]), "open": sum(max(0, d["left"]) for d in inv), "late": sum(1 for d in inv if d["late"]),
                "problems": self.ledger.check(), "load_error": self._store.load_error}


def _peppol(v: Any) -> str:
    """Address in the e-invoice network: four digits of the scheme, a colon, the number."""
    s = re.sub(r"\s", "", words(v, _t("Het Peppol-adres"), 60))
    if s and not re.match(r"^\d{4}:[A-Za-z0-9.\-]{3,50}$", s):
        raise BadRequest(_t("Een Peppol-adres heeft vier cijfers, een dubbelpunt en een nummer, bijvoorbeeld 0208:0123456789."))
    return s
