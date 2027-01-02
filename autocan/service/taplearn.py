"""Leren van de eigen auto via de meekijkkabel (passief).

AutoCAN LUISTERT alleen: dit bestand verstuurt nooit een frame. Het ontleedt ISO-TP in beide richtingen tot transacties
(verzoek + antwoord), maakt er een opname van en kan een stuk daarvan omzetten in een concept-recept (schema 2, bron eigen).
Seed en sleutel van SecurityAccess (0x27) worden bij het ontleden vervangen door 'xx' en nooit bewaard.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import hashlib
import json
import logging
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any

from ..protocols.isotp import Reassembler
from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.service.taplearn")

MAX_TRACES = 20
MAX_TX = 50_000
MAX_MARKS = 200
MAX_PENDING = 64
PENDING_TTL = 10.0
ID_RE = re.compile(r"^[a-f0-9]{12}$")

SERVICE_NL = {
    0x01: "Live-gegevens (OBD)", 0x10: "Sessie wisselen", 0x11: "Module herstarten", 0x14: "Foutcodes wissen",
    0x19: "Foutcodes lezen", 0x22: "Gegevens lezen", 0x23: "Geheugen lezen", 0x27: "Beveiligingstoegang",
    0x28: "Communicatie schakelen", 0x2E: "Gegevens schrijven", 0x2F: "Uitgang aansturen", 0x31: "Routine",
    0x34: "Download starten", 0x35: "Upload starten", 0x36: "Gegevensblok", 0x37: "Overdracht afronden",
    0x38: "Bestandsoverdracht", 0x3D: "Geheugen schrijven", 0x3E: "Verbinding aanhouden", 0x85: "Foutregistratie schakelen",
    0x2C: "Dynamische DID", 0x24: "Schaal lezen", 0x87: "Verbindingsregeling",
}
KIND = {0x10: "session", 0x3E: "session", 0x27: "security", 0x2F: "io", 0x31: "routine", 0x2E: "write", 0x14: "clear",
        0x11: "reset", 0x22: "read", 0x19: "read", 0x01: "read"}
# Vaste terugval als forbidden.py ontbreekt; de echte lijst staat in autocan/service/forbidden.py.
_NEVER_FALLBACK = frozenset({0x23, 0x28, 0x34, 0x35, 0x36, 0x37, 0x38, 0x3D, 0x85, 0x2C, 0x24, 0x87})
RESP_SIDS = {s + 0x40 for s in SERVICE_NL}
CONTROL = {0: "return_control", 1: "reset_to_default", 2: "freeze", 3: "short_term_adjust"}
OP = {1: "start", 2: "stop", 3: "result"}
CATEGORY = {"ecm": "motor", "tcm": "bak", "abs": "remmen", "eps": "stuur", "epb": "remmen", "sas": "stuur", "orc": "module",
            "radar": "adas", "camera": "adas", "bcm": "comfort", "hvac": "comfort", "ipc": "comfort", "tpms": "banden",
            "rfhub": "banden"}


def is_diag_id(arb_id: int, extended: bool) -> bool:
    if extended:
        return (arb_id >> 16) in (0x18DA, 0x18DB)
    return 0x600 <= arb_id <= 0x7FF


def _hexs(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def redact(payload: bytes) -> str:
    """Hex-tekst van een bericht; seed en sleutel (0x27 / 0x67) worden 'xx' (het niveau blijft zichtbaar)."""
    if payload[:1] in (b"\x27", b"\x67"):
        head = payload[:2]
        return " ".join([_hexs(head)] + ["xx"] * max(0, len(payload) - 2)).strip()
    return _hexs(payload)


def _safe_id(tid: Any) -> str:
    if not isinstance(tid, str) or not ID_RE.match(tid):
        raise NotFound(_t("Deze opname bestaat niet."))
    return tid


class _Tx:
    __slots__ = ("seq", "t", "tx_id", "rx_id", "ext", "bus", "req", "resp", "sid")

    def __init__(self, seq, t, tx_id, ext, bus, req):
        self.seq, self.t, self.tx_id, self.ext, self.bus, self.req = seq, t, tx_id, ext, bus, req
        self.rx_id = None
        self.resp: bytes | None = None
        self.sid = req[0]

    def json(self) -> dict:
        sid = self.sid
        kind = KIND.get(sid, "other")
        reason = None
        if sid in _never():
            reason = f"{SERVICE_NL.get(sid, 'Deze dienst')} neemt AutoCAN nooit over in een recept."
        return {"seq": self.seq, "t": round(self.t, 6), "tx_id": self.tx_id, "rx_id": self.rx_id, "ext": self.ext, "bus": self.bus,
                "req_hex": redact(self.req), "resp_hex": redact(self.resp) if self.resp is not None else None,
                "service_nl": SERVICE_NL.get(sid, f"Dienst {sid:02X}"), "kind": kind, "blocked_reason_nl": reason}


def _never() -> frozenset:
    try:
        from . import forbidden
        return frozenset(forbidden.NEVER_SIDS)
    except ImportError:
        return _NEVER_FALLBACK


class TapDecoder:
    """Voedt op CAN-frames, levert transacties. Verstuurt niets (geen verwijzing naar een adapter)."""

    def __init__(self, t0: float = 0.0):
        self._rs: dict[tuple, Reassembler] = {}
        self._pending: list[_Tx] = []
        self.txs: list[_Tx] = []
        self.full = False
        self._seq = 0

    def feed(self, bus: int, arb_id: int, ext: bool, data: bytes, ts: float) -> None:
        key = (bus, ext, arb_id)
        rs = self._rs.get(key)
        if rs is None:
            if len(self._rs) >= 512:
                return
            rs = self._rs[key] = Reassembler()
        res = rs.feed(bytes(data))           # res.send (flow control) wordt bewust genegeerd: wij zenden nooit
        if res.payload:
            self._message(bus, arb_id, ext, res.payload, ts)

    def _message(self, bus: int, arb_id: int, ext: bool, p: bytes, ts: float) -> None:
        sid = p[0]
        if sid == 0x7F and len(p) >= 3:
            self._response(bus, arb_id, ext, p[1], p, ts, pending_nrc=(p[2] == 0x78))
        elif sid in RESP_SIDS:
            self._response(bus, arb_id, ext, sid - 0x40, p, ts)
        elif sid in SERVICE_NL or sid in _never():
            self._request(bus, arb_id, ext, p, ts)

    def _request(self, bus, arb_id, ext, p, ts) -> None:
        if len(self.txs) >= MAX_TX:
            self.full = True
            return
        self._seq += 1
        tx = _Tx(self._seq, ts, arb_id, ext, bus, p)
        self.txs.append(tx)
        self._pending = [x for x in self._pending if ts - x.t < PENDING_TTL][-(MAX_PENDING - 1):] + [tx]

    @staticmethod
    def _swap(a: int) -> int:
        return (a & 0xFFFF0000) | ((a & 0xFF) << 8) | ((a >> 8) & 0xFF)

    def _response(self, bus, arb_id, ext, sid, p, ts, pending_nrc=False) -> None:
        cands = [x for x in self._pending if x.bus == bus and x.ext == ext and x.sid == sid and x.resp is None]
        if ext:
            cands = [x for x in cands if self._swap(x.tx_id) == arb_id]
        else:
            near = [x for x in cands if arb_id in (x.tx_id + 8,)]
            cands = near or cands
        if not cands or pending_nrc:
            return
        tx = cands[0]
        tx.resp, tx.rx_id = p, arb_id
        self._pending.remove(tx)


class TapLearner:
    def __init__(self, session: Any, home: Path | str | None = None, owner: Any = None):
        self.s = session
        if home is None:
            from ..session.paths import home as _home
            home = _home()
        self.home = Path(home)
        self.dir = self.home / "service" / "traces"
        self.owner = owner
        self._active: dict | None = None
        self._drafts: dict[str, dict] = {}
        self._observer = self._on_frame

    # ---- recording ----------------------------------------------------------------------------------------
    def _on_frame(self, f: Any) -> None:
        a = self._active
        if a is None or f.error or not f.rx or (a["bus"] is not None and f.bus != a["bus"]):
            return
        if not is_diag_id(f.arb_id, bool(f.extended)):
            return
        try:
            a["dec"].feed(int(f.bus), int(f.arb_id), bool(f.extended), bytes(f.data), float(f.ts))
        except Exception:  # noqa: BLE001 - een raar frame mag de opname niet breken
            log.exception("meekijken: frame overgeslagen")

    async def start(self, bus: Any, tool_nl: str, label_nl: str) -> dict:
        if self._active is not None:
            raise BadRequest(_t("Er loopt al een opname. Stop die eerst."))
        if bus is not None and (isinstance(bus, bool) or not isinstance(bus, int) or not 0 <= bus <= 15):
            raise BadRequest(_t("Kies een geldige bus."))
        tool = (tool_nl or "").strip()[:60]
        label = (label_nl or "").strip()[:100]
        if not tool or not label:
            raise BadRequest(_t("Zeg met welk programma je meekijkt en geef de opname een naam."))
        if getattr(self.s.agg, "observers", None) is None:
            raise BadRequest(_t("Meekijken is nu niet beschikbaar."))
        if not self.s.monitor_running:
            await self.s.monitor_start({"bus": bus} if bus is not None else {})       # alleen luisteren
        self._active = {"id": uuid.uuid4().hex[:12], "started": time.time(), "bus": bus, "tool_nl": tool, "label_nl": label,
                        "marks": [], "dec": TapDecoder()}
        self.s.agg.observers.append(self._observer)
        return self.status()

    def mark(self, label_nl: str) -> dict:
        a = self._active
        if a is None:
            raise BadRequest(_t("Er loopt geen opname."))
        if len(a["marks"]) >= MAX_MARKS:
            raise BadRequest(_t("Te veel markeringen in deze opname."))
        label = (label_nl or "").strip()[:100]
        if not label:
            raise BadRequest(_t("Geef de markering een naam."))
        a["marks"].append({"t": time.time(), "label_nl": label})
        return self.status()

    def status(self) -> dict:
        a = self._active
        if a is None:
            return {"active": False, "trace_id": None, "transactions": 0, "marks": 0, "started": None,
                    "note_nl": "AutoCAN luistert alleen mee en verstuurt niets."}
        return {"active": True, "trace_id": a["id"], "bus": a["bus"], "tool_nl": a["tool_nl"], "label_nl": a["label_nl"],
                "started": a["started"], "transactions": len(a["dec"].txs), "marks": len(a["marks"]), "full": a["dec"].full,
                "note_nl": "AutoCAN luistert alleen mee en verstuurt niets."}

    def _detach(self) -> None:
        try:
            self.s.agg.observers.remove(self._observer)
        except ValueError:
            pass

    async def stop(self) -> dict:
        a = self._active
        if a is None:
            raise BadRequest(_t("Er loopt geen opname."))
        self._active = None
        self._detach()
        ended = time.time()
        txs = [t.json() for t in a["dec"].txs]
        trace = {"id": a["id"], "started": a["started"], "ended": ended, "bus": a["bus"], "tool_nl": a["tool_nl"],
                 "label_nl": a["label_nl"], "marks": a["marks"], "transactions": txs, "truncated": a["dec"].full}
        self._save_trace(trace)
        return {"trace_id": a["id"], "transactions": len(txs)}

    # ---- storage ------------------------------------------------------------------------------------------
    def _save_trace(self, trace: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        text = json.dumps(trace, ensure_ascii=False, separators=(",", ":"))
        write_text_durable(self.dir / f"{trace['id']}.json", text)
        files = sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for old in files[:-MAX_TRACES]:
            old.unlink(missing_ok=True)

    def traces(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if self.dir.is_dir() else []:
            try:
                t = safe_loads(p.read_text("utf-8"))
                out.append({k: t[k] for k in ("id", "started", "ended", "bus", "tool_nl", "label_nl")} |
                           {"transactions": len(t.get("transactions", [])), "marks": len(t.get("marks", []))})
            except (OSError, ValueError, KeyError):
                continue
        return out

    def trace(self, tid: str) -> dict:
        p = self.dir / f"{_safe_id(tid)}.json"
        try:
            return safe_loads(p.read_text("utf-8"))
        except (OSError, ValueError) as e:
            raise NotFound(_t("Deze opname bestaat niet.")) from e

    # ---- concept-recept -----------------------------------------------------------------------------------
    def _ecu_for(self, tx_id: int, ext: bool) -> dict | None:
        for e in ((getattr(self.s, "vehicle", None) or {}).get("ecus") or []):
            if e.get("tx_id") == tx_id and bool(e.get("extended")) == bool(ext):
                return e
        return None

    @staticmethod
    def _bytes(hexs: str | None) -> bytes | None:
        if not hexs or "xx" in hexs.lower():
            return None
        return bytes.fromhex(hexs.replace(" ", ""))

    def draft(self, trace_id: str, from_seq: Any, to_seq: Any, name_nl: str, kind: str) -> dict:
        trace = self.trace(trace_id)
        if kind not in ("service", "actuator"):
            raise BadRequest(_t("Kies service of actuator."))
        name = (name_nl or "").strip()[:80]
        if len(name) < 3:
            raise BadRequest(_t("Geef het recept een naam."))
        if not all(isinstance(x, int) and not isinstance(x, bool) for x in (from_seq, to_seq)) or from_seq > to_seq:
            raise BadRequest(_t("Kies een begin en een einde uit de opname."))
        txs = [t for t in trace["transactions"] if from_seq <= t["seq"] <= to_seq]
        if not txs:
            raise BadRequest(_t("In dit stuk zitten geen transacties."))
        problems: list[str] = []
        steps: list[dict] = []
        verify: list[dict] = []
        seen_level: set[int] = set()
        acted = False
        needs_key = False
        level = None
        targets: set[tuple] = set()
        rpm = None
        never = _never()

        def add(step: dict) -> None:
            step["id"] = f"s{len(steps) + 1}"
            steps.append(step)

        add({"type": "ask", "text_nl": "Controleer: de auto staat stil en de voorwaarden hierboven kloppen."})
        for idx, t in enumerate(txs):
            nxt = txs[idx + 1]["t"] if idx + 1 < len(txs) else t["t"] + 3
            req = self._bytes(t["req_hex"]) if "xx" not in t["req_hex"] else bytes.fromhex(t["req_hex"].split(" xx")[0].replace(" ", ""))
            if not req:
                continue
            sid = req[0]
            resp = None
            if t["resp_hex"]:
                resp = bytes.fromhex(t["resp_hex"].split(" xx")[0].replace(" ", "")) if "xx" in t["resp_hex"] else self._bytes(t["resp_hex"])
            if sid == 0x01 and len(req) >= 2 and req[1] == 0x0C and resp and len(resp) >= 4 and resp[0] == 0x41:
                rpm = ((resp[2] << 8) | resp[3]) / 4
                continue
            if sid in never:
                problems.append(f"Transactie {t['seq']}: {t['service_nl']} neemt AutoCAN nooit over in een recept.")
                continue
            if sid == 0x3E or sid == 0x01:
                continue
            if sid in (0x10, 0x27, 0x2F, 0x31, 0x2E, 0x11):
                targets.add((t["tx_id"], t["ext"]))
            if sid == 0x10 and len(req) >= 2:
                sess = req[1] & 0x7F
                if sess not in (1, 3):
                    problems.append(f"Transactie {t['seq']}: alleen de standaardsessie (01) en de uitgebreide sessie (03) zijn toegestaan.")
                else:
                    add({"type": "session", "session": sess})
            elif sid == 0x27 and len(req) >= 2:
                if req[1] % 2 == 1 and req[1] not in seen_level:
                    if seen_level:
                        problems.append(f"Transactie {t['seq']}: meer dan één beveiligingsniveau in één recept is niet toegestaan.")
                        continue
                    seen_level.add(req[1])
                    level = req[1]
                    needs_key = True
                    add({"type": "security", "level": req[1], "needs_key_file": True})
            elif sid == 0x2F and len(req) >= 4:
                acted = True
                ctl = CONTROL.get(req[3])
                if ctl is None:
                    problems.append(f"Transactie {t['seq']}: onbekende bedieningsoptie {req[3]:02X}.")
                    continue
                hold = None if ctl == "return_control" else int(min(10, max(1, round(nxt - t["t"]))))
                add({"type": "io", "did": f"0x{req[1]:02X}{req[2]:02X}", "control": ctl,
                     "state": "" if ctl == "return_control" else (req[4:].hex().upper() or "00"), "hold_s": hold})
            elif sid == 0x31 and len(req) >= 4:
                acted = True
                op = OP.get(req[1], "start")
                add({"type": "routine", "op": op, "rid": f"0x{req[2]:02X}{req[3]:02X}", "data": req[4:].hex().upper(),
                     "expect": (resp[4:].hex().upper() if resp and resp[0] == 0x71 else "") if op == "result" else None, "timeout_s": 5})
            elif sid == 0x2E and len(req) >= 3:
                acted = True
                add({"type": "write", "did": f"0x{req[1]:02X}{req[2]:02X}", "data": req[3:].hex().upper(), "backup": True})
            elif sid == 0x11 and len(req) >= 2:
                add({"type": "reset", "reset": req[1]})
            elif sid == 0x22 and acted and len(req) >= 3 and resp and resp[0] == 0x62 and len(verify) < 8:
                verify.append({"type": "read_did", "did": f"0x{req[1]:02X}{req[2]:02X}", "expect": resp[3:].hex().upper(),
                               "text_nl": f"Waarde {req[1]:02X}{req[2]:02X} is zoals tijdens de opname."})
            elif sid == 0x14:
                problems.append(f"Transactie {t['seq']}: foutcodes wissen hoort niet in een recept; doe dat bij Foutcodes.")
        if not acted:
            problems.append("In dit stuk zit geen handeling (uitgang, routine of schrijven). Kies een ander stuk.")
        if len(targets) > 1:
            problems.append("Dit stuk gaat naar meer dan één module. Kies een stuk voor één module.")
        if not verify:
            verify.append({"type": "dtc_absent", "codes": [], "text_nl": "Er staan geen nieuwe foutcodes in de module."})
        tx_id, ext = next(iter(targets)) if targets else (None, False)
        ecu = self._ecu_for(tx_id, ext) if tx_id is not None else None
        role = None
        if ecu is not None:
            try:
                from . import roles
                role = roles.role_of(ecu)
            except ImportError:
                problems.append("De rollenlijst is niet beschikbaar: AutoCAN kan de module niet beoordelen.")
        elif tx_id is not None:
            problems.append("Deze module staat niet in de laatste scan. Doe eerst een scan.")
        try:
            from . import roles
            critical = roles.is_critical_role(role)
        except ImportError:
            critical = True
        duration = max(1.0, (txs[-1]["t"] - txs[0]["t"]))
        cap = 60 if kind == "actuator" else 300
        max_s = int(min(cap, max(10, math.ceil(duration) + 15)))
        engine = "uit"
        if rpm is not None:
            engine = "draait" if rpm >= 400 else "uit"
        rid = "eigen_" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:30] + "_" + hashlib.sha256(
            f"{trace_id}:{from_seq}:{to_seq}:{name}".encode()).hexdigest()[:8]
        rid = re.sub(r"_+", "_", rid)
        vin = None
        try:
            v = ((getattr(self.s, "vehicle", None) or {}).get("vin") or "")
            vin = hashlib.sha256(v.strip().upper().encode()).hexdigest()[:32] if len(v.strip()) >= 11 else None
        except Exception:  # noqa: BLE001
            vin = None
        recipe = {
            "schema": 2, "id": rid, "kind": kind, "category": CATEGORY.get(role or "", "module"), "name_nl": name,
            "what_nl": f"Eigen recept, opgenomen met {trace['tool_nl']} op de eigen auto.",
            "explain_nl": "Dit recept is opgenomen op je eigen auto, terwijl AutoCAN meeluisterde. AutoCAN speelt precies die stappen "
                          "af, met jouw goedkeuring, en controleert daarna het resultaat.",
            "makes": [], "models": [], "platform": "eigen_auto", "sim_only": False,
            "module": {"role": role, "names": [ecu.get("name")] if ecu and ecu.get("name") else [role or "onbekend"], "tx_id": tx_id,
                       "rx_id": ecu.get("rx_id") if ecu else None, "extended": bool(ext), "bus": int(trace["bus"] or 0) if isinstance(trace.get("bus"), int) else 0},
            "critical": critical, "confidence": "eigen", "sources": [f"eigen:trace:{trace_id}"],
            "security": {"level": level, "needs_key_file": needs_key},
            "session": next((s["session"] for s in steps if s["type"] == "session"), 3),
            "preconditions": {"speed_zero": True, "engine": engine, "battery_min_v": 12.0, "wired": True, "estop_off": True,
                              "extra_nl": []},
            "max_seconds": max_s, "params": [], "steps": steps, "verify": verify, "on_stop": [], "target_board_nl": [],
            "learn_hint_nl": None, "status": "klaar", "risk": "hoog" if critical else "middel",
            "warnings_nl": ["Opgenomen op de eigen auto, nog niet uitgeprobeerd door AutoCAN."],
            "learned": {"trace_id": trace_id, "trace_sha256": hashlib.sha256(json.dumps(txs, sort_keys=True).encode()).hexdigest(),
                        "tool_nl": trace["tool_nl"], "recorded_at": trace["started"], "vin_hash": vin},
            "tested_by_owner": False,
        }
        if role is None and tx_id is not None:
            problems.append("AutoCAN herkent de rol van deze module niet; een recept voor een onbekende module wordt geweigerd.")
        try:
            from . import forbidden
            problems += [p for p in forbidden.recipe_problems(recipe, learned=True) if p not in problems]
            if forbidden.needs_critical_confirm({**recipe, "source": "eigen"}):
                # v7 (docs/V7.md §3): allowed for the human only, with a second confirmation and a higher battery floor
                recipe["preconditions"]["battery_min_v"] = 12.2
                recipe["warnings_nl"].append("Dit recept schrijft naar of vraagt toegang tot een rijkritische module. Alleen jij "
                                             "start het, in de app, met een tweede bevestiging; eerst komt er een back-up.")
        except ImportError:
            problems.append("De lijst met verboden handelingen is niet beschikbaar: dit concept kan niet bevestigd worden.")
        if not problems:
            try:
                from . import catalog
                catalog.validate_recipe(recipe, source="eigen")
            except ImportError:
                problems.append("De receptencontrole is niet beschikbaar: dit concept kan niet bevestigd worden.")
            except Exception as e:  # noqa: BLE001 - RecipeV2Error: de Nederlandse reden tonen
                problems.append(str(e))
        did = uuid.uuid4().hex[:12]
        if len(self._drafts) >= 20:
            self._drafts.pop(next(iter(self._drafts)))
        self._drafts[did] = {"recipe": recipe, "problems": problems}
        return {"draft_id": did, "recipe": recipe, "problems_nl": problems}

    def confirm(self, draft_id: str, *, human: bool) -> dict:
        if not human:
            raise BadRequest(_t("Alleen een mens kan een eigen recept bevestigen."))
        d = self._drafts.get(draft_id)
        if d is None:
            raise NotFound(_t("Dit concept bestaat niet (meer). Maak het opnieuw."))
        if d["problems"]:
            raise BadRequest("Dit concept wordt geweigerd: " + " ".join(d["problems"]))
        if self.owner is None:
            raise BadRequest(_t("De opslag voor eigen recepten is niet beschikbaar."))
        out = self.owner.add_confirmed(d["recipe"])
        self._drafts.pop(draft_id, None)
        return out
