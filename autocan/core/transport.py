"""Concrete byte-stream transports: serial (USB + Bluetooth-classic SPP), BLE (GATT UART) and TCP.

All three share `_BufferedTransport`: received bytes land in an asyncio-side buffer (fed on the event loop,
from a reader thread via `loop.call_soon_threadsafe` for pyserial), `read()` waits on that buffer with a
timeout, and an unexpected link loss calls `on_lost(reason)` exactly once.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import sys
import threading
from typing import Any

from ..i18n import t as _t
from .model import AdapterError, AdapterTimeout, NotConnected, Unsupported
from .transport_base import Transport

log = logging.getLogger("autocan.transport")

AUTO_BAUDS: tuple[int, ...] = (38400, 115200, 500000, 9600, 230400, 2000000)
_MAX_BUFFER = 1 << 20   # 1 MiB of unread input is a runaway stream; oldest bytes are dropped


class _BufferedTransport(Transport):
    """Shared buffer / wake-up / lost-once logic."""

    def __init__(self, address: str, options: dict | None = None):
        super().__init__(address, options)
        self._buf = bytearray()
        self._event: asyncio.Event | None = None
        self._open = False
        self._closing = False
        self._lost_fired = False
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- called on the event loop ----------------------------------------------------------
    def _feed(self, data: bytes) -> None:
        if not data:
            return
        self._buf += data
        if len(self._buf) > _MAX_BUFFER:
            drop = len(self._buf) - _MAX_BUFFER
            del self._buf[:drop]
            log.warning("%s: invoerbuffer vol, %d oude bytes weggegooid", self.description, drop)
        if self._event is not None:
            self._event.set()

    def _fire_lost(self, reason: str) -> None:
        if self._closing or self._lost_fired:
            return
        self._lost_fired = True
        self._open = False
        log.warning("%s: verbinding verloren: %s", self.description, reason)
        if self._event is not None:
            self._event.set()          # wake readers so they raise NotConnected
        cb = self.on_lost
        if cb is not None:
            try:
                cb(reason)
            except Exception:  # noqa: BLE001 - a broken callback must not kill the transport
                log.exception("on_lost-callback faalde")

    def _prepare_open(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._event = asyncio.Event()
        self._buf.clear()
        self._closing = False
        self._lost_fired = False

    # ---- Transport API ---------------------------------------------------------------------
    async def read(self, max_bytes: int = 4096, timeout: float | None = None) -> bytes:
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + max(0.0, timeout)
        while True:
            if self._buf:
                n = min(max_bytes, len(self._buf))
                out = bytes(self._buf[:n])
                del self._buf[:n]
                return out
            if not self._open:
                raise NotConnected("Verbinding met de adapter is verbroken.")
            assert self._event is not None
            self._event.clear()
            if deadline is None:
                await self._event.wait()
                continue
            remaining = deadline - loop.time()
            if remaining <= 0:
                return b""
            try:
                await asyncio.wait_for(self._event.wait(), remaining)
            except asyncio.TimeoutError:
                if not self._buf:
                    if not self._open:
                        raise NotConnected("Verbinding met de adapter is verbroken.") from None
                    return b""

    def flush_input(self) -> None:
        self._buf.clear()

    @property
    def is_open(self) -> bool:
        return self._open

    # Only serial ports have a baud rate; the ELM adapter checks this before probing.
    supports_baud: bool = False

    async def set_baud(self, baud: int) -> None:
        raise Unsupported("Deze verbinding heeft geen instelbare baudrate.")


# =============================================================================================
# Serial (USB-serial bridges and Bluetooth-classic SPP ports)
# =============================================================================================
def _normalise_serial_path(path: str) -> str:
    """macOS: prefer /dev/cu.* over /dev/tty.* (tty.* blocks on open waiting for DCD)."""
    if sys.platform == "darwin" and path.startswith("/dev/tty."):
        cu = "/dev/cu." + path[len("/dev/tty."):]
        if os.path.exists(cu):
            return cu
    return path


def _looks_bluetooth(path: str) -> bool:
    p = path.lower()
    if p.startswith("/dev/rfcomm"):
        return True
    if p.startswith("/dev/cu.") or p.startswith("/dev/tty."):
        name = p.split(".", 1)[1]
        return not any(k in name for k in ("usb", "wch", "slab", "serial", "modem"))
    return False


def _default_open_timeout(path: str) -> float:
    """Opening a Bluetooth serial port connects the radio link inside open(): ~10 s on macOS and Windows. A Windows
    COM port does not say whether it is USB or Bluetooth, so it gets the long time too."""
    return 15.0 if (_looks_bluetooth(path) or path.upper().startswith(("COM", "\\\\.\\COM"))) else 8.0


_PORT_URL = re.compile(r"(?i)(socket|rfc2217)://[\w.\-]{1,253}:\d{1,5}/?")


def check_port_address(address: str) -> None:
    """pyserial also takes URLs, and some of those open files (spy://..?file=) or load other handlers. Only a serial port that is shared over the
    network is allowed, without options; everything else with :// is refused. `loop://` is the test port of pyserial and touches nothing."""
    if "://" in address and address != "loop://" and not _PORT_URL.fullmatch(address):
        raise AdapterError(_t("Dit is geen geldige poort. Kies een poort uit de lijst."))


class SerialTransport(_BufferedTransport):
    kind = "serial"
    supports_baud = True

    def __init__(self, address: str, options: dict | None = None):
        super().__init__(_normalise_serial_path(address), options)
        baud = self.options.get("baud", "auto")
        self.baud: int = AUTO_BAUDS[0] if baud in (None, "auto", "") else int(baud)
        self._ser: Any = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._write_lock = asyncio.Lock()

    @property
    def description(self) -> str:
        kind = "Bluetooth (SPP)" if _looks_bluetooth(self.address) else "USB-serieel"
        if self.address.upper().startswith("COM"):
            kind = "Serieel"
        return f"{kind} {self.address} @ {self.baud}"

    def _open_blocking(self) -> Any:
        import serial  # pyserial
        check_port_address(self.address)
        kwargs: dict[str, Any] = dict(baudrate=self.baud, bytesize=8, parity="N", stopbits=1, timeout=0.05,
                                      write_timeout=2.0, rtscts=False, dsrdtr=False, xonxoff=False)
        if "://" in self.address:            # pyserial URL handlers: rfc2217://, socket://, loop:// (tests)
            return serial.serial_for_url(self.address, **kwargs)
        if os.name == "posix":
            kwargs["exclusive"] = True
        return serial.Serial(port=self.address, **kwargs)

    async def open(self) -> None:
        if self._open:
            return
        self._prepare_open()
        # Bluetooth SPP ports set up the radio link inside open(); that can take ~10 s on macOS.
        timeout = float(self.options.get("open_timeout", _default_open_timeout(self.address)))
        loop = asyncio.get_running_loop()
        fut = loop.run_in_executor(None, self._open_blocking)
        try:
            self._ser = await asyncio.wait_for(asyncio.shield(fut), timeout)
        except asyncio.TimeoutError as e:
            fut.add_done_callback(_close_late_open)       # the thread may still open the port later
            raise AdapterTimeout(f"Poort {self.address} opent niet binnen {timeout:.0f} s. "
                                 "Is het Bluetooth-toestel gekoppeld en in de buurt?") from e
        except asyncio.CancelledError:
            fut.add_done_callback(_close_late_open)       # Disconnect/teardown cancelled open(): do not leak the port
            raise
        except Exception as e:  # noqa: BLE001 - pyserial raises SerialException/OSError/ValueError
            raise AdapterError(_serial_error_text(self.address, e)) from e
        self._stop.clear()
        self._open = True
        self._thread = threading.Thread(target=self._reader, name=f"serial-rx {self.address}", daemon=True)
        self._thread.start()
        log.info("geopend: %s", self.description)

    def _reader(self) -> None:
        ser = self._ser
        loop = self._loop
        assert loop is not None
        while not self._stop.is_set():
            try:
                n = ser.in_waiting
                data = ser.read(n if n > 0 else 1)
            except Exception as e:  # noqa: BLE001 - SerialException, OSError, TypeError on unplug (macOS)
                if self._stop.is_set():
                    return
                reason = f"Seriële poort {self.address} weggevallen ({type(e).__name__}: {e})."
                log.debug("serial reader stops: %r", e)
                try:
                    loop.call_soon_threadsafe(self._fire_lost, reason)
                except RuntimeError:
                    log.debug("event loop already closed; lost-event dropped")
                return
            if data:
                try:
                    loop.call_soon_threadsafe(self._feed, data)
                except RuntimeError:
                    return

    async def write(self, data: bytes) -> None:
        if not self._open or self._ser is None:
            raise NotConnected("Verbinding met de adapter is verbroken.")
        async with self._write_lock:
            try:
                await asyncio.wait_for(asyncio.to_thread(self._write_blocking, data), 3.0)
            except asyncio.TimeoutError as e:
                raise AdapterTimeout("Schrijven naar de seriële poort duurt te lang.") from e
            except Exception as e:  # noqa: BLE001
                reason = f"Schrijven naar {self.address} mislukt ({type(e).__name__}: {e})."
                self._fire_lost(reason)
                raise NotConnected("Verbinding met de adapter is verbroken.") from e

    def _write_blocking(self, data: bytes) -> None:
        self._ser.write(data)
        self._ser.flush()

    async def set_baud(self, baud: int) -> None:
        if self._ser is None:
            self.baud = int(baud)
            return

        def _apply() -> None:
            self._ser.baudrate = int(baud)
            self._ser.reset_input_buffer()

        try:
            await asyncio.wait_for(asyncio.to_thread(_apply), 2.0)
        except asyncio.TimeoutError as e:
            raise AdapterTimeout("Baudrate wijzigen duurt te lang.") from e
        except Exception as e:  # noqa: BLE001
            raise AdapterError(f"Baudrate {baud} wordt niet ondersteund door deze poort ({e}).") from e
        self.baud = int(baud)
        self.flush_input()

    async def close(self) -> None:
        self._closing = True
        self._open = False
        self._stop.set()
        ser, self._ser = self._ser, None
        if ser is not None:
            def _close_blocking() -> None:
                try:
                    if hasattr(ser, "cancel_read"):
                        ser.cancel_read()
                except Exception:  # noqa: BLE001
                    log.debug("cancel_read failed", exc_info=True)
                ser.close()
            try:
                await asyncio.wait_for(asyncio.to_thread(_close_blocking), 3.0)
            except Exception:  # noqa: BLE001 - closing must never raise
                log.warning("poort %s sloot niet netjes", self.address, exc_info=True)
        th, self._thread = self._thread, None
        if th is not None and th.is_alive():
            await asyncio.to_thread(th.join, 1.5)
        if self._event is not None:
            self._event.set()


def _close_late_open(fut: "asyncio.Future[Any]") -> None:
    """A port that finished opening after we gave up must not stay open (it would block the next try)."""
    if fut.cancelled() or fut.exception() is not None:
        return
    try:
        fut.result().close()
    except Exception:  # noqa: BLE001 - best effort cleanup
        log.debug("late serial close failed", exc_info=True)


def _serial_error_text(path: str, e: Exception) -> str:
    msg = str(e)
    low = msg.lower()
    if "permission" in low or "access is denied" in low or "errno 13" in low:
        return f"Geen toegang tot poort {path}. Geef dit programma toegang (Linux: groep 'dialout')."
    # pyserial with exclusive=True: "Could not exclusively lock port X: [Errno 11] Resource temporarily unavailable"
    # (Linux; macOS says Errno 35). Older/other paths say "Device or resource busy" (Errno 16) or "in use".
    if ("busy" in low or "errno 16" in low or "in use" in low or "exclusively" in low
            or "temporarily unavailable" in low or "errno 11" in low or "errno 35" in low):
        return f"Poort {path} is bezet door een ander programma. Sluit dat eerst."
    # Windows, outgoing Bluetooth COM port of a device that is off / out of range: OSError 121 "semaphore timeout"
    if "semaphore" in low or "winerror 121" in low or "winerror 1167" in low:
        return (f"Poort {path} reageert niet. Staat de adapter aan, zit hij in de OBD-poort en is hij gekoppeld "
                "in de Bluetooth-instellingen?")
    if "no such file" in low or "could not open port" in low or "filenotfound" in low or "errno 2" in low:
        return f"Poort {path} bestaat niet (meer). Steek de adapter in of koppel hem opnieuw."
    return f"Poort {path} kan niet geopend worden: {msg}"


# =============================================================================================
# Bluetooth Low Energy (GATT "UART" profiles)
# =============================================================================================
def _u16(x: int) -> str:
    return f"0000{x:04x}-0000-1000-8000-00805f9b34fb"


# (service, notify characteristic, write characteristic). The same UUID for notify and write means one
# bidirectional characteristic.
# Sources:
#  - FFF0/FFF1(notify)/FFF2(write): OBDLink CX adapter notes, support.obdlink.com/support/solutions/articles/
#    43000746707 ; also used by most "ELM327 BLE" clones (Veepeak OBDCheck BLE, Konnwei KW902/KW903 BLE).
#  - FFE0/FFE1 (single notify+write char, HM-10/CC254x "transparent UART"): common cheap ELM327 BLE clones;
#    listed as a candidate service in forum.arduino.cc/t/obdii-elm327-mini-and-esp32-dev-module.../1464766
#  - 18F0/2AF0(notify)/2AF1(write): Vgate iCar Pro BLE 4.0 / vLinker BLE (listed in the same forum thread).
#  - E7810A71-73AE-499D-8C15-FAA9AEF0C3F2 / BEF8D6C9-9C21-4C9E-B632-BD58C1009F9F: vLinker MC+/FS BLE and
#    "IOS-Vlink" (single bidirectional char). Not found in public docs; taken from the project brief and
#    community app configs. Unknown devices fall back to the generic GATT scan below.
#  - 6E400001/6E400003(notify)/6E400002(write): Nordic UART Service (NUS), used by ESP32/nRF DIY dongles.
#  - 49535343-FE7D-4AE5-8FA9-9FAFD205E455 with notify 49535343-1E4D-4BD9-BA61-23C647249616 and write
#    49535343-8841-43F4-A8D4-ECBE34729BB3: the "Transparent UART" service of Microchip/ISSC BLE modules (BM70, IS1678,
#    RN4870). These UUIDs are as commonly published for the ISSC transparent-UART service; they were NOT checked against
#    the Microchip datasheet (nobody here opened it), so treat them as unverified.
#    That service has more characteristics (e.g. 49535343-ACA3-481C-91EC-D85E28A60318 for firmware update), so the
#    generic fallback could pick the wrong one: it is listed explicitly. Whether a given OBD dongle uses it is not
#    verified here; the generic scan is the safety net.
BLE_PROFILES: list[tuple[str, str, str, str]] = [
    ("FFF0", _u16(0xFFF0), _u16(0xFFF1), _u16(0xFFF2)),
    ("FFE0", _u16(0xFFE0), _u16(0xFFE1), _u16(0xFFE1)),
    ("18F0", _u16(0x18F0), _u16(0x2AF0), _u16(0x2AF1)),
    ("vLinker", "e7810a71-73ae-499d-8c15-faa9aef0c3f2", "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
     "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f"),
    ("NUS", "6e400001-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
     "6e400002-b5a3-f393-e0a9-e50e24dcca9e"),
    ("ISSC", "49535343-fe7d-4ae5-8fa9-9fafd205e455", "49535343-1e4d-4bd9-ba61-23c647249616",
     "49535343-8841-43f4-a8d4-ecbe34729bb3"),
]
KNOWN_BLE_SERVICES = {p[1] for p in BLE_PROFILES}
# Services that are never a data UART (generic access/attribute, device info, battery, DFU, ...).
_SKIP_SERVICES = {_u16(0x1800), _u16(0x1801), _u16(0x180A), _u16(0x180F), _u16(0xFE59),
                  "8ec90001-f315-4f60-9fb8-838830daea50"}


def _norm_uuid(u: str) -> str:
    u = u.strip().lower()
    if len(u) == 4:
        return _u16(int(u, 16))
    if len(u) == 8:
        return f"{u}-0000-1000-8000-00805f9b34fb"
    return u


class BleTransport(_BufferedTransport):
    kind = "ble"

    def __init__(self, address: str, options: dict | None = None):
        super().__init__(address, options)
        self._client: Any = None
        self._write_char: Any = None
        self._notify_char: Any = None
        self._with_response = False
        self._chunk = 20
        self.profile: str | None = None
        self._write_lock = asyncio.Lock()

    @property
    def description(self) -> str:
        prof = f", profiel {self.profile}" if self.profile else ""
        return f"Bluetooth LE {self.address}{prof}"

    async def open(self) -> None:
        if self._open:
            return
        self._prepare_open()
        try:
            from bleak import BleakClient
            from bleak.exc import BleakError
        except ImportError as e:  # pragma: no cover - dependency is declared
            raise Unsupported("Bluetooth LE-ondersteuning (bleak) is niet geïnstalleerd.") from e
        from .discovery import BLE_BLOCKED_NL, mac_ble_allowed
        if not await asyncio.to_thread(mac_ble_allowed):
            raise AdapterError(BLE_BLOCKED_NL)
        timeout = float(self.options.get("ble_timeout", 15.0))
        client = BleakClient(self.address, disconnected_callback=self._on_disconnect, timeout=timeout)
        self._client = client
        try:
            await asyncio.wait_for(client.connect(), timeout + 2.0)
        except asyncio.CancelledError:
            await asyncio.shield(self._safe_disconnect())   # cancelled by Disconnect: do not leave the link up
            raise
        except asyncio.TimeoutError as e:
            await self._safe_disconnect()
            raise AdapterTimeout(f"Bluetooth LE-adapter {self.address} antwoordt niet binnen "
                                 f"{timeout:.0f} s. Staat hij aan en in de buurt?") from e
        except BleakError as e:
            await self._safe_disconnect()
            raise AdapterError(_ble_error_text(self.address, e)) from e
        except Exception as e:  # noqa: BLE001 - OS-level errors (permission, adapter off)
            await self._safe_disconnect()
            raise AdapterError(_ble_error_text(self.address, e)) from e
        try:
            self._select_chars(client)
            await asyncio.wait_for(client.start_notify(self._notify_char, self._on_notify), 5.0)
        except asyncio.CancelledError:
            await asyncio.shield(self._safe_disconnect())
            raise
        except AdapterError:
            await self._safe_disconnect()
            raise
        except Exception as e:  # noqa: BLE001
            await self._safe_disconnect()
            raise AdapterError(f"Bluetooth LE-adapter gevonden, maar meldingen inschakelen mislukt: {e}") from e
        self._open = True
        log.info("geopend: %s (notify %s, write %s, %d B/stuk, %s)", self.description,
                 self._notify_char.uuid, self._write_char.uuid, self._chunk,
                 "met bevestiging" if self._with_response else "zonder bevestiging")

    def _select_chars(self, client: Any) -> None:
        services = client.services
        o = self.options
        svc_o = o.get("ble_service")
        wr_o = o.get("ble_write_char")
        nt_o = o.get("ble_notify_char")

        def find_char(uuid: str, svc_uuid: str | None) -> Any:
            uuid = _norm_uuid(uuid)
            for s in services:
                if svc_uuid and s.uuid.lower() != svc_uuid:
                    continue
                for c in s.characteristics:
                    if c.uuid.lower() == uuid:
                        return c
            return None

        notify = write = None
        if wr_o or nt_o:
            svc = _norm_uuid(svc_o) if svc_o else None
            notify = find_char(nt_o or wr_o, svc)
            write = find_char(wr_o or nt_o, svc)
            self.profile = "handmatig"
        if notify is None or write is None:
            present = {s.uuid.lower() for s in services}
            for name, svc, nt, wr in BLE_PROFILES:
                if svc_o and _norm_uuid(svc_o) != svc:
                    continue
                if svc in present:
                    notify, write = find_char(nt, svc), find_char(wr, svc)
                    if notify is not None and write is not None:
                        self.profile = name
                        break
        if notify is None or write is None:
            # Generic: first service that has a notify/indicate char and a write char.
            for s in services:
                if s.uuid.lower() in _SKIP_SERVICES:
                    continue
                if svc_o and s.uuid.lower() != _norm_uuid(svc_o):
                    continue
                n = next((c for c in s.characteristics
                          if {"notify", "indicate"} & set(c.properties)), None)
                w = next((c for c in s.characteristics
                          if {"write", "write-without-response"} & set(c.properties)), None)
                if n is not None and w is not None:
                    notify, write = n, w
                    self.profile = f"generiek {s.uuid[:8]}"
                    break
        if notify is None or write is None:
            raise Unsupported("Dit Bluetooth LE-toestel heeft geen seriële (UART) dienst. "
                              "Is het wel een OBD-adapter?")
        props = set(write.properties)
        pref = self.options.get("ble_write_response")
        if pref is None:
            self._with_response = "write" in props
        else:
            self._with_response = (bool(pref) and "write" in props) or "write-without-response" not in props
        mtu = 0
        try:
            mtu = int(getattr(client, "mtu_size", 0) or 0)
        except Exception:  # noqa: BLE001 - some backends raise before MTU exchange
            log.debug("mtu_size unavailable", exc_info=True)
        chunk = mtu - 3 if mtu > 23 else 20
        if not self._with_response:
            mw = getattr(write, "max_write_without_response_size", 0) or 0
            if mw >= 20:
                chunk = min(chunk, mw) if mtu > 23 else mw
        self._chunk = max(20, min(chunk, 512))
        self._notify_char, self._write_char = notify, write

    def _on_notify(self, _char: Any, data: bytearray) -> None:
        # bleak calls this on the event loop
        self._feed(bytes(data))

    def _on_disconnect(self, _client: Any) -> None:
        loop = self._loop
        if loop is None:
            return
        try:
            loop.call_soon_threadsafe(self._fire_lost, "Bluetooth LE-verbinding verbroken.")
        except RuntimeError:
            log.debug("event loop closed during BLE disconnect")

    async def write(self, data: bytes) -> None:
        if not self._open or self._client is None:
            raise NotConnected("Verbinding met de adapter is verbroken.")
        async with self._write_lock:
            for i in range(0, len(data), self._chunk):
                part = data[i:i + self._chunk]
                try:
                    await asyncio.wait_for(
                        self._client.write_gatt_char(self._write_char, part, response=self._with_response), 3.0)
                except asyncio.TimeoutError as e:
                    raise AdapterTimeout("Schrijven naar de Bluetooth LE-adapter duurt te lang.") from e
                except Exception as e:  # noqa: BLE001 - BleakError / OSError
                    if self._client is not None and not self._client.is_connected:
                        self._fire_lost("Bluetooth LE-verbinding verbroken.")
                        raise NotConnected("Verbinding met de adapter is verbroken.") from e
                    raise AdapterError(f"Schrijven via Bluetooth LE mislukt: {e}") from e

    async def _safe_disconnect(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return
        try:
            await asyncio.wait_for(client.disconnect(), 5.0)
        except Exception:  # noqa: BLE001 - best effort
            log.debug("BLE disconnect failed", exc_info=True)

    async def close(self) -> None:
        self._closing = True
        self._open = False
        client = self._client
        if client is not None and self._notify_char is not None:
            try:
                if client.is_connected:
                    await asyncio.wait_for(client.stop_notify(self._notify_char), 2.0)
            except Exception:  # noqa: BLE001 - best effort
                log.debug("stop_notify failed", exc_info=True)
        await self._safe_disconnect()
        if self._event is not None:
            self._event.set()


def _ble_error_text(address: str, e: Exception) -> str:
    low = str(e).lower()
    if "not found" in low or "was not found" in low:
        return f"Bluetooth LE-adapter {address} niet gevonden. Staat hij aan en is hij niet met een ander toestel verbonden?"
    if "unauthorized" in low or "permission" in low or "denied" in low:
        return "Geen toestemming voor Bluetooth. Geef dit programma Bluetooth-toegang in de systeeminstellingen."
    if "powered off" in low or "turned off" in low or "no bluetooth adapters" in low:
        return "Bluetooth staat uit op deze computer. Zet Bluetooth aan."
    return f"Verbinden met Bluetooth LE-adapter {address} mislukt: {e}"


# =============================================================================================
# TCP (WiFi ELM327, GVRET over TCP, local emulators)
# =============================================================================================
def parse_host_port(address: str, default_port: int = 35000) -> tuple[str, int]:
    a = address.strip()
    for prefix in ("tcp://", "socket://"):
        if a.lower().startswith(prefix):
            a = a[len(prefix):]
    if a.startswith("["):                       # [ipv6]:port
        host, _, rest = a[1:].partition("]")
        port = int(rest[1:]) if rest.startswith(":") and rest[1:] else default_port
        return host, port
    if a.count(":") == 1:
        host, port_s = a.split(":")
        return host, int(port_s) if port_s else default_port
    return a, default_port


class TcpTransport(_BufferedTransport):
    kind = "tcp"

    def __init__(self, address: str, options: dict | None = None):
        super().__init__(address, options)
        try:
            self.host, self.port = parse_host_port(address, int(self.options.get("port", 35000)))
        except ValueError as e:
            raise AdapterError(f"Ongeldig netwerkadres '{address}'. Gebruik host:poort, bv. 192.168.0.10:35000.") from e
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._task: asyncio.Task | None = None

    @property
    def description(self) -> str:
        return f"WiFi/TCP {self.host}:{self.port}"

    async def open(self) -> None:
        if self._open:
            return
        self._prepare_open()
        timeout = float(self.options.get("timeout", 5.0))
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout)
        except asyncio.TimeoutError as e:
            raise AdapterTimeout(f"Geen verbinding met {self.host}:{self.port} binnen {timeout:.0f} s. "
                                 "Zit je op het WiFi-netwerk van de adapter?") from e
        except ConnectionRefusedError as e:
            raise AdapterError(f"{self.host}:{self.port} weigert de verbinding. Klopt de poort? Veel WiFi-adapters "
                               "nemen maar één verbinding tegelijk: sluit dan de app op je telefoon.") from e
        except OSError as e:
            raise AdapterError(f"Geen verbinding met {self.host}:{self.port}: {e.strerror or e}") from e
        sock = self._writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                for opt, val in (("TCP_KEEPIDLE", 10), ("TCP_KEEPALIVE", 10), ("TCP_KEEPINTVL", 5),
                                 ("TCP_KEEPCNT", 3)):
                    if hasattr(socket, opt):
                        sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, opt), val)
            except OSError:
                log.debug("socket options not applied", exc_info=True)
        self._open = True
        self._task = asyncio.create_task(self._rx_loop(), name=f"tcp-rx {self.host}:{self.port}")
        log.info("geopend: %s", self.description)

    async def _rx_loop(self) -> None:
        assert self._reader is not None
        try:
            while True:
                data = await self._reader.read(4096)
                if not data:
                    self._fire_lost(f"{self.host}:{self.port} sloot de verbinding.")
                    return
                self._feed(data)
        except asyncio.CancelledError:
            raise
        except (OSError, asyncio.IncompleteReadError) as e:
            self._fire_lost(f"Netwerkverbinding met {self.host}:{self.port} verbroken ({e}).")

    async def write(self, data: bytes) -> None:
        w = self._writer
        if not self._open or w is None:
            raise NotConnected("Verbinding met de adapter is verbroken.")
        try:
            w.write(data)
            await asyncio.wait_for(w.drain(), 3.0)
        except asyncio.TimeoutError as e:
            raise AdapterTimeout("Schrijven naar de netwerkadapter duurt te lang.") from e
        except (OSError, RuntimeError) as e:
            self._fire_lost(f"Netwerkverbinding met {self.host}:{self.port} verbroken ({e}).")
            raise NotConnected("Verbinding met de adapter is verbroken.") from e

    async def close(self) -> None:
        self._closing = True
        self._open = False
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, 2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            except Exception:  # noqa: BLE001
                log.debug("tcp rx task ended with error", exc_info=True)
        w, self._writer = self._writer, None
        self._reader = None
        if w is not None:
            try:
                w.close()
                await asyncio.wait_for(w.wait_closed(), 2.0)
            except Exception:  # noqa: BLE001 - peer may already be gone
                log.debug("tcp close", exc_info=True)
        if self._event is not None:
            self._event.set()


# =============================================================================================
def make_transport(transport: str, address: str, options: dict | None = None) -> Transport:
    """transport: "serial" (also "bluetooth"/"spp" = Bluetooth-classic serial port), "ble", "tcp"/"wifi"."""
    t = (transport or "").strip().lower()
    opts = dict(options or {})
    if t in ("serial", "bluetooth", "spp", "usb"):
        return SerialTransport(address, opts)
    if t in ("ble", "bluetooth-le", "btle"):
        return BleTransport(address, opts)
    if t in ("tcp", "wifi", "net"):
        return TcpTransport(address, opts)
    raise Unsupported(f"Onbekend verbindingstype '{transport}'. Kies serieel, BLE of TCP.")


def guess_transport(address: str) -> str:
    """Best-effort transport for an address without explicit type."""
    a = address.strip()
    if a.lower().startswith(("tcp://", "socket://")):
        return "tcp"
    if a.startswith("/dev/") or a.upper().startswith("COM"):
        return "serial"
    parts = a.split(":")
    if len(parts) == 6 and all(len(p) == 2 for p in parts):
        return "ble"                                   # MAC address (Linux/Windows BLE)
    if len(a) == 36 and a.count("-") == 4:
        return "ble"                                   # CoreBluetooth UUID (macOS)
    if ":" in a or a.replace(".", "").isdigit():
        return "tcp"
    return "serial"
