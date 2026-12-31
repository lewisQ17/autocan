"""DoIP (ISO 13400-2) as an adapter: diagnostics over Ethernet. No CAN frames, only request/response.

Message: version 0x02, inverse 0xFD, payload type (2), payload length (4), payload. Types used (ISO 13400-2 table of payload
types): 0000 generic negative acknowledge, 0001 vehicle identification request, 0004 vehicle announcement/identification
response (VIN 17, logical address 2, EID 6, GID 6, further action 1 [, sync 1]), 0005/0006 routing activation, 0007/0008
alive check, 8001 diagnostic message (source 2, target 2, UDS data), 8002 positive and 8003 negative acknowledge.
UDP and TCP port 13400.

Addressing: DiagRequest.tx_id is the logical address of one ECU; None is the functional address (option
"functional_address", default 0xE400; which value a car uses is maker specific). Tester address: option "tester" (0x0E00).
Reading only: DoIP logical addresses are maker specific, so the guard cannot tell the engine, the brakes or a functional
address from a harmless module. Until that is known every service outside READ_SIDS is refused here, whoever asks.
Not tried on a real car: only against a small server on this computer.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import struct

from ..core.adapter import Adapter, register
from ..core.model import (AdapterError, AdapterInfo, AdapterTimeout, Blocked, Capability, DiagRequest, DiagResponse, NoData,
                          NotConnected)
from ..i18n import t as _t

log = logging.getLogger("autocan.adapters.doip")

PORT = 13400
VERSION = 0x02
MAX_PAYLOAD = 1 << 20
NACK, VEHICLE_REQ, VEHICLE_RES, ACTIVATE_REQ, ACTIVATE_RES = 0x0000, 0x0001, 0x0004, 0x0005, 0x0006
ALIVE_REQ, ALIVE_RES, DIAG, DIAG_ACK, DIAG_NACK = 0x0007, 0x0008, 0x8001, 0x8002, 0x8003
ACTIVATION_OK = 0x10
READ_SIDS = frozenset({0x01, 0x02, 0x03, 0x06, 0x07, 0x09, 0x0A, 0x19, 0x1A, 0x21, 0x22, 0x23, 0x3E})
READ_SESSIONS = frozenset({0x01, 0x03})      # default and extended; never the programming or a maker's session


def is_reading(payload: bytes) -> bool:
    if payload and payload[0] == 0x10:
        return len(payload) == 2 and payload[1] & 0x7F in READ_SESSIONS
    return bool(payload) and payload[0] in READ_SIDS


async def own_network(host: str, port: int) -> str:
    """The IP address to connect to; a car hangs on a cable or the own network, never somewhere on the internet."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_loopback or ip.is_link_local or (ip.is_private and not ip.is_unspecified):
            return info[4][0]
    raise AdapterError(_t("Dit adres ligt niet op je eigen netwerk. Een auto met een netwerkkabel wel."))


def pack(kind: int, payload: bytes = b"") -> bytes:
    return struct.pack("!BBHI", VERSION, VERSION ^ 0xFF, kind, len(payload)) + payload


def unpack_header(head: bytes) -> tuple[int, int]:
    """(payload type, length); raises ValueError on a header that is not DoIP."""
    version, inverse, kind, length = struct.unpack("!BBHI", head)
    if version ^ 0xFF != inverse or length > MAX_PAYLOAD:
        raise ValueError("geen DoIP-bericht")
    return kind, length


def parse_vehicle(payload: bytes, host: str) -> dict | None:
    if len(payload) < 32:
        return None
    return {"address": host, "vin": payload[:17].decode("ascii", "replace").strip("\x00 "),
            "logical_address": int.from_bytes(payload[17:19], "big"), "eid": payload[19:25].hex(), "gid": payload[25:31].hex()}


class _Discovery(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.found: dict[str, dict] = {}

    def datagram_received(self, data: bytes, addr) -> None:
        try:
            kind, length = unpack_header(data[:8])
        except (ValueError, struct.error):
            return
        if kind == VEHICLE_RES:
            v = parse_vehicle(data[8:8 + length], addr[0])
            if v:
                self.found[addr[0]] = v


async def discover(address: str | None = None, port: int = PORT, wait: float = 1.0) -> list[dict]:
    """Vehicle identification request over UDP (broadcast, or to one address)."""
    host = address or "255.255.255.255"
    if ":" in host:
        host, p = host.rsplit(":", 1)
        port = int(p) if p.isdigit() else port
    loop = asyncio.get_running_loop()
    try:
        transport, proto = await loop.create_datagram_endpoint(_Discovery, family=socket.AF_INET,
                                                               local_addr=("0.0.0.0", 0), allow_broadcast=True)
    except OSError as e:
        raise AdapterError(_t("Zoeken op het netwerk lukt niet: {e}", e=e.strerror or e)) from e
    try:
        transport.sendto(pack(VEHICLE_REQ), (host, port))
        await asyncio.sleep(wait)
    except OSError as e:
        raise AdapterError(_t("Zoeken op het netwerk lukt niet: {e}", e=e.strerror or e)) from e
    finally:
        transport.close()
    return list(proto.found.values())


@register
class DoipAdapter(Adapter):
    kind = "doip"

    def __init__(self, address: str = "", options: dict | None = None):
        super().__init__(address, options)
        o = self.options
        self.tester = int(o.get("tester", 0x0E00))
        self.functional = int(o.get("functional_address", 0xE400))
        self.entity: int | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None
        self._inbox: asyncio.Queue = asyncio.Queue(256)
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._lost_reported

    async def connect(self) -> AdapterInfo:
        await self.close()
        self._reset_lost()
        host, _, port = self.address.partition(":")
        vin = None
        if not host:
            cars = await discover()
            if not cars:
                raise AdapterError(_t("Geen auto met DoIP gevonden op dit netwerk. Vul het adres in."))
            if len(cars) > 1:
                raise AdapterError(_t("Er zijn meerdere auto's gevonden: {adressen}. Vul het adres van jouw auto in.",
                                      adressen=", ".join(c["address"] for c in cars)))
            host, vin = cars[0]["address"], cars[0]["vin"]
        try:
            async with asyncio.timeout(5.0):
                target = await own_network(host, int(port or PORT))
                self._reader, self._writer = await asyncio.open_connection(target, int(port or PORT))
                await self._write(ACTIVATE_REQ, self.tester.to_bytes(2, "big") + bytes([0, 0, 0, 0, 0]))
                kind, p = await self._read()
        except TimeoutError as e:
            await self.close()
            raise AdapterTimeout(_t("De auto antwoordt niet op het DoIP-adres.")) from e
        except (OSError, ValueError, asyncio.IncompleteReadError) as e:
            await self.close()
            raise AdapterError(_t("Verbinden mislukt: {e}", e=e)) from e
        if kind != ACTIVATE_RES or len(p) < 5 or p[4] != ACTIVATION_OK:
            await self.close()
            code = f"{p[4]:02X}" if kind == ACTIVATE_RES and len(p) > 4 else "?"
            raise AdapterError(_t("De auto weigert de DoIP-activering (code {code}).", code=code))
        self.entity = int.from_bytes(p[2:4], "big")
        self._task = asyncio.create_task(self._receive(), name="doip-rx")
        self.info = AdapterInfo(kind=self.kind, name=f"DoIP {host}", transport="tcp", address=self.address or host,
                                protocol="DoIP (ISO 13400)", capabilities={Capability.DIAG},
                                extra={"logical_address": self.entity, "vin": vin, "notes": ["Niet getest op een echte auto."]})
        return self.info

    async def close(self) -> None:
        task, self._task = self._task, None
        writer, self._writer = self._writer, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if writer:
            writer.close()
            try:
                async with asyncio.timeout(2.0):
                    await writer.wait_closed()
            except (OSError, TimeoutError):
                pass

    async def _write(self, kind: int, payload: bytes) -> None:
        if self._writer is None:
            raise NotConnected(_t("Geen adapter verbonden."))
        self._writer.write(pack(kind, payload))
        await self._writer.drain()

    async def _read(self) -> tuple[int, bytes]:
        kind, length = unpack_header(await self._reader.readexactly(8))
        return kind, await self._reader.readexactly(length)

    async def _receive(self) -> None:
        try:
            while True:
                kind, payload = await self._read()
                if kind == ALIVE_REQ:
                    await self._write(ALIVE_RES, self.tester.to_bytes(2, "big"))
                elif kind in (DIAG, DIAG_NACK, NACK):
                    if self._inbox.full():
                        self._inbox.get_nowait()
                    self._inbox.put_nowait((kind, payload))
        except asyncio.CancelledError:
            raise
        except (OSError, ValueError, asyncio.IncompleteReadError) as e:
            self._lost(f"DoIP-verbinding weg: {e}")

    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        self._require(Capability.DIAG)
        target = self.functional if req.tx_id is None else int(req.tx_id)
        if not 0 <= target <= 0xFFFF:
            raise AdapterError(_t("Bij DoIP is een moduleadres een getal tot FFFF."))
        if not is_reading(req.payload):
            raise Blocked(_t("Via de netwerkkabel (DoIP) leest AutoCAN alleen: het is niet zeker welke module achter een adres zit."))
        sid = req.payload[0]
        async with self._lock:
            while not self._inbox.empty():
                self._inbox.get_nowait()
            try:
                await self._write(DIAG, self.tester.to_bytes(2, "big") + target.to_bytes(2, "big") + req.payload)
            except OSError as e:
                self._lost(f"DoIP-verbinding weg: {e}")
                raise NotConnected(_t("Geen adapter verbonden.")) from e
            loop = asyncio.get_running_loop()
            deadline = loop.time() + req.timeout
            out: list[DiagResponse] = []
            while (left := deadline - loop.time()) > 0:
                try:
                    kind, p = await asyncio.wait_for(self._inbox.get(), left)
                except TimeoutError:
                    break
                if kind == NACK or (kind == DIAG_NACK and p[:2] == target.to_bytes(2, "big")):
                    break
                if kind != DIAG or len(p) < 5 or p[2:4] != self.tester.to_bytes(2, "big"):
                    continue
                source, data = int.from_bytes(p[:2], "big"), bytes(p[4:])
                if req.tx_id is not None and source != target:
                    continue
                if data[0] == 0x7F and len(data) >= 3 and data[1] == sid and data[2] == 0x78:
                    deadline = loop.time() + 5.0
                    continue
                if data[0] not in ((sid + 0x40) & 0xFF, 0x7F) or (data[0] == 0x7F and data[1] != sid):
                    continue                  # a late answer to an earlier question
                # a functional answer has no CAN id the OBD screens could use as an address
                out.append(DiagResponse(None if req.tx_id is None else source, data))
                if req.tx_id is not None or not req.expect_multiple:
                    break
                deadline = min(deadline, loop.time() + 0.15)
            if not out:
                raise NoData(_t("Geen antwoord van de auto."))
            return out
