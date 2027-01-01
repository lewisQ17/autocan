"""Recalls for any make: looked up on request, kept for offline use.

Two public registers are asked, only after the person pressed the button that says so:
- RDW, the Dutch vehicle authority (https://opendata.rdw.nl, public domain): gets the MAKE only, the model is matched here. Texts are Dutch.
- NHTSA, the US authority (https://www.nhtsa.gov/nhtsa-datasets-and-apis, public domain): gets make, model and year. Texts are English.
The EU Safety Gate (https://ec.europa.eu/safety-gate-alerts, weekly XML, CC0 / CC BY 4.0) and the two RDW tables can also be loaded as a file.
Never sent: chassis number, number plate, name. A hit says "there is a recall for this model", never that this car is part of it.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable
from xml.etree import ElementTree

from ...extras.common import JsonStore
from ...i18n import t as _t
from ...session.errors import BadRequest

HOSTS = ("opendata.rdw.nl", "api.nhtsa.gov")
MAX_ANSWER, MAX_FILE = 4 * 1024 * 1024, 12 * 1024 * 1024
MAX_CACHE, MAX_EU, MAX_ITEMS = 60, 5000, 60
_CLEAN = re.compile(r"[^\w .+&/'-]", re.UNICODE)
RDW_TYPES, RDW_ACTIONS = "https://opendata.rdw.nl/resource/mu2x-mu5e.json", "https://opendata.rdw.nl/resource/j9yg-7rg9.json"
RDW_PAGE = "https://terugroepregister.rdw.nl/"
Getter = Callable[[str], Any]


def http_json(url: str) -> Any:
    """Blocking GET: https, one of the two registers, no redirects, size capped."""
    from ...service.community import opener
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or u.hostname not in HOSTS:
        raise BadRequest(_t("Dit adres is niet toegestaan."))
    req = urllib.request.Request(url, headers={"User-Agent": "AutoCAN", "Accept": "application/json"})
    try:
        with opener().open(req, timeout=20) as r:
            raw = r.read(MAX_ANSWER + 1)
    except urllib.error.HTTPError as e:
        raw = e.read(MAX_ANSWER + 1) if e.code == 400 and u.hostname == "api.nhtsa.gov" else b""
        if b'"results":[]' not in raw:          # NHTSA answers 400 with an empty list for a model that was never sold there
            raise
    if len(raw) > MAX_ANSWER:
        raise ValueError("te groot")
    return json.loads(raw.decode("utf-8"))


def clean(v: Any, limit: int = 40) -> str:
    return " ".join(_CLEAN.sub(" ", v).split())[:limit] if isinstance(v, str) else ""


def _key(s: Any) -> str:
    import unicodedata
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower())


def _model_fits(model: str, listed: str) -> bool:
    """"Golf" fits "GOLF" and "GOLF SPORTSVAN", "208" does not fit "2008"; every word we look for must be a word (or its start) of the listed type."""
    words = [_key(w) for w in re.split(r"[\s/,]+", model) if _key(w)]
    have = [_key(w) for w in re.split(r"[\s/,()-]+", listed) if _key(w)]
    return bool(words) and all(any(h == w or (len(w) > 2 and not w.isdigit() and h.startswith(w)) for h in have) for w in words)


def _day(s: Any) -> str | None:
    m = re.match(r"^(\d{4})-?(\d{2})-?(\d{2})", str(s or ""))
    return "-".join(m.groups()) if m else None


def _old(date: str | None, year: int | None) -> bool:
    """A recall announced before the car existed cannot be about it (one year of slack for the model year)."""
    return bool(date and year and int(date[:4]) < year - 1)


def rdw_item(a: dict) -> dict:
    return {"source": "rdw", "id": a.get("referentiecode_rdw"), "date": _day(a.get("publicatiedatum_rdw")), "text": a.get("omschrijving_defect") or "", "lang": "nl",
            "risk": a.get("materi_le_gevolgen") or "", "fix": a.get("beschrijving_van_het_herstel") or "", "maker_ref": a.get("referentiecode_producent") or None, "url": RDW_PAGE}


def rdw(make: str, model: str, get: Getter) -> list[dict]:
    """Only the make goes out with a name; the numbers of the recalls that fit the model are asked afterwards."""
    q = urllib.parse.urlencode({"$where": "merk='" + make.upper().replace("'", "''") + "'", "$select": "type,referentiecode_rdw", "$limit": 5000})
    refs = sorted({r["referentiecode_rdw"] for r in get(f"{RDW_TYPES}?{q}")
                   if re.fullmatch(r"[A-Z0-9]{5,20}", str(r.get("referentiecode_rdw"))) and _model_fits(model, str(r.get("type") or ""))})[-120:]
    out = []
    for i in range(0, len(refs), 40):
        q = urllib.parse.urlencode({"$where": "referentiecode_rdw in(" + ",".join(f"'{r}'" for r in refs[i:i + 40]) + ")", "$limit": 50})
        out += [rdw_item(a) for a in get(f"{RDW_ACTIONS}?{q}")]
    return out


def nhtsa(make: str, model: str, year: int, get: Getter) -> list[dict]:
    q = urllib.parse.urlencode({"make": make, "model": model, "modelYear": year})
    out = []
    for r in get(f"https://api.nhtsa.gov/recalls/recallsByVehicle?{q}").get("results") or []:
        m = re.match(r"(\d{2})/(\d{2})/(\d{4})", str(r.get("ReportReceivedDate") or ""))      # day/month/year
        num = str(r.get("NHTSACampaignNumber") or "")
        out.append({"source": "nhtsa", "id": num, "date": f"{m[3]}-{m[2]}-{m[1]}" if m else None, "text": str(r.get("Summary") or ""), "lang": "en",
                    "risk": str(r.get("Consequence") or ""), "fix": str(r.get("Remedy") or ""), "maker_ref": None, "url": "https://www.nhtsa.gov/recalls"})
    return out


# ---- files --------------------------------------------------------------------------------------------------
def parse_gate(raw: bytes) -> list[dict]:
    """The weekly XML of the EU Safety Gate: only motor vehicles, only the fields we show."""
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)", raw.replace(b"\0", b""), re.I):
        raise BadRequest(_t("Dit bestand bevat onderdelen die om veiligheidsredenen niet toegestaan zijn."))
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise BadRequest(_t("Dit bestand is geen leesbaar weekrapport.")) from None
    out = []
    for n in root.iter("notifications"):
        f = {c.tag: " ".join("".join(c.itertext()).split()) for c in n if c.tag != "pictures"}
        if "vehicle" not in f.get("category", "").lower() or not f.get("caseNumber"):
            continue
        d = re.match(r"(\d{2})[-/](\d{2})[-/](\d{4})", f.get("publicationDate", ""))
        url = f.get("reference", "")
        out.append({"source": "eu", "id": f["caseNumber"][:40], "date": f"{d[3]}-{d[2]}-{d[1]}" if d else None, "make": f.get("brand", "")[:80],
                    "model": " ".join(x for x in (f.get("name"), f.get("type_numberOfModel")) if x)[:300], "text": f.get("danger", "")[:1500], "lang": "en", "risk": "",
                    "fix": f.get("measures", "")[:600], "maker_ref": f.get("companyRecallCode", "")[:40] or None, "built": f.get("productionDates", "")[:80] or None,
                    "url": url if url.startswith("https://ec.europa.eu/") else "https://ec.europa.eu/safety-gate-alerts/"})
    return out


def _rows(raw: bytes) -> list[dict]:
    """A table of the RDW as JSON (from the API) or CSV (from the website): the column names are made equal."""
    try:
        text = raw.decode("utf-8-sig")
        rows = json.loads(text) if text.lstrip()[:1] == "[" else list(csv.DictReader(io.StringIO(text), delimiter=";" if text[:2000].count(";") > text[:2000].count(",") else ","))
    except (UnicodeDecodeError, ValueError, csv.Error):
        raise BadRequest(_t("Dit bestand is geen tabel die we kennen.")) from None

    def name(k: Any) -> str:
        return re.sub(r"[^a-z]+", "_", str(k or "").lower()).strip("_")
    return [{name(k): str(v) for k, v in r.items() if v is not None} for r in rows if isinstance(r, dict)]


class Recalls:
    def __init__(self, home: Path, get: Getter = http_json, clock: Callable[[], float] = time.time):
        self._get, self._clock = get, clock
        self._store = JsonStore(Path(home) / "terugroepacties.json", dict)
        d = self._store.data if isinstance(self._store.data, dict) else {}
        self._store.data = {k: d[k] if isinstance(d.get(k), type(empty)) else empty for k, empty in (("found", {}), ("eu", {}), ("rdw_types", []), ("rdw", {}))}

    @staticmethod
    def _car(make: Any, model: Any, year: Any) -> tuple[str, str, int | None]:
        mk, md = clean(make), clean(model)
        if len(mk) < 2 or not md:
            raise BadRequest(_t("Vul het merk en het model in."))
        if re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", md.upper()) or re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", mk.upper()):
            raise BadRequest(_t("Dat lijkt een chassisnummer. Dat versturen we niet. Vul merk en model in."))
        return mk, md, year if type(year) is int and 1950 <= year <= 2100 else None

    def view(self, make: Any, model: Any, year: Any) -> dict:
        """What is already on this computer for this car: nothing is sent."""
        mk, md, yr = self._car(make, model, year)
        d = self._store.data
        hit = d["found"].get("|".join((_key(mk), _key(md), str(yr or ""))))
        items = list(hit["items"]) if hit else []
        items += [i for i in d["eu"].values() if _key(mk) in _key(i["make"]) and _model_fits(md, i["model"])]
        refs = {r for m, t, r in d["rdw_types"] if _key(m) == _key(mk) and _model_fits(md, t)}
        known = {i["id"] for i in items}
        items += [rdw_item(d["rdw"][r]) for r in refs if r in d["rdw"] and r not in known]
        items = sorted((i for i in items if not _old(i["date"], yr)), key=lambda i: i["date"] or "", reverse=True)
        return {"make": mk, "model": md, "year": yr, "asked_at": hit["at"] if hit else None, "errors": hit["errors"] if hit else [], "total": len(items), "items": items[:MAX_ITEMS],
                "files": {"eu": len(d["eu"]), "rdw": len(d["rdw"])}}

    async def lookup(self, make: Any, model: Any, year: Any) -> dict:
        mk, md, yr = self._car(make, model, year)

        def work() -> tuple[list[dict], list[str]]:
            jobs: dict[str, Callable[[], list[dict]]] = {"RDW": lambda: rdw(mk, md, self._get)}
            if yr:
                jobs["NHTSA"] = lambda: nhtsa(mk, md, yr, self._get)
            items, errors = [], []
            with ThreadPoolExecutor(2) as pool:
                for name, fut in [(n, pool.submit(f)) for n, f in jobs.items()]:
                    try:
                        items += fut.result()
                    except (OSError, ValueError, KeyError, TypeError, AttributeError, urllib.error.URLError):
                        errors.append(name)
            return items, errors
        items, errors = await asyncio.to_thread(work)
        if errors and not items and len(errors) == (2 if yr else 1):
            raise BadRequest(_t("De registers zijn nu niet bereikbaar. Wat al op deze computer stond, blijft staan."))
        found = self._store.data["found"]
        key = "|".join((_key(mk), _key(md), str(yr or "")))
        found.pop(key, None)
        found[key] = {"at": self._clock(), "items": items, "errors": errors}
        while len(found) > MAX_CACHE:
            del found[next(iter(found))]
        await asyncio.to_thread(self._store.save)
        return self.view(mk, md, yr)

    async def load_file(self, raw: bytes) -> dict:
        if not raw or len(raw) > MAX_FILE:
            raise BadRequest(_t("Dit bestand is leeg of te groot."))
        d = self._store.data
        if raw.lstrip()[:1] == b"<" or raw[:5] == b"\xef\xbb\xbf<?":
            got = await asyncio.to_thread(parse_gate, raw)
            if not got:
                raise BadRequest(_t("In dit weekrapport staan geen auto's."))
            d["eu"] = dict(list({**d["eu"], **{i["id"]: i for i in got}}.items())[-MAX_EU:])
            n = len(got)
        else:
            rows = [r for r in await asyncio.to_thread(_rows, raw) if r.get("referentiecode_rdw")]
            types = [[r["merk"][:60], r["type"][:120], r["referentiecode_rdw"][:20]] for r in rows if r.get("merk") and r.get("type")]
            # only what rdw_item shows; the JSON of the register spells it "materi_le", the same as our equal-made name of the CSV column
            actions = {r["referentiecode_rdw"][:20]: {k: r[k][:2000] for k in ("referentiecode_rdw", "publicatiedatum_rdw", "omschrijving_defect", "materi_le_gevolgen",
                       "beschrijving_van_het_herstel", "referentiecode_producent") if r.get(k)} for r in rows if r.get("omschrijving_defect")}
            if not types and not actions:
                raise BadRequest(_t("Dit bestand is geen tabel die we kennen."))
            d["rdw_types"] = types[:40000] or d["rdw_types"]
            d["rdw"] = {**d["rdw"], **actions}
            n = len(types) or len(actions)
        await asyncio.to_thread(self._store.save)
        return {"loaded": n, "files": {"eu": len(d["eu"]), "rdw": len(d["rdw"])}}
