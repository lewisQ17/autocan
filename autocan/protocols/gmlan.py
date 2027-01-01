"""GM's own diagnosis (GMLAN, GMW3110) for Opel, Vauxhall, Chevrolet, Cadillac, Saab ... of about 2004-2015. Reading only.

Questions go over ISO-TP to 0x241-0x25F; a module answers on its request id + 0x400 and streams loose eight-byte messages on its
request id + 0x300 (the engine: 7E0 -> 7E8 and 5E8). Services used:
  3E                  tester present, without the 00 that UDS wants -> 7E
  1A id               read identification -> 5A id data
  A9 81 mask          fault codes by status mask -> loose messages `81 DTC_hi DTC_lo failure_type status`, ending with DTC 00 00 type 00
Status bits used: 1 = current, 4 = history (mask 12 = both), 3 = failed since cleared, 7 = warning lamp asked for.

Checked against public sources, not against the standard itself: the service and identifier names in Scapy's GMLAN layer
(secdev/scapy, contrib/automotive/gm/gmlan.py), the message layout, end marker and ids in two open programs (roffe/gocan gmlan.go,
PabloSoage/opendash Diagnostics.kt and Faults.kt) and a written-out Saab 9-3 network (jbsanderson92/openLAN93ng). Nothing copied.
What the failure type byte means differs per module, so it is shown as a number. Never tried on a real car.

Some of these ids are ordinary messages on some GM networks (0x242 on a Saab). `discover` therefore first listens and leaves every id
alone that the car uses itself.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable

from ..core.adapter import Adapter
from ..core.model import AdapterError, DiagRequest, NoData, NotConnected
from ..i18n import t as _t
from . import isotp

log = logging.getLogger("autocan.gmlan")

MODULE_IDS = range(0x241, 0x260)
ANSWER, STREAM = 0x400, 0x300            # offset from the request id
CURRENT_AND_HISTORY = 0x12
IDENTS = {0x97: "Naam van de module", 0xCB: "Onderdeelnummer", 0xCC: "Onderdeelnummer (basis)", 0xC1: "Softwarenummer", 0xB4: "Serienummer"}
TEXT_IDENTS = frozenset({0x97, 0xB4})
LISTEN_S = 3.0
MAX_CODES = 512
GM_MAKES = ("OPEL", "VAUXHALL", "CHEVROLET", "CADILLAC", "BUICK", "GMC", "SAAB", "HOLDEN", "PONTIAC", "SATURN", "HUMMER", "GM ", "(GM",
            "GENERAL MOTORS")


def is_gm(make: str | None) -> bool:
    return any(w in (make or "").upper() + " " for w in GM_MAKES)


def usable(adapter: Adapter) -> bool:
    """The fault codes come as loose messages on another id: that takes an adapter that hands those over."""
    return hasattr(adapter, "conversation") or hasattr(adapter, "loose")


def answer_id(tx: int) -> int:
    return tx + ANSWER if tx in MODULE_IDS else tx + 8


def stream_id(tx: int) -> int:
    return tx + STREAM if tx in MODULE_IDS else tx - 0x1F8


async def _ask(adapter: Adapter, tx: int, bus: int, payload: bytes, timeout: float) -> bytes:
    r = (await adapter.request(DiagRequest(payload, tx, answer_id(tx), False, bus, timeout, False)))[0]
    if r.negative:
        raise AdapterError(_t("De module weigert dienst {sid} (antwoordcode {nrc}).", sid=f"{r.payload[1]:02X}", nrc=f"{r.nrc:02X}"))
    return r.payload


async def _own_ids(adapter: Adapter, bus: int) -> set[int]:
    """Ids in our range that the car itself sends."""
    loop = asyncio.get_running_loop()
    heard: set[int] = set()
    if not hasattr(adapter, "conversation"):          # an ELM327 or STN chip: a second of monitoring
        await adapter.start_monitor(lambda f: heard.add(f.arb_id), bus, [(0x240, 0x7E0)])
        try:
            await asyncio.sleep(LISTEN_S)
        finally:
            await adapter.stop_monitor()
        return heard
    async with adapter.conversation(bus, set(MODULE_IDS)) as c:
        end = loop.time() + LISTEN_S
        while (left := end - loop.time()) > 0:
            if (f := await c.recv(left)) is not None:
                heard.add(f.arb_id)
    return heard


async def discover(adapter: Adapter, bus: int = 0, timeout: float = 0.1, allowed: Callable[[int], bool] = lambda _id: True) -> list[dict]:
    """[{tx_id, rx_id, extended, bus, dids, protocol, ident}] of the modules that answer; same shape as uds.discover_ecus."""
    taken = await _own_ids(adapter, bus)
    found: list[dict] = []

    async def probe(tx: int) -> None:
        try:
            await _ask(adapter, tx, bus, b"\x3e", timeout)
        except NotConnected:
            raise
        except AdapterError:
            return
        found.append({"tx_id": tx, "rx_id": answer_id(tx), "extended": False, "bus": bus, "dids": {}, "protocol": "gmlan",
                      "ident": await identification(adapter, tx, bus)})

    await asyncio.gather(*(probe(tx) for tx in MODULE_IDS if tx not in taken and allowed(tx)))
    return sorted(found, key=lambda m: m["tx_id"])


async def identification(adapter: Adapter, tx: int, bus: int = 0) -> list[dict]:
    out = []
    for ident, name in IDENTS.items():
        try:
            data = (await _ask(adapter, tx, bus, bytes([0x1A, ident]), 0.5))[2:]
        except NotConnected:
            raise
        except AdapterError:
            continue
        # part numbers are a four-byte number, names are text
        text = data.decode("ascii", "replace").strip("\x00 ") if ident in TEXT_IDENTS or len(data) != 4 else str(int.from_bytes(data, "big"))
        out.append({"id": f"1A {ident:02X}", "name_nl": name, "text": text if text.isprintable() else data.hex(" ").upper()})
    return out


async def read_dtcs(adapter: Adapter, tx: int, bus: int = 0, mask: int = CURRENT_AND_HISTORY, timeout: float = 1.0) -> list[tuple[str, int, int]]:
    """[(code, failure type, status)]. One repeat when a message of the list got lost: half a list is not shown as the list."""
    for attempt in (1, 2):
        try:
            return await _stream(adapter, tx, bus, mask, timeout)
        except _Incomplete:
            log.info("GMLAN %X: foutlijst onvolledig (poging %d)", tx, attempt)
    raise AdapterError(_t("De module stuurde haar foutlijst niet volledig. Probeer het opnieuw."))


class _Incomplete(Exception):
    pass


async def _stream(adapter: Adapter, tx: int, bus: int, mask: int, timeout: float) -> list[tuple[str, int, int]]:
    from ..kb import dtc as kb_dtc
    loop = asyncio.get_running_loop()
    answer, stream = answer_id(tx), stream_id(tx)
    out: list[tuple[str, int, int]] = []
    question = isotp.encode_single(bytes([0xA9, 0x81, mask]), 8, 0)

    def take(d: bytes) -> bool:
        """True at the end mark."""
        if len(d) < 5 or d[0] != 0x81:
            return False
        if d[1:3] == b"\0\0":
            return True
        code, ftb = kb_dtc.from_uds_bytes(bytes(d[1:4]))
        out.append((code, ftb, d[4]))
        if len(out) > MAX_CODES:
            raise AdapterError(_t("De module stuurt meer foutcodes dan mogelijk is. AutoCAN stopt met lezen."))
        return False

    if not hasattr(adapter, "conversation"):
        if any([take(d) for d in await adapter.loose(tx, question, stream, bus, min(timeout, 1.0))]):
            return out
        if out:
            raise _Incomplete
        raise NoData(_t("Geen antwoord van de module."))
    async with adapter.conversation(bus, {answer, stream}) as c:
        await c.send(tx, question)
        end = loop.time() + timeout
        while True:
            f = await c.recv(max(0.0, end - loop.time()))
            if f is None:
                if out:
                    raise _Incomplete
                raise NoData(_t("Geen antwoord van de module."))
            d = f.data
            if f.arb_id == answer:
                if len(d) >= 4 and d[1:3] == b"\x7f\xa9":
                    if d[3] != 0x78:
                        raise AdapterError(_t("De module weigert dienst {sid} (antwoordcode {nrc}).", sid="A9", nrc=f"{d[3]:02X}"))
                    end = loop.time() + 5.0
                continue
            if take(d):
                return out
            end = loop.time() + timeout


def uds_status(status: int) -> int:
    """GM's status byte in the words every other module uses: current -> failing now, history -> confirmed."""
    return (0x01 if status & 0x02 else 0) | (0x08 if status & 0x10 else 0) | (0x20 if status & 0x08 else 0) | (0x80 if status & 0x80 else 0)
