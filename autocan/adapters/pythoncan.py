"""python-can adapter: any python-can interface (socketcan, slcan/CANable/USBtin, gs_usb/candleLight, pcan, kvaser,
vector, ixxat, neovi, seeedstudio, serial, canalystii, cantact, usb2can, udp_multicast, virtual, ...).

options:
  interface, channel (default = address), bitrate (default 500000), fd, data_bitrate, listen_only,
  bus_kwargs (dict passed to can.Bus), buses: [{interface, channel, bitrate, fd, data_bitrate, listen_only, name}]
Every channel gets its own receive thread (bus.recv(0.1)); frames are handed to the loop with call_soon_threadsafe.

Listen-only support per backend (python-can 4.6 source): slcan/vector/nixnet `listen_only=True`, kvaser
`driver_mode=False` (silent), seeedstudio `operation_mode="silent"`, pcan/systec `state=BusState.PASSIVE`.
CAN FD and unusual bitrates (python-can 4.6 source): pcan and slcan want a BitTimingFd instead of fd + data_bitrate, and pcan
quietly takes 500 kbit/s for a bitrate it does not know, so an unknown one is refused here. "socketcand" (a CAN port of another
computer) needs host and port, only on the own network.
Other backends (socketcan, gs_usb, virtual, ...) cannot do it from here: AutoCAN then refuses to transmit on that bus
(software listen-only), but the controller still ACKs frames. That is noted in AdapterInfo.extra.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging
import threading
import time

from ..core.adapter import register
from ..core.model import (AdapterError, AdapterInfo, BusError, BusInfo, CanFrame, Capability, NotConnected,
                          Unsupported)
from ..core.transport import check_port_address
from .raw_base import RawCanAdapter

log = logging.getLogger("autocan.adapters.pythoncan")

OPEN_TIMEOUT = 10.0
SEND_TIMEOUT = 0.5
RESTORE_TIMEOUT = 3.0          # best-effort "back to listen-only" on close


def _listen_only_kwargs(interface: str) -> dict | None:
    import can
    if interface in ("slcan", "vector", "nixnet"):
        return {"listen_only": True}
    if interface == "kvaser":
        return {"driver_mode": False}
    if interface == "seeedstudio":
        return {"operation_mode": "silent"}
    if interface in ("pcan", "systec"):
        return {"state": can.BusState.PASSIVE}
    return None


def dutch_error(e: BaseException, interface: str, channel: str) -> str:
    """Typical python-can failures -> short Dutch sentence."""
    text = str(e)
    low = text.lower()
    name = type(e).__name__
    if isinstance(e, PermissionError) or "permission" in low or "access denied" in low:
        return f"Geen toegang tot '{channel}' (rechten). Probeer als beheerder of pas de rechten aan."
    if isinstance(e, (ImportError, ModuleNotFoundError)) or name == "CanInterfaceNotImplementedError" \
            or "not implemented" in low or "unknown interface" in low or "driver" in low or ".dll" in low \
            or "library" in low or "not installed" in low:
        return f"Stuurprogramma of bibliotheek voor '{interface}' ontbreekt. Installeer de driver van de fabrikant."
    if isinstance(e, FileNotFoundError) or "no such device" in low or "no such file" in low \
            or "not found" in low or "could not open port" in low or "cannot find" in low:
        return f"Kanaal '{channel}' bestaat niet of is niet aangesloten."
    if "busy" in low or "in use" in low or "resource" in low:
        return f"Kanaal '{channel}' is al in gebruik door een ander programma."
    if "bitrate" in low or "baud" in low or "timing" in low:
        return f"Bitrate wordt niet aanvaard door '{interface}': {text}"
    return f"Kon '{interface}' op '{channel}' niet openen: {text or name}"


SOCKETCAND_PORT = 29536
# What a caller may pass on to the backend besides interface, channel and speed. Everything else is refused: some backends take the path of a
# library or a file, or another interface, and this request needs no human.
EXTRA_OPTIONS = {"host": str, "port": int, "serial": int, "unique_hardware_id": int, "f_clock": int, "sjw": int, "tseg1": int, "tseg2": int,
                 "poll_interval": (int, float), "rx_queue_size": int, "tty_baudrate": int, "ttyBaudrate": int, "sleep_after_open": (int, float), "rtscts": bool}
# names of slow bus speeds in python-can: the driver writes 33.3 kbit/s as 33000, slcan writes 83.3 as 83300
_SLOW = {"pcan": {33333: 33000, 83333: 83000, 95238: 95000}, "slcan": {83333: 83300}}


def bus_speed(interface: str, bitrate: int, fd: bool, data_bitrate: int | None) -> dict:
    """The speed arguments this backend understands."""
    import can
    if fd:
        data = int(data_bitrate or 2_000_000)
        if interface in ("pcan", "slcan"):
            return {"timing": can.BitTimingFd.from_sample_point(f_clock=80_000_000, nom_bitrate=bitrate, nom_sample_point=80.0,
                                                                data_bitrate=data, data_sample_point=80.0)}
        return {"bitrate": bitrate, "fd": True, "data_bitrate": data}
    bitrate = _SLOW.get(interface, {}).get(bitrate, bitrate)
    if interface == "pcan":
        from can.interfaces.pcan.basic import PCAN_BITRATES
        if bitrate not in PCAN_BITRATES:
            raise AdapterError(_t("Deze adapter kent de snelheid {speed} kbit/s niet.", speed=f"{bitrate / 1000:g}"))
    return {"bitrate": bitrate}


class _Channel:
    def __init__(self, index: int, cfg: dict):
        self.index = index
        self.cfg = cfg
        self.bus = None
        self.thread: threading.Thread | None = None
        self.stop = threading.Event()
        # passive unless the user asked otherwise: nothing is ACKed or transmitted until a request/send needs it
        self.listen_only = bool(cfg["listen_only"]) if cfg.get("listen_only") is not None else True
        self.auto_passive = cfg.get("listen_only") is None
        self.hw_listen_only = False
        self.lock = threading.Lock()


@register
class PythonCanAdapter(RawCanAdapter):
    kind = "pythoncan"

    def __init__(self, address: str, options: dict | None = None):
        super().__init__(address, options)
        self._channels: list[_Channel] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    def _channel_cfgs(self) -> list[dict]:
        o = self.options
        base = {"interface": o.get("interface") or "socketcan", "channel": o.get("channel") or self.address,
                "bitrate": o.get("bitrate", 500_000), "fd": bool(o.get("fd", False)),
                "data_bitrate": o.get("data_bitrate"), "listen_only": o.get("listen_only"),
                "bus_kwargs": dict(o.get("bus_kwargs") or {})}
        lst = o.get("buses")
        if not lst:
            return [base]
        out = []
        for i, b in enumerate(lst):
            cfg = dict(base)
            cfg.update({k: v for k, v in b.items() if v is not None})
            cfg.setdefault("name", f"CAN{i}")
            out.append(cfg)
        return out

    def _open_bus(self, ch: _Channel):
        import can
        cfg = ch.cfg
        iface = str(cfg["interface"])
        more = cfg.get("bus_kwargs") or {}
        for k, v in more.items():
            if k not in EXTRA_OPTIONS or not isinstance(v, EXTRA_OPTIONS[k]):
                raise AdapterError(_t("De extra optie '{name}' kent AutoCAN niet.", name=str(k)[:40]))
        check_port_address(str(cfg["channel"]))
        kw = {"interface": iface, "channel": cfg["channel"], "receive_own_messages": False}
        if cfg.get("bitrate") or cfg.get("fd"):
            kw.update(bus_speed(iface, int(cfg.get("bitrate") or 500_000), bool(cfg.get("fd")), cfg.get("data_bitrate")))
        if ch.listen_only:
            extra = _listen_only_kwargs(iface)
            if extra:
                kw.update(extra)
                ch.hw_listen_only = True
        kw.update(cfg.get("bus_kwargs") or {})
        if iface == "socketcand":
            kw.setdefault("port", SOCKETCAND_PORT)
        if iface in ("socketcan", "socketcand", "virtual", "udp_multicast"):
            kw.pop("bitrate", None)        # socketcan: bitrate is set with `ip link`; virtual ignores it
        try:
            return can.Bus(**kw)
        except TypeError:
            if ch.hw_listen_only:          # backend rejected the listen-only kwarg: retry without it
                for k in (_listen_only_kwargs(iface) or {}):
                    kw.pop(k, None)
                ch.hw_listen_only = False
                return can.Bus(**kw)
            raise

    def _rx_thread(self, ch: _Channel) -> None:
        loop = self._loop
        assert loop is not None
        bus = ch.bus
        idx = ch.index
        reason = None
        while not ch.stop.is_set():
            try:
                msg = bus.recv(0.1)
            except Exception as e:      # unplug, bus error, driver failure
                if ch.stop.is_set():
                    break
                log.warning("python-can ontvangst faalde op %s: %s", ch.cfg["channel"], e)
                reason = f"CAN-kanaal '{ch.cfg['channel']}' viel weg: {e}"
                break
            if msg is None:
                continue
            frame = CanFrame(arb_id=msg.arbitration_id, data=bytes(msg.data),
                             ts=msg.timestamp if msg.timestamp and msg.timestamp > 1e9 else time.time(),
                             bus=idx, extended=bool(msg.is_extended_id), fd=bool(msg.is_fd),
                             brs=bool(getattr(msg, "bitrate_switch", False)), rx=True,
                             error=bool(msg.is_error_frame))
            try:
                loop.call_soon_threadsafe(self._dispatch, frame)
            except RuntimeError:        # loop closed
                break
        if reason and not ch.stop.is_set():
            try:
                loop.call_soon_threadsafe(self._lost, reason)
            except RuntimeError:
                log.warning("event loop dicht; verlies niet gemeld: %s", reason)

    async def _open(self) -> AdapterInfo:
        try:
            import can  # noqa: F401
        except ImportError as e:
            raise AdapterError(_t("python-can is niet geïnstalleerd.")) from e
        self._loop = asyncio.get_running_loop()
        self._channels = []
        self._auto_passive = set()
        buses: list[BusInfo] = []
        notes: list[str] = []
        for i, cfg in enumerate(self._channel_cfgs()):
            ch = _Channel(i, cfg)
            if cfg["interface"] == "socketcand":
                from .doip import own_network
                more = cfg["bus_kwargs"]
                if not str(more.get("host") or "").strip():
                    raise AdapterError(_t("Vul het adres in van de computer waar de CAN-adapter aan hangt."))
                try:
                    cfg["bus_kwargs"] = {**more, "host": await own_network(str(more["host"]).strip(), int(more.get("port") or SOCKETCAND_PORT))}
                except OSError as e:
                    raise AdapterError(_t("Dit adres bestaat niet op je netwerk: {host}", host=str(more["host"])[:80])) from e
            try:
                async with asyncio.timeout(OPEN_TIMEOUT):
                    ch.bus = await asyncio.to_thread(self._open_bus, ch)
            except TimeoutError as e:
                raise AdapterError(_t("'{v}' op '{v2}' reageert niet bij openen.", v=cfg['interface'], v2=cfg['channel'])) from e
            except AdapterError:
                raise
            except Exception as e:
                log.warning("python-can open faalde (%s %s): %r", cfg["interface"], cfg["channel"], e)
                raise AdapterError(dutch_error(e, str(cfg["interface"]), str(cfg["channel"]))) from e
            self._channels.append(ch)
            if ch.auto_passive:
                self._auto_passive.add(i)
            if ch.listen_only and not ch.hw_listen_only:
                notes.append(f"{cfg['channel']}: luistermodus alleen in AutoCAN (de adapter bevestigt nog frames)")
            buses.append(BusInfo(index=i, name=str(cfg.get("name") or cfg["channel"]),
                                 bitrate=int(cfg["bitrate"]) if cfg.get("bitrate") else None,
                                 fd=bool(cfg.get("fd")), data_bitrate=cfg.get("data_bitrate") if cfg.get("fd") else None,
                                 listen_only=ch.listen_only))
        for ch in self._channels:
            ch.thread = threading.Thread(target=self._rx_thread, args=(ch,), daemon=True,
                                         name=f"autocan-pycan-rx-{ch.index}")
            ch.thread.start()
        first = self._channel_cfgs()[0]
        caps: set[Capability] = set()
        if any(b.fd for b in buses):
            caps.add(Capability.FD)
        desc = getattr(self._channels[0].bus, "channel_info", "") or ""
        return AdapterInfo(kind=self.kind, name=f"python-can {first['interface']}" + (f" — {desc}" if desc else ""),
                           transport="python-can", address=str(first["channel"]), capabilities=caps, buses=buses,
                           extra={"interfaces": [c.cfg["interface"] for c in self._channels],
                                  "notes": notes})

    async def _close(self) -> None:
        chans, self._channels = self._channels, []
        for ch in chans:
            ch.stop.set()
        for ch in chans:
            if ch.thread is not None:
                await asyncio.to_thread(ch.thread.join, 1.0)
                if ch.thread.is_alive():
                    log.warning("ontvangstthread %d stopte niet op tijd", ch.index)
            await self._restore_listen_only(ch)
            if ch.bus is not None:
                try:
                    async with asyncio.timeout(3.0):
                        await asyncio.to_thread(ch.bus.shutdown)
                except TimeoutError:
                    log.warning("python-can shutdown van kanaal %d duurde te lang", ch.index)
                except Exception:
                    log.exception("python-can shutdown faalde")

    async def _restore_listen_only(self, ch: _Channel) -> None:
        """Best effort on close: a channel we made active is reopened in hardware listen-only before it is shut
        down, so the adapter does not keep ACKing on the car. Backends without a listen-only mode (socketcan,
        gs_usb, virtual, ...) cannot be silenced from here. Never raises."""
        if ch.bus is None or ch.listen_only:
            return
        ch.listen_only = True
        if self.info:
            for b in self.info.buses:
                if b.index == ch.index:
                    b.listen_only = True
        if not _listen_only_kwargs(str(ch.cfg["interface"])):
            return
        try:
            async with asyncio.timeout(RESTORE_TIMEOUT):
                await asyncio.to_thread(ch.bus.shutdown)
                ch.bus = None
                ch.bus = await asyncio.to_thread(self._open_bus, ch)     # ch.listen_only is True now
        except Exception as e:        # noqa: BLE001 - closing must never fail because of this
            log.warning("terugzetten naar luistermodus van kanaal %d mislukt: %s", ch.index, e)

    def _send_blocking(self, ch: _Channel, msg) -> None:
        with ch.lock:
            ch.bus.send(msg, timeout=SEND_TIMEOUT)

    async def _send(self, frame: CanFrame) -> None:
        import can
        if frame.bus >= len(self._channels):
            raise AdapterError(_t("Bus {bus} bestaat niet op deze adapter.", bus=frame.bus))
        ch = self._channels[frame.bus]
        if ch.bus is None:
            raise NotConnected(_t("CAN-kanaal is gesloten."))
        msg = can.Message(arbitration_id=frame.arb_id, data=frame.data, is_extended_id=frame.extended,
                          is_fd=frame.fd or len(frame.data) > 8, bitrate_switch=frame.brs)
        try:
            await asyncio.to_thread(self._send_blocking, ch, msg)
        except can.CanError as e:
            low = str(e).lower()
            if "buffer" in low or "timeout" in low or "timed out" in low:
                raise BusError(_t("Zendbuffer vol: geen ACK op de bus (verkeerde bitrate of geen auto?).")) from e
            raise BusError(_t("Zenden mislukt: {e}", e=e)) from e
        except OSError as e:
            self._lost(f"CAN-kanaal '{ch.cfg['channel']}' viel weg: {e}")
            raise BusError(_t("Zenden mislukt: {e}", e=e)) from e

    async def configure_bus(self, bus: int, bitrate: int | None = None, listen_only: bool | None = None,
                            fd: bool | None = None, data_bitrate: int | None = None) -> None:
        info = self._bus_info(bus)
        if bitrate is not None or fd is not None or data_bitrate is not None:
            raise Unsupported(_t("Bitrate of CAN FD wijzigen kan hier alleen door opnieuw te verbinden."))
        if listen_only is not None:
            new = bool(listen_only)
            if bus < len(self._channels):
                ch = self._channels[bus]
                if ch.hw_listen_only and not new:
                    await self._reopen_active(ch)        # hardware listen-only can only be left by reopening the bus
                ch.listen_only = new
            info.listen_only = new
            self._auto_passive.discard(bus)

    async def _reopen_active(self, ch: _Channel) -> None:
        ch.stop.set()
        if ch.thread is not None:
            await asyncio.to_thread(ch.thread.join, 1.0)
        if ch.bus is not None:
            try:
                async with asyncio.timeout(3.0):
                    await asyncio.to_thread(ch.bus.shutdown)
            except Exception:      # noqa: BLE001 - reopening below decides success
                log.warning("python-can shutdown voor heropenen van kanaal %d mislukte", ch.index, exc_info=True)
        ch.listen_only = False
        ch.hw_listen_only = False
        ch.stop = threading.Event()
        try:
            async with asyncio.timeout(OPEN_TIMEOUT):
                ch.bus = await asyncio.to_thread(self._open_bus, ch)
        except Exception as e:   # noqa: BLE001
            ch.bus = None
            self._lost(f"CAN-kanaal '{ch.cfg['channel']}' kon niet actief heropend worden: {e}")
            raise BusError(dutch_error(e, str(ch.cfg["interface"]), str(ch.cfg["channel"]))) from e
        ch.thread = threading.Thread(target=self._rx_thread, args=(ch,), daemon=True,
                                     name=f"autocan-pycan-rx-{ch.index}")
        ch.thread.start()
