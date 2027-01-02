"""Schrijven met een extern toestel (docs/research/tune-extwrite.md): the honest version of "write my own ECU" for a computer that
AutoCAN cannot program itself (Magneti Marelli MM10JA and friends). AutoCAN prepares and checks the file, the human writes it with a
commercial tool (Autotuner, KESS3, ...), AutoCAN then checks read-only that the car still answers and what changed.

What this module does
* Package: for an edited image and the stock image of the same ECU it refuses unless the existing export policy passes (stock present,
  forbidden tables, limits, LSPI; all in `TuneManager.export`, reused, nothing duplicated), then keeps the modified file byte for byte
  (same size and layout as the stored read) plus a manifest (JSON and plain text). Human only; an agent can only file the existing
  request kind "export" (tune/requests.py).
* Checklist the human ticks (power, same ECU serial, backup, tool and mode). Saved with the job.
* Before/after check: read-only identification, SAE J1979 mode 09 (CALID, CVN, ECU name), stored/pending/permanent DTCs and the MIL
  status, compared as gelijk / veranderd / niet uitgelezen. Same read-only guard as the first test (`ReadOnlyAdapter`).
* Round trip recorded in the workshop history when a vehicle is linked.

What it never does: no security-access, no key calculation, no checksum or signature handling, no decrypting of tool files, no
clearing of DTCs, no adaptation resets. Whatever is not verified from a source stays "onbekend".
"""
from __future__ import annotations

from ...safejson import loads as safe_loads
from ...i18n import t as _t
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

from ...core.model import AdapterError, Blocked, Busy, NotConnected
from ...protocols.obd import Obd
from ...protocols.uds import Uds, UdsNegative
from ...session import paths
from ...session.durable import write_text_durable
from ...session.errors import BadRequest, NotFound
from .. import families as fam
from ..ident import decode_did
from ..manager import HUMAN_ONLY_NL, NOT_TESTED_NL, TuneBlocked, family_of_key
from .firsttest import READ_SIDS, FirstTest, find_ecu, redact

log = logging.getLogger("autocan.tune.pro.extwrite")

SCHEMA = "autocan-extwrite/1"
JOB_RE = re.compile(r"^xw_[0-9a-f]{12}$")
VEHICLE_RE = re.compile(r"^wv_[0-9a-f]{12}$")
FILES = ("bin", "manifest.json", "manifest.txt")
MODES = {"obd": "Via OBD", "bench": "Op de tafel (bench)", "boot": "Boot-modus", "anders": "Anders"}
POWER = {"lader": "Acculader aan", "accu": "Spanning van de accu van 12,6 V of hoger"}
MIN_BATTERY_V = 12.6
MAX_JOBS = 30
IDENT_DIDS = (0xF187, 0xF188, 0xF189, 0xF18A, 0xF18B, 0xF190, 0xF191, 0xF192, 0xF193, 0xF194, 0xF195, 0xF197, 0xF19E)
DTC_MODES = ("03", "07", "0A")
DTC_NAMES = {"03": "Opgeslagen foutcodes", "07": "Voorlopige foutcodes", "0A": "Permanente foutcodes"}
MODE09_NAMES = {"04": "Kalibratie-id (CALID)", "06": "Kalibratie-controlegetal (CVN)", "0A": "Naam van de computer"}
MAX_DIFF_RANGES = 200
# Rows an agent sees without values (VIN and serial-like identification): only the label and gelijk/veranderd/niet_uitgelezen.
AGENT_HIDDEN_ROWS = frozenset({"did:F18C", "did:F190", "mode09:02"})

NOTES_NL = [
    "AutoCAN schrijft deze motorcomputer niet zelf. Jij schrijft het bestand met een extern toestel (bv. Autotuner of KESS3); "
    "AutoCAN controleert vooraf het bestand en kijkt achteraf alleen-lezen of de auto nog netjes antwoordt.",
    "AutoCAN bevat geen beveiligingssleutels van een fabrikant, omzeilt geen beveiliging, raakt geen checksum of handtekening aan en "
    "opent geen versleutelde bestanden van tuning-tools.",
    NOT_TESTED_NL,
]
UNKNOWN_NL = [
    "In welk bestandsformaat je extern toestel het bestand terug wil (heel beeld of alleen het kalibratiegebied, eigen verpakking): "
    "onbekend voor de MM10JA. Lees dat in de handleiding van je toestel.",
    "Of je toestel zelf de checksums herstelt bij het schrijven: onbekend voor de MM10JA (de leverancierspagina's zeggen er niets over).",
    "Wat de 'adaptatie' is die Autotuner voor het OBD-schrijven van de MM10JA noemt: niet beschreven; AutoCAN raadt het niet.",
    "Of schrijven via OBD met jouw toestel op deze computer lukt: de leverancier claimt het, AutoCAN heeft het niet getest.",
]
AFTER_ADVICE_NL = [
    "Zet het contact aan en laat de motor een paar minuten stationair draaien.",
    "Rijd daarna een rustige rit: de motorcomputer leert dan brandstofcorrecties, stationair en gasklep opnieuw. Verwacht dat de "
    "gereedheidstesten (monitors) even 'niet voltooid' zijn.",
    "Vraagt je extern toestel zelf om een adaptatie-reset, volg dan zijn handleiding. AutoCAN stuurt hier geen reset.",
    "Maak daarna een eerste log (Tunen > Logs) en kijk of de waarden normaal zijn voordat je hard rijdt.",
]
READ_ONLY_NL = ("Alles in deze controle is alleen-lezen: AutoCAN stuurt hier uitsluitend leesopdrachten (OBD 01, 02, 03, 07, 09, 0A en "
                "UDS 0x22) en wist geen foutcodes.")


class ExtWriteError(BadRequest):
    pass


def _now_iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t))


# ---------------------------------------------------------------------------------------------------------------------------------
# pure helpers
def byte_ranges(a: bytes, b: bytes) -> dict:
    """Changed bytes between two equal-sized byte strings: count + merged ranges (offset, length), capped."""
    count, ranges, i, n = 0, [], 0, min(len(a), len(b))
    while i < n:
        if a[i] != b[i]:
            j = i
            while j < n and a[j] != b[j]:
                j += 1
            count += j - i
            if len(ranges) < MAX_DIFF_RANGES:
                ranges.append({"offset": i, "length": j - i})
            i = j
        else:
            i += 1
    return {"count": count, "ranges": ranges, "ranges_truncated": count > 0 and len(ranges) >= MAX_DIFF_RANGES}


def _hex_groups(raw: bytes) -> str:
    return ", ".join(raw[i:i + 4].hex().upper() for i in range(0, len(raw), 4))


def _calid(raw: bytes) -> str:
    parts = [raw[i:i + 16] for i in range(0, len(raw), 16)] or [raw]
    out = [decode_did(p) for p in parts if p.strip(b"\x00")]
    return ", ".join(out)


def _pick(by_rx: dict, rx: Any) -> Any:
    """The answer of the engine computer: by its own response id, else the only responder; never another computer's."""
    if not isinstance(by_rx, dict) or not by_rx:
        return None
    if rx in by_rx:
        return by_rx[rx]
    if len(by_rx) == 1:
        return next(iter(by_rx.values()))
    return None


def _state(b: Any, a: Any) -> str:
    if b is None or a is None:
        return "niet_uitgelezen"
    return "gelijk" if b == a else "veranderd"


def compare(before: dict | None, after: dict | None) -> dict:
    """Compare two snapshots without guessing: gelijk / veranderd / niet_uitgelezen (a value missing on either side)."""
    before, after = before or {}, after or {}
    rows: list[dict] = []

    def add(key: str, label: str, b: Any, a: Any, note_same: str = "", note_changed: str = "") -> dict:
        st = _state(b, a)
        row = {"key": key, "label": label, "before": b, "after": a, "state": st,
               "note_nl": {"gelijk": note_same, "veranderd": note_changed,
                           "niet_uitgelezen": "Niet uitgelezen vóór of na het schrijven: niet te vergelijken (onbekend)."}[st]}
        rows.append(row)
        return row

    keys = set((before.get("dids") or {}).keys()) | set((after.get("dids") or {}).keys())
    for d in sorted(keys or {f"{x:04X}" for x in IDENT_DIDS}):
        add(f"did:{d}", f"Identificatie {d}", (before.get("dids") or {}).get(d), (after.get("dids") or {}).get(d),
            "Ongewijzigd.", "Veranderd. Dat kan door het schrijven komen (bv. een nieuw softwarenummer); AutoCAN duidt het niet.")
    for k, label in MODE09_NAMES.items():
        same, chg = "", ""
        if k == "06":
            same = ("Ongewijzigd. Dat bewijst niet dat er niets veranderd is: het controlegetal (CVN) dekt alleen het emissie-relevante "
                    "deel van de kalibratie.")
            chg = ("Veranderd: de kalibratie die voor emissies telt is anders dan ervoor. Geen oordeel over de rest van het bestand "
                   "(het controlegetal dekt alleen het emissie-relevante deel).")
        elif k == "04":
            same = "Ongewijzigd: dezelfde kalibratie-id."
            chg = "Veranderd: een andere kalibratie-id, wat past bij een geschreven bestand."
        add(f"mode09:{k}", label, (before.get("mode09") or {}).get(k), (after.get("mode09") or {}).get(k), same, chg)
    for m in DTC_MODES:
        b, a = (before.get("dtcs") or {}).get(m), (after.get("dtcs") or {}).get(m)
        row = add(f"dtc:{m}", DTC_NAMES[m], b, a, "Geen verschil in foutcodes.", "Er is een verschil in foutcodes; zie hieronder.")
        if isinstance(b, list) and isinstance(a, list):
            row["new"] = [c for c in a if c not in b]
            row["gone"] = [c for c in b if c not in a]
        else:
            row["new"], row["gone"] = [], []
        row["note_nl"] += " AutoCAN wist geen foutcodes; dat beslis jij."
    mb, ma = before.get("monitors") or {}, after.get("monitors") or {}
    add("monitors:mil", "Storingslampje", mb.get("mil"), ma.get("mil"), "Zelfde stand van het lampje.", "Het lampje staat anders.")
    add("monitors:raw", "Gereedheidstesten (monitors)", mb.get("raw"), ma.get("raw"), "",
        "Anders dan ervoor. Na een flash of een losgekoppelde accu zijn de testen vaak 'niet voltooid': dat is te verwachten.")
    counts = {s: sum(1 for r in rows if r["state"] == s) for s in ("gelijk", "veranderd", "niet_uitgelezen")}
    if not before:
        summary = "Er is geen meting van vóór het schrijven: er valt niets te vergelijken. Doe eerst de controle 'Vóór het schrijven'."
    else:
        summary = (f"{counts['gelijk']} gelijk, {counts['veranderd']} veranderd, {counts['niet_uitgelezen']} niet uitgelezen. "
                   "Verandering is geen fout en gelijk is geen bewijs: het toestel zelf blijft de enige bron voor 'het schrijven is gelukt'.")
    return {"rows": rows, "counts": counts, "summary_nl": summary}


# ---------------------------------------------------------------------------------------------------------------------------------
class ExtWrite:
    def __init__(self, session: Any = None, mgr: Any = None, home: Path | None = None, *,
                 clock: Callable[[], float] = time.time, workshop: Callable[[], Any] | None = None):
        self.session = session
        self.mgr = mgr
        self.home = Path(home) if home is not None else Path(getattr(mgr, "home", None) or paths.home())
        self._clock = clock
        self._workshop = workshop or (lambda: None)
        self._ft = FirstTest(session, mgr, home=self.home)
        self._busy = False
        self.jobs: dict[str, dict] = {}
        self._load_all()

    # ---- storage
    @property
    def dir(self) -> Path:
        return self.home / "tune" / "extwrite"

    def _load_all(self) -> None:
        if not self.dir.is_dir():
            return
        for p in sorted(self.dir.glob("xw_*/job.json")):
            try:
                job = safe_loads(p.read_text(encoding="utf-8"))
                if isinstance(job, dict) and JOB_RE.match(str(job.get("id"))):
                    self.jobs[job["id"]] = job
            except (OSError, ValueError):
                log.warning("extwrite: onleesbaar bestand %s overgeslagen", p)
        self._evict()

    def _save(self, job: dict) -> None:
        d = self.dir / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        write_text_durable(d / "job.json", json.dumps(job, indent=1, ensure_ascii=False, default=str))

    def _job(self, jid: Any) -> dict:
        j = self.jobs.get(jid) if isinstance(jid, str) and JOB_RE.match(jid) else None
        if j is None:
            raise NotFound(_t("Deze schrijfopdracht bestaat niet (meer)."))
        return j

    @staticmethod
    def _human(human: Any, what: str) -> None:
        if human is not True:
            raise Blocked(f"{what}: {HUMAN_ONLY_NL}")

    # ---- views
    def status(self, *, human: bool = False) -> dict:
        claims = []
        f = fam.get_family("mm10ja")
        if f is not None:
            claims = list(f.tools)
        return {"schema": SCHEMA, "notes_nl": NOTES_NL, "unknown_nl": UNKNOWN_NL, "after_advice_nl": AFTER_ADVICE_NL,
                "read_only_nl": READ_ONLY_NL, "logs_link": {"tab": "logs"}, "modes": MODES, "power": POWER,
                "min_battery_v": MIN_BATTERY_V, "vendor_claims_nl": claims,
                "vendor_claims_note_nl": "Dit zijn claims van de leveranciers; AutoCAN heeft ze niet getest.",
                "read_sids_hex": [f"{s:02X}" for s in sorted(READ_SIDS)], "jobs": self.list_jobs(human=human),
                "connected": self._connected()}

    def _connected(self) -> bool:
        try:
            return self.session is not None and self.session.conn.connected_adapter() is not None
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _brief(j: dict, human: bool = False) -> dict:
        keys = ("id", "created", "state", "image", "ecu_key", "family", "label", "vehicle_id", "checklist_done")
        if not human:  # an agent never sees serial / label / vehicle (same rule as get_job)
            keys = ("id", "created", "state", "image", "family", "checklist_done")
        return {k: j.get(k) for k in keys}

    def list_jobs(self, *, human: bool = False) -> list[dict]:
        return sorted((self._brief(j, human) for j in self.jobs.values()), key=lambda x: x.get("created") or 0, reverse=True)

    def _stock_backup_ok(self, j: dict) -> bool:
        sid = (j.get("manifest") or {}).get("stock_sha256")
        try:
            return bool(sid) and bool(self.mgr.store.verify(sid))
        except Exception:  # noqa: BLE001
            return False

    def _checklist_view(self, j: dict) -> dict:
        c = j.get("checklist") or {}
        key_serial = (j.get("ecu_key") or "").split(":")[3] if len((j.get("ecu_key") or "").split(":")) >= 4 else "?"
        typed = str(c.get("serial") or "").strip()
        serial_ok = bool(typed) and key_serial not in ("", "?") and typed.upper() == key_serial.upper()
        live = getattr(self.mgr, "ident", None)
        if serial_ok and live is not None and getattr(live, "serial", None) and str(live.serial).upper() != typed.upper():
            serial_ok = False
        power = c.get("power_ok")
        v = c.get("battery_v")
        power_ok = power == "lader" or (power == "accu" and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= MIN_BATTERY_V)
        backup_store = self._stock_backup_ok(j)
        items = [
            {"id": "power", "label": "Acculader aan, of spanning van de accu van 12,6 V of hoger", "ok": power_ok,
             "detail": "" if power_ok else "Kies 'acculader' of geef een gemeten spanning van de accu van minstens 12,6 V op."},
            {"id": "serial", "label": "Serienummer van de motorcomputer overgetypt", "ok": serial_ok,
             "detail": "" if serial_ok else ("Het serienummer van dit beeld is onbekend: koppel het beeld eerst aan een computer (Overzicht)."
                                             if key_serial in ("", "?") else "Typ het serienummer van de computer waar je op schrijft precies over.")},
            {"id": "backup_stored", "label": "Originele uitlezing staat in AutoCAN en klopt", "ok": backup_store,
             "detail": "" if backup_store else "Het stock-beeld ontbreekt of is niet te verifiëren."},
            {"id": "backup_kept", "label": "Je hebt ook zelf een kopie van de originele uitlezing buiten AutoCAN", "ok": c.get("backup_kept") is True,
             "detail": ""},
            {"id": "tool", "label": "Toestel en stand genoteerd", "ok": bool(str(c.get("tool") or "").strip()) and c.get("mode") in MODES,
             "detail": ""},
        ]
        return {"items": items, "stock_backup_ok": backup_store, "key_serial_known": key_serial not in ("", "?")}

    def _view(self, j: dict, human: bool = True) -> dict:
        out = {k: v for k, v in j.items() if k not in ("before", "after")}
        out["before_taken"] = bool(j.get("before"))
        out["after_taken"] = bool(j.get("after"))
        out["checklist_view"] = self._checklist_view(j)
        out["checklist_done"] = all(i["ok"] for i in out["checklist_view"]["items"])
        out["comparison"] = compare(j.get("before"), j.get("after")) if j.get("after") else None
        if human:
            out["before"], out["after"] = j.get("before"), j.get("after")
            return out
        # an agent sees progress and the redacted comparison only: no manifest, serial, VIN or file details
        brief = {k: out.get(k) for k in ("id", "state", "image", "family", "created", "before_taken", "after_taken", "checklist_done",
                                         "comparison", "history")}
        if brief.get("comparison"):
            rows = []
            for r in brief["comparison"].get("rows") or []:
                if r.get("key") in AGENT_HIDDEN_ROWS:
                    r = {**r, "before": None, "after": None, "verborgen": True}
                rows.append(r)
            brief["comparison"] = {**brief["comparison"], "rows": rows}
        return redact(brief)

    def get_job(self, jid: str, *, human: bool = True) -> dict:
        return self._view(self._job(jid), human)

    # ---- 1. package
    def create_job(self, body: Any, *, human: Any, author: str = "mens") -> dict:
        self._human(human, "Het pakket voor een extern toestel maken")
        body = body if isinstance(body, dict) else {}
        mgr = self.mgr
        image_id, def_id = body.get("image"), body.get("def") if isinstance(body.get("def"), str) and body.get("def") else None
        vid = body.get("vehicle_id")
        if vid not in (None, "") and (not isinstance(vid, str) or not VEHICLE_RE.match(vid)):
            raise ExtWriteError(_t("Ongeldige voertuig-id."))
        img = mgr._image(image_id)
        stock = mgr._stock(img)
        if stock is None:
            raise ExtWriteError(_t("Er is geen stock-beeld voor deze computer: AutoCAN maakt alleen een pakket voor een beeld dat het tegen het originele beeld kon controleren. Markeer eerst de originele uitlezing als stock (Overzicht)."))
        if stock.id == img.id:
            raise ExtWriteError(_t("Dit is het originele beeld zelf: er valt niets te schrijven. Kies een bewerkt beeld."))
        if stock.size != img.size:
            raise ExtWriteError(_t("Dit beeld heeft een andere grootte dan de originele uitlezing. Een extern toestel verwacht dezelfde grootte; AutoCAN maakt hier geen pakket van."))
        problem, issues = mgr._policy_problem(img, def_id)
        if problem:
            raise TuneBlocked(problem, issues)
        _name, blob = mgr.export(img.id, def_id, human=True)      # the one human-gated export + policy path (audit log included)
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            exp = json.loads(z.read("manifest.json").decode("utf-8"))
        data = img.data
        family = family_of_key(img.ecu_key)
        finfo = fam.get_family(family) if family else None
        now = self._clock()
        jid = "xw_" + secrets.token_hex(6)
        ecu_parts = (img.ecu_key or "").split(":")
        manifest = {
            "schema": SCHEMA, "created": _now_iso(now),
            "ecu": {"key": img.ecu_key, "family": family, "family_name": finfo.name if finfo else None,
                    "hardware": None if len(ecu_parts) < 2 or ecu_parts[1] == "?" else ecu_parts[1],
                    "software": None if len(ecu_parts) < 3 or ecu_parts[2] == "?" else ecu_parts[2],
                    "serial": None if len(ecu_parts) < 4 or ecu_parts[3] == "?" else ecu_parts[3]},
            "stock_sha256": stock.id, "new_sha256": img.id, "size": img.size,
            "file": {"name": f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', img.label or '')[:40].strip('_') or 'beeld'}_{img.id[:12]}.bin",
                     "container": "ruw binair beeld, precies de grootte en indeling van de opgeslagen uitlezing"},
            "changed_tables": self._tables(exp.get("diff") or []),
            "changed_bytes": byte_ranges(stock.data, data),
            "limits_checked": {"limits": exp.get("limits"), "issues": exp.get("issues") or [], "profile": exp.get("profile")},
            "policy_notes_nl": list(exp.get("honesty_nl") or []) + list(exp.get("legal_nl") or []),
            "checksum": exp.get("checksum"),
            "external_tool_nl": ("Je extern toestel moet bij het schrijven zelf de checksums corrigeren en het bestand in zijn eigen "
                                 "verpakking zetten. AutoCAN raakt geen checksum of handtekening van de motorcomputer aan en opent "
                                 "geen versleutelde toestelbestanden."),
            "unknown_nl": list(UNKNOWN_NL),
            "test_status": "niet getest op een echte auto",
        }
        job = {"id": jid, "created": now, "state": "voorbereid", "by": str(author)[:80], "image": img.id, "def": def_id,
               "label": img.label, "ecu_key": img.ecu_key, "family": family, "vehicle_id": vid or None,
               "manifest": manifest, "files": {k: True for k in FILES}, "checklist": {}, "before": None, "after": None, "history": None}
        d = self.dir / jid
        d.mkdir(parents=True, exist_ok=True)
        self._write_bytes(d / "file.bin", data)
        write_text_durable(d / "manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False, default=str))
        write_text_durable(d / "manifest.txt", self._manifest_text(manifest))
        self._save(job)
        self.jobs[jid] = job
        self._evict()
        log.warning("extwrite: pakket %s voor beeld %s gemaakt door de mens", jid, img.id[:12])
        return self._view(job)

    def _evict(self) -> None:
        """Keep at most MAX_JOBS; only finished jobs go, and their directory (with the ECU image) goes too."""
        while len(self.jobs) > MAX_JOBS:
            done = [k for k, v in self.jobs.items() if v.get("state") == "afgerond"]
            if not done:
                return
            old = min(done, key=lambda k: self.jobs[k].get("created") or 0)
            self.jobs.pop(old)
            shutil.rmtree(self.dir / old, ignore_errors=True)

    @staticmethod
    def _write_bytes(path: Path, data: bytes) -> None:
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    @staticmethod
    def _tables(diff: list) -> list[dict]:
        out = []
        for it in diff:
            if it.get("kind") == "tabel":
                cells = it.get("cells") or []
                out.append({"table": it.get("table"), "kind": "tabel", "cells": len(cells),
                            "sample": [{k: c.get(k) for k in ("row", "col", "a", "b")} for c in cells[:10]]})
            elif it.get("kind") == "as":
                pts = it.get("points") or []
                out.append({"table": it.get("table"), "kind": "as", "axis": it.get("axis"), "cells": len(pts),
                            "sample": [{k: p.get(k) for k in ("index", "a", "b")} for p in pts[:10]]})
        return out

    @staticmethod
    def _manifest_text(m: dict) -> str:
        e = m["ecu"]
        lines = [
            "AutoCAN: pakket voor schrijven met een extern toestel", "",
            f"Gemaakt: {m['created']}",
            f"Computer: {e.get('family_name') or e.get('family') or 'onbekend'} (hardware {e.get('hardware') or 'onbekend'}, "
            f"software {e.get('software') or 'onbekend'}, serienummer {e.get('serial') or 'onbekend'})",
            f"Origineel (stock) sha256: {m['stock_sha256']}", f"Nieuw bestand sha256: {m['new_sha256']}",
            f"Grootte: {m['size']} bytes ({m['file']['container']})", "", "Gewijzigde tabellen:"]
        for t in m["changed_tables"]:
            lines.append(f"- {t['table']}: {t['cells']} {'waarde(n)' if t['kind'] == 'tabel' else 'aspunt(en)'}")
        if not m["changed_tables"]:
            lines.append("- geen tabelwijzigingen gevonden")
        cb = m["changed_bytes"]
        lines += [f"Gewijzigde bytes: {cb['count']} in {len(cb['ranges'])} gebied(en).", "",
                  "Gecontroleerd tegen de grenzen en verboden tabellen van AutoCAN: ja (anders was dit pakket er niet).", "",
                  m["external_tool_nl"], "", "Onbekend (niet uit een bron gecontroleerd):"]
        lines += [f"- {u}" for u in m["unknown_nl"]]
        lines += ["", f"Status: {m['test_status']}."]
        return "\n".join(lines) + "\n"

    def package_file(self, jid: str, which: str, *, human: Any) -> bytes:
        self._human(human, "Het pakket ophalen")
        self._job(jid)
        if which not in FILES:
            raise NotFound(_t("Dit bestand bestaat niet."))
        name = "file.bin" if which == "bin" else which
        try:
            return (self.dir / jid / name).read_bytes()
        except OSError:
            raise NotFound(_t("Dit bestand is niet meer te vinden.")) from None

    def request_package(self, body: Any, *, author: str) -> dict:
        """What an agent may do: file the existing human-approved request kind 'export'. Nothing is made until the human approves."""
        body = body if isinstance(body, dict) else {}
        req = {"kind": "export", "params": {"image": body.get("image"), "def": body.get("def")},
               "reason": body.get("reason") or ""}
        out = self.mgr.requests.create(req, human=False, author=author)
        return {"request": out["request"], "text": out["text"] + " Daarna maak jij zelf het pakket in Tunen > Schrijven."}

    # ---- 2. checklist
    def set_checklist(self, jid: str, body: Any, *, human: Any) -> dict:
        self._human(human, "De controlelijst invullen")
        j = self._job(jid)
        b = body if isinstance(body, dict) else {}
        power = b.get("power_ok")
        v = b.get("battery_v")
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not 6.0 <= float(v) <= 20.0):
            raise ExtWriteError(_t("De spanning van de accu is een getal in volt (bv. 12,7)."))
        c = {"power_ok": power if power in POWER else None, "battery_v": float(v) if v is not None else None,
             "serial": str(b.get("serial") or "")[:64].strip(), "backup_kept": b.get("backup_kept") is True,
             "tool": str(b.get("tool") or "")[:80].strip(), "mode": b.get("mode") if b.get("mode") in MODES else None,
             "notes": str(b.get("notes") or "")[:500], "at": self._clock()}
        j["checklist"] = c
        view = self._view(j)
        if view["checklist_done"] and j["state"] == "voorbereid":
            j["state"] = "klaar_om_te_schrijven"
        elif not view["checklist_done"] and j["state"] == "klaar_om_te_schrijven":
            j["state"] = "voorbereid"
        self._save(j)
        return self._view(j)

    # ---- 3. before / after check (read-only)
    def _estop(self) -> None:
        g = getattr(self.session, "guard", None)
        if g is not None and getattr(g, "estop", False):
            raise Blocked(_t("De noodstop staat aan: pas na vrijgeven kan er weer gelezen worden."))

    async def take_snapshot(self, jid: str, phase: str, *, author: str = "mens") -> dict:
        j = self._job(jid)
        if phase not in ("before", "after"):
            raise NotFound(_t("Kies 'before' (vóór) of 'after' (na) het schrijven."))
        if j["state"] == "afgerond":
            raise ExtWriteError(_t("Deze opdracht is afgerond; er kan geen controle meer bij."))
        if phase == "before" and j.get("after"):
            raise ExtWriteError(_t("De meting vóór het schrijven kan niet opnieuw nadat er al een meting erna is."))
        if author != "mens" and j.get(phase):
            raise ExtWriteError(_t("Deze meting bestaat al; alleen de mens kan hem opnieuw nemen."))
        if author != "mens" and phase == "after" and (not j.get("before") or j["state"] != "klaar_om_te_schrijven"):
            raise ExtWriteError(_t("Een agent meet 'na het schrijven' pas als er een meting vóór is en de mens de controlelijst afgerond heeft. Anders zou een meting vóór het schrijven als 'na' kunnen tellen."))
        if self.session is None or not self._connected():
            raise ExtWriteError(_t("Verbind eerst met je adapter (Verbinden-scherm): zonder verbinding kan AutoCAN niets uitlezen."))
        self._estop()
        refuse = getattr(self.mgr, "_refuse_while_writing", None)
        if callable(refuse):
            refuse()
        if self._busy:
            raise Busy(_t("Er loopt al een uitlezing."))
        self._busy = True
        try:
            snap = await self._read(author)
        finally:
            self._busy = False
        j["before" if phase == "before" else "after"] = snap
        if phase == "after" and j["state"] in ("klaar_om_te_schrijven", "voorbereid"):
            j["state"] = "gecontroleerd"
        self._save(j)
        return self._view(j, human=author == "mens")

    async def _read(self, author: str) -> dict:
        run: dict = {"sent": {}, "refused": 0, "vin": None, "vehicle": {}}
        v = await self._ft._ensure_scan(run)
        ro = self._ft._ro(run)
        ecm = find_ecu(v.get("ecus") or [], "ecm")
        tx = ecm.get("tx_id") if ecm else None
        rx = ecm.get("rx_id") if ecm else None
        notes: list[str] = []
        dids: dict[str, str | None] = {f"{d:04X}": None for d in IDENT_DIDS}
        if ecm and isinstance(tx, int) and not isinstance(tx, bool) and tx != 0x7DF and not 0x18DB0000 <= tx <= 0x18DBFFFF:
            uds = Uds(ro, tx, rx, bool(ecm.get("extended")), int(ecm.get("bus") or 0))
            for d in IDENT_DIDS:
                try:
                    dids[f"{d:04X}"] = decode_did(await uds.read_did(d, timeout=0.6))
                except (NotConnected, Blocked):
                    raise
                except (UdsNegative, AdapterError):
                    pass
        else:
            notes.append("De motorcomputer is niet gevonden in de scan: identificatie niet uitgelezen.")
        obd = Obd(ro)
        mode09: dict[str, str | None] = {}
        for k, fmt in (("04", _calid), ("06", _hex_groups), ("0A", lambda r: decode_did(r))):
            try:
                raw = _pick(await obd.vehicle_info(int(k, 16)), rx)
                mode09[k] = fmt(raw) if raw else None
            except (NotConnected, Blocked):
                raise
            except AdapterError:
                mode09[k] = None
        dtcs: dict[str, list[str] | None] = {}
        for m in DTC_MODES:
            try:
                got = _pick(await obd.read_dtcs(int(m, 16)), rx)
                dtcs[m] = list(got) if got is not None else None
            except (NotConnected, Blocked):
                raise
            except AdapterError:
                dtcs[m] = None
        monitors: dict[str, Any] = {"mil": None, "raw": None}
        try:
            raw = _pick(await obd.read_pid(0x01), rx)
            if raw and len(raw) >= 4:
                monitors = {"mil": bool(raw[0] & 0x80), "raw": bytes(raw[:4]).hex().upper()}
        except (NotConnected, Blocked):
            raise
        except AdapterError:
            pass
        sim = False
        try:
            ad = self.session.conn.connected_adapter()
            sim = bool(ad is not None and ad.info is not None and ad.info.kind == "simulator")
        except Exception:  # noqa: BLE001
            pass
        if sim:
            notes.append("Dit is de SIMULATOR: de uitkomst zegt niets over een echte auto.")
        return {"at": self._clock(), "by": author, "simulator": sim, "dids": dids, "mode09": mode09, "dtcs": dtcs,
                "monitors": monitors, "sent_services_hex": dict(run["sent"]), "notes_nl": notes}

    # ---- 4. finish + workshop history
    def finish(self, jid: str, *, human: Any) -> dict:
        self._human(human, "De schrijfopdracht afronden")
        j = self._job(jid)
        if j["state"] == "afgerond":
            return self._view(j)  # idempotent: no second history entry
        view = self._view(j)
        if not view["checklist_done"]:
            raise ExtWriteError(_t("Vul eerst de hele controlelijst in; pas daarna kun je de opdracht afronden."))
        c = j["checklist"]
        cmp_ = view["comparison"]
        outcome = (f"controle na schrijven: {cmp_['counts']['gelijk']} gelijk, {cmp_['counts']['veranderd']} veranderd, "
                   f"{cmp_['counts']['niet_uitgelezen']} niet uitgelezen" if cmp_ else "geen controle na het schrijven gedaan")
        note = f"Extern geschreven met {c['tool']} ({MODES[c['mode']]}); {outcome}. Niet door AutoCAN geschreven."[:500]
        hist: dict = {"recorded": False, "reason_nl": "Er is geen voertuig aan deze opdracht gekoppeld."}
        if j.get("vehicle_id"):
            ws = self._workshop()
            if ws is None:
                hist["reason_nl"] = "De werkplaats is niet beschikbaar; niets vastgelegd."
            else:
                try:
                    entry = ws.vehicle_add_file(j["vehicle_id"], {"kind": "image", "ref": j["image"], "label": "aangepast", "note": note},
                                                author="mens")
                    hist = {"recorded": True, "n": entry["n"], "vehicle_id": j["vehicle_id"]}
                except Exception as e:  # noqa: BLE001 - never lose the round trip over a history problem; say it honestly
                    hist["reason_nl"] = f"Vastleggen in de werkplaats lukte niet: {e}"
        j["history"] = hist
        j["state"] = "afgerond"
        j["finished"] = self._clock()
        self._save(j)
        return self._view(j)
