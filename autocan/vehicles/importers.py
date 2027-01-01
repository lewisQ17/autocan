"""Importers for the user's own PID files: Torque CSV, Car Scanner CSV/.csp, OBDb JSON, AutoCAN pack.

Formats (docs/research/datasources.md section 4):
- Torque CSV: `"Name","ShortName","ModeAndPID","Equation","Min Value","Max Value","Units","Header"`, e.g.
  `"Transmission Temperature(Method 3)","Trans","0105","A-40",0,200,"C","TCM"`.
- Car Scanner CSV (as in danardi78/Alfaromeo-Giulia-Stelvio-PIDs, `;`-separated, UTF-8 BOM): `Long description; Short description;
  Header; Command ID; Formula; Measure unit; Max; Min`. Car Scanner `.csp` is JSON with the keys CMD, HDR, FR, NM, SNM, MIN, MAX, UN; the
  exact nesting of a `.csp` is not documented, so every object that carries CMD plus FR is picked up wherever it sits.
- OBDb JSON: a signalset (`{"commands": [...]}`), see obdb.py.
- WiCAN vehicle profile (docs/research/datasources.md section 5): `{"car_model", "init", "pids": [{"pid": "22D4101", "pid_init":
  "ATSH6B4;ATFCSH6B4;ATCRA694;", "parameters": {"SOC": "[B4:B5]/512"}}]}`. One `pid` with several `parameters` becomes several values
  that share ONE request. Only the user's own file is read; no WiCAN profile is bundled. `filters` (passive frames of the WiCAN PRO)
  are not read. The numbering of B-bytes is not confirmed to match AutoCAN's, which the result says.
- AutoCAN custom values export (`{"format": "autocan-custom-pids", "pids": [...]}`), see custom_export.py.
- AutoCAN pack: `{id, name, match, pids, ...}`, see packs.py.
Torque functions that are not portable (LOOKUP, `{A:7}`), virtual PIDs (`[220011]`), header names (`TCM`) and writes are refused
per row with a Dutch reason; the other rows still import. Nothing is sent to the car by importing.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..session.errors import BadRequest
from .commands import commands_from_signalset, parse_command_id, slug
from .atinit import MAX_LEN as MAX_INIT, parse_at_init
from .custom_pids import MAX_ENTRIES, entry_to_command

MAX_BYTES = 5 * 1024 * 1024


@dataclass
class ImportResult:
    format: str
    entries: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    pack: dict | None = None
    notes: list[str] = field(default_factory=list)          # plain Dutch remarks about the whole file

    def to_json(self) -> dict:
        return {"format": self.format, "entries": len(self.entries), "skipped": self.skipped, "notes": self.notes,
                "pack": self.pack["id"] if self.pack else None}


_HEADERS = {
    "name": ("name", "long description", "longdescription", "nm"),
    "short": ("shortname", "short description", "shortdescription", "snm"),
    "command": ("modeandpid", "command id", "commandid", "cmd"),
    "expression": ("equation", "formula", "fr"),
    "min": ("min value", "min", "minvalue"),
    "max": ("max value", "max", "maxvalue"),
    "unit": ("units", "measure unit", "unit", "un"),
    "header": ("header", "hdr", "obd header"),
}
_UNIT_FIX = {"C": "°C", "c": "°C", "F": "°F", "kmh": "km/u", "km/h": "km/u", "rpm": "tpm"}


def _decode(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise BadRequest("Dit bestand is groter dan 5 MB; kies een kleiner bestand.")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise BadRequest("Dit bestand is geen leesbare tekst.")


def _pick(row: dict[str, str], key: str) -> str:
    for h in _HEADERS[key]:
        if h in row and row[h] is not None:
            return str(row[h]).strip()
    return ""


def _row_to_entry(row: dict[str, str], source: str) -> dict:
    name = _pick(row, "name") or _pick(row, "short")
    unit = _pick(row, "unit")
    cmd = _pick(row, "command")
    header = _pick(row, "header")
    service, _pid = parse_command_id(cmd)                   # raises AddressError (Dutch)
    if not header and service == 0x01:
        header = "7DF"                                       # Torque: no header = the standard functional request
    entry = {"name": name, "header": header, "command": cmd, "expression": _pick(row, "expression"),
             "unit": _UNIT_FIX.get(unit, unit), "source": source, "confidence": "unverified"}
    for k in ("min", "max"):
        v = _pick(row, k).replace(",", ".")
        if v != "":
            entry[k] = v
    return entry


def _from_csv(text: str, fmt_hint: str, source: str) -> ImportResult:
    head = text.splitlines()[0] if text.strip() else ""
    delim = ";" if head.count(";") > head.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = list(reader)
    if not rows:
        raise BadRequest("Het bestand is leeg.")
    header = [h.strip().lower() for h in rows[0]]
    known = {h for hs in _HEADERS.values() for h in hs}
    if sum(1 for h in header if h in known) < 3:
        raise BadRequest("De kolomnamen zijn niet herkend. Verwacht: Torque (Name, ShortName, ModeAndPID, Equation, ...) of Car Scanner "
                         "(Long description; Short description; Header; Command ID; Formula; ...).")
    kind = "torque-csv" if "modeandpid" in header else "carscanner-csv"
    res = ImportResult(kind)
    for n, raw in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in raw):
            continue
        row = {header[i]: raw[i] for i in range(min(len(header), len(raw)))}
        label = _pick(row, "name") or f"regel {n}"
        try:
            entry = _row_to_entry(row, f"{kind}:{source}")
            entry_to_command(entry)
            res.entries.append(entry)
        except Exception as e:  # noqa: BLE001 - BadRequest / AddressError / ExprError: every row reports its own reason in Dutch
            res.skipped.append({"name": label, "line": n, "reason": str(e) or "Onbekende fout in deze regel."})
        if len(res.entries) > MAX_ENTRIES:
            raise BadRequest(f"Dit bestand heeft meer dan {MAX_ENTRIES} PID's.")
    return res


def _walk_csp(node: Any, out: list[dict]) -> None:
    if isinstance(node, dict):
        if "CMD" in node and ("FR" in node or "NM" in node):
            out.append(node)
        for v in node.values():
            _walk_csp(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_csp(v, out)


def _from_csp(data: Any, source: str) -> ImportResult:
    items: list[dict] = []
    _walk_csp(data, items)
    if not items:
        raise BadRequest("In dit Car Scanner-bestand zijn geen PID's gevonden (verwacht: velden CMD, HDR, FR en NM).")
    res = ImportResult("carscanner-csp")
    for n, it in enumerate(items, start=1):
        row = {k.lower(): ("" if v is None else str(v)) for k, v in it.items()}
        label = row.get("nm") or row.get("snm") or f"PID {n}"
        try:
            entry = _row_to_entry({"nm": row.get("nm", ""), "snm": row.get("snm", ""), "cmd": row.get("cmd", ""),
                                   "fr": row.get("fr", ""), "min": row.get("min", ""), "max": row.get("max", ""),
                                   "un": row.get("un", ""), "hdr": row.get("hdr", "")}, f"carscanner-csp:{source}")
            entry_to_command(entry)
            res.entries.append(entry)
        except Exception as e:  # noqa: BLE001
            res.skipped.append({"name": label, "line": n, "reason": str(e) or "Onbekende fout in dit PID."})
    return res


def _from_obdb(data: dict, source: str) -> ImportResult:
    res = ImportResult("obdb-json")
    for raw in data.get("commands", []):
        if not isinstance(raw, dict):
            continue
        cmds = commands_from_signalset({"commands": [raw]}, year=None, source=f"obdb-json:{source}", layer="import")
        if not cmds:
            res.skipped.append({"name": str(raw.get("cmd")), "reason": "Commando zonder bruikbare signalen."})
            continue
        c = cmds[0]
        for s in c.signals:
            if c.unsupported:
                res.skipped.append({"name": s.name, "reason": c.unsupported})
                continue
            res.entries.append({"id": s.id, "name": s.name, "source": f"obdb-json:{source}", "confidence": "unverified",
                                "obdb": {"hdr": raw.get("hdr"), "rax": raw.get("rax"), "pri": raw.get("pri"), "tst": raw.get("tst"), "eax": raw.get("eax"),
                                         "cmd": raw.get("cmd"), "freq": raw.get("freq", 1), "fmt": s.fmt, "path": s.path}})
    if not res.entries and not res.skipped:
        raise BadRequest("Geen bruikbare OBDb-signalen gevonden in dit bestand.")
    return res


WICAN_INDEX_NOTE = ("WiCAN telt de bytes in zijn formules vanaf B0. Of dat dezelfde byte is als bij AutoCAN (B0 is bij ons de eerste byte van het "
                    "antwoord, 62 bij een vraag met 22) staat niet vast: de uitleg van WiCAN zegt het niet. Vergelijk een waarde met een "
                    "meting waarvan je het antwoord kent voor je erop vertrouwt.")
_WICAN_PID = re.compile(r"^[0-9A-Fa-f]+$")


def _wican_command(raw: str) -> tuple[str, str | None]:
    """`22D4101` -> ("22D410", "1"), `015B2` -> ("015B", "2"). A mode 01 request is 2 bytes and a 22 request 3 bytes, so an odd number of
    hex digits means the last one is not part of the request. What that digit means is not documented; it is dropped and reported."""
    t = re.sub(r"\s", "", str(raw or ""))
    if not t or not _WICAN_PID.match(t):
        raise BadRequest(f"Het pid '{raw}' is geen hexadecimale code (bijvoorbeeld 22D4101).")
    if len(t) % 2:
        return t[:-1], t[-1]
    return t, None


def _from_wican(obj: dict, source: str) -> ImportResult:
    res = ImportResult("wican-profiel")
    model = str(obj.get("car_model") or "").strip()[:80]
    label = f"wican-profiel:{model} ({source})" if model else f"wican-profiel:{source}"
    try:
        top = parse_at_init(obj.get("init"))
    except Exception as e:  # noqa: BLE001 - AddressError: Dutch
        raise BadRequest("De 'init' van dit WiCAN-profiel is niet te lezen: " + str(e)) from e
    unused: list[str] = list(top.unused)
    dropped_digits = False
    if isinstance(obj.get("filters"), list) and obj["filters"]:
        res.skipped.append({"name": f"{len(obj['filters'])} filter(s)", "reason": "Filters zijn passieve CAN-berichten (alleen WiCAN PRO); "
                            "AutoCAN leest hier alleen waarden die het aan de auto vraagt. Gebruik 'Automatisch ontcijferen' voor berichten."})
    for n, item in enumerate(obj.get("pids") or [], start=1):
        if not isinstance(item, dict):
            res.skipped.append({"name": f"pid {n}", "line": n, "reason": "Dit item is geen object."})
            continue
        params = item.get("parameters")
        pid_name = str(item.get("pid") or f"pid {n}")
        if not isinstance(params, dict) or not params:
            res.skipped.append({"name": pid_name, "line": n, "reason": "Dit pid heeft geen parameters (formules)."})
            continue
        try:
            cmd_hex, digit = _wican_command(item.get("pid"))
            dropped_digits = dropped_digits or digit is not None
            parse_command_id(cmd_hex)                                  # read services only; Dutch reason otherwise
            own = parse_at_init(item.get("pid_init"))
        except Exception as e:  # noqa: BLE001 - BadRequest / AddressError
            for pname in params:
                res.skipped.append({"name": str(pname), "line": n, "reason": str(e)})
            continue
        unused.extend(own.unused)
        # a pid_init that names its own module wins over the file's init; its reply id belongs to that module
        header, rax = (own.header, own.rax) if own.header else (top.header, top.rax)
        init_text = str(item.get("pid_init") or obj.get("init") or "").strip()
        for pname, expr in params.items():
            unit = ""
            if isinstance(expr, dict):                                   # a richer profile style: {"expression": ..., "unit": ...}
                unit = str(expr.get("unit") or "")[:16]
                expr = expr.get("expression") if expr.get("expression") is not None else expr.get("expr")
            entry = {"name": str(pname).strip(), "header": header or "", "rax": rax or "", "command": cmd_hex,
                     "expression": str(expr if expr is not None else ""), "unit": unit, "source": label[:200],
                     "confidence": "unverified", "note": ("Uit een WiCAN-profiel van jezelf; byte-nummering niet bevestigd." + (
                         f" Deelt één vraag met {len(params) - 1} andere waarde(n)." if len(params) > 1 else ""))}
            if init_text and len(init_text) <= MAX_INIT:
                entry["init"] = init_text
            entry = {k: v for k, v in entry.items() if v != ""}
            try:
                entry_to_command(entry)
                res.entries.append(entry)
            except Exception as e:  # noqa: BLE001 - every value reports its own reason in Dutch
                res.skipped.append({"name": str(pname), "line": n, "reason": str(e) or "Onbekende fout in deze formule."})
    if not res.entries and not res.skipped:
        raise BadRequest("Dit WiCAN-profiel bevat geen waarden (de lijst 'pids' is leeg).")
    if res.entries:
        res.notes.append(WICAN_INDEX_NOTE)
    if unused:
        shown = ", ".join(dict.fromkeys(unused))[:160]
        res.notes.append(f"Deze instellingen uit het profiel zijn niet gebruikt: {shown}. AutoCAN stelt protocol, time-outs en flow control zelf in; "
                         "alleen het adres (ATSH) en het antwoord-adres (ATCRA) tellen mee.")
    if dropped_digits:
        res.notes.append("Het laatste cijfer van een pid (zoals de 1 in 22D4101) is niet gebruikt: WiCAN legt dat niet uit en AutoCAN "
                         "leest het hele antwoord zelf.")
    return res


def _from_autocan_export(obj: dict, source: str) -> ImportResult:
    res = ImportResult("autocan-eigen-waarden")
    for n, raw in enumerate(obj.get("pids") or [], start=1):
        label = str(raw.get("name")) if isinstance(raw, dict) and raw.get("name") else f"waarde {n}"
        try:
            entry = {k: v for k, v in raw.items() if k not in ("id", "added")}
            entry.setdefault("source", f"autocan-export:{source}")
            entry_to_command(entry)
            res.entries.append(entry)
        except Exception as e:  # noqa: BLE001
            res.skipped.append({"name": label, "line": n, "reason": str(e) or "Onbekende fout in deze waarde."})
    if not res.entries and not res.skipped:
        raise BadRequest("Dit AutoCAN-bestand bevat geen waarden.")
    return res


def parse_import(filename: str, data: bytes) -> ImportResult:
    """Detect the format and parse. Raises BadRequest (Dutch) when the file is not understood."""
    text = _decode(data)
    stripped = text.lstrip()
    source = re.sub(r"[^\w.\- ]", "_", filename or "bestand")[:80]
    if stripped[:1] in "{[":
        try:
            obj = json.loads(text)
        except ValueError as e:
            raise BadRequest("Dit bestand lijkt JSON maar is ongeldig.") from e
        if isinstance(obj, dict) and isinstance(obj.get("match"), dict) and isinstance(obj.get("pids"), list):
            return ImportResult("autocan-pack", pack=obj)
        if isinstance(obj, dict) and isinstance(obj.get("commands"), list):
            return _from_obdb(obj, source)
        if isinstance(obj, dict) and obj.get("format") == "autocan-custom-pids" and isinstance(obj.get("pids"), list):
            return _from_autocan_export(obj, source)
        if isinstance(obj, dict) and isinstance(obj.get("pids"), list) and any(isinstance(p, dict) and "pid" in p and "parameters" in p
                                                                               for p in obj["pids"]):
            return _from_wican(obj, source)
        if isinstance(obj, dict) and isinstance(obj.get("pids"), list):
            raise BadRequest("Dit JSON-bestand heeft een lijst 'pids' maar AutoCAN herkent de vorm niet. Verwacht: een WiCAN-profiel "
                             "(pid, parameters), een AutoCAN-export of een autopakket (met 'match').")
        try:
            return _from_csp(obj, source)
        except BadRequest as e:
            raise BadRequest("Dit JSON-bestand is geen bekend formaat. Verwacht: WiCAN-profiel, Car Scanner-profiel (.csp), OBDb-signalen, "
                             "AutoCAN-export of autopakket.") from e
    return _from_csv(text, "", source)
