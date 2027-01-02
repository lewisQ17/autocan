"""Per-module diagnosis for the topology screens (docs/V6.md §1, shared contracts ModuleService).

Reads only, plus clearing fault codes per module (0x14, physical address, human + stationary + SGW). Every request goes
through `exchange`, which also writes the UDS log."""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import re
import time
from collections import deque
from typing import Any

from ..core.model import AdapterError, Blocked, Busy, DiagRequest, NoData
from ..kb import dtc as kb_dtc
from ..kb import pids as kb_pids
from ..protocols import gmlan
from ..protocols.periodic import PeriodicReader
from ..protocols.uds import UdsNegative
from ..session import scan
from ..session.errors import BadRequest
from . import preconditions as pc
from .roles import is_critical_role, role_of
from .udslog import log_of

log = logging.getLogger("autocan.service.modules")

MAX_DIDS = 32
MAX_SUPPORTED = 500
DISPLAY_RATE = 20             # requests per second for live displays, all modules together
IDENT_DIDS = (0xF187, 0xF18A, 0xF18C, 0xF189, 0xF191, 0xF193, 0xF195, 0xF197)   # never F190 (VIN)
HUMAN_ONLY_NL = "Dit kan alleen een mens vanuit de AutoCAN-app zelf doen (geen agent, script of ander programma)."

EXPLAIN = {
    "ecm": "De motorcomputer: regelt inspuiting, ontsteking en turbo. Rijkritisch: AutoCAN leest hier, en schrijft alleen via een gekeurd recept.",
    "tcm": "De computer van de automatische versnellingsbak. Rijkritisch.",
    "abs": "Rem- en stabiliteitssysteem (ABS/ESC). Rijkritisch: alleen lezen, behalve gekeurde service (bv. ontluchten).",
    "eps": "Elektrische stuurbekrachtiging. Rijkritisch.",
    "epb": "Elektrische parkeerrem. Rijkritisch: servicemodus alleen via een gekeurd recept.",
    "sas": "Stuurhoeksensor: meet hoe ver het stuur gedraaid is. Rijkritisch.",
    "orc": "Airbagcomputer. Rijkritisch: AutoCAN leest hier alleen.",
    "radar": "Radar vooraan voor adaptieve cruise control en noodrem. Rijkritisch.",
    "camera": "Camera achter de voorruit voor rijstrook- en verkeersbordherkenning. Rijkritisch.",
    "bcm": "De carrosseriecomputer: lichten, sloten, ruitenwissers en veel comfortfuncties.",
    "ipc": "Het instrumentenpaneel achter het stuur.",
    "rfhub": "De RF-hub: ontvangt de sleutel en de bandensensoren. AutoCAN raakt hem niet aan, behalve het gekeurde TPMS-recept.",
    "hvac": "Klimaatregeling: airco en verwarming.",
    "radio": "Radio en infotainment.",
    "door": "Een deurmodule: ruit, spiegel en slot van die deur.",
    "seat": "Een stoelmodule: verstelling, geheugen of verwarming.",
    "tpms": "Bandenspanningscontrole.",
    "sgw": "De Security Gateway: houdt schrijven naar de auto tegen zonder bypass. AutoCAN omzeilt hem nooit in software.",
    "immo": "Startonderbreker. AutoCAN raakt deze nooit aan.",
}
UNKNOWN_EXPLAIN = "AutoCAN weet niet wat deze module doet; daarom telt ze als rijkritisch en wordt er alleen gelezen."


def ecu_label(ecu: dict) -> str:
    return str(ecu.get("name") or ecu.get("key") or "module")


async def exchange(session: Any, ecu: dict, payload: bytes, *, source: str, timeout: float = 2.0,
                   expect_answer: bool = True) -> bytes:
    """One physical UDS request to this module. Returns the positive answer; raises UdsNegative / NoData. Logs tx/rx/nrc."""
    ad = session._diag()
    busy = getattr(session, "flash_busy", None)
    if callable(busy) and busy():
        raise Busy(_t("AutoCAN schrijft of leest nu de motorcomputer. Wacht tot dat klaar is."))
    tx, ext, bus = ecu["tx_id"], bool(ecu.get("extended")), int(ecu.get("bus") or 0)
    udslog = log_of(session)
    base = {"tx_id": tx, "ext": ext, "bus": bus, "source": source, "ecu_key": ecu.get("key")}
    if udslog is not None:
        udslog.add({**base, "dir": "tx", "rx_id": ecu.get("rx_id"), "hex": payload.hex()})
    req = DiagRequest(payload=bytes(payload), tx_id=tx, rx_id=ecu.get("rx_id"), extended=ext, bus=bus, timeout=timeout,
                      expect_multiple=False, address_ext=ecu.get("address_ext"))
    try:
        resps = await ad.request(req)
    except AdapterError as e:
        if udslog is not None:
            udslog.add({**base, "dir": "info", "rx_id": ecu.get("rx_id"), "hex": "", "note_nl": f"Geen antwoord: {e}"})
        raise
    if not resps:
        if not expect_answer:
            return b""
        if udslog is not None:
            udslog.add({**base, "dir": "info", "rx_id": ecu.get("rx_id"), "hex": "", "note_nl": "Geen antwoord"})
        raise NoData(_t("Geen antwoord van {v}.", v=ecu_label(ecu)))
    r = resps[0]
    p = bytes(r.payload)
    if r.negative:
        if udslog is not None:
            udslog.add({**base, "dir": "nrc", "rx_id": r.rx_id, "hex": p.hex()})
        raise UdsNegative(p[1], p[2], r.rx_id)
    if udslog is not None:
        udslog.add({**base, "dir": "rx", "rx_id": r.rx_id, "hex": p.hex()})
    if not p or p[0] != (payload[0] + 0x40) & 0xFF:
        raise AdapterError(_t("Onverwacht antwoord van {v}: {v2}", v=ecu_label(ecu), v2=p.hex()))
    return p


def _did_len(did: int) -> int | None:
    """Byte length of a snapshot DID only when a standard defines it: F4xx = OBD mode 01 PID xx (ISO 27145)."""
    if 0xF400 <= did <= 0xF4FF:
        d = kb_pids.get(did & 0xFF)
        if d is not None and d.length_certain and d.bytes > 0:
            return int(d.bytes)
    return None


def _decode_pid_item(did: int, data: bytes) -> dict:
    try:
        vals = kb_pids.decode(did & 0xFF, data)
        v = next((x for x in vals if getattr(x, "ok", False)), None)
        if v is not None:
            return {"did": did, "name_nl": v.label_nl, "value": v.value, "unit": v.unit or None, "raw": data.hex()}
    except Exception:  # noqa: BLE001 - shown raw below
        log.debug("snapshot-DID %04X niet te verklaren", did, exc_info=True)
    return {"did": did, "name_nl": f"DID {did:04X}", "value": None, "unit": None, "raw": data.hex()}


def parse_snapshot(body: bytes) -> list[dict]:
    """59 04 DTC status are stripped; `body` = [record, n, (DID data)*n]*. Lengths are only taken from a standard; the
    first identifier of unknown length ends the parse and everything from there on stays raw hex (never guessed)."""
    out: list[dict] = []
    i = 0
    while i + 2 <= len(body):
        rec, n = body[i], body[i + 1]
        i += 2
        items: list[dict] = []
        for k in range(n):
            if i + 2 > len(body):
                break
            did = (body[i] << 8) | body[i + 1]
            ln = _did_len(did)
            last = k == n - 1
            if ln is None and last and n == 1:
                data = body[i + 2:]
                items.append(_decode_pid_item(did, data) if 0xF400 <= did <= 0xF4FF else
                             {"did": did, "name_nl": _did_name(did), "value": None, "unit": None, "raw": data.hex()})
                i = len(body)
                break
            if ln is None or i + 2 + ln > len(body):
                items.append({"did": None, "name_nl": "Rest van de momentopname (lengte van de gegevens niet bekend)",
                              "value": None, "unit": None, "raw": body[i:].hex()})
                out.append({"record": rec, "items": items})
                return out
            data = body[i + 2:i + 2 + ln]
            items.append(_decode_pid_item(did, data))
            i += 2 + ln
        out.append({"record": rec, "items": items})
    return out


def _did_name(did: int) -> str:
    try:
        from ..kb import uds_info
        return uds_info.did_name(did)
    except Exception:  # noqa: BLE001
        return f"DID {did:04X}"


def _status_bits(status: int | None) -> list[dict]:
    if status is None:
        return []
    return [{"bit": i, "name_nl": txt, "on": on} for i, (txt, on) in enumerate(kb_dtc.status_text(status))]


def _parse_dtc_hex(dtc_hex: Any) -> bytes:
    h = str(dtc_hex or "").strip().lower()
    if len(h) != 6 or any(c not in "0123456789abcdef" for c in h):
        raise BadRequest(_t("De foutcode moet 6 hex-tekens zijn (zoals in de lijst, bv. 450100)."))
    return bytes.fromhex(h)


def _one_per_computer(mods: list[dict]) -> list[dict]:
    """A computer can answer on the 11-bit address of OBD and on its own 29-bit one. Shown once, on its own address; what the other way found goes along."""
    def eleven(m: dict) -> bool:
        return bool(re.fullmatch(r"(0x)?7E[0-7]", str(m["address"]).strip(), re.I))

    out = []
    for m in mods:
        twins = [x for x in mods if m["role"] and x["role"] == m["role"]]
        same = [x for x in twins if not eleven(x) and len(str(x["address"]).replace("0x", "")) == 8 and x.get("bus") == m.get("bus")] if eleven(m) else []
        if len(same) != 1 or sum(eleven(x) for x in twins) != 1:           # two engine computers stay two
            out.append(m)
            continue
        x = same[0]
        x["also"] = m["address"]
        if x["dtc_count"] is None and m["dtc_count"] is not None:
            x["dtc_count"], x["status"] = m["dtc_count"], m["status"]
    return out


class ModuleService:
    def __init__(self, session: Any, clock=time.time):
        self.s = session
        self._clock = clock
        self._dtc_cache: dict[str, dict] = {}
        self._rate: deque[float] = deque()
        self._periodic = PeriodicReader()
        self._did_lengths: dict[tuple[str, int], int] = {}

    # ---- helpers ----
    def _ecu(self, key: str) -> dict:
        return self.s._ecu(key)

    def _make(self) -> str | None:
        return ((getattr(self.s, "vehicle", None) or {}).get("vin_info") or {}).get("manufacturer")

    def _brief(self, e: dict) -> dict:
        role = role_of(e)
        idents = {i.get("did"): i.get("value") for i in e.get("identification") or [] if isinstance(i, dict)}
        cached = self._dtc_cache.get(str(e.get("key")))
        dtcs = cached["dtcs"] if cached else None
        if dtcs is None:
            uds = (e.get("dtcs") or {}).get("uds")
            dtc_count = len(uds) if uds else None
        else:
            dtc_count = len(dtcs)
        if role == "sgw":
            status = "lock"
        elif dtc_count is None:
            status = "unknown"
        elif dtc_count == 0:
            status = "ok"
        else:
            active = any((d.get("status") or 0) & 0x01 for d in (dtcs or []))
            status = "err" if active else "warn"
        try:
            crit = is_critical_role(role) or bool(self.s.guard.is_critical_module(e))
        except Exception:  # noqa: BLE001
            crit = True
        name = ecu_label(e)
        return {"key": e.get("key"), "address": scan.address_label(e), "name": name, "short": (role or "").upper() or name[:8], "role": role,
                "tx_id": e.get("tx_id"), "rx_id": e.get("rx_id"), "extended": bool(e.get("extended")), "bus": int(e.get("bus") or 0),
                "critical": crit, "status": status, "dtc_count": dtc_count,
                "ident": {"part": idents.get(0xF187), "hw": idents.get(0xF191) or idents.get(0xF193),
                          "sw": idents.get(0xF195) or idents.get(0xF189) or idents.get(0xF188), "supplier": idents.get(0xF18A)},
                "explain_nl": EXPLAIN.get(role or "", UNKNOWN_EXPLAIN)}

    def topology(self) -> dict:
        v = getattr(self.s, "vehicle", None) or {}
        buses: list[dict] = []
        try:
            ad = self.s.conn.connected_adapter()
            for b in (ad.info.buses if ad is not None and ad.info else []):
                buses.append({"index": b.index, "name": b.name, "bitrate": b.bitrate})
        except Exception:  # noqa: BLE001
            pass
        eff, _setting = pc.sgw_state(self.s)
        label = {"aanwezig": "Security Gateway aanwezig: schrijven geblokkeerd", "waarschijnlijk": "Waarschijnlijk een Security Gateway",
                 "afwezig": "Geen Security Gateway", "omzeild": "Security Gateway omzeild (bypass)"}.get(str(eff), "Niet gekend")
        present = True if eff in ("aanwezig", "waarschijnlijk", "omzeild") else (False if eff == "afwezig" else None)
        mods = [self._brief(e) for e in v.get("ecus") or [] if isinstance(e, dict) and e.get("tx_id") is not None]
        mods = _one_per_computer(mods)
        return {"scanned_at": v.get("scanned_at"), "buses": buses, "gateway": {"present": present, "state": eff, "label_nl": label},
                "modules": mods}

    def module(self, key: str) -> dict:
        e = self._ecu(key)
        return {**self._brief(e), "identification": [{"did": i.get("did"), "name": i.get("name"), "value": i.get("value")}
                                                     for i in e.get("identification") or [] if i.get("did") != 0xF190]}

    # ---- reads ----
    async def ident(self, key: str) -> dict:
        e = self._ecu(key)
        vals = await self.read_dids(key, list(IDENT_DIDS), source="module")
        out = []
        from ..kb import uds_info
        for did in IDENT_DIDS:
            v = vals.get(did)
            if isinstance(v, (bytes, bytearray)):
                text = uds_info.decode_did(did, bytes(v))
                scan.set_ident(e, did, uds_info.did_name(did), text)
                out.append({"did": did, "name": uds_info.did_name(did), "value": text})
        return {"key": e.get("key"), "ident": out}

    async def dtcs(self, key: str, mask: int = 0xFF) -> dict:
        e = self._ecu(key)
        make = self._make()
        if e.get("protocol") == "gmlan":
            rows = [(kb_dtc.to_obd_bytes(code) + bytes([ftb]), gmlan.uds_status(st))
                    for code, ftb, st in await gmlan.read_dtcs(self.s._diag(), e["tx_id"], int(e.get("bus") or 0))]
        else:
            p = await exchange(self.s, e, bytes([0x19, 0x02, mask & 0xFF]), source="module")
            rows = [(bytes(p[i:i + 3]), p[i + 3]) for i in range(3, len(p) - 3, 4)]
        items = []
        for d3, st in rows:
            code, ftb = kb_dtc.from_uds_bytes(d3)
            try:
                info = kb_dtc.describe(code, ftb=ftb, make=make).to_json()
            except Exception:  # noqa: BLE001
                info = {"title_nl": "", "explain_nl": "", "severity": "let op"}
            own = getattr(self.s, "descriptions", None)          # the person's own ODX or CDD file for this computer (v9/files)
            own = own.dtc(str(e.get("key")), d3.hex(), e.get("tx_id"), e.get("rx_id")) if own is not None else None
            items.append({"code": code, "dtc_hex": d3.hex(), "status": st, "bits": _status_bits(st),
                          "title_nl": (own or {}).get("text") or info.get("title_nl") or "", "explain_nl": info.get("explain_nl") or "",
                          "severity": info.get("severity") or "let op"})
        res = {"key": e.get("key"), "read_at": self._clock(), "mask": mask & 0xFF, "dtcs": items}
        self._dtc_cache[str(e.get("key"))] = res
        try:
            e.setdefault("dtcs", {})["uds"] = [scan.make_dtc(d["code"], "uds", e.get("name") or "", make, status=d["status"])
                                               for d in items]
        except Exception:  # noqa: BLE001 - the vehicle copy is a convenience
            log.debug("foutcodes niet in voertuig gezet", exc_info=True)
        return res

    def dtcs_cached(self, key: str) -> dict:
        e = self._ecu(key)
        return self._dtc_cache.get(str(e.get("key"))) or {"key": e.get("key"), "read_at": None, "mask": 0xFF, "dtcs": []}

    async def dtc_detail(self, key: str, dtc_hex: str) -> dict:
        e = self._ecu(key)
        d3 = _parse_dtc_hex(dtc_hex)
        notes = []
        snaps: list[dict] = []
        ext: list[dict] = []
        try:
            p = await exchange(self.s, e, bytes([0x19, 0x04, *d3, 0xFF]), source="module")
            snaps = parse_snapshot(p[6:])
        except UdsNegative as ex:
            notes.append(f"Geen momentopname: de module antwoordt '{ex}'.")
        try:
            p = await exchange(self.s, e, bytes([0x19, 0x06, *d3, 0xFF]), source="module")
            rest = p[6:]
            if rest:
                ext.append({"record": rest[0], "name_nl": None, "value": None, "raw": rest[1:].hex()})
                notes.append("De lengte van de uitgebreide gegevens is per merk anders; ze staan als ruwe hex.")
        except UdsNegative as ex:
            notes.append(f"Geen uitgebreide gegevens: de module antwoordt '{ex}'.")
        return {"key": e.get("key"), "dtc_hex": d3.hex(), "snapshots": snaps, "extended": ext,
                "note_nl": " ".join(notes) or None}

    async def dtc_extra(self, key: str) -> dict:
        """What is building up (19 14) and which codes this module can set at all (19 0A). Both are optional in UDS, so a part the
        module refuses is None and the screen leaves it out."""
        e = self._ecu(key)
        out: dict[str, Any] = {"key": e.get("key"), "building": None, "supported": None}
        if e.get("protocol") == "gmlan":
            return out
        for name, sub, skip in (("building", 0x14, 2), ("supported", 0x0A, 3)):
            try:
                p = await exchange(self.s, e, bytes([0x19, sub]), source="module", timeout=3.0)
            except (UdsNegative, NoData):
                continue
            rows = []
            for i in range(skip, len(p) - 3, 4):
                code, ftb = kb_dtc.from_uds_bytes(bytes(p[i:i + 3]))
                row = {"code": code, "dtc_hex": bytes(p[i:i + 3]).hex(), "ftb": f"{ftb:02X}"}
                if sub == 0x14:            # signed byte: 127 = the test failed for certain, below 0 = it is passing
                    count = p[i + 3] - 256 if p[i + 3] > 127 else p[i + 3]
                    if count <= 0:
                        continue
                    row["percent"] = round(100 * count / 127)
                rows.append(row)
            out[name] = sorted(rows, key=lambda r: -r.get("percent", 0)) if sub == 0x14 else rows[:MAX_SUPPORTED]
            if sub == 0x0A:
                out["supported_count"] = len(rows)
        known = {d["code"]: d for d in self.dtcs_cached(key)["dtcs"]}
        for r in (out["building"] or []) + (out["supported"] or []):
            r["title_nl"] = known.get(r["code"], {}).get("title_nl") or self._title(r["code"], int(r["ftb"], 16))
        return out

    async def stop_periodic(self) -> None:
        """Tell every module that sends values by itself to stop."""
        await self._periodic.stop()

    def _log_periodic(self, e: dict, payload: bytes) -> None:
        if (udslog := log_of(self.s)) is not None:
            udslog.add({"tx_id": e.get("tx_id"), "ext": bool(e.get("extended")), "bus": int(e.get("bus") or 0), "source": "display", "ecu_key": e.get("key"),
                        "dir": "tx", "rx_id": e.get("rx_id"), "hex": payload.hex()})

    def _title(self, code: str, ftb: int) -> str:
        try:
            return kb_dtc.describe(code, ftb=ftb, make=self._make()).to_json().get("title_nl") or ""
        except Exception:  # noqa: BLE001 - a missing description is shown as such
            return ""

    async def _count(self, e: dict) -> int:
        p = await exchange(self.s, e, b"\x19\x02\xff", source="module")
        return max(0, (len(p) - 3) // 4)

    async def clear_dtcs(self, key: str, *, human: bool) -> dict:
        if human is not True:
            raise Blocked("Foutcodes wissen: " + HUMAN_ONLY_NL)
        e = self._ecu(key)
        if e.get("protocol") == "gmlan":
            raise Blocked(_t("Deze oudere GM-module leest AutoCAN alleen uit. Wissen kan hier niet."))
        tx = e.get("tx_id")
        if isinstance(tx, bool) or not isinstance(tx, int) or tx == 0x7DF or 0x18DB0000 <= tx <= 0x18DBFFFF:
            raise Blocked(_t("Wissen per module gaat alleen naar het eigen adres van één module."))
        guard = self.s.guard
        lock = getattr(getattr(self.s, "coding", None), "write_lock", None) or asyncio.Lock()
        if lock.locked():
            raise Blocked(_t("AutoCAN schrijft al iets naar de auto (codering of een andere functie). Wacht tot dat klaar is."))
        async with lock:
            # every check inside the lock: what was true before waiting may not be true any more
            if guard.estop:
                raise Blocked(_t("De noodstop staat aan. Foutcodes wissen kan pas nadat je hem zelf hebt vrijgegeven."))
            refresh = getattr(self.s, "_refresh_safety_signals", None)
            if refresh is not None:
                await refresh()
            speed = guard.known_speed()
            if speed is None:
                raise Blocked(_t("Foutcodes wissen wordt geweigerd: de snelheid is niet gekend. Zet het contact aan en probeer opnieuw."))
            if speed != 0:
                raise Blocked(_t("Foutcodes wissen kan alleen bij stilstand; de auto rijdt nu {speed} km/u.", speed=format(speed, ".0f")))
            eff, _ = pc.sgw_state(self.s)
            if eff in pc.SGW_BLOCKS:
                raise Blocked(_t("Deze auto heeft waarschijnlijk een Security Gateway: die laat wissen per module niet toe. Dat kan alleen een garage met een toestel dat bij de fabrikant is aangemeld."))
            try:
                before = await self._count(e)
            except AdapterError:
                before = 0
            if guard.estop:
                raise Blocked(_t("De noodstop staat aan. Foutcodes wissen kan pas nadat je hem zelf hebt vrijgegeven."))
            try:
                await exchange(self.s, e, b"\x14\xff\xff\xff", source="module", timeout=5.0)
            except UdsNegative as ex:
                return {"ok": False, "cleared": False, "before": before, "after": None, "nrc": ex.nrc,
                        "text_nl": f"{ecu_label(e)} wiste niet: {ex}"}
            await asyncio.sleep(0.3)
            try:
                after: int | None = await self._count(e)
            except AdapterError:
                after = None
        log.warning("foutcodes gewist in %s (voor %s, na %s)", ecu_label(e), before, after)
        try:
            await self.dtcs(key)
        except AdapterError:
            pass
        text = (f"{ecu_label(e)}: foutcodes gewist." if after == 0 else
                f"{ecu_label(e)}: gewist, maar er staan er weer {after} (de fout is nog aanwezig)." if after else
                f"{ecu_label(e)}: gewist; opnieuw lezen lukte niet.")
        return {"ok": True, "cleared": True, "before": before, "after": after, "nrc": None, "text_nl": text}

    def _rate_gate(self) -> None:
        now = self._clock()
        while self._rate and now - self._rate[0] >= 1.0:
            self._rate.popleft()
        if len(self._rate) >= DISPLAY_RATE:
            raise Blocked(_t("Te veel verzoeken: live-displays lezen samen hoogstens {DISPLAY_RATE} keer per seconde.", DISPLAY_RATE=DISPLAY_RATE))
        self._rate.append(now)

    async def read_dids(self, key: str, dids: list[int], *, source: str = "module") -> dict[int, Any]:
        if not isinstance(dids, list) or not dids or len(dids) > MAX_DIDS:
            raise BadRequest(_t("Geef 1 tot {MAX_DIDS} DID's.", MAX_DIDS=MAX_DIDS))
        for d in dids:
            if isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 0xFFFF:
                raise BadRequest(_t("Een DID is een getal van 0x0000 tot 0xFFFF."))
        e = self._ecu(key)
        out: dict[int, Any] = {}
        busy = getattr(self.s, "flash_busy", None)
        if source == "display" and not (callable(busy) and busy()):      # a module that can send its values by itself is not asked each time
            lengths = {d: n for d in dids if (n := self._did_lengths.get((str(e.get("key")), d)))}
            # service 2A makes a module send by itself: the same conditions as for a service that changes something, else it is asked with 22
            g = self.s.guard
            if self.s.settings.get("allow_write") and not g.estop and not g.is_critical_module(e):
                out.update(await self._periodic.read(self.s._diag(), e, dids, lengths, lambda p: self._log_periodic(e, p)))
            else:
                await self._periodic.stop()
        for did in dids:
            if did in out:
                continue
            if source == "display":
                self._rate_gate()
            try:
                p = await exchange(self.s, e, bytes([0x22, did >> 8, did & 0xFF]), source=source, timeout=1.0)
                if len(p) < 3 or ((p[1] << 8) | p[2]) != did:
                    raise AdapterError(_t("{v} gaf een ander DID terug dan gevraagd ({did}).", v=ecu_label(e), did=format(did, "04X")))
                out[did] = bytes(p[3:])
                self._did_lengths[(str(e.get("key")), did)] = len(out[did])
            except UdsNegative as ex:
                out[did] = ex
            except NoData as ex:
                out[did] = ex
        return out
