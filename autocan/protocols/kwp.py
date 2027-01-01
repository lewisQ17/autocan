"""KWP2000 (ISO 14230-3) for older modules, on CAN (ISO-TP) or K-line. Adapter-agnostic: only `adapter.request`.

Services (ISO 14230-3): 10 startDiagnosticSession (81 = standard session), 1A readEcuIdentification -> 5A option data,
18 00 FF00 readDiagnosticTroubleCodesByStatus -> 58 count (DTC[2] status)*, 14 FF00 clearDiagnosticInformation -> 54,
21 readDataByLocalIdentifier -> 61 id data.

What the two DTC bytes, the status byte and the bytes of a 21 block MEAN differs per maker and module; they are shown as raw
hex. Only identification option 0x90 (vehicle identification number, ISO 14230-3 identification option table) is named.
Over VW TP2.0 (protocols/tp20.py) the same services are used, with the session 89 of its public example and the code list asked as
18 02 FF 00 first (both forms are in use; a module that refuses one gets the other).
"""
from __future__ import annotations

from ..core.adapter import Adapter
from ..core.model import AdapterError, DiagRequest, NoData
from . import vagblocks

SESSION_STANDARD = bytes([0x10, 0x81])
SESSION_VAG = bytes([0x10, 0x89])
IDENT_OPTIONS = (0x90, 0x91, 0x92, 0x94, 0x97, 0x9B)
IDENT_NAMES = {0x90: "Chassisnummer (VIN)"}


class Kwp:
    def __init__(self, adapter: Adapter, tx_id: int, rx_id: int | None = None, bus: int = 0, extended: bool = False,
                 timeout: float = 1.0, vag: bool = False):
        self.vag = vag
        self.adapter, self.tx_id, self.rx_id, self.bus, self.extended, self.timeout = adapter, tx_id, rx_id, bus, extended, timeout

    async def request(self, payload: bytes) -> bytes:
        resps = await self.adapter.request(DiagRequest(payload=payload, tx_id=self.tx_id, rx_id=self.rx_id, bus=self.bus,
                                                       extended=self.extended, timeout=self.timeout, expect_multiple=False))
        if not resps:
            raise NoData("Geen antwoord van de module.")
        p = resps[0].payload
        if resps[0].negative:
            raise AdapterError(f"De module weigert dienst {p[1]:02X} (antwoordcode {p[2]:02X}).")
        if not p or p[0] != payload[0] + 0x40:
            raise AdapterError(f"Onverwacht antwoord van de module: {p.hex()}")
        return p

    async def start_session(self) -> bool:
        """Standard session; many modules answer without it, so a refusal is not an error."""
        try:
            await self.request(SESSION_VAG if self.vag else SESSION_STANDARD)
            return True
        except NoData:
            raise
        except AdapterError:
            return False

    async def identification(self) -> list[dict]:
        out = []
        for option in IDENT_OPTIONS:
            try:
                p = await self.request(bytes([0x1A, option]))
            except NoData:
                if option == IDENT_OPTIONS[0]:
                    raise
                continue
            except AdapterError:
                continue
            data = p[2:]
            text = data.rstrip(b"\x00 ").decode("ascii") if data and all(0x20 <= c < 0x7F for c in data.rstrip(b"\x00 ")) else None
            out.append({"id": f"{option:02X}", "name_nl": IDENT_NAMES.get(option), "hex": data.hex(" ").upper(), "text": text})
        return out

    async def dtcs(self) -> list[dict]:
        forms = (b"\x18\x02\xff\x00", b"\x18\x00\xff\x00") if self.vag else (b"\x18\x00\xff\x00",)
        for form in forms:
            try:
                p = await self.request(form)
                break
            except NoData:
                raise
            except AdapterError:
                if form is forms[-1]:
                    raise
        body = p[2:]
        return [{"code": body[i:i + 2].hex().upper(), "status": f"{body[i + 2]:02X}"} for i in range(0, len(body) - 2, 3)]

    async def clear(self) -> None:
        await self.request(b"\x14\xff\x00")

    async def block(self, local_id: int) -> dict:
        p = await self.request(bytes([0x21, local_id]))
        out = {"id": f"{local_id:02X}", "hex": p[2:].hex(" ").upper(), "bytes": list(p[2:])}
        if self.vag and len(p) > 2 and not (len(p) - 2) % 3:
            out["values"] = vagblocks.decode(p[2:])
        return out
