"""Diagnostic addressing as written in OBDb, Torque and Car Scanner files -> CAN ids.

Facts used (all from docs/research/datasources.md and the OBDb schema https://github.com/OBDb/.schemas signals.json):
- OBDb `hdr` of 3 hex digits is an 11-bit request id (`7E0`), its `rax` the 11-bit reply id (`7E8`); without `rax` the
  conventional reply id is request + 8 (ISO 15765-4).
- OBDb 29-bit shorthand: `hdr` `DA18` = `18DA18F1` (priority 0x18, tester F1) and `rax` `18` = the module address, so the
  reply is `18DAF118`. `DB33` is the functional address (`18DB33F1`): any module may answer. A `rax` of 3 to 6 digits is
  the low part of the reply id under the command's priority; 8 digits is the whole reply id. `pri` / `tst` override
  priority and tester address.
- OBDb `eax` is the address byte in front of every frame (BMW `hdr` 6F1 `eax` 12, Toyota 750 with 40). A BMW module answers on
  600 + its own address, and its answers start with the tester (F1). Callers must ask for these with `allow_ext`, because the
  request is only right when `DiagRequest.address_ext` is filled in too.
- Torque and Car Scanner write the 29-bit header as 6 hex digits: `DA10F1` = `18DA10F1`; the reply is `18DAF110`.
Nothing here transmits: it is pure arithmetic. Unknown or unsupported forms raise `AddressError` with a Dutch reason.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace

from ..core.model import TESTER_ID_EXT, ext_reply_id

_HEX = re.compile(r"^[0-9A-Fa-f]+$")
DEFAULT_PRI = 0x18
DEFAULT_TESTER = 0xF1


class AddressError(ValueError):
    """The header cannot be used; str(e) is a Dutch sentence."""


@dataclass(frozen=True, slots=True)
class Address:
    tx_id: int
    rx_id: int | None        # None = any module may answer (functional request)
    extended: bool           # 29-bit
    functional: bool = False
    address_ext: int | None = None

    def label(self) -> str:
        w = 8 if self.extended else 3
        rx = "*" if self.rx_id is None else f"{self.rx_id:0{w}X}"
        byte = "" if self.address_ext is None else f":{self.address_ext:02X}"
        return f"{self.tx_id:0{w}X}{byte}>{rx}"


def _hexint(text: str, what: str) -> int:
    if not isinstance(text, str) or not _HEX.match(text.strip()):
        raise AddressError(f"{what} '{text}' is geen hexadecimaal getal.")
    return int(text.strip(), 16)


def resolve_obdb(hdr: str, rax: str | None = None, pri: str | None = None, tst: str | None = None,
                 eax: str | None = None, allow_ext: bool = False) -> Address:
    """OBDb command addressing -> Address. 11-bit for 3 digits, 29-bit shorthand for 4, whole id for 8."""
    if eax and allow_ext:
        byte = _hexint(eax, "Adresbyte (eax)")
        base = resolve_obdb(hdr, rax, pri, tst)
        if byte > 0xFF or base.extended or base.functional:
            raise AddressError(f"Adresbyte (eax) '{eax}' past niet bij header {hdr}.")
        return replace(base, rx_id=base.rx_id if rax else ext_reply_id(base.tx_id, byte), address_ext=byte)
    if eax:
        raise AddressError("Uitgebreide adressering (eax) wordt nog niet ondersteund; deze waarde wordt overgeslagen.")
    hdr = (hdr or "").strip().upper()
    rax = (rax or "").strip().upper() or None
    n = len(hdr)
    if n == 3:
        tx = _hexint(hdr, "Header")
        if tx > 0x7FF:
            raise AddressError(f"Header {hdr} is groter dan een 11-bit id.")
        if tx == 0x7DF:
            return Address(tx, None, False, True)
        rx = _hexint(rax, "Antwoord-adres") if rax else tx + 8
        if rx > 0x7FF:
            raise AddressError(f"Antwoord-adres {rax} is groter dan een 11-bit id.")
        return Address(tx, rx, False)
    if n == 8:
        tx = _hexint(hdr, "Header")
        return _extended(tx, rax, tx >> 24 & 0x1F or DEFAULT_PRI, tx & 0xFF)
    if n == 4:
        p = _hexint(pri, "Prioriteit") if pri else DEFAULT_PRI
        t = _hexint(tst, "Tester-adres") if tst else DEFAULT_TESTER
        if p > 0x1F or t > 0xFF:
            raise AddressError("Prioriteit of tester-adres is te groot voor een 29-bit id.")
        return _extended(p << 24 | _hexint(hdr, "Header") << 8 | t, rax, p, t)
    raise AddressError(f"Header '{hdr}' heeft een onbekende lengte (3, 4 of 8 tekens verwacht).")


def _extended(tx: int, rax: str | None, pri: int, tester: int) -> Address:
    """29-bit: tx = pri << 24 | DAxx << 8 | tester. The target address is byte 1 of the request."""
    tx &= 0x1FFFFFFF
    page = (tx >> 16) & 0xFF                 # 0xDA physical, 0xDB functional
    target = (tx >> 8) & 0xFF
    if page == 0xDB:
        return Address(tx, None, True, True)
    if rax:
        if len(rax) == 2:
            rx = pri << 24 | page << 16 | tester << 8 | _hexint(rax, "Antwoord-adres")
        elif len(rax) == 8:
            rx = _hexint(rax, "Antwoord-adres")
        elif 3 <= len(rax) <= 6:
            rx = pri << 24 | _hexint(rax, "Antwoord-adres")
        else:
            raise AddressError(f"Antwoord-adres '{rax}' heeft een onbekende lengte.")
    else:
        rx = pri << 24 | page << 16 | tester << 8 | target
    return Address(tx, rx & 0x1FFFFFFF, True)


def resolve_text(header: str | None) -> Address:
    """Header as typed in Torque / Car Scanner files: `7E0`, `DA10F1`, `18DA10F1`. Names like `TCM` are refused."""
    h = (header or "").strip().upper().removeprefix("0X")
    if not h:
        raise AddressError("Er is geen header (module-adres) opgegeven.")
    if not _HEX.match(h):
        raise AddressError(f"Header '{header}' is een naam, geen adres. Vul het adres in (bijvoorbeeld 7E0 of DA10F1).")
    if len(h) == 3:
        return resolve_obdb(h)
    if len(h) == 6:
        tx = DEFAULT_PRI << 24 | int(h, 16)
        return _extended(tx, None, DEFAULT_PRI, tx & 0xFF)
    if len(h) == 8:
        return resolve_obdb(h)
    raise AddressError(f"Header '{header}' heeft een onbekende lengte (3, 6 of 8 tekens verwacht).")


def short_form(addr: Address) -> str:
    """The shorthand a human would write (`7E0`, `DA18`)."""
    if not addr.extended:
        return f"{addr.tx_id:03X}" + ("" if addr.address_ext is None else f":{addr.address_ext:02X}")
    return f"DA{(addr.tx_id >> 8) & 0xFF:02X}" if (addr.tx_id >> 16) & 0xFF == 0xDA else f"{addr.tx_id:08X}"


def with_reply(addr: Address, rax: str | None) -> Address:
    """The same request id with an explicit reply id (WiCAN `ATCRA`, a typed "antwoord-adres"). Empty rax leaves `addr` as it is.
    11-bit modules take 3 hex digits, 29-bit modules 8. An explicit reply id also ends a functional request's "anyone may answer"."""
    r = (rax or "").strip().upper().removeprefix("0X")
    if not r:
        return addr
    if not _HEX.match(r):
        raise AddressError(f"Antwoord-adres '{rax}' is geen hexadecimaal getal.")
    if addr.extended:
        if len(r) != 8:
            raise AddressError(f"Het antwoord-adres van een 29-bit module heeft 8 tekens (bijvoorbeeld 18DAF110); '{rax}' heeft er {len(r)}.")
        return Address(addr.tx_id, int(r, 16) & 0x1FFFFFFF, True, False)
    if len(r) != 3 or int(r, 16) > 0x7FF:
        raise AddressError(f"Het antwoord-adres van een 11-bit module heeft 3 tekens, hoogstens 7FF (bijvoorbeeld 7E8); '{rax}' past niet.")
    return Address(addr.tx_id, int(r, 16), False, False, addr.address_ext)
