"""Vehicle scans: full OBD scan (+ deep UDS scan), ECU discovery, DTC helpers and the Dutch summary.

All functions only use the Adapter contract, protocols.obd/uds and the knowledge base. They raise AdapterError
subclasses with Dutch messages; per-ECU / per-step problems are logged in the job log and the scan continues.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, AdapterTimeout, Capability, NoData, NotConnected, Unsupported
from ..kb import dtc as kb_dtc
from ..kb import obd_info, pids as kb_pids, uds_info
from ..kb import vin as kb_vin
from ..protocols import uds as uds_mod
from ..protocols.obd import Obd
from .jobs import Job

Gate = Callable[[], Awaitable[Callable[[int], bool] | None]]         # see Session._loose_gate

log = logging.getLogger("autocan.session.scan")

# Conventional OBD responder names. 7E8/7E9 and 29-bit source addresses 10/18 are the de-facto engine/gearbox
# addresses of ISO 15765-4 cars; the other names are used only when the ECU does not tell its own name.
OBD_NAMES_11 = {0x7E8: "Motor (ECM)", 0x7E9: "Versnellingsbak (TCM)"}
NAMES_29 = {0x10: "Motor (ECM)", 0x18: "Versnellingsbak (TCM)", 0x11: "Motor (ECM 2)", 0x17: "Versnellingsbak"}
BITMAP_PIDS = set(range(0x00, 0xE0, 0x20))
MODE9_IDENT = ((0x02, "VIN (OBD 09 02)"), (0x04, "Kalibratie-ID (CALID)"), (0x06, "Kalibratie-controlenummer (CVN)"),
               (0x0A, "ECU-naam (OBD 09 0A)"))


def nl_num(v: float, d: int = 1) -> str:
    return f"{v:.{d}f}".replace(".", ",")


# ---- ECU identity ---------------------------------------------------------------------------------
def ecu_key(tx_id: int | None, rx_id: int | None, address_ext: int | None = None) -> str:
    if address_ext is not None:
        return f"{tx_id:x}-{address_ext:02x}"          # all modules behind an address byte share the request id
    if tx_id is not None:
        return f"{tx_id:x}"
    return f"obd{rx_id:02x}" if rx_id is not None else "obd"


def obd_tx_for(rx_id: int | None) -> tuple[int | None, bool]:
    """Physical request id for an OBD responder id; (None, False) for non-CAN source addresses."""
    if rx_id is None or rx_id < 0x100:
        return None, False
    if rx_id > 0x7FF:
        return ((rx_id & 0xFFFF0000) | ((rx_id & 0xFF) << 8) | ((rx_id >> 8) & 0xFF)), True
    return rx_id - 8, False


def is_doip(adapter: Any) -> bool:
    return getattr(adapter, "kind", None) == "doip"


def address_label(ecu: dict) -> str:
    """The address as people of that network write it: 7E0, 18DA10F1, 6F1:12 (address byte), 1010 (DoIP: always 4 digits)."""
    tx, ext = ecu.get("tx_id"), ecu.get("address_ext")
    if tx is None:
        return ""
    if ecu.get("source") == "doip":
        return f"{tx:04X}"
    return f"{tx:0{8 if ecu.get('extended') else 3}X}" + (f":{ext:02X}" if ext is not None else "")


def default_name(tx_id: int | None, rx_id: int | None, extended: bool) -> str:
    if rx_id is not None and not extended and rx_id in OBD_NAMES_11:
        return OBD_NAMES_11[rx_id]
    if extended and tx_id is not None:
        sa = (tx_id >> 8) & 0xFF
        if sa in NAMES_29:
            return NAMES_29[sa]
        return f"Module {tx_id:X}"
    if rx_id is not None and rx_id < 0x100:
        return f"OBD-module {rx_id:02X}"
    if tx_id is not None:
        return f"Module {tx_id:X}"
    return "OBD-module"


def new_ecu(tx_id: int | None, rx_id: int | None, extended: bool, bus: int, source: str, address_ext: int | None = None) -> dict:
    ecu = {"key": ecu_key(tx_id, rx_id, address_ext), "rx_id": rx_id, "tx_id": tx_id, "extended": extended, "bus": bus,
           "name": default_name(tx_id, rx_id, extended), "source": source, "supported_pids": [],
           "identification": [], "dtcs": {"stored": [], "pending": [], "permanent": [], "uds": []}}
    if address_ext is not None:
        ecu["address_ext"] = address_ext
    ecu["address"] = address_label(ecu)
    if address_ext is not None or source == "doip":
        ecu["name"] = f"Module {ecu['address']}"
    return ecu


def _clean_text(b: bytes) -> str | None:
    s = "".join(chr(c) if 0x20 <= c < 0x7F else " " for c in b).strip()
    s = " ".join(s.split())
    return s or None


_ACRONYMS = frozenset({"ABS", "ESC", "ECM", "TCM", "BCM", "ACC", "EPS", "SGW", "ECU", "PCM", "SRS", "HVAC", "TPMS",
                       "ADAS", "IPC", "OBD", "DCT", "VIN", "CAN", "BMS", "VCU", "GPS", "USB", "LED"})
_SIM_WORDS = frozenset({"SIMULATIE", "SIMULATION", "SIMULATOR"})
_AUTO_NAME = ("Module", "OBD-module")     # names we generated ourselves: an ECU's own name may replace them


def friendly_name(raw: str) -> str:
    """ECUs often report their name in ALL CAPS ('INSTRUMENTENPANEEL SIMULATIE'). Turn that into sentence case,
    keep known acronyms and tokens with digits, and show a trailing 'simulatie' as '(simulatie)'. Names that are
    not all caps are left alone."""
    s = " ".join((raw or "").split())
    if not s or s != s.upper() or not any(c.isalpha() for c in s):
        return s
    words = s.split(" ")
    sim = len(words) > 1 and words[-1] in _SIM_WORDS
    if sim:
        words.pop()
    out = [w if w in _ACRONYMS or any(c.isdigit() for c in w) else w.lower() for w in words]
    if out and out[0] not in _ACRONYMS and not any(c.isdigit() for c in out[0]):
        out[0] = out[0][:1].upper() + out[0][1:]
    return " ".join(out) + (" (simulatie)" if sim else "")


def set_ecu_name(ecu: dict, raw: str | None, renames: dict[str, str] | None = None) -> None:
    """Give an ECU the name it reports (only when we only had a generated name). Dtc.ecu of its codes follows,
    so the UI keeps matching freeze frames and summary lines by name."""
    if not raw or not str(ecu.get("name", "")).startswith(_AUTO_NAME):
        return
    new = friendly_name(raw)
    old = ecu["name"]
    if not new or new == old:
        return
    ecu["name"] = new
    if renames is not None:
        renames[old] = new
    for lst in (ecu.get("dtcs") or {}).values():
        for d in lst:
            d["ecu"] = new


def set_ident(ecu: dict, did: Any, name: str, value: str | None) -> None:
    if value is None or value == "":
        return
    for item in ecu["identification"]:
        if item["did"] == did:
            item["value"] = value
            return
    ecu["identification"].append({"did": did, "name": name, "value": value})


# ---- DTCs -----------------------------------------------------------------------------------------
def make_dtc(code: str, kind: str, ecu_name: str, make: str | None = None, ftb: int | None = None,
             status: int | None = None) -> dict:
    try:
        info = kb_dtc.describe(code, ftb=ftb, make=make).to_json()
    except Exception:  # noqa: BLE001 - the KB must never break a scan; show the bare code
        log.exception("kb.dtc.describe(%s) faalde", code)
        info = {"code": code, "system": None, "generic": None, "title_en": "", "title_nl": "",
                "explain_nl": "", "causes_nl": [], "severity": "let op", "ftb": ftb, "ftb_text": "", "source": ""}
    info["ftb"] = ftb
    info["status"] = [[t, on] for t, on in kb_dtc.status_text(status)] if status is not None else None
    info["ecu"] = ecu_name
    info["kind"] = kind
    return info


def all_dtcs(vehicle: dict | None) -> list[dict]:
    out: list[dict] = []
    for e in (vehicle or {}).get("ecus") or []:
        for k in ("stored", "pending", "permanent", "uds"):
            out.extend(e["dtcs"].get(k) or [])
    return out


def count_dtcs(vehicle: dict) -> int:
    return len({(d["ecu"], d["code"]) for d in all_dtcs(vehicle)})


def _make_of(vehicle: dict | None) -> str | None:
    vi = (vehicle or {}).get("vin_info") or {}
    return vi.get("manufacturer")


async def read_obd_dtcs(obd: Obd, ecus: dict[str, dict], job: Job | None, make: str | None,
                        create_missing: bool = True) -> None:
    """Modes 03/07/0A into ecus[*]['dtcs'] (stored/pending/permanent). Creates ECU entries for new responders."""
    for mode, kind, label in ((0x03, "stored", "opgeslagen"), (0x07, "pending", "in afwachting"),
                              (0x0A, "permanent", "permanent")):
        try:
            res = await obd.read_dtcs(mode)
        except NotConnected:
            raise
        except NoData:
            res = {}
            if job:
                job.note(f"Foutcodes {label} (mode {mode:02X}): geen antwoord")
        except AdapterError as e:
            res = {}
            if job:
                job.note(f"Foutcodes {label} (mode {mode:02X}): {e}")
        for e in ecus.values():
            if e["source"] in ("obd", "doip"):
                e["dtcs"][kind] = []
        for rx, codes in res.items():
            e = _ecu_for_rx(ecus, rx, create_missing, is_doip(obd.adapter))
            if e is None:
                continue
            e["dtcs"][kind] = [make_dtc(c, kind, e["name"], make) for c in codes]
        n = sum(len(c) for c in res.values())
        if job and res:
            job.note(f"Foutcodes {label}: {n}")


def _ecu_for_rx(ecus: dict[str, dict], rx: int | None, create: bool = True, doip: bool = False) -> dict | None:
    tx, ext = (rx, False) if doip else obd_tx_for(rx)        # DoIP: a module answers from the address it is asked on
    key = ecu_key(tx, rx)
    e = ecus.get(key)
    if e is None and create:
        e = ecus[key] = new_ecu(tx, rx, ext, 0, "doip" if doip else "obd")
    return e


async def read_uds_dtcs(adapter: Adapter, ecu: dict, make: str | None) -> list[dict]:
    if ecu.get("tx_id") is None:
        raise Unsupported(_t("Deze module heeft geen CAN-adres; UDS-foutcodes lezen kan niet."))
    if ecu.get("protocol") == "gmlan":
        from ..protocols import gmlan
        return [make_dtc(code, "uds", ecu["name"], make, ftb=ftb, status=gmlan.uds_status(st))
                for code, ftb, st in await gmlan.read_dtcs(adapter, ecu["tx_id"], int(ecu.get("bus") or 0))]
    u = uds_mod.Uds(adapter, ecu["tx_id"], ecu.get("rx_id"), bool(ecu.get("extended")), int(ecu.get("bus") or 0), ecu.get("address_ext"))
    out = []
    for dtc3, status in await u.read_dtcs(0xFF):
        if len(dtc3) < 3:
            continue
        code, ftb = kb_dtc.from_uds_bytes(dtc3)
        out.append(make_dtc(code, "uds", ecu["name"], make, ftb=ftb, status=status))
    return out


# ---- values ---------------------------------------------------------------------------------------
def decode_values(pid_data: dict[int, bytes]) -> list[dict]:
    out = []
    for pid in sorted(pid_data):
        if pid in BITMAP_PIDS:
            continue
        try:
            out.extend(v.to_json() for v in kb_pids.decode(pid, pid_data[pid]))
        except Exception:  # noqa: BLE001 - KB promises not to raise; defend anyway
            log.exception("kb.pids.decode(%#x) faalde", pid)
    return out




# ---- summary --------------------------------------------------------------------------------------
_SEV_RANK = {"info": 0, "let op": 1, "ernstig": 2}
_KIND_TXT = {"stored": "", "pending": " (in afwachting)", "permanent": " (permanent)", "uds": ""}


def _effective_sev(d: dict) -> int:
    """Summary severity: unconfirmed codes (pending, UDS without confirmedDTC) count at most as 'let op'."""
    sev = _SEV_RANK.get(d.get("severity"), 1)
    if d.get("kind") == "pending":
        return min(sev, 1)
    st = d.get("status")
    if d.get("kind") == "uds" and st and len(st) > 3 and not st[3][1]:   # UDS status bit 3 = confirmedDTC
        return min(sev, 1)
    return sev


def build_summary(v: dict) -> dict:
    lines: list[str] = []
    level = 0
    seen: dict[tuple[str, str], dict] = {}
    for d in all_dtcs(v):
        k = (d["ecu"], d["code"])
        if k not in seen or _effective_sev(d) > _effective_sev(seen[k]):
            seen[k] = d
    ranked = sorted(seen.values(), key=lambda d: -_effective_sev(d))
    for d in ranked[:5]:
        level = max(level, _effective_sev(d))
        title = d.get("title_nl") or d.get("title_en") or "onbekende fout"
        lines.append(f"{d['code']}: {title}{_KIND_TXT.get(d['kind'], '')} — {d['ecu']}.")
    if len(ranked) > 5:
        lines.append(f"En nog {len(ranked) - 5} andere foutcode(s); zie Foutcodes.")
    if v.get("mil"):
        level = max(level, 1)
        lines.append("Het motorlampje brandt.")
    bat = v.get("battery_v")
    if isinstance(bat, (int, float)):
        if bat < 11.8:
            level = max(level, 2)
            lines.append(f"Accu {nl_num(bat)} V: veel te laag. Laad de accu of laat hem testen.")
        elif bat < 12.2:
            level = max(level, 1)
            lines.append(f"Accu {nl_num(bat)} V: laag. Laad de accu.")
        elif bat > 15.0:
            level = max(level, 1)
            lines.append(f"Accu {nl_num(bat)} V: te hoog. Laat de laadregeling nakijken.")
        elif bat >= 13.2:
            lines.append(f"Accu {nl_num(bat)} V: de dynamo laadt goed.")
        else:
            lines.append(f"Accu {nl_num(bat)} V: in orde.")
    mons = [m for m in v.get("readiness") or [] if m.get("available")]
    if mons:
        ready = sum(1 for m in mons if m.get("complete"))
        if ready == len(mons):
            lines.append(f"Alle {len(mons)} keuringstests zijn klaar.")
        else:
            lines.append(f"{ready} van {len(mons)} keuringstests klaar (normaal na het wissen van codes of een "
                         "lege accu; nodig voor de keuring).")
    if not v.get("vin"):
        lines.append("Chassisnummer (VIN) niet gelezen.")
    n = len(ranked)
    if level == 2:
        worst = ranked[0] if ranked and _effective_sev(ranked[0]) == 2 else None
        title = (f"Laat dit snel nakijken: {worst.get('title_nl') or worst['code']}" if worst
                 else "Laat de accu snel nakijken")
    elif level == 1:
        # no "Rijdbaar": whether you can keep driving is the advice per code (Foutcodes / Thuis), not a claim made here
        title = f"Let op — {n} foutcode{'s' if n != 1 else ''} om na te kijken" if n else "Let op — kijk de punten hieronder na"
    else:
        title = "Alles in orde" if not n else "In orde — enkel informatieve meldingen"
    return {"level": ("ok", "let op", "ernstig")[level], "title": title, "lines": lines}


# ---- full scan ------------------------------------------------------------------------------------
FIRST_RETRY_WAIT = 0.5      # s between the first question to the car and the one repeat of it


def _require_diag(adapter: Adapter | None) -> Adapter:
    if adapter is None or not adapter.connected:
        raise NotConnected(_t("Geen adapter verbonden."))
    if not adapter.has(Capability.DIAG):
        raise Unsupported(_t("Deze verbinding kan geen diagnose doen (bv. een opname). Verbind met een adapter."))
    return adapter


async def full_scan(adapter: Adapter, job: Job, deep: bool, previous: dict | None, gate: Gate | None = None) -> tuple[dict, list[dict]]:
    """Returns (vehicle, freeze_frames)."""
    _require_diag(adapter)
    obd = Obd(adapter)
    ecus: dict[str, dict] = {}
    renames: dict[str, str] = {}          # generated ECU name -> name the ECU reported (keeps freeze frames matching)
    v: dict[str, Any] = {"vin": None, "vin_info": None, "protocol": None, "battery_v": None, "mil": None,
                         "dtc_count": None, "readiness": [], "ecus": [], "scanned_at": None, "summary": None,
                         "values": [], "readiness_text": None}

    job.update(0.02, "Accu meten")
    if adapter.has(Capability.BATTERY):
        try:
            bv = await asyncio.wait_for(adapter.battery_voltage(), 8.0)
            if bv is not None:
                v["battery_v"] = round(float(bv), 2)
                job.note(f"Accu: {nl_num(v['battery_v'])} V (adapter)")
        except NotConnected:
            raise
        except (AdapterError, asyncio.TimeoutError) as e:
            job.note(f"Accu niet gemeten: {e or 'time-out'}")

    job.update(0.06, "Ondersteunde waarden (PID's) opvragen")
    try:
        try:
            sup = await obd.supported_pids(1)
        except (NoData, AdapterTimeout):
            # One lost answer to the very first question must not end the scan (a car that wakes up, a busy computer): ask once more.
            job.note("Nog geen antwoord van de auto; we vragen het nog één keer")
            await asyncio.sleep(FIRST_RETRY_WAIT)
            sup = await obd.supported_pids(1)
    except NoData as e:
        if is_doip(adapter):           # many cars do not answer the emission questions over the network cable, their modules do
            job.note("Geen antwoord op de OBD-vragen via de netwerkkabel; we zoeken de modules één voor één")
            found = await ecu_scan(adapter, job, previous, (0,), False, gate=gate)
            if not found["ecus"]:
                raise NoData(_t("Geen enkele module antwoordt via de netwerkkabel. Staat het contact aan? Je kunt moduleadressen invullen bij Handmatig verbinden.")) from e
            return found, []
        raise NoData(_t("De auto antwoordt niet op OBD-vragen. Staat het contact aan? (motor mag uit, contact moet aan)")) from e
    direct = is_doip(adapter)
    v["protocol"] = adapter.info.protocol if adapter.info else None
    for rx in sorted(sup, key=lambda x: (x is None, x or 0)):
        e = _ecu_for_rx(ecus, rx, doip=direct)
        e["supported_pids"] = sorted(p for p in sup[rx] if p not in BITMAP_PIDS)
    job.note(f"{len(sup)} OBD-module(s) antwoorden: " + ", ".join(e["name"] for e in ecus.values()))

    job.update(0.12, "Alle ondersteunde waarden één keer lezen")
    main_rx = min((rx for rx in sup if rx is not None), default=None)
    wanted = sorted({p for s in sup.values() for p in s if p not in BITMAP_PIDS})
    per_ecu: dict[int | None, dict[int, bytes]] = {}
    if wanted:
        try:
            per_ecu = await obd.read_pids(wanted)
        except NotConnected:
            raise
        except AdapterError as e:
            job.note(f"Waarden lezen mislukt: {e}")
    main = per_ecu.get(main_rx) or (next(iter(per_ecu.values())) if per_ecu else {})
    v["values"] = decode_values(main)
    job.note(f"{len(main)} waarden gelezen")

    job.update(0.3, "Keuringstests en motorlampje")
    pid01_src = next((d for rx, d in sorted(per_ecu.items(), key=lambda x: (x[0] is None, x[0] or 0))
                      if 0x01 in d), None)
    if pid01_src is not None:
        b = pid01_src[0x01]
        v["readiness"] = obd_info.readiness(b)
        v["readiness_text"] = obd_info.readiness_summary(b)
        mc = obd_info.mil_and_count(b)
        if mc:
            v["mil"] = mc[0]
            job.note(f"Motorlampje {'aan' if mc[0] else 'uit'}, {mc[1]} bevestigde code(s) gemeld")
    if v["battery_v"] is None:
        bv = None
        for val in v["values"]:
            if val.get("pid") == 0x42 and val.get("ok") and isinstance(val.get("value"), (int, float)):
                bv = float(val["value"])
                break
        if bv is not None:
            v["battery_v"] = round(bv, 2)
            job.note(f"Accu: {nl_num(bv)} V (PID 42)")

    job.update(0.4, "VIN en voertuiginformatie (mode 09)")
    vin = None
    try:
        vin = await obd.vin()
    except NotConnected:
        raise
    except AdapterError as e:
        job.note(f"VIN niet gelezen: {e}")
    if vin:
        v["vin"] = vin
        v["vin_info"] = kb_vin.decode(vin)
        job.note(f"VIN: {vin}" + (f" ({v['vin_info'].get('manufacturer')})" if v["vin_info"].get("manufacturer")
                                   else ""))
    make = _make_of(v)
    for infotype, label in MODE9_IDENT:
        try:
            res = await obd.vehicle_info(infotype)
        except NotConnected:
            raise
        except AdapterError:
            continue
        for rx, data in res.items():
            e = _ecu_for_rx(ecus, rx, doip=direct)
            if infotype == 0x06:
                txt = data.hex().upper() if data else None
                txt = " ".join(txt[i:i + 8] for i in range(0, len(txt), 8)) if txt else None
            else:
                txt = _clean_text(data)
            set_ident(e, f"09 {infotype:02X}", label, txt)
            if infotype == 0x0A and txt:
                set_ecu_name(e, txt, renames)

    job.update(0.5, "Foutcodes lezen (opgeslagen, in afwachting, permanent)")
    await read_obd_dtcs(obd, ecus, job, make)

    job.update(0.6, "Momentopname bij de fout (freeze frame)")
    frames: list[dict] = []
    try:
        ff = await obd.freeze_frame(0)
        for rx, pdata in ff.items():
            if not pdata:
                continue
            e = _ecu_for_rx(ecus, rx, doip=direct)
            code = None
            if 0x02 in pdata and len(pdata[0x02]) >= 2 and pdata[0x02][:2] != b"\x00\x00":
                code = kb_dtc.from_obd_bytes(pdata[0x02][:2])
            vals = decode_values({p: d for p, d in pdata.items() if p != 0x02})
            if vals:
                frames.append({"ecu": e["name"], "dtc": code, "values": vals})
        if frames:
            job.note(f"Freeze frame: {len(frames)} module(s)")
    except NotConnected:
        raise
    except AdapterError as e:
        job.note(f"Geen freeze frame: {e}")

    if deep:
        await _deep(adapter, job, ecus, make, (0,), True, 0.65, 0.97, renames, v["vin"], gate)
        for f in frames:                       # freeze frames were made before the UDS names were known
            f["ecu"] = renames.get(f["ecu"], f["ecu"])

    v["ecus"] = list(ecus.values())
    v["dtc_count"] = count_dtcs(v)
    v["scanned_at"] = time.time()
    v["summary"] = build_summary(v)
    job.update(0.99, "Samenvatting maken")
    job.note(v["summary"]["title"])
    return v, frames


async def _deep(adapter: Adapter, job: Job, ecus: dict[str, dict], make: str | None, buses, include_29bit: bool,
                p0: float, p1: float, renames: dict[str, str] | None = None, vin: str | None = None,
                gate: Gate | None = None) -> None:
    span = p1 - p0

    async def progress(frac: float, text: str) -> None:
        job.update(p0 + span * 0.75 * frac, text)

    job.update(p0, "Modules zoeken (UDS)")
    doip = is_doip(adapter)
    if doip:
        from ..v9.networks import known
        vin = vin or (adapter.info.extra.get("vin") if adapter.info else None)
        adapter.known = await asyncio.to_thread(known.recall, vin)
    found = await uds_mod.discover_ecus(adapter, buses=tuple(buses), include_29bit=include_29bit,
                                        progress=progress, make=make)
    job.note(f"{len(found)} module(s) gevonden via {'de netwerkkabel' if doip else 'UDS'}")
    if doip:
        vin = vin or next((t for f in found if len(t := _clean_text(f["dids"].get(0xF190, b"")) or "") == 17), None)
        await asyncio.to_thread(known.remember, vin, [f["tx_id"] for f in found])
    found += await _find_gmlan(adapter, job, make, buses, {(f["bus"], f["tx_id"]) for f in found}, gate)
    for f in found:
        f["key"] = key = ecu_key(f["tx_id"], f["rx_id"], f.get("address_ext"))
        e = ecus.get(key)
        if e is None:
            e = ecus[key] = new_ecu(f["tx_id"], f["rx_id"], bool(f["extended"]), int(f["bus"]), "doip" if doip else "uds",
                                    f.get("address_ext"))
        if f.get("protocol"):
            e["protocol"] = f["protocol"]
            for item in f["ident"]:
                set_ident(e, item["id"], item["name_nl"], item["text"])
        e["bus"] = int(f["bus"])
        for did, data in (f.get("dids") or {}).items():
            set_ident(e, int(did), uds_info.did_name(int(did)), uds_info.decode_did(int(did), data))
            if int(did) == 0xF197:
                set_ecu_name(e, _clean_text(data), renames)
    targets = [e for e in ecus.values() if e.get("tx_id") is not None and
               any(f["key"] == e["key"] for f in found)]
    for i, e in enumerate(targets):
        job.update(p0 + span * (0.75 + 0.25 * i / max(1, len(targets))), f"UDS-foutcodes lezen: {e['name']}")
        try:
            e["dtcs"]["uds"] = await read_uds_dtcs(adapter, e, make)
            if e["dtcs"]["uds"]:
                job.note(f"{e['name']}: {len(e['dtcs']['uds'])} UDS-foutcode(s)")
        except NotConnected:
            raise
        except AdapterError as ex:
            job.note(f"{e['name']}: UDS-foutcodes niet gelezen ({ex})")


async def _find_gmlan(adapter: Adapter, job: Job, make: str | None, buses, have: set, gate: Gate | None = None) -> list[dict]:
    """GM cars of about 2004-2015: body and chassis modules that speak GMLAN instead of UDS. Their ids are not diagnostic ids: on a GM car an
    ordinary message may use one. So `gate` (the session) decides whether that is allowed now and which ids stay out; without it nothing is sent."""
    from ..protocols import gmlan
    # only GM has a CAN bus of 33.3 kbit/s over one wire; its body modules hang on it, and the VIN cannot be asked there
    single_wire = [b.index for b in (adapter.info.buses if adapter.info else []) if 33_000 <= (b.bitrate or 0) <= 33_400]
    wanted = [*buses, *single_wire] if gmlan.is_gm(make) else [b for b in single_wire if b in buses and not make]
    if not gmlan.usable(adapter):
        return []
    out = []
    allowed = await gate() if gate and wanted else None
    if wanted and allowed is None:
        job.note("Oudere GM-modules niet gezocht: dat kan alleen als je de scan zelf start, bij stilstand en met het contact aan")
        return []
    for bus in dict.fromkeys(wanted):
        try:
            found = await gmlan.discover(adapter, bus, allowed=allowed)
        except Unsupported as e:
            job.note(str(e))
            continue
        for m in found:
            if (bus, m["tx_id"]) not in have:
                out.append(m)
    if out:
        job.note(f"{len(out)} module(s) gevonden via GMLAN")
    return out


async def ecu_scan(adapter: Adapter, job: Job, vehicle: dict | None, buses, include_29bit: bool,
                   freeze: list[dict] | None = None, gate: Gate | None = None) -> dict:
    _require_diag(adapter)
    v = vehicle or {"vin": None, "vin_info": None, "protocol": adapter.info.protocol if adapter.info else None,
                    "battery_v": None, "mil": None, "dtc_count": None, "readiness": [], "ecus": [],
                    "scanned_at": None, "summary": None, "values": []}
    ecus = {e["key"]: e for e in v.get("ecus") or []}
    renames: dict[str, str] = {}
    if not v.get("vin") and not is_doip(adapter):       # the make decides where else to look (address bytes, GMLAN)
        try:
            v["vin"] = await Obd(adapter).vin()
        except NotConnected:
            raise
        except AdapterError as e:
            log.debug("VIN voor de modulescan niet gelezen: %s", e)
        v["vin_info"] = kb_vin.decode(v["vin"]) if v.get("vin") else None
    await _deep(adapter, job, ecus, _make_of(v), buses, include_29bit, 0.0, 0.98, renames, v.get("vin"), gate)
    for f in freeze or []:
        f["ecu"] = renames.get(f["ecu"], f["ecu"])
    v["ecus"] = list(ecus.values())
    if not v.get("vin"):
        for e in v["ecus"]:
            for item in e["identification"]:
                if item["did"] == 0xF190 and item.get("value") and len(str(item["value"])) == 17:
                    v["vin"] = str(item["value"])
                    v["vin_info"] = kb_vin.decode(v["vin"])
                    break
            if v.get("vin"):
                break
    v["dtc_count"] = count_dtcs(v)
    v["scanned_at"] = time.time()
    v["summary"] = build_summary(v)
    return v
