"""Configuration back-up of all modules: every identification and configuration value the found modules give out, in one file, and
the difference between two of those files. Service 22 only: nothing is written, no session is opened, nothing is unlocked.

Which values: the standard identification block (F180-F19F, F1A0), 0600 (where many modules keep their coding), and per module
everything an earlier DID scan found or a configuration back-up was made of. AutoCAN does not guess other numbers.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Any

from ..safejson import loads as safe_loads
from ..core.model import AdapterError, NotConnected, Unsupported
from ..i18n import t as _t
from ..kb.uds_info import did_name
from ..protocols.uds import Uds, UdsNegative
from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound
from ..tune.ident import decode_did

log = logging.getLogger("autocan.flashtools.modconfig")

FORMAT = "autocan-config-backup"
ID_RE = re.compile(r"^cfg_\d{8}-\d{6}_[0-9a-f]{6}$")
DID_RE = re.compile(r"^[0-9A-F]{4}$")
HEX_RE = re.compile(r"^(?:[0-9a-f]{2})*$")
_CHANGING = {0xF186}                     # the active session: says nothing about the configuration
STANDARD = tuple(d for d in range(0xF180, 0xF1A1) if d not in _CHANGING) + (0x0600,)
MAX_DIDS = 600                           # per module
MAX_FILE = 8 * 1024 * 1024
MAX_MODULES = 128
SILENT_STOP = 3                          # unanswered questions in a row: the module is asleep or gone


def folder(home: Path) -> Path:
    return Path(home) / "tune" / "configs"


def dids_for(session: Any, ecu: dict) -> list[int]:
    key = str(ecu.get("key"))
    extra: set[int] = set()
    try:
        extra |= {int(d["did"]) for d in session.didscan.results(key)["dids"]}
        extra |= {int(b["did"]) for b in session.coding.backups() if (b.get("ecu") or {}).get("key") == key and b.get("did") is not None}
    except (AttributeError, KeyError, TypeError, ValueError):
        log.info("bekende gegevensnummers van module %s niet beschikbaar", key)
    return [*STANDARD, *sorted(d for d in extra if d not in STANDARD and d not in _CHANGING)][:MAX_DIDS]


async def read_module(uds: Any, dids: list[int], stop: Any) -> tuple[dict, dict, str | None]:
    """({DID: hex}, {DID: refusal code}, why it stopped)."""
    got: dict[str, str] = {}
    refused: dict[str, str] = {}
    silent = 0
    for did in dids:
        why = stop()
        if why:
            return got, refused, why
        try:
            got[f"{did:04X}"] = (await uds.read_did(did, timeout=0.6)).hex()
            silent = 0
        except UdsNegative as e:
            silent = 0
            if e.nrc not in (0x31, 0x12, 0x11):                  # "does not exist" is not worth keeping
                refused[f"{did:04X}"] = f"{e.nrc:02X}"
        except NotConnected:
            raise
        except AdapterError:
            silent += 1
            if silent >= SILENT_STOP:
                return got, refused, _t("Deze module antwoordt niet (meer).")
    return got, refused, None


def start(session: Any, mgr: Any) -> dict:
    """One job over all modules of the last scan; the file appears in list_files() when it is done."""
    session._refuse_while_writing()
    ad = session._diag()
    vehicle = session.vehicle or {}
    modules = [e for e in vehicle.get("ecus") or [] if isinstance(e.get("tx_id"), int)][:MAX_MODULES]
    if not modules:
        raise NotFound(_t("Er zijn nog geen modules gevonden. Doe eerst een scan."))

    def writing() -> str | None:
        return _t("Gestopt: er begon een schrijfactie.") if session._writing_to_car() else None

    async def run(job: Any) -> None:
        out = {"format": FORMAT, "version": 1, "created": time.time(), "vin": vehicle.get("vin"), "modules": []}
        for n, e in enumerate(modules):
            why = await session._didscan_safety()
            if why:
                raise Unsupported(why)
            job.update(n / len(modules), _t("{name} lezen ({n} van {total})", name=e.get("name") or e["key"], n=n + 1, total=len(modules)))
            uds = Uds(ad, e["tx_id"], e.get("rx_id"), bool(e.get("extended")), int(e.get("bus") or 0))
            got, refused, stopped = await read_module(uds, dids_for(session, e), writing)
            if writing():
                raise Unsupported(stopped or "")
            out["modules"].append({"key": e["key"], "name": e.get("name"), "tx_id": e["tx_id"], "bus": int(e.get("bus") or 0),
                                   "extended": bool(e.get("extended")), "dids": got, "refused": refused, "stopped": stopped})
        if not any(m["dids"] for m in out["modules"]):
            raise Unsupported(_t("Geen enkele module gaf gegevens. Staat het contact aan?"))
        out["sha256"] = digest(out)
        cid = f"cfg_{time.strftime('%Y%m%d-%H%M%S')}_{secrets.token_hex(3)}"
        folder(mgr.home).mkdir(parents=True, exist_ok=True)
        write_text_durable(folder(mgr.home) / f"{cid}.json", json.dumps(out, ensure_ascii=False, indent=1))
        job.result = {"id": cid, "modules": len(out["modules"]), "values": sum(len(m["dids"]) for m in out["modules"])}
        job.update(1.0, _t("Klaar"))

    return session.jobs.start("config_backup", run).to_json()


def digest(doc: dict) -> str:
    return hashlib.sha256(json.dumps(doc.get("modules"), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate(doc: Any) -> dict:
    """A file as AutoCAN wrote it, or BadRequest. Also for a file the person picks from disk."""
    wrong = _t("Dit is geen configuratieback-up van AutoCAN, of het bestand is beschadigd.")
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(doc.get("modules"), list) \
            or len(doc["modules"]) > MAX_MODULES or doc.get("sha256") != digest(doc):
        raise BadRequest(wrong)
    for m in doc["modules"]:
        if not isinstance(m, dict) or not isinstance(m.get("tx_id"), int) or not isinstance(m.get("dids"), dict) or len(m["dids"]) > MAX_DIDS \
                or not all(isinstance(k, str) and DID_RE.match(k) and isinstance(v, str) and HEX_RE.match(v) for k, v in m["dids"].items()):
            raise BadRequest(wrong)
    return doc


def path_of(home: Path, cid: Any) -> Path:
    if not isinstance(cid, str) or not ID_RE.match(cid) or not (folder(home) / f"{cid}.json").is_file():
        raise NotFound(_t("Deze configuratieback-up bestaat niet (meer)."))
    return folder(home) / f"{cid}.json"


def load(home: Path, ref: Any) -> dict:
    """`ref`: the id of a kept file, or the content of a file."""
    if isinstance(ref, dict):
        return validate(ref)
    try:
        return validate(safe_loads(path_of(home, ref).read_text(encoding="utf-8")))
    except ValueError:
        raise BadRequest(_t("Dit is geen configuratieback-up van AutoCAN, of het bestand is beschadigd.")) from None


def list_files(home: Path) -> list[dict]:
    out = []
    for p in sorted(folder(home).glob("cfg_*.json"), reverse=True):
        if not ID_RE.match(p.stem):
            continue
        try:
            doc = load(home, p.stem)
        except (BadRequest, NotFound, OSError):
            out.append({"id": p.stem, "ok": False})
            continue
        out.append({"id": p.stem, "ok": True, "created": doc.get("created"), "vin": doc.get("vin"), "modules": len(doc["modules"]),
                    "values": sum(len(m["dids"]) for m in doc["modules"])})
    return out


def _show(hexed: str | None) -> str | None:
    return None if hexed is None else decode_did(bytes.fromhex(hexed))


def compare(a: dict, b: dict) -> dict:
    """What differs between two files. A value that only one file has is shown as such, never as "changed to empty"."""
    def by(doc: dict) -> dict:
        return {(m["tx_id"], m.get("bus") or 0): m for m in doc["modules"]}
    ma, mb = by(a), by(b)
    rows, same = [], 0
    for k in sorted(set(ma) | set(mb)):
        x, y = ma.get(k), mb.get(k)
        name = str((y or x or {}).get("name") or f"{k[0]:X}")[:80]
        if x is None or y is None:
            rows.append({"module": name, "did": None, "name": None, "a": None, "b": None, "kind": "module_only_b" if x is None else "module_only_a"})
            continue
        for did in sorted(set(x["dids"]) | set(y["dids"])):
            va, vb = x["dids"].get(did), y["dids"].get(did)
            if va == vb:
                same += 1
                continue
            rows.append({"module": name, "did": did, "name": did_name(int(did, 16)), "a": _show(va), "b": _show(vb),
                         "a_hex": va, "b_hex": vb, "kind": "only_b" if va is None else "only_a" if vb is None else "changed"})
    return {"rows": rows, "same": same, "other_car": bool(a.get("vin") and b.get("vin") and a["vin"] != b["vin"])}
