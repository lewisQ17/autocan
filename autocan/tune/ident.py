"""Identify an engine/gearbox computer, read-only (docs/V4.md): only UDS 0x22 ReadDataByIdentifier on the standard
identification DIDs (names: autocan/kb/uds_info.py, ISO 14229-1 Annex C as summarised there). Never anything else:
no session change, no SecurityAccess. A DID the computer does not answer simply stays absent ("onbekend").
"""
from __future__ import annotations

from ..i18n import t as _t
import logging
from typing import Any, Awaitable, Callable

from ..core.model import AdapterError, NotConnected
from .families import apply_match
from .model import EcuIdent

log = logging.getLogger("autocan.tune.ident")

# Standard identification DIDs (F180-F1A0 range; see kb/uds_info.py). Read one by one: a computer that does not
# know one DID would otherwise refuse the whole request.
IDENT_DIDS: tuple[int, ...] = (0xF187, 0xF188, 0xF18A, 0xF18C, 0xF190, 0xF191, 0xF192, 0xF194, 0xF195, 0xF197,
                               0xF1A0)
READ_SID = 0x22


def decode_did(raw: bytes) -> str:
    """Printable ASCII (trailing NUL/space/0xFF padding removed), otherwise upper-case hex."""
    text = bytes(raw).rstrip(b"\x00\xff ").lstrip(b"\x00")
    if text and all(0x20 <= b < 0x7F for b in text):
        return text.decode("ascii").strip()
    return bytes(raw).hex().upper()


def _first(dids: dict[str, str], *keys: str) -> str | None:
    for k in keys:
        v = dids.get(k)
        if v:
            return v
    return None


def ident_from_dids(address: int, extended: bool, dids: dict[str, str]) -> EcuIdent:
    ident = EcuIdent(address=address, extended=extended, dids=dict(dids),
                     hardware=_first(dids, "F191", "F192"),
                     software=_first(dids, "F188", "F194", "F195"),
                     serial=_first(dids, "F18C"),
                     vin=_first(dids, "F190"),
                     supplier=_first(dids, "F18A"))
    return apply_match(ident)


async def identify(uds_factory: Callable[[int], Any], ecu_addr: int, *,
                   dids: tuple[int, ...] = IDENT_DIDS, timeout: float = 1.0) -> EcuIdent:
    """Read the identification of the computer at diagnostic request id `ecu_addr` (11-bit <= 0x7FF, else 29-bit).

    `uds_factory(ecu_addr)` returns an object with `async read_did(did, timeout) -> bytes` (protocols/uds.py Uds).
    Raises AdapterError (Dutch) when the computer answers none of the DIDs; NotConnected passes through."""
    if isinstance(ecu_addr, bool) or not isinstance(ecu_addr, int) or not 0 <= ecu_addr <= 0x1FFFFFFF:
        raise AdapterError(_t("Ongeldig diagnose-adres voor de motorcomputer."))
    if ecu_addr == 0x7DF or 0x18DB0000 <= ecu_addr <= 0x18DBFFFF:
        raise AdapterError(_t("Een functioneel adres (alle computers tegelijk) kan niet herkend worden; kies één computer."))
    extended = ecu_addr > 0x7FF
    uds = uds_factory(ecu_addr)
    out: dict[str, str] = {}
    errors = 0
    for did in dids:
        try:
            read: Callable[..., Awaitable[bytes]] = uds.read_did
            raw = await read(did, timeout=timeout)
        except NotConnected:
            raise
        except AdapterError as e:
            errors += 1
            log.debug("DID %04X van %X niet gelezen: %s", did, ecu_addr, e)
            continue
        out[f"{did:04X}"] = decode_did(raw)
    if not out:
        raise AdapterError(_t("Computer {ecu_addr} beantwoordt geen enkele identificatievraag. Staat het contact aan en is dit het juiste adres?", ecu_addr=format(ecu_addr, "X")))
    return ident_from_dids(ecu_addr, extended, out)


def ident_json(ident: EcuIdent) -> dict:
    return {"address": ident.address, "extended": ident.extended, "dids": dict(ident.dids),
            "hardware": ident.hardware, "software": ident.software, "serial": ident.serial, "vin": ident.vin,
            "supplier": ident.supplier, "family": ident.family, "family_confidence": ident.family_confidence,
            "key": ident.key}
