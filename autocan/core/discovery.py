"""Find adapters: serial ports (USB + Bluetooth-classic SPP), BLE dongles, python-can interfaces, presets.

`discover()` never raises: every source has its own timeout, and a failing source yields an empty list
plus a Dutch note in `result["notes"][source]`.
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
import re
import sys
import threading
from typing import Any

from .transport import KNOWN_BLE_SERVICES

log = logging.getLogger("autocan.discovery")

# USB VID -> (chip, kind_guess, Dutch hint). Sources: VIDs from the usb.ids registry (linux-usb.org/usb.ids):
# 0403 FTDI, 1A86 QinHeng (CH340/CH9102), 10C4 Silicon Labs (CP210x), 067B Prolific (PL2303), 0483 STMicro,
# 303A Espressif, 16C0 Van Ooijen (Teensy), 2341 Arduino, 1D50 OpenMoko (candleLight/gs_usb), 16D0 MCS (CANable).
_VID_HINTS: dict[int, tuple[str, str | None, str]] = {
    0x0403: ("FTDI", "elm327", "USB-serieel (FTDI) — typisch ELM327/OBDLink/vLinker met kabel"),
    0x1A86: ("CH340/CH9102", "elm327", "USB-serieel (CH340) — typisch ELM327-kabel; kan ook een ESP32 zijn"),
    0x10C4: ("CP210x", "elm327", "USB-serieel (CP210x) — ELM327-kabel of ESP32-bord (ESP32RET)"),
    0x067B: ("PL2303", "elm327", "USB-serieel (PL2303) — oudere ELM327-kabel"),
    0x303A: ("ESP32 USB", "gvret", "ESP32 met eigen USB — waarschijnlijk ESP32RET (GVRET)"),
    0x16C0: ("Teensy", "gvret", "Teensy — Flipper CAN3-lite (Teensy 4.1) of andere GVRET-firmware"),
    0x2341: ("Arduino", "gvret", "Arduino-bord — mogelijk GVRET-firmware"),
}
# (vid, pid) -> override
_VIDPID_HINTS: dict[tuple[int, int], tuple[str, str | None, str]] = {
    (0x0483, 0x5740): ("STM32 VCP", "gvret", "STM32 virtuele COM-poort — Flipper CAN3 / GVRET-adapter"),
    (0x0403, 0x6015): ("FTDI FT231X", "elm327", "FTDI FT231X — o.a. OBDLink SX/EX (USB)"),
    (0x16D0, 0x117E): ("CANable slcan", "pythoncan", "CANable (slcan) — gebruik python-can, interface 'slcan'"),
    (0x1D50, 0x606F): ("candleLight", "pythoncan", "candleLight (gs_usb) — gebruik python-can"),
}
# Text in product/description that identifies the adapter better than the VID.
_NAME_HINTS: list[tuple[str, str | None, str]] = [
    ("obdlink", "elm327", "OBDLink (STN-chip)"),
    ("vlinker", "elm327", "vLinker (ELM327-compatibel)"),
    ("scantool", "elm327", "OBDLink/ScanTool (STN-chip)"),
    ("elm327", "elm327", "ELM327"),
    ("obd", "elm327", "OBD-adapter (ELM327)"),
    ("flipper", "gvret", "Flipper (CAN3 / GVRET)"),
    ("gvret", "gvret", "GVRET-adapter"),
    ("macchina", "gvret", "Macchina M2 (GVRET)"),
]
# Bluetooth names (classic SPP ports and BLE adverts), lowercase substring match.
_BT_NAME_HINTS: list[tuple[str, str]] = [
    ("obdlink", "OBDLink"), ("vlinker", "vLinker"), ("v-link", "Vgate vLinker/iCar"),
    ("ios-vlink", "Vgate vLinker (iOS)"), ("android-vlink", "Vgate vLinker"), ("vgate", "Vgate"),
    ("icar", "Vgate iCar"), ("veepeak", "Veepeak"), ("konnwei", "KONNWEI"), ("kw9", "KONNWEI"),
    ("viecar", "Viecar"), ("obdii", "ELM327"), ("obd2", "ELM327"), ("obd", "ELM327"), ("elm", "ELM327"),
    ("carly", "Carly"), ("lelink", "LELink"), ("thinkcar", "Thinkcar"), ("bafx", "BAFX"),
]
_SERIAL_SKIP = ("bluetooth-incoming-port", "debug-console", "wlan-debug", "/dev/ttys0", "airpods")


def _hex(x: int | None) -> str | None:
    return f"{x:04x}" if x is not None else None


def _bt_hint(name: str) -> str | None:
    low = name.lower()
    for key, label in _BT_NAME_HINTS:
        if key in low:
            return label
    # Short names "CX" / "MX+" (OBDLink) only as whole name
    if low.strip() in ("cx", "mx+", "mx", "lx", "ex"):
        return "OBDLink"
    return None


def _serial_entry(p: Any) -> dict | None:
    path = p.device
    low = (path or "").lower()
    if not path or any(s in low for s in _SERIAL_SKIP):
        return None
    if sys.platform == "darwin" and low.startswith("/dev/tty."):
        return None                           # the matching /dev/cu.* is listed too; cu never blocks on DCD
    vid, pid = getattr(p, "vid", None), getattr(p, "pid", None)
    if vid is None and re.fullmatch(r"/dev/tty(S|AMA|O|mxc|THS)\d+", path) and "bluetooth" not in str(p.description).lower():
        return None                           # a port on the board itself; a Linux computer lists dozens, connected or not. Typing the address still works
    text = " ".join(str(x) for x in (p.description, getattr(p, "product", None),
                                     getattr(p, "manufacturer", None), path) if x)
    tl = text.lower()
    hint: str | None = None
    kind: str | None = None
    if vid is not None:
        if (vid, pid) in _VIDPID_HINTS:
            _, kind, hint = _VIDPID_HINTS[(vid, pid)]
        elif vid in _VID_HINTS:
            _, kind, hint = _VID_HINTS[vid]
        for key, k, h in _NAME_HINTS:
            if key in tl:
                kind, hint = k, f"{h} — {hint}" if hint else h
                break
    else:
        # No USB ids: Bluetooth-classic SPP port (macOS /dev/cu.<name>, Linux rfcomm, Windows 'Standard Serial over Bluetooth').
        bt = _bt_hint(path.rsplit("/", 1)[-1]) or (_bt_hint(text) if "bluetooth" in tl else None)
        if bt:
            kind, hint = "elm327", f"Bluetooth (klassiek) — {bt}. Eerst koppelen in de Bluetooth-instellingen."
        elif "bluetooth" in tl or low.startswith("/dev/rfcomm"):
            hint = "Bluetooth seriële poort"
        else:
            hint = "Seriële poort"
    desc = p.description if p.description and p.description != "n/a" else path.rsplit("/", 1)[-1].replace("cu.", "")
    return {"path": path, "description": desc, "vid": _hex(vid), "pid": _hex(pid),
            "manufacturer": getattr(p, "manufacturer", None), "hint": hint, "kind_guess": kind}


def _list_serial_blocking() -> list[dict]:
    from serial.tools import list_ports
    out = []
    for p in list_ports.comports():
        e = _serial_entry(p)
        if e is not None:
            out.append(e)
    # Known adapters first
    out.sort(key=lambda e: (e["kind_guess"] is None, e["path"]))
    return out


async def _scan_serial(notes: dict) -> list[dict]:
    try:
        return await asyncio.wait_for(asyncio.to_thread(_list_serial_blocking), 5.0)
    except asyncio.TimeoutError:
        notes["serial"] = "Seriële poorten opvragen duurde te lang."
    except Exception as e:  # noqa: BLE001 - never let discovery crash
        log.warning("serial scan failed", exc_info=True)
        notes["serial"] = f"Seriële poorten opvragen mislukt: {e}"
    return []


_MAC_BLE_PROBE = "import asyncio; from bleak import BleakScanner; asyncio.run(BleakScanner.discover(timeout=0.2))"
_mac_ble_ok: bool | None = None


def _mac_ble_undecided() -> bool:
    try:
        from CoreBluetooth import CBManager
        return int(CBManager.authorization()) == 0
    except Exception:  # noqa: BLE001 - no pyobjc or an old macOS: let bleak report it
        return False


def mac_ble_allowed() -> bool:
    """False when macOS would kill this process for touching Bluetooth.

    macOS aborts a program (no exception, just gone) when the program that started it, for instance an editor with a built-in
    terminal, has no Bluetooth usage description. The packaged AutoCAN.app has one. From source, and only while macOS has not decided
    yet, a throw-away child process tries first: if macOS kills that one, AutoCAN stays alive and says what to do."""
    global _mac_ble_ok
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        return True
    if _mac_ble_ok is None:
        if not _mac_ble_undecided():
            return True
        try:
            r = subprocess.run([sys.executable, "-c", _MAC_BLE_PROBE], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
            _mac_ble_ok = r.returncode >= 0           # negative = killed by a signal; any other failure is bleak's to report
        except (OSError, subprocess.SubprocessError):
            return True                               # still waiting: macOS is asking the user
    return _mac_ble_ok


BLE_BLOCKED_NL = ("macOS laat het programma waarmee je AutoCAN startte geen Bluetooth gebruiken. Start AutoCAN via de app (AutoCAN.app) "
                  "of via start.command, en sta Bluetooth toe als macOS het vraagt.")


async def _scan_ble(timeout: float, notes: dict) -> list[dict]:
    try:
        from bleak import BleakScanner
    except ImportError:
        notes["ble"] = "Bluetooth LE-ondersteuning (bleak) is niet geïnstalleerd."
        return []
    if not await asyncio.to_thread(mac_ble_allowed):
        notes["ble"] = BLE_BLOCKED_NL
        return []
    try:
        found = await asyncio.wait_for(BleakScanner.discover(timeout=timeout, return_adv=True), timeout + 5.0)
    except asyncio.TimeoutError:
        notes["ble"] = "Bluetooth LE-scan reageerde niet. Staat Bluetooth aan?"
        return []
    except Exception as e:  # noqa: BLE001 - BleakError, permission errors, no adapter
        log.info("BLE scan failed: %r", e)
        low = str(e).lower()
        if "unauthorized" in low or "permission" in low or "denied" in low:
            notes["ble"] = "Geen toestemming voor Bluetooth. Geef dit programma Bluetooth-toegang in de systeeminstellingen."
        elif "powered off" in low or "turned off" in low or "not available" in low or "no bluetooth" in low:
            notes["ble"] = "Bluetooth staat uit of deze computer heeft geen Bluetooth."
        else:
            notes["ble"] = f"Bluetooth LE-scan mislukt: {e}"
        return []
    out = []
    for addr, (dev, adv) in found.items():
        name = adv.local_name or dev.name or ""
        services = {s.lower() for s in (adv.service_uuids or [])}
        label = _bt_hint(name) if name else None
        known_svc = bool(services & KNOWN_BLE_SERVICES)
        if not label and not known_svc:
            continue
        hint = f"Bluetooth LE — {label}" if label else "Bluetooth LE — seriële dienst (mogelijk OBD)"
        out.append({"address": addr, "name": name or None, "rssi": adv.rssi, "hint": hint,
                    "kind_guess": "elm327"})
    out.sort(key=lambda e: -(e["rssi"] if e["rssi"] is not None else -999))
    if not out and "ble" not in notes:
        notes["ble"] = "Geen Bluetooth LE OBD-adapter gevonden. Steek hem in en zet het contact aan."
    return out


def _detect_python_can_blocking() -> list[dict]:
    import can
    from can.interfaces import VALID_INTERFACES
    # socketcand listens several seconds for UDP adverts; virtual/udp_multicast are not hardware; "serial"
    # (python-can's own serial framing) would just repeat every serial port already listed above.
    ifaces = sorted(set(VALID_INTERFACES) - {"socketcand", "virtual", "udp_multicast", "serial"})
    configs = can.detect_available_configs(interfaces=ifaces)
    out, seen = [], set()
    for c in configs:
        iface, chan = c.get("interface"), c.get("channel")
        if iface in ("virtual", "udp_multicast"):
            continue                              # always "available", not real hardware
        key = (iface, str(chan))
        if key in seen:
            continue
        seen.add(key)
        out.append({"interface": iface, "channel": chan, "available": True, "note": None})
        if len(out) >= 32:
            break
    return out


def _in_daemon_thread(fn: Any) -> "asyncio.Future[Any]":
    """Run a possibly-hanging blocking call in a daemon thread (not the default executor, so a stuck
    driver probe can never block interpreter or event-loop shutdown)."""
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[Any] = loop.create_future()

    def _set(ok: bool, val: Any) -> None:
        if fut.done():
            return
        if ok:
            fut.set_result(val)
        else:
            fut.set_exception(val)

    def _run() -> None:
        try:
            res = fn()
        except BaseException as e:  # noqa: BLE001 - forwarded to the awaiting coroutine
            ok, val = False, e
        else:
            ok, val = True, res
        try:
            loop.call_soon_threadsafe(_set, ok, val)
        except RuntimeError:
            pass                      # loop closed: nobody is waiting any more

    threading.Thread(target=_run, name="python-can-detect", daemon=True).start()
    return fut


async def _scan_python_can(notes: dict) -> list[dict]:
    try:
        return await asyncio.wait_for(_in_daemon_thread(_detect_python_can_blocking), 3.0)
    except asyncio.TimeoutError:
        notes["python_can"] = "python-can-adapters zoeken duurde te lang (>3 s); overgeslagen."
    except Exception as e:  # noqa: BLE001 - driver import errors etc.
        log.info("python-can detection failed: %r", e)
        notes["python_can"] = f"python-can-adapters zoeken mislukt: {e}"
    return []


PRESETS: list[dict] = [
    {"id": "sim", "label": "Simulator (virtuele Alfa Romeo Giulia)", "kind": "simulator",
     "transport": "virtual", "address": "sim", "options": {}},
    {"id": "wifi-elm", "label": "WiFi ELM327 (192.168.0.10:35000)", "kind": "elm327",
     "transport": "tcp", "address": "192.168.0.10:35000", "options": {}},
    {"id": "esp32ret", "label": "ESP32RET via WiFi (192.168.4.1:23)", "kind": "gvret",
     "transport": "tcp", "address": "192.168.4.1:23", "options": {}},
    {"id": "emu-elm", "label": "Lokale ELM327-emulator (127.0.0.1:35000)", "kind": "elm327",
     "transport": "tcp", "address": "127.0.0.1:35000", "options": {}},
    {"id": "emu-gvret", "label": "Lokale GVRET-emulator (127.0.0.1:2323)", "kind": "gvret",
     "transport": "tcp", "address": "127.0.0.1:2323", "options": {}},
]


DEV_PRESETS = frozenset({"sim", "emu-elm", "emu-gvret"})   # test instruments: the simulated car and the emulators of autocan.sim


def without_dev_presets(result: dict) -> dict:
    """The discovery result without the simulator and the local emulators (what a normal user is offered)."""
    return {**result, "presets": [p for p in result.get("presets", []) if p.get("id") not in DEV_PRESETS and p.get("kind") != "simulator"]}


async def discover(ble: bool = True, ble_timeout: float = 5.0) -> dict:
    notes: dict[str, str] = {}
    tasks = [_scan_serial(notes), _scan_python_can(notes)]
    if ble:
        tasks.append(_scan_ble(ble_timeout, notes))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    out: dict[str, Any] = {"serial": [], "ble": [], "python_can": [],
                           "presets": [dict(p) for p in PRESETS], "notes": notes}
    for key, res in zip(("serial", "python_can", "ble"), results, strict=False):   # "ble" absent when ble=False
        if isinstance(res, BaseException):
            log.error("discovery source %s crashed", key, exc_info=res)
            notes[key] = f"Zoeken mislukt: {res}"
        else:
            out[key] = res
    out["j2534"] = await _scan_j2534(notes)
    out["presets"] += [{"id": f"j2534:{d['name']}", "label": f"J2534: {d['name']}" + (f" ({d['vendor']})" if d.get("vendor") else ""),
                        "kind": "j2534", "transport": "j2534", "address": d["name"], "options": {}} for d in out["j2534"]]
    return out


async def _scan_j2534(notes: dict) -> list[dict]:
    """Installed SAE J2534 PassThru devices (Windows registry, ~/.passthru/*.json). Never raises."""
    try:
        from ..adapters import j2534
        return await asyncio.wait_for(asyncio.to_thread(j2534.list_devices), 3.0)
    except Exception as e:  # noqa: BLE001 - discovery must not break the connect screen
        notes["j2534"] = f"J2534-toestellen zoeken mislukt: {e}"
        return []
