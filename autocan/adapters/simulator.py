"""Simulator adapter: a RawCanAdapter around autocan.sim.VirtualCar (an Alfa Romeo Giulia on 3 CAN buses).

options: car ("giulia" default, or golf, corolla, focus, ev, oude, x29: see autocan/sim/registry.py), seed (int, default 1), extended (bool: car answers OBD on 29-bit ids), buses (1-3),
broadcast (bool: periodic DBC traffic, default on), plus the scenario options of VirtualCar.from_options
(alles, reverse, style, knock, gear_pid, torque_pids, sgw, sgw_block, proxi, bcm_lock, ...).
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import logging

from ..core.adapter import register
from ..core.model import AdapterError, AdapterInfo, BusInfo, CanFrame, Capability, NotConnected
from .raw_base import RawCanAdapter

log = logging.getLogger("autocan.adapters.simulator")

SIM_BUSES = (("OBD 6/14", 500_000), ("OBD 3/11", 125_000), ("OBD 12/13", 500_000))


@register
class SimulatorAdapter(RawCanAdapter):
    kind = "simulator"

    def __init__(self, address: str = "giulia", options: dict | None = None):
        super().__init__(address or "giulia", options)
        self.car = None
        self._extras = None                  # modules of docs/V9.md area networks (TP2.0, address byte, GMLAN)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._errors = 0

    def _from_car(self, frame: CanFrame) -> None:
        """VirtualCar transmit callback. May be called from the loop or (defensively) another thread."""
        loop = self._loop
        if loop is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._dispatch(frame)
        else:
            try:
                loop.call_soon_threadsafe(self._dispatch, frame)
            except RuntimeError:
                log.debug("simulator-frame na sluiten genegeerd")

    def _deliver(self, frame: CanFrame) -> None:
        car = self.car
        if car is None:
            return
        try:
            car.receive(frame)
        except Exception:
            self._errors += 1
            if self._errors <= 5:
                log.exception("virtuele auto faalde bij frame %X", frame.arb_id)

    async def _open(self) -> AdapterInfo:
        try:
            from ..sim import VirtualCar     # lazy: written in parallel by SIM
        except ImportError:
            try:
                from ..sim.car import VirtualCar
            except ImportError as e:
                raise AdapterError(_t("De simulator is niet beschikbaar in deze installatie.")) from e
        nbus = max(1, min(3, int(self.options.get("buses", 3))))
        self._loop = asyncio.get_running_loop()
        self._errors = 0
        try:
            car = VirtualCar.from_options({**self.options, "buses": nbus})
        except (TypeError, ValueError) as e:
            raise AdapterError(_t("Ongeldige simulatie-instelling: {e}", e=e)) from e
        from ..v9.networks.sim import add_modules
        self._extras = add_modules(car, self.options)
        nbus = min(nbus, car.buses)          # an older or simpler simulated car has fewer buses than the default three
        car.attach(self._from_car)
        self.car = car
        try:
            async with asyncio.timeout(5.0):
                await car.start()
                await self._extras.start()
        except TimeoutError as e:
            raise AdapterError(_t("De virtuele auto start niet op.")) from e
        buses = [BusInfo(index=i, name=n, bitrate=r, listen_only=False) for i, (n, r) in enumerate(SIM_BUSES[:nbus])]
        name = "Simulator — Alfa Romeo Giulia (952)" if car.profile.name == "giulia" else f"Simulator — {car.profile.label}"
        return AdapterInfo(kind=self.kind, name=name, transport="virtual",
                           address=self.address, firmware=None, capabilities={Capability.SET_BITRATE},
                           buses=buses, extra={"seed": int(self.options.get("seed", 1)), "car": car.profile.name})

    async def _close(self) -> None:
        car, self.car = self.car, None
        extras, self._extras = self._extras, None
        if extras is not None:
            await extras.stop()
        if car is not None:
            try:
                async with asyncio.timeout(3.0):
                    await car.stop()
            except TimeoutError:
                log.warning("virtuele auto stopte niet op tijd")

    async def _send(self, frame: CanFrame) -> None:
        if self.car is None or self._loop is None:
            raise NotConnected(_t("Simulator is niet gestart."))
        # deliver on the next loop iteration so the echo of our frame reaches the monitor before the reply
        self._loop.call_soon(self._deliver, frame)

    async def configure_bus(self, bus: int, bitrate: int | None = None, listen_only: bool | None = None,
                            fd: bool | None = None, data_bitrate: int | None = None) -> None:
        info = self._bus_info(bus)
        if bitrate is not None:
            info.bitrate = int(bitrate)
        if listen_only is not None:
            info.listen_only = bool(listen_only)
