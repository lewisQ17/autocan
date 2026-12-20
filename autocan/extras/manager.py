"""ExtrasManager: one object that owns every extra (adapter doctor, garage, maintenance, export center, log converters,
integrations, GPS, dyno, laps, alerts, mode 06 view, DTC advice, bookmarks, rate reporting) and wires them to the session through
injected callables (`Deps`). Nothing here imports the Session class, so it runs in tests without a car.

INTEGRATOR wiring (see routes.py for the HTTP side):
    session.extras = build_manager(session)            # extras.routes.build_manager
    await session.extras.start()  /  await session.extras.close()      # in Session.start() / shutdown()
    session.extras.on_vehicle(vehicle)                 # after every scan (selects or suggests a car in the garage)
Everything is optional: a missing collaborator makes that item report "niet beschikbaar" instead of failing.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..session.errors import BadRequest, NotFound
from . import compare as compare_mod, dtc_advice, dyno as dyno_mod
from .alerts import UserAlerts
from .bookmarks import Bookmarks
from .doctor import AdapterDoctor
from .exporter import Exporter, ExportSources
from .garage import Garage
from .gps import GpsTracker
from .integrations import Integrations
from .laps import LapTimer
from .maintenance import Maintenance
from .mode06 import Mode06
from .purchase import PurchaseCheck
from .rates import RateTracker, batching_hints

log = logging.getLogger("autocan.extras.manager")


@dataclass
class Deps:
    home: Path
    bus: Any
    get_adapter: Callable[[], Any] = lambda: None
    conn_status: Callable[[], dict] = lambda: {}
    polling: Callable[[], bool] = lambda: False
    sgw: Callable[[], str | None] = lambda: None
    emit: Callable[[str, Any], None] = lambda t, d: None
    trips_list: Callable[[], list[dict]] | None = None
    trip_get: Callable[[str], dict] | None = None
    trip_status: Callable[[], dict] | None = None
    recording_mark: Callable[[str], Any] | None = None
    recordings_list: Callable[[], list[dict]] | None = None
    recording_path: Callable[[str], Path | None] | None = None
    scan_history: Callable[[], dict] | None = None
    vehicle: Callable[[], dict | None] | None = None
    dtc_list: Callable[[], dict] | None = None
    signals: Callable[[], dict] | None = None
    settings_get: Callable[[], dict] | None = None
    settings_update: Callable[[dict], Any] | None = None
    report_html: Callable[[], str] | None = None
    coding_backups: Callable[[], list[dict]] | None = None
    coding_backup_get: Callable[[str], dict] | None = None
    ecu_name: Callable[[Any], str] | None = None
    live_info: Callable[[], dict] | None = None
    version: str = ""
    clock: Callable[[], float] = time.time


class ExtrasManager:
    def __init__(self, d: Deps):
        self.d = d
        home = Path(d.home)
        self.garage = Garage(home, d.clock, on_activate=self._car_changed)
        self.maintenance = Maintenance(home, self._car_km, lambda: (self.garage.active() or {}).get("id"), d.clock)
        self.alerts = UserAlerts(home, d.bus, d.emit, d.clock)
        self.rates = RateTracker(d.bus, d.clock)
        self.doctor = AdapterDoctor(d.get_adapter, d.conn_status, d.polling, d.clock, d.sgw)
        self.mode06 = Mode06(d.get_adapter, d.ecu_name, d.clock)
        self.gps = GpsTracker(home, d.bus, d.trip_status, d.clock)
        self.laps = LapTimer(home, d.clock, self.gps.latest, on_lap=lambda lap: d.emit("lap", lap))
        self.gps.listeners.append(self.laps.feed)
        self.dyno_store = dyno_mod.DynoStore(home, d.clock)
        self.live_dyno = dyno_mod.LiveDyno(d.bus, d.clock)
        self.bookmarks = Bookmarks(home, d.bus, d.recording_mark, d.trip_status, d.clock)
        self.integrations = Integrations(home, d.bus, self._car_brief, self._vin, d.clock)
        self.exporter = Exporter(home, ExportSources(
            trips_list=d.trips_list, trip_get=d.trip_get, gps_track=self.gps.track, recordings_list=d.recordings_list,
            recording_path=d.recording_path, scan_history=d.scan_history, vehicle=d.vehicle, dtc_list=d.dtc_list, signals=d.signals,
            settings=d.settings_get, garage=self.garage.list, maintenance=self.maintenance.all_items, alerts=self.alerts.get,
            laps=self.laps.status, dyno=self.dyno_store.list, integrations=self.integrations.get, bookmarks=self.bookmarks.list,
            report_html=d.report_html, make=self._make, coding_backups=d.coding_backups, coding_backup_get=d.coding_backup_get),
            d.clock, d.version)
        self.purchase = PurchaseCheck(lambda: d.vehicle() if d.vehicle else None, d.signals, d.scan_history, self.garage.active, d.clock)
        self._off_odo: Callable[[], None] | None = None
        self._odo_t = 0.0

    # ---- lifecycle ---------------------------------------------------------------------------------------------------------------
    async def start(self) -> None:
        self.rates.start()
        try:
            self.alerts.start_ticker()
        except RuntimeError:
            log.warning("alarmen: geen draaiende event loop")
        self._off_odo = self.d.bus.subscribe(self._on_signal)
        await self.integrations.start()

    async def close(self) -> None:
        if self._off_odo is not None:
            self._off_odo()
            self._off_odo = None
        self.rates.stop()
        await self.alerts.close()
        await self.integrations.stop()

    # ---- hooks from the session --------------------------------------------------------------------------------------------------
    def on_vehicle(self, vehicle: dict | None) -> None:
        """Call after a scan: switches to the car with this VIN or suggests adding it."""
        try:
            self.garage.observe_vehicle(vehicle)
        except Exception:  # noqa: BLE001
            log.exception("garage bijwerken na scan faalde")

    def _on_signal(self, sig: Any) -> None:
        if sig.key != "odometer":
            return
        now = time.monotonic()
        if now - self._odo_t < 30:
            return
        self._odo_t = now
        self.garage.record_odometer(sig.value, "obd")

    def _car_changed(self, car: dict | None, prev: str | None = None) -> None:
        """The active car changed: its fuel price replaces the global one. Switching to a car WITHOUT a price (or to no car) clears it:
        unknown stays unknown, never the previous car's price. Creating the very first car keeps a price the user set earlier."""
        if self.d.settings_update is None:
            return
        price = (car or {}).get("fuel_price_eur_l")
        if price is None and car is not None and (prev is None or prev == car.get("id")):
            return
        try:
            self.d.settings_update({"brandstofprijs_eur_l": price})
        except Exception:  # noqa: BLE001 - e.g. a settings validation error: the garage itself must keep working
            log.exception("brandstofprijs van de auto overnemen faalde")

    def _car_km(self, car_id: str | None) -> float | None:
        if not car_id:
            return None
        try:
            return self.garage.get(car_id).get("km")
        except NotFound:
            return None
        except BadRequest:
            return None

    def _car_brief(self) -> dict:
        c = self.garage.active() or {}
        return {k: c.get(k) for k in ("id", "name", "make", "model", "year")}

    def _vin(self) -> str | None:
        v = self.d.vehicle() if self.d.vehicle else None
        vin = (v or {}).get("vin")
        return vin if isinstance(vin, str) else ((self.garage.active() or {}).get("vin"))

    def _make(self) -> str | None:
        v = self.d.vehicle() if self.d.vehicle else None
        return ((v or {}).get("vin_info") or {}).get("manufacturer") or (self.garage.active() or {}).get("make")

    # ---- garage / maintenance glue ------------------------------------------------------------------------------------------------
    def garage_delete(self, car_id: str) -> dict:
        out = self.garage.delete(car_id)
        out["maintenance_removed"] = self.maintenance.drop_car(car_id)
        return out

    # ---- advice ------------------------------------------------------------------------------------------------------------------
    def dtc_advice(self, code: str, others: list[str] | None = None, make: str | None = None, mil_flashing: bool | None = None) -> dict:
        present = others
        if present is None and self.d.dtc_list is not None:
            try:
                present = [x.get("code") for x in (self.d.dtc_list() or {}).get("dtcs") or [] if isinstance(x, dict)]
            except Exception:  # noqa: BLE001
                present = []
        return dtc_advice.advice(code, present, make or self._make(), mil_flashing)

    def dtc_triage(self, codes: list[str] | None = None) -> dict:
        if codes is None:
            codes = [x.get("code") for x in ((self.d.dtc_list() or {}).get("dtcs") or []) if isinstance(x, dict)] if self.d.dtc_list else []
        return dtc_advice.triage(codes, self._make())

    # ---- dyno ----------------------------------------------------------------------------------------------------------------------
    def dyno_state(self) -> dict:
        car = self.garage.active()
        return {"results": self.dyno_store.list((car or {}).get("id")), "car": car, "running": self.live_dyno.phase != "uit",
                "phase": self.live_dyno.phase, "explain_nl": dyno_mod.EXPLAIN_NL, "howto_nl": dyno_mod.HOWTO_NL,
                "defaults": dyno_mod.DEFAULTS, "polling_hint": dyno_mod.polling_hint(), "needs_weight": True,
                "weight_hint_nl": ("Gewicht van de auto met bestuurder en brandstof. Het leeggewicht staat in het kentekenbewijs of de "
                                   "handleiding; tel de bestuurder en een halve tank erbij.")}

    def dyno_from_trip(self, trip_id: str, params: dict) -> dict:
        if self.d.trip_get is None:
            raise NotFound("Ritten zijn niet beschikbaar.")
        trip = self.d.trip_get(trip_id)
        samples = [(s["t"], s["v"], s.get("n"), s.get("p")) for s in (trip.get("samples") or []) if "v" in s and "t" in s]
        res = dyno_mod.analyze(samples, params, f"rit {trip_id}")
        res["warnings_nl"].insert(0, "Ritten worden maar twee keer per seconde bewaard: voor een betere schatting is een live-run nauwkeuriger.")
        return self.dyno_store.add(res, (self.garage.active() or {}).get("id"))

    async def dyno_live(self, params: dict, job: Any = None, max_wait_s: float = 120.0) -> dict:
        res = await self.live_dyno.run(params, job, max_wait_s)
        return self.dyno_store.add(res, (self.garage.active() or {}).get("id"))

    # ---- trip comparison ----------------------------------------------------------------------------------------------------------
    def trips_compare(self, a_id: str, b_id: str) -> dict:
        if self.d.trip_get is None:
            raise NotFound("Ritten zijn niet beschikbaar.")
        if not isinstance(a_id, str) or not isinstance(b_id, str) or not a_id or not b_id:
            raise BadRequest("Kies twee ritten om te vergelijken (a en b).")
        if a_id == b_id:
            raise BadRequest("Kies twee verschillende ritten.")
        a, b = self.d.trip_get(a_id), self.d.trip_get(b_id)
        return compare_mod.compare(a, b, self._fixes(a_id), self._fixes(b_id))

    def _fixes(self, trip_id: str) -> list[dict]:
        try:
            return self.gps.track(trip_id)
        except (BadRequest, NotFound):
            return []

    # ---- rates ---------------------------------------------------------------------------------------------------------------------
    def rates_report(self) -> dict:
        return self.rates.report()

    def rate_hints(self, features: list[str] | None = None) -> dict:
        info = (self.d.live_info() if self.d.live_info else None) or {}
        pids = list(info.get("pids") or [])
        adapter = (self.d.conn_status() or {}).get("adapter")
        rep = self.rates.report()
        fast_hz = [c["hz"] for c in rep["channels"] if c["hz"] is not None and c["key"] in ("speed", "rpm")]
        round_ms = 1000.0 / max(fast_hz) if fast_hz else None
        out = batching_hints(pids, fast=info.get("fast"), interval_ms=info.get("interval_ms"), adapter=adapter, round_ms=round_ms,
                             measured_hz={c["key"]: c["hz"] for c in rep["channels"] if c["hz"] is not None}, features=features)
        out["pids"] = pids
        return out
