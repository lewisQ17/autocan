"""Workshop actions of obdx: clear all modules, KWP2000 modules, freeze frames side by side, mode 05 / 08 / 09.

Nothing here has its own road to the car around the guard: clearing uses the existing Session.dtc_clear (mode 04) and the
existing per-module clear (service/modules.py: human, standing still, emergency stop, Security Gateway). KWP2000 clearing has
the same conditions plus "writing allowed"."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from ..core.model import AdapterError, Blocked, DiagRequest, NoData, NotConnected
from ..i18n import t as _t
from ..kb import pids as kb_pids
from ..protocols.kwp import Kwp
from ..protocols import tp20
from ..protocols.obd import Obd
from ..service import preconditions as pc
from ..session import scan
from ..session.core import ConfirmRequired, is_diag_id
from ..session.durable import write_text_durable
from ..session.errors import BadRequest

log = logging.getLogger("autocan.obdx")

PLAN_MAX_AGE = 600.0
KWP_WHAT = ("ident", "dtcs", "block", "clear")
KWP_LINKS = ("can", "kline", "tp20", "kw1281")
VAG_MAKES = ("VOLKSWAGEN", "AUDI", "SEAT", "ŠKODA", "SKODA", "CUPRA", "BENTLEY")


def _confirm(body: dict) -> None:
    if body.get("confirm") is not True:
        raise ConfirmRequired(_t("Bevestig eerst dat je de foutcodes wilt wissen (confirm: true)."))


async def _stationary(session: Any) -> None:
    """Checked right before a changing request: emergency stop off and a fresh speed of zero."""
    if session.guard.estop:
        raise Blocked(_t("De noodstop staat aan. Dit kan pas nadat je hem zelf hebt vrijgegeven."))
    await session._refresh_safety_signals()
    if session.guard.estop:                      # pressed during that read, which can take seconds
        raise Blocked(_t("De noodstop staat aan. Dit kan pas nadat je hem zelf hebt vrijgegeven."))
    speed = session.guard.known_speed()
    if speed is None:
        raise Blocked(_t("Geweigerd: de snelheid is niet gekend. Zet het contact aan en probeer opnieuw."))
    if speed != 0:
        raise Blocked(_t("Dit kan alleen bij stilstand; de auto rijdt nu {speed} km/u.", speed=format(speed, ".0f")))


def _save(home: Path, folder: str, data: dict) -> str:
    d = home / folder
    d.mkdir(parents=True, exist_ok=True)
    name = time.strftime("%Y%m%d-%H%M%S") + f"-{uuid.uuid4().hex[:4]}.json"
    write_text_durable(d / name, json.dumps(data, ensure_ascii=False, indent=1, default=str))
    return name


# ---- clear everything in one go ---------------------------------------------------------------------
class ClearAll:
    def __init__(self, session: Any):
        self.s = session
        self.plan_id: str | None = None
        self.planned_at = 0.0
        self.planned_for: tuple[Any, Any] = (None, None)      # the connection and VIN whose codes the human saw

    async def plan(self) -> dict:
        """Read the codes of every known module now, keep them on disk, show what would be cleared."""
        s = self.s
        await s.dtc_read()
        modules = []
        for e in (s.vehicle or {}).get("ecus") or []:
            if e.get("tx_id") is not None:
                try:
                    await s.ecu_dtcs(e["key"])
                except NotConnected:
                    raise
                except AdapterError as ex:
                    log.info("UDS-foutcodes van %s niet gelezen: %s", e.get("name"), ex)
        for e in (s.vehicle or {}).get("ecus") or []:
            codes = sorted({d["code"] for lst in (e.get("dtcs") or {}).values() for d in lst or []})
            if codes:
                modules.append({"key": e["key"], "name": e["name"], "codes": codes})
        saved = await asyncio.to_thread(_save, s.home, "gewist", {"at": time.time(), "vin": s._vin(),
                                        "dtcs": scan.all_dtcs(s.vehicle), "freeze": list(s.freeze or [])})
        self.plan_id, self.planned_at = uuid.uuid4().hex, time.time()
        self.planned_for = (s.conn.connected_adapter(), s._vin())
        return {"plan_id": self.plan_id, "modules": modules, "saved": saved}

    async def apply(self, body: dict) -> dict:
        _confirm(body)
        if not self.plan_id or body.get("plan_id") != self.plan_id or time.time() - self.planned_at > PLAN_MAX_AGE \
                or self.planned_for[0] is not self.s.conn.connected_adapter() or self.planned_for[1] != self.s._vin():
            raise Blocked(_t("Lees eerst de lijst opnieuw: wissen kan alleen op een lijst die je net gezien hebt."))
        self.plan_id = None
        s = self.s
        ecus = list((s.vehicle or {}).get("ecus") or [])
        results = []
        try:
            r = await s.dtc_clear({"confirm": True})
            results.append({"name": _t("Motor en uitlaat (OBD)"), "ok": bool(r["ok"]), "text": ""})
        except (NotConnected, Blocked):
            raise                       # moving, emergency stop or no car: nothing else is tried either
        except AdapterError as e:
            results.append({"name": _t("Motor en uitlaat (OBD)"), "ok": False, "text": str(e)})
        modules = getattr(getattr(s, "v6", None), "modules", None)
        for e in ecus:
            if e.get("tx_id") is None or modules is None:
                continue
            try:
                r = await modules.clear_dtcs(e["key"], human=True)
                results.append({"name": e["name"], "ok": bool(r["ok"]), "text": r.get("text_nl") or ""})
            except NotConnected:
                raise
            except AdapterError as ex:
                results.append({"name": e["name"], "ok": False, "text": str(ex)})
        return {"results": results, "ok": all(x["ok"] for x in results)}


# ---- KWP2000 -----------------------------------------------------------------------------------------
async def _tp20_allowed(session: Any, ad: Any) -> None:
    """TP2.0 opens its talk on id 200. On a car of another make that can be an ordinary message, so: only on a Volkswagen group car, or when the
    person allows own messages; never with the emergency stop on or while driving; and only when nothing else uses that id."""
    if not session._is_simulation():
        await session._refresh_safety_signals()
        if session.guard.estop:
            raise Blocked(_t("De noodstop staat aan. Dit kan pas nadat je hem zelf hebt vrijgegeven."))
        if (speed := session.guard.known_speed()) not in (None, 0):
            raise Blocked(_t("Dit kan alleen bij stilstand; de auto rijdt nu {speed} km/u.", speed=format(speed, ".0f")))
    make = (((session.vehicle or {}).get("vin_info") or {}).get("manufacturer") or "").upper()
    if make and not any(m in make for m in VAG_MAKES) and not session._is_simulation():
        raise Blocked(_t("TP2.0 bestaat alleen bij Volkswagen, Audi, SEAT en Skoda. Deze auto is van een ander merk."))
    if not make and not session.settings.get("allow_send") and not session._is_simulation():
        raise Blocked(_t("AutoCAN weet nog niet welk merk dit is. Scan de auto eerst, of zet 'CAN-berichten zenden' aan bij Instellingen."))
    if not hasattr(ad, "conversation"):
        raise Blocked(_t("TP2.0 kan alleen met een CAN-adapter die losse berichten verstuurt, niet met een ELM327 of via J2534 K-lijn."))
    heard = False
    if not session._is_simulation():
        async with ad.conversation(0, {tp20.SETUP_ID}) as c:
            heard = await c.recv(0.5) is not None
    if heard or session.guard.is_dbc_critical_id(tp20.SETUP_ID):
        raise Blocked(_t("Dat adres hoort bij een rijkritisch systeem. Daar verstuurt AutoCAN niets naartoe."))


@asynccontextmanager
async def _tp20_module(ad: Any, address: int) -> AsyncIterator[Kwp]:
    async with tp20.Tp20(ad) as link:
        yield Kwp(link, address, vag=True)


@asynccontextmanager
async def _direct(k: Kwp) -> AsyncIterator[Kwp]:
    yield k


def _kwp_args(session: Any, body: dict) -> tuple[Any, str, int]:
    link, what = body.get("link"), body.get("what")
    if link not in KWP_LINKS or what not in KWP_WHAT:
        raise BadRequest(_t("Kies CAN of K-lijn en wat je wil lezen."))
    tx, rx, local = body.get("tx"), body.get("rx"), body.get("local_id", 1)
    top = 0x7FF if link == "can" else 0xFF
    for v, lo, hi in ((tx, 1, top), (local, 0, 0xFF), (rx if rx is not None else 1, 0, 0x7FF)):
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            raise BadRequest(_t("Ongeldig adres of bloknummer."))
    if link == "can" and tx == 0x7DF:
        raise Blocked(_t("Kies het eigen adres van één module, niet het adres voor alle modules tegelijk."))
    ad = session._diag()
    if link in ("tp20", "kw1281"):
        if tx > 0x7F:
            raise BadRequest(_t("Ongeldig adres of bloknummer."))
        if link == "kw1281" and not hasattr(ad, "kw1281"):
            raise Blocked(_t("KW1281 kan alleen met een K-lijn-kabel (KKL) aan de computer. Een ELM327 kent deze taal niet."))
        return _tp20_module(ad, tx) if link == "tp20" else None, what, local
    if link == "kline" and not getattr(ad, "kline", False):
        raise Blocked(_t("K-lijn kan alleen met een ELM327- of J2534-adapter op een auto die KWP2000 over de K-lijn spreekt."))
    if link == "can" and not is_diag_id(tx, False):
        # outside the diagnostic range the request is an ordinary frame: the raw-frame limits of the guard apply
        session.guard.check_raw_send(tx, 0)
    elif link == "can" and session.guard.is_dbc_critical_id(tx):
        raise Blocked(_t("Dat adres hoort bij een rijkritisch systeem. Daar verstuurt AutoCAN niets naartoe."))
    return _direct(Kwp(ad, tx, rx if link == "can" else None)), what, local


async def _kw1281(session: Any, ad: Any, address: int, what: str, local: int) -> dict:
    """One KW1281 conversation. Clearing needs a standstill like everywhere else: the module itself has to give a speed."""
    loop = asyncio.get_running_loop()

    async def standstill(speed: float | None, before: list[dict]) -> str:
        if speed is not None:
            session.bus.publish("speed", speed, "km/h", "kw1281", _t("Snelheid"), time.time())
        if session.guard.estop:
            raise Blocked(_t("De noodstop staat aan. Dit kan pas nadat je hem zelf hebt vrijgegeven."))
        known = session.guard.known_speed()
        if known is None:
            raise Blocked(_t("Geweigerd: deze module zegt niet hoe snel de auto rijdt, dus AutoCAN weet niet zeker of hij stilstaat."))
        if known != 0:
            raise Blocked(_t("Dit kan alleen bij stilstand; de auto rijdt nu {speed} km/u.", speed=format(known, ".0f")))
        return await asyncio.to_thread(_save, session.home, "gewist", {"at": time.time(), "kw1281": address, "dtcs": before})

    def talk(m: Any) -> dict:
        ident = {"session": True, "ident": [{"id": str(i + 1), "name_nl": None, "hex": "", "text": x} for i, x in enumerate(m.texts)]}
        if what == "ident":
            return ident
        if what == "block":
            got = m.block(local)
            if got is None:
                raise NoData(_t("Deze module heeft geen meetwaardenblok {nr}.", nr=local))
            return {**ident, "block": got}
        before = m.dtcs()
        if what == "dtcs":
            return {**ident, "dtcs": before}
        speed = m.speed()
        try:
            saved = asyncio.run_coroutine_threadsafe(standstill(speed, before), loop).result(2.0)
        except TimeoutError:
            raise AdapterError(_t("AutoCAN kon niet op tijd nakijken of de auto stilstaat. Er is niets gewist.")) from None
        m.clear()
        return {**ident, "before": before, "saved": saved, "dtcs": m.dtcs()}
    return await ad.kw1281(address, talk)


async def find_tp20(session: Any) -> dict:
    """Which Volkswagen modules open a TP2.0 conversation (nothing is asked of them)."""
    session._refuse_while_writing()
    ad = session._diag()
    await _tp20_allowed(session, ad)
    async with session.coding.write_lock:
        return {"modules": await tp20.find_modules(ad)}


async def kwp(session: Any, body: dict) -> dict:
    session._refuse_while_writing()
    opened, what, local = _kwp_args(session, body)
    link = body["link"]
    if what == "clear":
        _confirm(body)
        if not session.settings.get("allow_write"):
            raise Blocked(_t("Wissen staat uit. Zet 'Wijzigen in de auto toestaan' aan bij Instellingen."))
        if session.coding.write_lock.locked():
            raise Blocked(_t("AutoCAN schrijft al iets naar de auto. Wacht tot dat klaar is."))
        if pc.sgw_state(session)[0] in pc.SGW_BLOCKS:
            raise Blocked(_t("Deze auto heeft waarschijnlijk een Security Gateway: die laat wissen per module niet toe."))
        if link == "kw1281":
            async with session.coding.write_lock:
                return await _kw1281(session, session._diag(), body["tx"], what, local)
        if link == "tp20":
            await _tp20_allowed(session, session._diag())
        async with session.coding.write_lock, opened as k:
            await _stationary(session)
            await k.start_session()
            before = await k.dtcs()
            saved = await asyncio.to_thread(_save, session.home, "gewist", {"at": time.time(), "kwp": k.tx_id, "dtcs": before})
            await _stationary(session)
            await k.clear()
            return {"before": before, "saved": saved, "dtcs": await k.dtcs()}
    if link == "kw1281":
        async with session.coding.write_lock:
            return await _kw1281(session, session._diag(), body["tx"], what, local)
    if link == "tp20":
        await _tp20_allowed(session, session._diag())
    async with session.coding.write_lock, opened as k:          # no second conversation with a module in between
        session_ok = await k.start_session()
        if what == "ident":
            return {"session": session_ok, "ident": await k.identification()}
        if what == "dtcs":
            return {"session": session_ok, "dtcs": await k.dtcs()}
        return {"session": session_ok, "block": await k.block(local)}


# ---- freeze frames side by side ----------------------------------------------------------------------
MAX_FRAMES = 6


async def freeze_compare(session: Any) -> dict:
    session._refuse_while_writing()
    obd = Obd(session._diag())
    frames: list[dict] = []
    seen: set = set()
    for n in range(1 if obd.on_uds else MAX_FRAMES):
        try:
            data = await obd.freeze_frame(n)
        except NoData:
            break
        new = False
        for rx, pdata in sorted(data.items(), key=lambda x: x[0] or 0):
            raw = tuple(sorted(pdata.items()))
            if not raw or (rx, raw) in seen:
                continue
            seen.add((rx, raw))
            new = True
            code = pdata.get(0x02)
            frames.append({"rx": rx, "frame": n, "dtc": scan.kb_dtc.from_obd_bytes(code[:2]) if code and code[:2] != b"\0\0" else None,
                           "values": scan.decode_values({p: d for p, d in pdata.items() if p != 0x02})})
        if not new:
            break
    pids = sorted({v["pid"] for f in frames for v in f["values"] if v.get("pid") is not None})
    current = []
    if pids:
        try:
            now = await obd.read_pids(pids)
            current = scan.decode_values(now[min(now, key=lambda x: x or 0)])
        except NoData:
            pass
    return {"frames": frames, "current": current, "labels": {d.pid: d.name_nl for d in kb_pids.all() if d.pid in pids}}


# ---- mode 05 / 08 / 09 -------------------------------------------------------------------------------
async def mode5(session: Any) -> dict:
    session._refuse_while_writing()
    ad = session._diag()
    proto = str(getattr(ad.info, "protocol", "") or "")
    if "CAN" in proto.upper():
        return {"available": False, "reason": _t("Mode 05 bestaat niet op CAN-auto's: daar staan de zuurstofsensoren in mode 06."), "rows": []}
    return {"available": True, "reason": "", "rows": await Obd(ad).mode5()}


async def mode9(session: Any) -> dict:
    session._refuse_while_writing()
    return {"items": await Obd(session._diag()).vehicle_info_all()}


async def evap_test(session: Any, body: dict) -> dict:
    """Mode 08 TID 01 (evaporative system leak test, SAE J1979 service 08): the engine computer closes the system so it can
    be checked. Human only, engine off, standing still."""
    if body.get("confirm") is not True:
        raise ConfirmRequired(_t("Bevestig eerst de voorwaarden van de dampsysteemtest."))
    ad = session._diag()
    if not session.settings.get("allow_write"):
        raise Blocked(_t("Deze test staat uit. Zet 'Wijzigen in de auto toestaan' aan bij Instellingen."))
    if session.coding.write_lock.locked():
        raise Blocked(_t("AutoCAN schrijft al iets naar de auto. Wacht tot dat klaar is."))
    async with session.coding.write_lock:
        await _stationary(session)
        rpm = session.guard._fresh_rpm()
        if rpm is None or rpm > 0:
            raise Blocked(_t("Zet de motor uit en laat het contact aan. AutoCAN moet toerental 0 zien."))
        resps = await ad.request(DiagRequest(payload=b"\x08\x01\x00\x00\x00\x00\x00", timeout=3.0, expect_multiple=True))
        log.warning("mode 08 TID 01 (dampsysteemtest) gestart op vraag van de gebruiker")
    ok = any(not r.negative and r.payload[:2] == b"\x48\x01" for r in resps)
    return {"started": ok, "raw": [r.payload.hex(" ").upper() for r in resps]}
