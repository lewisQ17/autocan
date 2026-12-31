"""SAE J2534-1 (version 04.04) PassThru adapter via ctypes.

Three layers:
  * `PassThru(lib)`: thin ctypes wrapper around the 04.04 API (Open/Close, Connect/Disconnect, ReadMsgs/WriteMsgs,
    Start/StopMsgFilter, Ioctl, ReadVersion, GetLastError). `lib` is a loaded DLL/so or any object with the same
    functions (tests use a Python fake).
  * `list_devices()`: installed PassThru devices. Windows: HKLM\\SOFTWARE\\PassThruSupport.04.04 (and the
    WOW6432Node view for 32-bit DLLs). Linux/macOS: JSON files in ~/.passthru/ and /usr/share/passthru/ (the
    convention of the open j2534 ports for Linux; key names vary, so several spellings are accepted).
  * `J2534Adapter`: AutoCAN adapter on a raw CAN channel (ProtocolID CAN, 11- and 29-bit). ISO-TP, the monitor,
    the listen-only default and the "heard traffic first" rule come from RawCanAdapter, exactly like GVRET and
    python-can. The ISO15765 channel + flow-control filter helpers are available on `PassThru` for callers that
    want the device to do ISO-TP itself.

Listen-only: J2534-1 has no standard silent mode. AutoCAN blocks every transmit in software until the guard allows
it (same as socketcan), but the device itself still ACKs frames on the bus. That is noted in AdapterInfo.extra.

Not tested with real J2534 hardware: only against a fake library that follows the 04.04 specification.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import ctypes
import glob
import json
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass

from ..core.adapter import Adapter, register
from ..core.model import (AdapterError, AdapterInfo, BusError, BusInfo, CanFrame, Capability, DiagRequest, DiagResponse,
                          NoData, NotConnected, Unsupported)
from .elm327 import normalise_legacy
from .raw_base import RawCanAdapter

log = logging.getLogger("autocan.adapters.j2534")

# ---- J2534-1 04.04 constants -----------------------------------------------------------------------
J1850VPW = 0x01
J1850PWM = 0x02
ISO9141 = 0x03
ISO14230 = 0x04
CAN = 0x05
ISO15765 = 0x06

FIVE_BAUD_INIT = 0x04            # Ioctl ids, J2534-1 04.04
FAST_INIT = 0x05

CAN_29BIT_ID = 0x00000100        # TxFlags / RxStatus / Connect flags
ISO15765_FRAME_PAD = 0x00000040
CAN_ID_BOTH = 0x00000800         # Connect flag: receive 11- and 29-bit ids on one channel

TX_MSG_TYPE = 0x00000001         # RxStatus: echo of our own transmit
START_OF_MESSAGE = 0x00000002    # RxStatus: ISO15765 first-frame indication (no payload yet)
TX_INDICATION = 0x00000008       # RxStatus: transmit done indication (ISO15765)

PASS_FILTER = 0x01
BLOCK_FILTER = 0x02
FLOW_CONTROL_FILTER = 0x03

CLEAR_TX_BUFFER = 0x07
CLEAR_RX_BUFFER = 0x08

STATUS_NOERROR = 0x00
ERR_TIMEOUT = 0x09
ERR_BUFFER_EMPTY = 0x10

ERROR_NAMES = {
    0x01: "ERR_NOT_SUPPORTED", 0x02: "ERR_INVALID_CHANNEL_ID", 0x03: "ERR_INVALID_PROTOCOL_ID",
    0x04: "ERR_NULL_PARAMETER", 0x05: "ERR_INVALID_IOCTL_VALUE", 0x06: "ERR_INVALID_FLAGS", 0x07: "ERR_FAILED",
    0x08: "ERR_DEVICE_NOT_CONNECTED", 0x09: "ERR_TIMEOUT", 0x0A: "ERR_INVALID_MSG",
    0x0B: "ERR_INVALID_TIME_INTERVAL", 0x0C: "ERR_EXCEEDED_LIMIT", 0x0D: "ERR_INVALID_MSG_ID",
    0x0E: "ERR_DEVICE_IN_USE", 0x0F: "ERR_INVALID_IOCTL_ID", 0x10: "ERR_BUFFER_EMPTY", 0x11: "ERR_BUFFER_FULL",
    0x12: "ERR_BUFFER_OVERFLOW", 0x13: "ERR_PIN_INVALID", 0x14: "ERR_CHANNEL_IN_USE", 0x15: "ERR_MSG_PROTOCOL_ID",
    0x16: "ERR_INVALID_FILTER_ID", 0x17: "ERR_NO_FLOW_CONTROL", 0x18: "ERR_NOT_UNIQUE",
    0x19: "ERR_INVALID_BAUDRATE", 0x1A: "ERR_INVALID_DEVICE_ID",
}

# Short Dutch hint per error code (the device's own GetLastError text is appended).
_DUTCH = {
    0x08: "Het J2534-toestel is niet aangesloten of viel weg.",
    0x0E: "Het J2534-toestel is al in gebruik door een ander programma.",
    0x14: "Dit kanaal is al in gebruik door een ander programma.",
    0x19: "Het J2534-toestel aanvaardt deze bitrate niet.",
    0x1A: "Onbekend J2534-toestel.",
    0x01: "Het J2534-toestel kan dit niet.",
}

MAX_DATA = 4128
REG_KEY = "SOFTWARE\\PassThruSupport.04.04"
REG_KEY_WOW = "SOFTWARE\\WOW6432Node\\PassThruSupport.04.04"
JSON_DIRS = ("~/.passthru", "/usr/share/passthru")
LIB_EXTS = (".dll", ".so", ".dylib")

READ_BATCH = 32
READ_TIMEOUT_MS = 20
WRITE_TIMEOUT_MS = 100


class PASSTHRU_MSG(ctypes.Structure):
    _fields_ = [("ProtocolID", ctypes.c_ulong), ("RxStatus", ctypes.c_ulong), ("TxFlags", ctypes.c_ulong),
                ("Timestamp", ctypes.c_ulong), ("DataSize", ctypes.c_ulong), ("ExtraDataIndex", ctypes.c_ulong),
                ("Data", ctypes.c_ubyte * MAX_DATA)]


class J2534Error(AdapterError):
    def __init__(self, code: int, func: str, detail: str = ""):
        self.code = code
        self.func = func
        self.detail = detail
        name = ERROR_NAMES.get(code, f"0x{code:02X}")
        hint = _DUTCH.get(code, f"J2534-fout bij {func}.")
        super().__init__(f"{hint} ({func}: {name}{': ' + detail if detail else ''})")


@dataclass(slots=True)
class RxMsg:
    arb_id: int
    data: bytes
    extended: bool
    rx_status: int
    timestamp_us: int


def _msg(protocol: int, flags: int, payload: bytes) -> PASSTHRU_MSG:
    if len(payload) > MAX_DATA:
        raise AdapterError(_t("Bericht te lang voor J2534."))
    m = PASSTHRU_MSG()
    m.ProtocolID = protocol
    m.TxFlags = flags
    m.DataSize = len(payload)
    m.ExtraDataIndex = len(payload)
    ctypes.memmove(m.Data, payload, len(payload))
    return m


class PassThru:
    """ctypes wrapper for one loaded PassThru library. Every call raises J2534Error on a non-zero status."""

    def __init__(self, lib):
        self.lib = lib

    def last_error(self) -> str:
        buf = ctypes.create_string_buffer(80)
        try:
            self.lib.PassThruGetLastError(buf)
        except Exception:  # noqa: BLE001 - error text is best effort
            return ""
        return buf.value.decode("latin-1", "replace").strip()

    def _check(self, func: str, status: int) -> None:
        if status != STATUS_NOERROR:
            raise J2534Error(int(status), func, self.last_error())

    # ---- device --------------------------------------------------------------------------------
    def open(self, name: str | None = None) -> int:
        dev = ctypes.c_ulong(0)
        arg = name.encode() if name else None
        self._check("PassThruOpen", self.lib.PassThruOpen(arg, ctypes.byref(dev)))
        return dev.value

    def close(self, dev: int) -> None:
        self._check("PassThruClose", self.lib.PassThruClose(dev))

    def read_version(self, dev: int) -> dict:
        fw, dll, api = (ctypes.create_string_buffer(80) for _ in range(3))
        self._check("PassThruReadVersion", self.lib.PassThruReadVersion(dev, fw, dll, api))
        dec = lambda b: b.value.decode("latin-1", "replace").strip()  # noqa: E731
        return {"firmware": dec(fw), "dll": dec(dll), "api": dec(api)}

    # ---- channel -------------------------------------------------------------------------------
    def connect(self, dev: int, protocol: int, flags: int, baud: int) -> int:
        chan = ctypes.c_ulong(0)
        self._check("PassThruConnect", self.lib.PassThruConnect(dev, protocol, flags, baud, ctypes.byref(chan)))
        return chan.value

    def disconnect(self, chan: int) -> None:
        self._check("PassThruDisconnect", self.lib.PassThruDisconnect(chan))

    def clear_rx(self, chan: int) -> None:
        self._check("PassThruIoctl", self.lib.PassThruIoctl(chan, CLEAR_RX_BUFFER, None, None))

    def start_filter(self, chan: int, ftype: int, mask: PASSTHRU_MSG, pattern: PASSTHRU_MSG,
                     flow: PASSTHRU_MSG | None = None) -> int:
        fid = ctypes.c_ulong(0)
        self._check("PassThruStartMsgFilter", self.lib.PassThruStartMsgFilter(
            chan, ftype, ctypes.byref(mask), ctypes.byref(pattern),
            ctypes.byref(flow) if flow is not None else None, ctypes.byref(fid)))
        return fid.value

    def stop_filter(self, chan: int, fid: int) -> None:
        self._check("PassThruStopMsgFilter", self.lib.PassThruStopMsgFilter(chan, fid))

    def start_pass_all(self, chan: int, protocol: int = CAN) -> list[int]:
        """Raw CAN: a channel receives nothing until a filter passes it. One pass-all filter per id width."""
        out = []
        for flags in (0, CAN_29BIT_ID):
            zero = bytes(4)
            out.append(self.start_filter(chan, PASS_FILTER, _msg(protocol, flags, zero), _msg(protocol, flags, zero)))
        return out

    def start_iso15765_flow(self, chan: int, tx_id: int, rx_id: int, extended: bool, pad: bool = True) -> int:
        """ISO15765 channel: flow-control filter so the device reassembles answers from rx_id and sends flow
        control on tx_id (29-bit for FCA Giorgio: tx 0x18DAxxF1 / rx 0x18DAF1xx)."""
        flags = (CAN_29BIT_ID if extended else 0) | (ISO15765_FRAME_PAD if pad else 0)
        mask = (0x1FFFFFFF if extended else 0x7FF).to_bytes(4, "big")
        return self.start_filter(chan, FLOW_CONTROL_FILTER, _msg(ISO15765, flags, mask),
                                 _msg(ISO15765, flags, rx_id.to_bytes(4, "big")),
                                 _msg(ISO15765, flags, tx_id.to_bytes(4, "big")))

    # ---- messages ------------------------------------------------------------------------------
    def read_msgs(self, chan: int, max_msgs: int = READ_BATCH, timeout_ms: int = READ_TIMEOUT_MS) -> list[RxMsg]:
        arr = (PASSTHRU_MSG * max_msgs)()
        num = ctypes.c_ulong(max_msgs)
        status = self.lib.PassThruReadMsgs(chan, arr, ctypes.byref(num), timeout_ms)
        if status not in (STATUS_NOERROR, ERR_BUFFER_EMPTY, ERR_TIMEOUT):
            self._check("PassThruReadMsgs", status)
        out = []
        for i in range(min(int(num.value), max_msgs)):
            m = arr[i]
            if m.RxStatus & (TX_MSG_TYPE | START_OF_MESSAGE | TX_INDICATION):
                continue            # echo of our own frame or an indication without payload
            size = min(int(m.DataSize), MAX_DATA)
            if size < 4:
                continue
            raw = bytes(m.Data[:size])
            out.append(RxMsg(int.from_bytes(raw[:4], "big"), raw[4:], bool(m.RxStatus & CAN_29BIT_ID),
                             int(m.RxStatus), int(m.Timestamp)))
        return out

    def write_msgs(self, chan: int, protocol: int, frames: list[tuple[int, bytes, bool]],
                   timeout_ms: int = WRITE_TIMEOUT_MS, extra_flags: int = 0) -> int:
        arr = (PASSTHRU_MSG * len(frames))()
        for i, (arb_id, data, ext) in enumerate(frames):
            arr[i] = _msg(protocol, (CAN_29BIT_ID if ext else 0) | extra_flags,
                          arb_id.to_bytes(4, "big") + bytes(data))
        num = ctypes.c_ulong(len(frames))
        self._check("PassThruWriteMsgs", self.lib.PassThruWriteMsgs(chan, arr, ctypes.byref(num), timeout_ms))
        return int(num.value)


# ---- library loading + discovery --------------------------------------------------------------------
_FUNCS = ("PassThruOpen", "PassThruClose", "PassThruConnect", "PassThruDisconnect", "PassThruReadMsgs",
          "PassThruWriteMsgs", "PassThruStartMsgFilter", "PassThruStopMsgFilter", "PassThruIoctl",
          "PassThruReadVersion", "PassThruGetLastError")


def load_library(path: str):
    """Load a PassThru DLL/so with ctypes (stdcall on Windows). Raises AdapterError in Dutch."""
    try:
        lib = ctypes.WinDLL(path) if sys.platform == "win32" else ctypes.CDLL(path)  # type: ignore[attr-defined]
    except OSError as e:
        bits = "64" if sys.maxsize > 2**32 else "32"
        raise AdapterError(_t("Kon het J2534-stuurprogramma '{path}' niet laden ({e}). Python hier is {bits}-bit; het stuurprogramma moet dezelfde bitbreedte hebben.", path=path, e=e, bits=bits)) from e
    missing = [f for f in _FUNCS if not hasattr(lib, f)]
    if missing:
        raise AdapterError(_t("'{path}' is geen J2534 04.04-stuurprogramma (ontbreekt: {v}).", path=path, v=', '.join(missing)))
    for f in _FUNCS:
        getattr(lib, f).restype = ctypes.c_long
    return lib


def _reg_devices(winreg, root_path: str, source: str) -> list[dict]:
    out = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root_path, 0, winreg.KEY_READ)
    except OSError:
        return out
    try:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{root_path}\\{sub}", 0, winreg.KEY_READ)
            except OSError:
                continue

            def val(name, default=None, key=key):
                try:
                    return winreg.QueryValueEx(key, name)[0]
                except OSError:
                    return default
            lib = val("FunctionLibrary")
            if lib:
                out.append({"name": str(val("Name", sub)), "vendor": str(val("Vendor", "") or ""),
                            "library": str(lib), "can": bool(val("CAN", 0)), "iso15765": bool(val("ISO15765", 0)),
                            "source": source})
            try:
                winreg.CloseKey(key)
            except OSError:
                pass
    finally:
        try:
            winreg.CloseKey(root)
        except OSError:
            pass
    return out


def _json_devices(dirs) -> list[dict]:
    out = []
    for d in dirs:
        for path in sorted(glob.glob(os.path.join(os.path.expanduser(d), "*.json"))):
            try:
                with open(path, encoding="utf-8") as fh:
                    cfg = json.load(fh)
            except (OSError, ValueError) as e:
                log.info("J2534-beschrijving %s onleesbaar: %s", path, e)
                continue
            if not isinstance(cfg, dict):
                continue
            lib = cfg.get("library") or cfg.get("FunctionLibrary") or cfg.get("lib") or cfg.get("path")
            if not lib:
                continue
            protos = {str(p).upper() for p in (cfg.get("protocols") or [])}
            out.append({"name": str(cfg.get("name") or cfg.get("Name") or os.path.basename(path)[:-5]),
                        "vendor": str(cfg.get("vendor") or cfg.get("Vendor") or ""), "library": str(lib),
                        "can": bool(cfg.get("CAN") or "CAN" in protos or not protos),
                        "iso15765": bool(cfg.get("ISO15765") or "ISO15765" in protos), "source": path})
    return out


def list_devices(platform: str | None = None, winreg=None, dirs=None) -> list[dict]:
    """Installed PassThru devices: [{name, vendor, library, can, iso15765, source}]. Never raises."""
    platform = platform or sys.platform
    out: list[dict] = []
    try:
        if platform == "win32":
            if winreg is None:
                import winreg as _wr  # type: ignore[import-not-found]
                winreg = _wr
            out += _reg_devices(winreg, REG_KEY, "register")
            out += _reg_devices(winreg, REG_KEY_WOW, "register (32-bit)")
        out += _json_devices(JSON_DIRS if dirs is None else dirs)
    except Exception:  # noqa: BLE001 - discovery must never break the connect screen
        log.exception("J2534-toestellen zoeken mislukt")
    seen, uniq = set(), []
    for d in out:
        k = (d["name"], d["library"])
        if k not in seen:
            seen.add(k)
            uniq.append(d)
    return uniq


def resolve_library(address: str, options: dict, devices: list[dict] | None = None) -> tuple[str, str | None]:
    """(library path, device name) for an address: a discovered device name, or a manual library path.

    Loading a library runs its code, so a path that is not a registered PassThru device is only accepted with
    options.manual_library = True, an existing file and a .dll/.so/.dylib extension."""
    devs = list_devices() if devices is None else devices
    want = str(options.get("library") or address or "").strip()
    for d in devs:
        if want in (d["name"], d["library"]):
            return d["library"], d["name"]
    if not (os.sep in want or "/" in want or want.lower().endswith(LIB_EXTS)):
        raise AdapterError(_t("J2534-toestel '{want}' is niet gevonden. Installeer het stuurprogramma van de fabrikant of kies het bestand van het stuurprogramma.", want=want))
    if not want.lower().endswith(LIB_EXTS):
        raise AdapterError(_t("Kies een J2534-stuurprogramma (.dll, .so of .dylib)."))
    if not os.path.isfile(want):
        raise AdapterError(_t("Bestand '{want}' bestaat niet.", want=want))
    if not options.get("manual_library"):
        raise AdapterError(_t("Dit stuurprogramma staat niet in de lijst van geïnstalleerde J2534-toestellen. Bevestig eerst dat je dit bestand zelf wil laden."))
    return want, None


# ---- AutoCAN adapter -------------------------------------------------------------------------------
@register
class J2534Adapter(RawCanAdapter):
    kind = "j2534"

    def __new__(cls, address: str = "", options: dict | None = None):
        """options.protocol = iso9141 / iso14230 / j1850vpw / j1850pwm gives the non-CAN channel instead."""
        if str((options or {}).get("protocol") or "").lower() in LEGACY:
            return J2534LegacyAdapter(address, options)
        return super().__new__(cls)

    def __init__(self, address: str, options: dict | None = None):
        super().__init__(address, options)
        self._pt: PassThru | None = None
        self._dev: int | None = None
        self._chan: int | None = None
        self._lock = threading.Lock()          # one PassThru call at a time (DLLs are not all thread-safe)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _call(self, fn, *a):
        with self._lock:
            return fn(*a)

    def _open_blocking(self) -> AdapterInfo:
        o = self.options
        lib_path, dev_name = resolve_library(self.address, o)
        self._pt = pt = PassThru(load_library(lib_path))
        self._dev = pt.open(o.get("device") or None)
        bitrate = int(o.get("bitrate") or 500_000)
        version: dict = {}
        try:
            version = pt.read_version(self._dev)
        except J2534Error as e:
            log.info("J2534 ReadVersion faalde: %s", e)
        self._chan = pt.connect(self._dev, CAN, CAN_ID_BOTH, bitrate)
        pt.start_pass_all(self._chan)
        try:
            pt.clear_rx(self._chan)
        except J2534Error as e:
            log.info("J2534 CLEAR_RX_BUFFER faalde: %s", e)
        listen = bool(o["listen_only"]) if o.get("listen_only") is not None else True
        name = dev_name or os.path.basename(lib_path)
        return AdapterInfo(
            kind=self.kind, name=f"J2534 {name}", transport="j2534", address=self.address,
            firmware=version.get("firmware") or None,
            buses=[BusInfo(0, "CAN (OBD 6/14)", bitrate, listen_only=listen)],
            extra={"library": lib_path, "dll_version": version.get("dll"), "api_version": version.get("api"),
                   "notes": ["Luistermodus alleen in AutoCAN: J2534 kent geen stille modus, het toestel bevestigt "
                             "nog frames op de bus.",
                             "Niet getest met echte J2534-hardware."]})

    def _close_blocking(self) -> None:
        pt, chan, dev = self._pt, self._chan, self._dev
        self._chan = self._dev = None
        if pt is None:
            return
        if chan is not None:
            try:
                self._call(pt.disconnect, chan)
            except AdapterError as e:
                log.warning("J2534 Disconnect faalde: %s", e)
        if dev is not None:
            try:
                self._call(pt.close, dev)
            except AdapterError as e:
                log.warning("J2534 Close faalde: %s", e)

    async def _open(self) -> AdapterInfo:
        self._loop = asyncio.get_running_loop()
        try:
            info = await asyncio.to_thread(self._open_blocking)
        except BaseException:
            await asyncio.to_thread(self._close_blocking)
            raise
        # passive unless the user asked otherwise: the base switches to active on the first real request/send
        self._auto_passive = {0} if self.options.get("listen_only") is None else set()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._rx_thread, daemon=True, name="autocan-j2534-rx")
        self._thread.start()
        return info

    def _rx_thread(self) -> None:
        loop, pt, chan, stop = self._loop, self._pt, self._chan, self._stop
        assert loop is not None and pt is not None and chan is not None
        reason = None
        while not stop.is_set():
            try:
                msgs = self._call(pt.read_msgs, chan, READ_BATCH, READ_TIMEOUT_MS)
            except Exception as e:  # noqa: BLE001 - device unplugged, driver failure
                if stop.is_set():
                    break
                reason = f"J2534-toestel viel weg: {e}"
                break
            if not msgs:
                time.sleep(0.002)      # let a waiting write take the lock
                continue
            now = time.time()
            for m in msgs:
                frame = CanFrame(arb_id=m.arb_id, data=m.data[:8], ts=now, bus=0, extended=m.extended, rx=True)
                try:
                    loop.call_soon_threadsafe(self._dispatch, frame)
                except RuntimeError:
                    return
        if reason and not stop.is_set():
            try:
                loop.call_soon_threadsafe(self._lost, reason)
            except RuntimeError:
                log.warning("event loop dicht; verlies niet gemeld: %s", reason)

    async def _close(self) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None:
            await asyncio.to_thread(t.join, 1.0)
        await asyncio.to_thread(self._close_blocking)

    async def _send(self, frame: CanFrame) -> None:
        pt, chan = self._pt, self._chan
        if pt is None or chan is None:
            raise NotConnected(_t("J2534-kanaal is gesloten."))
        if frame.fd or len(frame.data) > 8:
            raise AdapterError(_t("Deze J2534-verbinding kan geen CAN FD-frames zenden."))
        try:
            await asyncio.to_thread(self._call, pt.write_msgs, chan, CAN,
                                    [(frame.arb_id, frame.data, frame.extended)], WRITE_TIMEOUT_MS)
        except J2534Error as e:
            if e.code == 0x08:
                self._lost(str(e))
            raise BusError(_t("Zenden mislukt: {e}", e=e)) from e

    async def configure_bus(self, bus: int, bitrate: int | None = None, listen_only: bool | None = None,
                            fd: bool | None = None, data_bitrate: int | None = None) -> None:
        info = self._bus_info(bus)
        if bitrate is not None or fd is not None or data_bitrate is not None:
            raise Unsupported(_t("Bitrate wijzigen kan hier alleen door opnieuw te verbinden."))
        if listen_only is not None:
            info.listen_only = bool(listen_only)      # software only: J2534 has no silent mode
            self._auto_passive.discard(bus)


# ---- K-line and J1850 channels ---------------------------------------------------------------------------------------
class SBYTE_ARRAY(ctypes.Structure):
    _fields_ = [("NumOfBytes", ctypes.c_ulong), ("BytePtr", ctypes.POINTER(ctypes.c_ubyte))]


# name -> (protocol id, baud, functional OBD header, label). Headers as SAE J1979 / ISO 14230-2 (also the ELM327DS table).
LEGACY = {"iso9141": (ISO9141, 10400, "686AF1", "ISO 9141-2 (K-lijn)"),
          "iso14230": (ISO14230, 10400, "C033F1", "ISO 14230-4 KWP2000 (K-lijn)"),
          "j1850vpw": (J1850VPW, 10400, "686AF1", "SAE J1850 VPW"),
          "j1850pwm": (J1850PWM, 41600, "616AF1", "SAE J1850 PWM")}


class J2534LegacyAdapter(Adapter):
    """Request/response on a K-line or J1850 channel of the PassThru device. The device adds and checks the checksum."""
    kind = "j2534"

    def __init__(self, address: str = "", options: dict | None = None):
        super().__init__(address, options)
        self.name = str(self.options.get("protocol")).lower()
        self.protocol, self.baud, self.header, self.label = LEGACY[self.name]
        self._pt: PassThru | None = None
        self._dev: int | None = None
        self._chan: int | None = None
        self._lock = asyncio.Lock()
        self._initialised: int | None = None

    @property
    def connected(self) -> bool:
        return self._chan is not None and not self._lost_reported

    @property
    def kline(self) -> bool:
        return self.protocol == ISO14230

    def _open_blocking(self) -> str:
        lib_path, dev_name = resolve_library(self.address, self.options)
        self._pt = pt = PassThru(load_library(lib_path))
        self._dev = pt.open(self.options.get("device") or None)
        self._chan = pt.connect(self._dev, self.protocol, 0, int(self.options.get("bitrate") or self.baud))
        zero = _msg(self.protocol, 0, bytes(1))
        pt.start_filter(self._chan, PASS_FILTER, zero, _msg(self.protocol, 0, bytes(1)))
        return dev_name or os.path.basename(lib_path)

    def _init_blocking(self, target: int) -> None:
        """Wake the bus. ISO 9141-2: 5-baud init to 0x33. KWP2000: fast init with StartCommunication (81)."""
        pt, chan = self._pt, self._chan
        if self.protocol == ISO9141:
            key = (ctypes.c_ubyte * 1)(target)
            out = (ctypes.c_ubyte * 8)()
            pt._check("PassThruIoctl", pt.lib.PassThruIoctl(chan, FIVE_BAUD_INIT,
                      ctypes.byref(SBYTE_ARRAY(1, ctypes.cast(key, ctypes.POINTER(ctypes.c_ubyte)))),
                      ctypes.byref(SBYTE_ARRAY(8, ctypes.cast(out, ctypes.POINTER(ctypes.c_ubyte))))))
        elif self.protocol == ISO14230:
            first = 0xC1 if target == 0x33 else 0x81
            req, resp = _msg(self.protocol, 0, bytes([first, target, 0xF1, 0x81])), PASSTHRU_MSG()
            pt._check("PassThruIoctl", pt.lib.PassThruIoctl(chan, FAST_INIT, ctypes.byref(req), ctypes.byref(resp)))

    async def connect(self) -> AdapterInfo:
        await self.close()
        self._reset_lost()
        try:
            name = await asyncio.to_thread(self._open_blocking)
        except BaseException:
            await self.close()
            raise
        self._initialised = None
        self.info = AdapterInfo(kind=self.kind, name=f"J2534 {name}", transport="j2534", address=self.address,
                                protocol=self.label, capabilities={Capability.DIAG},
                                extra={"notes": ["Niet getest met echte J2534-hardware."]})
        return self.info

    async def close(self) -> None:
        pt, chan, dev = self._pt, self._chan, self._dev
        self._pt = self._chan = self._dev = None
        if pt is None:
            return
        for fn, handle in ((pt.disconnect, chan), (pt.close, dev)):
            if handle is not None:
                try:
                    await asyncio.to_thread(fn, handle)
                except AdapterError as e:
                    log.warning("J2534 sluiten faalde: %s", e)

    def _request_blocking(self, req: DiagRequest) -> list[DiagResponse]:
        pt, chan = self._pt, self._chan
        if pt is None or chan is None:
            raise NotConnected(_t("J2534-kanaal is gesloten."))
        target = 0x33 if req.tx_id is None else int(req.tx_id)
        if req.tx_id is not None and not (self.kline and 0 <= target <= 0xFF):
            raise Unsupported(_t("Een losse module aanspreken kan hier alleen met KWP2000 op de K-lijn."))
        if len(req.payload) > 7:
            raise Unsupported(_t("Verzoek te lang voor dit protocol (max. 7 bytes)."))
        if self.protocol in (ISO9141, ISO14230) and self._initialised != target:
            self._init_blocking(target)
            self._initialised = target
        if self.kline:
            head = bytes([(0xC0 if req.tx_id is None else 0x80) | len(req.payload), target, 0xF1])
        else:
            head = bytes.fromhex(self.header)
        pt.clear_rx(chan)
        arr = (PASSTHRU_MSG * 1)(_msg(self.protocol, 0, head + req.payload))
        num = ctypes.c_ulong(1)
        pt._check("PassThruWriteMsgs", pt.lib.PassThruWriteMsgs(chan, arr, ctypes.byref(num), WRITE_TIMEOUT_MS))
        found: dict[int, list[bytes]] = {}
        sid = req.payload[0]
        deadline = time.monotonic() + max(req.timeout, 0.2)
        while time.monotonic() < deadline:
            rx = (PASSTHRU_MSG * 8)()
            count = ctypes.c_ulong(8)
            status = pt.lib.PassThruReadMsgs(chan, rx, ctypes.byref(count), READ_TIMEOUT_MS)
            if status not in (STATUS_NOERROR, ERR_BUFFER_EMPTY, ERR_TIMEOUT):
                pt._check("PassThruReadMsgs", status)
            for i in range(min(int(count.value), 8)):
                m = rx[i]
                if m.RxStatus & (TX_MSG_TYPE | START_OF_MESSAGE | TX_INDICATION):
                    continue
                raw = bytes(m.Data[:min(int(m.DataSize), MAX_DATA)])
                skip = 4 if self.kline and raw and not raw[0] & 0x3F else 3
                data = raw[skip:]
                if not data or not (data[0] == (sid + 0x40) & 0xFF or data[:2] == bytes([0x7F, sid])):
                    continue
                if data[:1] == b"\x7f" and data[2:3] == b"\x78":
                    deadline = time.monotonic() + 5.0
                    continue
                found.setdefault(raw[2], []).append(data)
            if not int(count.value):
                time.sleep(0.005)
        if not found:
            self._initialised = None          # the link may have gone to sleep: wake it again next time
            raise NoData(_t("Geen antwoord van de auto."))
        out = []
        for source, msgs in found.items():
            out += [DiagResponse(source, p) for p in normalise_legacy(msgs)]
        return out

    async def request(self, req: DiagRequest) -> list[DiagResponse]:
        self._require(Capability.DIAG)
        async with self._lock:
            try:
                return await asyncio.to_thread(self._request_blocking, req)
            except J2534Error as e:
                if e.code == 0x08:
                    self._lost(str(e))
                raise
