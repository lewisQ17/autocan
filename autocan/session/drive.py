"""TripRecorder (trips with events, score and fuel estimate) and PerfTimers (0-100, 80-120, 100-0, quarter mile).

Both consume the SignalBus only; they never transmit anything. They take their notion of "now" from the signal
timestamps / an explicit `tick(now)`, so synthetic streams can drive them in tests.

Trip files live in `store_dir`: `<id>.json` (full trip) and `<id>.meta.json` (summary head, used by list()). While a trip
runs it is checkpointed every 60 s with `"open": true`; after a crash the next start finalises such a file.

Everything measured here comes from OBD speed/rpm/temperature samples. Nothing has been tested on a real car.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import asyncio
import json
import logging
import math
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..kb import advice
from .errors import BadRequest, NotFound
from .durable import quarantine, write_text_durable
from .signals import Signal, SignalBus

log = logging.getLogger("autocan.session.drive")

SAMPLE_DT = 0.5                 # 2 Hz samples
CHECKPOINT_S = 60.0
AUTO_START_KMH = 3.0
AUTO_STOP_S = 120.0
MAX_TRIP_S = 12 * 3600.0
TRIP_ID_RE = re.compile(r"^\d{8}-\d{6}(-\d{1,2})?$")
MAX_START_GAP = 1.5             # s without speed data before a timing run may start (it would interpolate across the gap)
FRESH_FAST = 2.5                # seconds a speed/rpm sample stays valid
FRESH_SLOW = 8.0                # temperatures, trims, voltage (polled less often)


def _r(v: Any, d: int = 1) -> Any:
    return round(v, d) if isinstance(v, float) else v


def _atomic_write(path: Path, data: dict) -> None:
    write_text_durable(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))


# ===================================================================================================================
# Trip recorder
# ===================================================================================================================
@dataclass(slots=True)
class _Ctx:
    """Values of one sample as the event rules see them (None = unknown; a rule on an unknown value is false)."""
    speed: float | None = None
    rpm: float | None = None
    cool: float | None = None
    load: float | None = None
    pedal: float | None = None
    map: float | None = None
    boost_cmd: float | None = None
    boost_act: float | None = None
    volts: float | None = None
    trim: float | None = None
    stft: float | None = None
    ltft: float | None = None
    knock: float | None = None
    retard: float | None = None
    oil: float | None = None
    accel: float | None = None
    on: bool = False
    elapsed: float = 0.0


def _gt(a: float | None, b: float) -> bool:
    return a is not None and a >= b


def _lt(a: float | None, b: float) -> bool:
    return a is not None and a < b


@dataclass(slots=True)
class _Rule:
    name: str
    kind: str
    cond: Callable[[_Ctx], bool]
    values: Callable[[_Ctx], dict]
    sustain: float = 0.0
    cooldown: float = 60.0
    #: kinds of car this rule makes sense for ("benzine" ...); None = every car. A car whose kind is not known yet gets every rule.
    only: tuple[str, ...] | None = None


# The thresholds of these rules (low-speed pre-ignition, rev limit, boost pressure, knock) are rules of thumb for a turbo PETROL engine
# (kb/advice.py). A diesel works at other revs and loads, a hybrid switches its engine off while driving and an electric car has no
# engine speed at all, so on those the rules stay silent instead of reporting a fault that is normal for that kind of car.
PETROL_ONLY = ("benzine",)

RULES: tuple[_Rule, ...] = (
    _Rule("koud_hard", "koud_hard",
          lambda c: c.on and _lt(c.cool, advice.COLD_EVENT_C) and (_gt(c.rpm, advice.COLD_EVENT_RPM) or
                                                                  _gt(c.pedal, advice.COLD_EVENT_PEDAL)),
          lambda c: {"rpm": c.rpm, "pedal": c.pedal, "coolant": c.cool}, sustain=1.5, cooldown=90),
    _Rule("lugging", "lugging",
          lambda c: c.on and _lt(c.rpm, advice.LUGGING_RPM) and _gt(c.load, advice.LUGGING_LOAD)
          and _gt(c.speed, advice.LUGGING_MIN_SPEED) and (c.rpm or 0) > 500,
          lambda c: {"rpm": c.rpm, "load": c.load, "speed": c.speed}, sustain=2.0, cooldown=60, only=PETROL_ONLY),
    _Rule("hard_optrekken", "hard_optrekken", lambda c: _gt(c.accel, advice.HARD_ACCEL_MS2),
          lambda c: {"accel": c.accel, "speed": c.speed}, sustain=0.0, cooldown=20),
    _Rule("hard_remmen", "hard_remmen", lambda c: c.accel is not None and c.accel <= advice.HARD_BRAKE_MS2,
          lambda c: {"accel": c.accel, "speed": c.speed}, sustain=0.0, cooldown=20),
    _Rule("overtoeren", "overtoeren", lambda c: _gt(c.rpm, advice.OVERREV_RPM),
          lambda c: {"rpm": c.rpm}, sustain=0.3, cooldown=30, only=PETROL_ONLY),
    _Rule("oververhitting", "oververhitting", lambda c: _gt(c.cool, advice.OVERHEAT_WARN_C),
          lambda c: {"coolant": c.cool}, sustain=5.0, cooldown=120),
    _Rule("olie_heet", "olie_heet", lambda c: _gt(c.oil, advice.OIL_WARN_C),
          lambda c: {"oil": c.oil}, sustain=10.0, cooldown=300),
    _Rule("lv_warn", "lage_laadspanning", lambda c: _gt(c.rpm, 600) and _lt(c.volts, advice.LOW_VOLT_WARN),
          lambda c: {"volts": c.volts, "rpm": c.rpm}, sustain=30.0, cooldown=120),
    _Rule("lv_danger", "lage_laadspanning", lambda c: _gt(c.rpm, 600) and _lt(c.volts, advice.LOW_VOLT_DANGER),
          lambda c: {"volts": c.volts, "rpm": c.rpm}, sustain=8.0, cooldown=120),
    _Rule("trim_warn", "brandstofcorrectie",
          lambda c: c.trim is not None and abs(c.trim) >= advice.TRIM_WARN and _gt(c.rpm, 600) and _gt(c.cool, 70),
          lambda c: {"trim": c.trim, "stft": c.stft, "ltft": c.ltft}, sustain=20.0, cooldown=300),
    _Rule("trim_danger", "brandstofcorrectie",
          lambda c: c.trim is not None and abs(c.trim) >= advice.TRIM_DANGER and _gt(c.rpm, 600) and _gt(c.cool, 70),
          lambda c: {"trim": c.trim, "stft": c.stft, "ltft": c.ltft}, sustain=10.0, cooldown=300),
    _Rule("weinig_turbo", "weinig_turbodruk",
          lambda c: _gt(c.pedal, advice.BOOST_LOW_PEDAL) and _gt(c.rpm, advice.BOOST_LOW_RPM)
          and (_lt(c.map, advice.BOOST_LOW_MAP_KPA) or
               (c.boost_cmd is not None and c.boost_act is not None and c.boost_cmd >= 150 and c.boost_cmd - c.boost_act >= 40)),
          lambda c: {"rpm": c.rpm, "map": c.map, "pedal": c.pedal}, sustain=2.0, cooldown=60, only=PETROL_ONLY),
    _Rule("klop", "klop_mogelijk", lambda c: _gt(c.knock, advice.KNOCK_EVENT),
          lambda c: {"retard": c.retard, "knock": c.knock, "rpm": c.rpm, "load": c.load}, sustain=0.8, cooldown=60, only=PETROL_ONLY),
    _Rule("lang_stationair", "lang_stationair",
          lambda c: c.on and _lt(c.speed, 1.5) and _gt(c.rpm, 400),
          lambda c: {"seconds": c.elapsed}, sustain=advice.LONG_IDLE_S, cooldown=600),
    _Rule("hoge_snelheid", "hoge_snelheid", lambda c: _gt(c.speed, advice.HIGH_SPEED_KMH),
          lambda c: {"speed": c.speed}, sustain=30.0, cooldown=600),
)

# accumulator names (all plain numbers so a checkpoint can be finalised after a crash)
_ACC0 = {"dist_m": 0.0, "moving_s": 0.0, "run_s": 0.0, "idle_s": 0.0, "cold_s": 0.0, "coolant_known_s": 0.0,
         "fast_s": 0.0, "hirpm_s": 0.0, "firm_s": 0.0, "fuel_l": 0.0, "fuel_cover_s": 0.0, "max_speed": 0.0,
         "max_rpm": 0.0, "max_coolant": -999.0, "min_volts": 999.0, "samples_n": 0.0}


@dataclass
class _Trip:
    id: str
    t0: float
    reason: str
    vin: str | None
    acc: dict = field(default_factory=lambda: dict(_ACC0))
    samples: list = field(default_factory=list)
    events: list = field(default_factory=list)
    last_tick: float | None = None
    last_data: float = 0.0
    off_since: float | None = None
    last_checkpoint: float = 0.0
    hist: deque = field(default_factory=lambda: deque(maxlen=12))
    rule_since: dict = field(default_factory=dict)
    rule_fired: dict = field(default_factory=dict)
    start_info: dict = field(default_factory=dict)
    fuel_sources: dict = field(default_factory=dict)
    save_error: str | None = None
    closed: bool = False                  # set when the trip is finished: a late background checkpoint must not overwrite it


def _bus_val(bus: SignalBus, key: str, now: float, max_age: float) -> float | None:
    """A numeric, finite, fresh value from the bus, else None (unknown)."""
    s = bus.get(key)
    if s is None or isinstance(s.value, bool) or not isinstance(s.value, (int, float)):
        return None
    if now - s.t > max_age or s.t - now > 5.0 or not math.isfinite(s.value):
        return None
    return float(s.value)


def read_signals(bus: SignalBus, now: float) -> dict:
    """The values the event rules and the trip samples use, each None when not fresh."""
    v = lambda k, age: _bus_val(bus, k, now, age)       # noqa: E731
    volts = v("afgeleid.accu", FRESH_SLOW)
    if volts is None:
        volts = v("ecu_voltage", FRESH_SLOW)
    if volts is None:
        volts = v("systeem.accu", FRESH_SLOW)
    pedal = v("afgeleid.gaspedaal", FRESH_FAST)
    if pedal is None:
        pedal = v("pedal_d", FRESH_FAST)
    if pedal is None:
        pedal = v("pedal_rel", FRESH_FAST)
    return {
        "speed": v("speed", FRESH_FAST), "rpm": v("rpm", FRESH_FAST),
        "cool": v("coolant_temp", FRESH_SLOW), "load": v("engine_load", FRESH_SLOW),
        "pedal": pedal, "map": v("map", FRESH_FAST),
        "boost": v("afgeleid.boost_kpa", FRESH_FAST), "gear": v("afgeleid.versnelling", FRESH_FAST),
        "l100": v("afgeleid.verbruik_l100", FRESH_FAST), "lh": v("afgeleid.verbruik_lh", FRESH_FAST),
        "volts": volts, "knock": v("afgeleid.klop_indicatie", FRESH_FAST),
        "retard": v("afgeleid.ontsteking_terugname", FRESH_FAST),
        "stft": v("stft_b1", 15.0), "ltft": v("ltft_b1", 60.0), "oil": v("oil_temp", 30.0),
        "boost_cmd": v("boost_cmd_a", FRESH_FAST), "boost_act": v("boost_act_a", FRESH_FAST),
    }


def make_ctx(c: dict, on: bool, accel: float | None) -> "_Ctx":
    trims = [x for x in (c["stft"], c["ltft"]) if x is not None]
    return _Ctx(speed=c["speed"], rpm=c["rpm"], cool=c["cool"], load=c["load"], pedal=c["pedal"], map=c["map"],
                boost_cmd=c["boost_cmd"], boost_act=c["boost_act"], volts=c["volts"],
                trim=(sum(trims) if trims else None), stft=c["stft"], ltft=c["ltft"], knock=c["knock"],
                retard=c["retard"], oil=c["oil"], accel=accel, on=on)


def eval_rules(rules, ctx: "_Ctx", now: float, since: dict, fired: dict) -> list[tuple[str, dict, dict]]:
    """Run event rules with sustain times and per-(kind, severity) cooldowns. Returns [(kind, values, built)]."""
    out = []
    for r in rules:
        try:
            active = bool(r.cond(ctx))
        except Exception:  # noqa: BLE001
            log.exception("regel %s faalde", r.name)
            active = False
        if not active:
            since.pop(r.name, None)
            continue
        t0 = since.setdefault(r.name, now)
        if now - t0 < r.sustain:
            continue
        ctx.elapsed = now - t0
        vals = {k: v for k, v in r.values(ctx).items() if v is not None}
        built = advice.build_event(r.kind, vals)
        key = (r.kind, built["severity"])
        last = fired.get(key)
        if last is not None and now - last < r.cooldown:
            continue
        fired[key] = now
        out.append((r.kind, vals, built))
    return out


class TripRecorder:
    def __init__(self, bus: SignalBus, store_dir: Path, emit: Callable[[str, Any], None], auto: Callable[[], bool], *,
                 clock: Callable[[], float] = time.time, fuel_price: Callable[[], float | None] | None = None,
                 vin: Callable[[], str | None] | None = None, car_kind: Callable[[], str | None] | None = None,
                 reference_l100: Callable[[], float | None] | None = None):
        self.bus = bus
        self.dir = Path(store_dir)
        self._car_kind = car_kind or (lambda: None)             # "benzine" | "diesel" | "hybride" | "elektrisch" | None (unknown)
        self._reference_l100 = reference_l100 or (lambda: None)   # catalogue consumption of THIS car, None when none is known
        self._emit = emit
        self._auto = auto
        self._clock = clock
        self._price = fuel_price
        self._vin = vin
        self._active: _Trip | None = None
        self._need_standstill = False
        self._task: asyncio.Task | None = None
        self._last_status_emit = 0.0
        self._tick_err = 0.0
        self._bg_io = False                       # True under start_ticker(): checkpoints are written by a worker thread
        self._ckpt_future: asyncio.Future | None = None
        self._io_lock = threading.Lock()
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.error("Ritmap niet aan te maken (%s): %s", self.dir, e)
        self._off = bus.subscribe(self._on_signal)
        self._recover()

    # ---- lifecycle ---------------------------------------------------------------------------------------------------
    def start_ticker(self) -> None:
        """Run tick() every 0.5 s on the running event loop (call once at startup)."""
        self._bg_io = True
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run(), name="trip-ticker")

    async def close(self) -> None:
        self._off()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await asyncio.wait_for(task, 3.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
        if self._active is not None:
            self.stop(reason="afgesloten")

    async def _run(self) -> None:
        try:
            while True:
                await asyncio.sleep(SAMPLE_DT)
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - keep recording; log at most every 10 s
                    now = time.monotonic()
                    if now - self._tick_err > 10:
                        self._tick_err = now
                        log.exception("ritopname-tick faalde")
        except asyncio.CancelledError:
            raise

    # ---- bus ----------------------------------------------------------------------------------------------------------
    def _on_signal(self, sig: Signal) -> None:
        if sig.key != "speed" or isinstance(sig.value, bool) or not isinstance(sig.value, (int, float)):
            return
        v = float(sig.value)
        if v <= 1.0:
            self._need_standstill = False
        if self._active is None and v > AUTO_START_KMH and not self._need_standstill:
            try:
                enabled = bool(self._auto())
            except Exception:  # noqa: BLE001
                log.exception("auto()-instelling lezen faalde")
                enabled = False
            if enabled:
                self._begin("auto", sig.t)

    # ---- public API -------------------------------------------------------------------------------------------------------
    def start(self, reason: str = "handmatig") -> dict:
        if self._active is None:
            self._begin(reason, self._clock())
        return self.status()

    def stop(self, reason: str = "handmatig") -> dict | None:
        t = self._active
        if t is None:
            return None
        end = t.last_tick if t.last_tick is not None else self._clock()
        meta = self._finish(t, end, reason)
        return meta

    def status(self) -> dict:
        t = self._active
        if t is None:
            return {"running": False, "auto": self._safe_auto(), "id": None}
        now = t.last_tick if t.last_tick is not None else t.t0
        a = t.acc
        return {"running": True, "auto": self._safe_auto(), "id": t.id, "reason": t.reason, "started": t.t0,
                "duration_s": round(max(0.0, now - t.t0), 1), "distance_km": round(a["dist_m"] / 1000.0, 2),
                "events": len(t.events), "last_event": (t.events[-1] if t.events else None),
                "save_error": t.save_error}

    def list(self) -> list[dict]:
        out: list[dict] = []
        try:
            files = sorted(self.dir.glob("*.meta.json"), reverse=True)
        except OSError as e:
            log.error("Ritten lezen mislukt: %s", e)
            return out
        for p in files:
            try:
                out.append(safe_loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError) as e:
                log.warning("Rit-overzicht %s onleesbaar: %s", p.name, e)
        return out

    def get(self, id: str) -> dict:
        p = self._path(id)
        if self._active is not None and self._active.id == id:
            return self._full(self._active, final=False)
        try:
            return safe_loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotFound(_t("Deze rit bestaat niet (meer).")) from None
        except (OSError, ValueError) as e:
            log.error("Rit %s onleesbaar: %s", id, e)
            raise NotFound(_t("Deze rit kon niet gelezen worden.")) from None

    def delete(self, id: str) -> None:
        p = self._path(id)
        if self._active is not None and self._active.id == id:
            raise BadRequest(_t("Deze rit loopt nog. Stop hem eerst."))
        if not p.exists():
            raise NotFound(_t("Deze rit bestaat niet (meer)."))
        for q in (p, self._meta_path(id)):
            try:
                q.unlink(missing_ok=True)
            except OSError as e:
                log.error("Rit wissen mislukt (%s): %s", q, e)
                raise BadRequest(_t("De rit kon niet gewist worden.")) from None

    # ---- paths -----------------------------------------------------------------------------------------------------------
    def _path(self, id: str) -> Path:
        if not isinstance(id, str) or not TRIP_ID_RE.match(id):
            raise BadRequest(_t("Ongeldige rit-id."))
        return self.dir / f"{id}.json"

    def _meta_path(self, id: str) -> Path:
        return self.dir / f"{id}.meta.json"

    def _safe_auto(self) -> bool:
        try:
            return bool(self._auto())
        except Exception:  # noqa: BLE001
            log.debug("auto-modus niet leesbaar", exc_info=True)
            return False

    # ---- start / finish ----------------------------------------------------------------------------------------------------
    def _begin(self, reason: str, now: float) -> None:
        base = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        tid, n = base, 1
        while (self.dir / f"{tid}.json").exists():
            n += 1
            tid = f"{base}-{n}"
        vin = None
        if self._vin is not None:
            try:
                vin = self._vin()
            except Exception:  # noqa: BLE001
                log.exception("VIN ophalen voor rit faalde")
        t = _Trip(id=tid, t0=now, reason=reason, vin=vin, last_data=now, last_checkpoint=now)
        c = self._read(now)
        t.start_info = {k: v for k, v in {"coolant": c.get("cool"), "odometer": self._val("odometer", now, 3600),
                                         "fuel_level": self._val("fuel_level", now, 600),
                                         "volts": c.get("volts")}.items() if v is not None}
        self._active = t
        log.info("Rit gestart (%s): %s", reason, tid)
        self._emit("trip", self.status())

    def _finish(self, t: _Trip, end: float, reason: str) -> dict:
        self._active = None
        t.closed = True
        # After a manual stop or "engine off" a new trip waits for a standstill. After a data dropout it does not: the
        # car may well still be moving, and the next speed reading must be able to open a new trip.
        self._need_standstill = reason != "geen data"
        self._maybe_cold_trip_event(t, end)
        full = self._full(t, final=True, ended=end, stop_reason=reason)
        try:
            with self._io_lock:
                _atomic_write(self._path(t.id), full)
                _atomic_write(self._meta_path(t.id), self._meta(full))
        except OSError as e:
            log.error("Rit %s bewaren mislukt: %s", t.id, e)
            full["save_error"] = f"De rit kon niet bewaard worden: {e}"
        log.info("Rit gestopt (%s): %s, %.1f km", reason, t.id, t.acc["dist_m"] / 1000.0)
        self._emit("trip", self.status())
        return self._meta(full) | ({"save_error": full["save_error"]} if "save_error" in full else {})

    def _maybe_cold_trip_event(self, t: _Trip, end: float) -> None:
        a = t.acc
        dur = end - t.t0
        if a["run_s"] > 60 and dur < 15 * 60 and a["max_coolant"] > -900 and a["max_coolant"] < advice.COOLANT_COLD_C:
            self._add_event(t, end, "koude_rit", {"seconds": dur, "max_coolant": a["max_coolant"]}, emit=False)

    @staticmethod
    def _meta(full: dict) -> dict:
        s = full.get("summary") or {}
        return {"id": full["id"], "started": full["started"], "ended": full.get("ended"), "open": full.get("open", False),
                "reason": full.get("reason"), "stop_reason": full.get("stop_reason"), "vin": full.get("vin"),
                "summary": s, "events_count": len(full.get("events") or [])}

    def _recover(self) -> None:
        """Finalise trip files left open by a crash or power loss."""
        try:
            files = list(self.dir.glob("*.json"))
        except OSError:
            return
        for p in files:
            if p.name.endswith(".meta.json") or p.name.endswith(".tmp"):
                continue
            try:
                d = safe_loads(p.read_text(encoding="utf-8"))
                if not isinstance(d, dict):
                    raise ValueError("geen rit")
                if not d.get("open"):
                    if not self._meta_path(d["id"]).exists():
                        _atomic_write(self._meta_path(d["id"]), self._meta(d))
                    continue
                acc = dict(_ACC0)
                acc.update(d.get("acc") or {})
                end = float(d.get("last_tick") or d["started"])
                d["open"] = False
                d["ended"] = end
                d["stop_reason"] = "onderbroken (app of auto uit)"
                d["summary"] = self._summarize(acc, d.get("events") or [], end - float(d["started"]), self._price_now(),
                                               d.get("fuel_sources") or {}, self._reference_l100())
                _atomic_write(p, d)
                _atomic_write(self._meta_path(d["id"]), self._meta(d))
                log.warning("Onderbroken rit %s afgesloten", d["id"])
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
                # unreadable (e.g. an empty file after a power cut): set it aside once instead of failing on every start
                dest = quarantine(p)
                log.warning("Rit-bestand %s onleesbaar (%s); apart gezet als %s", p.name, e, dest.name if dest else "?")
            except OSError as e:
                log.warning("Rit-bestand %s overgeslagen: %s", p.name, e)

    def _price_now(self) -> float | None:
        if self._price is None:
            return None
        try:
            p = self._price()
        except Exception:  # noqa: BLE001
            log.exception("brandstofprijs ophalen faalde")
            return None
        return float(p) if isinstance(p, (int, float)) and not isinstance(p, bool) and 0 < p < 20 else None

    # ---- reading the bus -----------------------------------------------------------------------------------------------------
    def _val(self, key: str, now: float, max_age: float) -> float | None:
        return _bus_val(self.bus, key, now, max_age)

    def _read(self, now: float) -> dict:
        return read_signals(self.bus, now)

    @staticmethod
    def _slope(hist: deque, now: float, window: float = 1.0) -> float | None:
        pts = [(a, b) for a, b in hist if now - a <= window + 1e-6]
        if len(pts) < 2 or pts[-1][0] - pts[0][0] < 0.45:
            return None
        ts = [p[0] for p in pts]
        vs = [p[1] for p in pts]
        mt, mv = sum(ts) / len(ts), sum(vs) / len(vs)
        den = sum((x - mt) ** 2 for x in ts)
        if den <= 0:
            return None
        return sum((x - mt) * (y - mv) for x, y in zip(ts, vs)) / den / 3.6

    # ---- the tick ------------------------------------------------------------------------------------------------------------
    def tick(self, now: float | None = None) -> None:
        """Take a sample, update statistics, detect events, apply the auto-stop rules."""
        t = self._active
        if t is None:
            return
        now = self._clock() if now is None else now
        if t.last_tick is not None and now - t.last_tick < SAMPLE_DT - 1e-6:
            return
        c = self._read(now)
        have = c["speed"] is not None or c["rpm"] is not None
        if have:
            t.last_data = now
        if now - t.last_data >= AUTO_STOP_S:
            self._finish(t, t.last_data, "geen data")      # the dead time is not part of the trip
            return
        if now - t.t0 >= MAX_TRIP_S:
            self._finish(t, now, "maximale duur")
            return
        # engine state (rpm unknown + speed known: assume running while moving)
        rpm, speed = c["rpm"], c["speed"]
        moving = bool(speed and speed > 1.5)
        # A hybrid drives with its engine stopped: rpm 0 while it moves is not "motor uit". For a car that is not known to be one, rpm 0
        # still counts as off, whether or not it rolls on (an engine that died while driving).
        stops_by_design = self._car_kind() == "hybride"
        on = (rpm >= 400 or (moving and stops_by_design)) if rpm is not None else moving
        if rpm is not None and rpm < 100 and not (moving and stops_by_design):
            t.off_since = t.off_since if t.off_since is not None else now
            if now - t.off_since >= AUTO_STOP_S:
                self._finish(t, t.off_since, "motor uit")
                return
        else:
            t.off_since = None
        dt = 0.0 if t.last_tick is None else now - t.last_tick
        if dt > 5.0:
            dt = 0.0                                    # data gap: do not integrate across it
        dt = min(dt, 2.0)
        t.last_tick = now
        if not have and not on:
            return
        a = t.acc
        if speed is not None:
            t.hist.append((now, speed))
            a["dist_m"] += speed / 3.6 * dt
            a["max_speed"] = max(a["max_speed"], speed)
            if speed >= 1.5:
                a["moving_s"] += dt
            if speed >= advice.HIGH_SPEED_KMH:
                a["fast_s"] += dt
        accel = self._slope(t.hist, now)
        c["accel"] = accel
        if on:
            a["run_s"] += dt
            if speed is not None and speed < 1.5 and rpm is not None and rpm >= 400:
                a["idle_s"] += dt
            if c["cool"] is not None:
                a["coolant_known_s"] += dt
                if c["cool"] < advice.COOLANT_COLD_C:
                    a["cold_s"] += dt
            if rpm is not None and rpm >= advice.HIGH_RPM_SHARE:
                a["hirpm_s"] += dt
            if c["lh"] is not None:
                a["fuel_l"] += c["lh"] * dt / 3600.0
                a["fuel_cover_s"] += dt
                s = self.bus.get("afgeleid.verbruik_bron")
                if s is not None and isinstance(s.value, str):
                    t.fuel_sources[s.value] = t.fuel_sources.get(s.value, 0.0) + dt
        if accel is not None and accel >= advice.FIRM_ACCEL_MS2:
            a["firm_s"] += dt
        if rpm is not None:
            a["max_rpm"] = max(a["max_rpm"], rpm)
        if c["cool"] is not None:
            a["max_coolant"] = max(a["max_coolant"], c["cool"])
        if c["volts"] is not None and on:
            a["min_volts"] = min(a["min_volts"], c["volts"])
        self._detect(t, now, c, on, accel)
        # sample
        row: dict[str, Any] = {"t": round(now - t.t0, 1)}
        for k, src in (("v", "speed"), ("n", "rpm"), ("ct", "cool"), ("ld", "load"), ("p", "pedal"), ("b", "boost"),
                       ("g", "gear"), ("l", "l100"), ("fh", "lh"), ("u", "volts"), ("k", "knock")):
            val = c.get(src)
            if val is not None:
                row[k] = round(val, 2 if k in ("u", "k", "fh") else 1)
        if accel is not None:
            row["a"] = round(accel, 2)
        t.samples.append(row)
        a["samples_n"] += 1
        if now - t.last_checkpoint >= CHECKPOINT_S:
            self._checkpoint(t, now)
        if now - self._last_status_emit >= 5.0:
            self._last_status_emit = now
            self._emit("trip", self.status())

    # ---- events -----------------------------------------------------------------------------------------------------------------
    def _detect(self, t: _Trip, now: float, c: dict, on: bool, accel: float | None) -> None:
        car = self._car_kind()
        rules = tuple(r for r in RULES if r.only is None or car is None or car in r.only)
        for kind, vals, _ in eval_rules(rules, make_ctx(c, on, accel), now, t.rule_since, t.rule_fired):
            self._add_event(t, now, kind, vals)

    def _add_event(self, t: _Trip, now: float, kind: str, values: dict, emit: bool = True) -> None:
        built = advice.build_event(kind, values)
        ev = {"t": round(now - t.t0, 1), "kind": kind, "severity": built["severity"], "title_nl": built["title_nl"],
              "advice_nl": built["advice_nl"], "values": {k: _r(v, 2) for k, v in values.items()}}
        t.events.append(ev)
        if emit:
            try:
                self._emit("trip_event", {"trip_id": t.id, **ev})
            except Exception:  # noqa: BLE001 - a broken listener must not break recording
                log.exception("trip_event versturen faalde")

    # ---- persistence ---------------------------------------------------------------------------------------------------------
    def _checkpoint(self, t: _Trip, now: float) -> None:
        t.last_checkpoint = now
        if self._bg_io:
            # Running under the event loop (start_ticker): serialising a long trip costs hundreds of ms, so snapshot cheaply
            # here and let a worker thread do the JSON and the disk. One write at a time; a busy one skips this round.
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                if self._ckpt_future is not None and not self._ckpt_future.done():
                    return
                snap = self._full(t, final=False)
                snap["samples"], snap["events"], snap["acc"] = list(t.samples), list(t.events), dict(t.acc)
                self._ckpt_future = loop.run_in_executor(None, self._checkpoint_write, t, snap)
                return
        try:
            _atomic_write(self._path(t.id), self._full(t, final=False))
            t.save_error = None
        except OSError as e:
            t.save_error = f"Tussentijds bewaren mislukt: {e}"
            log.error("Rit %s bewaren mislukt: %s", t.id, e)

    def _checkpoint_write(self, t: _Trip, snap: dict) -> None:
        with self._io_lock:
            if t.closed:
                return                      # the trip finished meanwhile: its final file must not be overwritten
            try:
                _atomic_write(self._path(t.id), snap)
                t.save_error = None
            except OSError as e:
                t.save_error = f"Tussentijds bewaren mislukt: {e}"
                log.error("Rit %s bewaren mislukt: %s", t.id, e)

    def _full(self, t: _Trip, final: bool, ended: float | None = None, stop_reason: str | None = None) -> dict:
        last = ended if ended is not None else (t.last_tick if t.last_tick is not None else t.t0)
        d = {"id": t.id, "version": 1, "open": not final, "reason": t.reason, "stop_reason": stop_reason, "vin": t.vin,
             "started": t.t0, "ended": ended, "last_tick": last, "start_info": t.start_info, "acc": t.acc,
             "fuel_sources": t.fuel_sources, "events": t.events, "samples": t.samples,
             "summary": self._summarize(t.acc, t.events, last - t.t0, self._price_now(), t.fuel_sources, self._reference_l100())}
        return d

    # ---- summary & score -------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _summarize(acc: dict, events: list[dict], duration: float, price: float | None, fuel_sources: dict, ref: float | None = None) -> dict:
        a = {**_ACC0, **acc}
        km = a["dist_m"] / 1000.0
        run_s = a["run_s"]
        idle_share = a["idle_s"] / run_s if run_s > 30 else None
        cold_share = a["cold_s"] / a["coolant_known_s"] if a["coolant_known_s"] > 30 else None
        moving = a["moving_s"]
        fast_share = a["fast_s"] / moving if moving > 30 else None
        hi_share = a["hirpm_s"] / run_s if run_s > 30 else None
        kinds: dict[str, int] = {}
        for e in events:
            kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
        fuel = None
        coverage = a["fuel_cover_s"] / run_s if run_s > 0 else 0.0
        if a["fuel_cover_s"] > 30 and coverage >= 0.5:
            liters = a["fuel_l"] / coverage if coverage < 1 else a["fuel_l"]      # extrapolate over uncovered engine time
            src = max(fuel_sources, key=fuel_sources.get) if fuel_sources else "onbekend"
            fuel = {"label": "schatting", "liters": round(liters, 2), "bron": src, "dekking": round(coverage, 2),
                    "l100": round(liters / km * 100.0, 1) if km >= 1.0 else None,
                    "kosten_eur": round(liters * price, 2) if price else None,
                    "prijs_per_liter": price,
                    "uitleg_nl": "Schatting uit brandstofdebiet of luchtmassa en lambda; kan 10 tot 15 % afwijken."}
        stats = {"idle_share": idle_share, "cold_share": cold_share, "fast_share": fast_share, "high_rpm_share": hi_share,
                 "duration_s": duration, "l100": (fuel or {}).get("l100")}
        score = TripRecorder._score(a, kinds, events, km, duration, idle_share, cold_share, fast_share, hi_share, fuel, ref)
        tips = TripRecorder._tips(events, stats)
        return {"distance_km": round(km, 2), "duration_s": round(duration, 1), "moving_s": round(moving, 1),
                "avg_speed_kmh": round(km / (duration / 3600.0), 1) if duration > 60 and km > 0.2 else None,
                "avg_moving_kmh": round(km / (moving / 3600.0), 1) if moving > 30 and km > 0.2 else None,
                "max_speed_kmh": _r(a["max_speed"], 0) if a["max_speed"] > 0 else None,
                "max_rpm": _r(a["max_rpm"], 0) if a["max_rpm"] > 0 else None,
                "max_coolant": _r(a["max_coolant"], 0) if a["max_coolant"] > -900 else None,
                "min_volts_running": round(a["min_volts"], 2) if a["min_volts"] < 900 else None,
                "fuel": fuel, "idle": {"seconds": round(a["idle_s"], 1), "share": _r(idle_share, 3) if idle_share is not None else None},
                "cold": {"seconds": round(a["cold_s"], 1), "share": _r(cold_share, 3) if cold_share is not None else None},
                "events": kinds, "score": score, "tips": tips}

    @staticmethod
    def _score(a: dict, kinds: dict, events: list[dict], km: float, duration: float, idle_share, cold_share, fast_share,
               hi_share, fuel, ref: float | None = None) -> dict:
        if km < advice.MIN_SCORE_KM or duration < advice.MIN_SCORE_S:
            return {"totaal": None, "uitleg_nl": "Te kort voor een score (minstens 1 km en 1,5 minuut nodig).",
                    "onderdelen": {}}
        norm = max(km, 3.0) / 10.0
        moving = max(a["moving_s"], 1.0)

        def part(name: str, items: list[tuple[float, str]], note: str = "") -> dict:
            pts = [(round(p), why) for p, why in items if p >= 0.5]
            score = max(0, 100 - sum(p for p, _ in pts))
            return {"score": score, "naam": advice.SCORE_NAMES[name],
                    "aftrek": [{"punten": p, "reden": why} for p, why in pts],
                    "uitleg_nl": (" ".join(f"−{p}: {why}." for p, why in pts) or "Geen aftrek.") + (" " + note if note else "")}

        hb, ha = kinds.get("hard_remmen", 0), kinds.get("hard_optrekken", 0)
        firm = a["firm_s"] / moving
        rustig = part("rustig", [
            (min(40.0, 6.0 * hb / norm), f"{hb}× hard remmen"),
            (min(30.0, 4.0 * ha / norm), f"{ha}× hard optrekken"),
            (min(15.0, 60.0 * firm), f"{advice.n(firm * 100, 0, '%')} van de rijtijd stevig optrekken"),
        ])
        sev_pen = 0.0
        heat = [e for e in events if e["kind"] == "oververhitting"]
        for e in heat:
            sev_pen += 25.0 if e["severity"] == "ernstig" else 10.0
        zorg_items = [
            (min(30.0, 10.0 * kinds.get("koud_hard", 0)), f"{kinds.get('koud_hard', 0)}× koude motor hard belast"),
            (min(25.0, 8.0 * kinds.get("overtoeren", 0)), f"{kinds.get('overtoeren', 0)}× overtoeren"),
            (min(40.0, sev_pen), f"{len(heat)}× te hoge motortemperatuur"),
            (min(15.0, 3.0 * kinds.get("lugging", 0)), f"{kinds.get('lugging', 0)}× te lage toeren bij veel gas"),
            (min(25.0, 8.0 * kinds.get("klop_mogelijk", 0)), f"{kinds.get('klop_mogelijk', 0)}× mogelijke klop (indirect)"),
            (min(15.0, 5.0 * kinds.get("olie_heet", 0)), f"{kinds.get('olie_heet', 0)}× hete olie"),
        ]
        if cold_share is not None and cold_share >= 0.5 and a["run_s"] >= 120:
            zorg_items.append((10.0, "meer dan de helft van de rit met een koude motor"))
        zorg = part("motor_zorg", zorg_items)
        z_items: list[tuple[float, str]] = []
        if idle_share is not None and idle_share > advice.ECO_IDLE_SHARE:
            z_items.append((min(20.0, (idle_share - advice.ECO_IDLE_SHARE) * 100 * 0.8),
                            f"{advice.n(idle_share * 100, 0, '%')} stationair gedraaid"))
        if fast_share is not None:
            z_items.append((min(15.0, fast_share * 50.0), f"{advice.n(fast_share * 100, 0, '%')} sneller dan "
                                                         f"{advice.n(advice.HIGH_SPEED_KMH, 0, 'km/u')}"))
        if hi_share is not None:
            z_items.append((min(20.0, hi_share * 60.0), f"{advice.n(hi_share * 100, 0, '%')} op hoog toerental"))
        z_items.append((min(15.0, 2.0 * ha), f"{ha}× hard optrekken"))
        note = ""
        if fuel and fuel.get("l100") is not None and ref is not None:
            z_items.append((min(45.0, max(0.0, fuel["l100"] - ref) * 6.0),
                            f"geschat verbruik {advice.n(fuel['l100'], 1, 'l/100 km')} boven de richtwaarde "
                            f"{advice.n(ref, 1)} (stads- en korte ritten komen er altijd hoger uit)"))
        elif fuel and fuel.get("l100") is not None:
            note = ("Het verbruik is geschat, maar AutoCAN kent voor deze auto geen catalogusverbruik om het mee te vergelijken. "
                    "Het telt daarom niet mee in de score.")
        else:
            note = "Geen verbruiksmeting beschikbaar: deze score is gebaseerd op rijgedrag alleen (beperkt betrouwbaar)."
        zuinig = part("zuinig", z_items, note)
        zuinig["beperkt"] = not (fuel and fuel.get("l100") is not None and ref is not None)
        parts = {"rustig": rustig, "motor_zorg": zorg, "zuinig": zuinig}
        wsum = sum(advice.SCORE_WEIGHTS[k] for k in parts)
        total = round(sum(advice.SCORE_WEIGHTS[k] * parts[k]["score"] for k in parts) / wsum)
        return {"totaal": total, "onderdelen": parts, "gewichten": advice.SCORE_WEIGHTS, "uitleg_nl": advice.SCORE_INTRO_NL}

    @staticmethod
    def _tips(events: list[dict], stats: dict) -> list[str]:
        by_kind: dict[str, list[dict]] = {}
        for e in events:
            by_kind.setdefault(e["kind"], []).append(e)
        ranked = sorted(by_kind.values(), key=lambda es: (-max(advice.SEV_RANK[e["severity"]] for e in es), -len(es)))
        tips: list[str] = []
        for es in ranked[:3]:
            e = max(es, key=lambda x: advice.SEV_RANK[x["severity"]])
            cnt = f" ({len(es)}×)" if len(es) > 1 else ""
            if e["advice_nl"]:
                tips.append(f"{e['title_nl']}{cnt}: {e['advice_nl']}")
        for _, text in advice.tips_from_stats(stats):
            if len(tips) >= 5:
                break
            tips.append(text)
        return tips


# ===================================================================================================================
# Performance timers
# ===================================================================================================================
QUARTER_MILE_M = 402.336
EIGHTH_MILE_M = QUARTER_MILE_M / 2
# distances from standstill whose time is kept with a run: 1 foot (where a drag strip starts its clock), 60 feet, 1/8 mile, 1/4 mile
SPLITS_M = (0.3048, 18.288, EIGHTH_MILE_M, QUARTER_MILE_M)
PERF_LABELS = {"0-100": "0 tot 100 km/u", "80-120": "80 tot 120 km/u", "100-0": "100 tot 0 km/u (remmen)",
               "kwartmijl": "Kwart mijl (402 m)", "achtste": "Achtste mijl (201 m)"}
RANGE_RE = re.compile(r"^(\d{1,3})-(\d{1,3})$")


def perf_range(kind: str) -> tuple[int, int] | None:
    """(from, to) in km/h of a kind like "60-140", or None. To 0 is braking; from 0 is a standing start."""
    m = RANGE_RE.match(kind) if isinstance(kind, str) else None
    a, b = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    ok = m and max(a, b) <= 350 and (b >= 20 if a == 0 else a >= 20 if b == 0 else a >= 20 and b - a >= 10)
    return (a, b) if ok else None


def perf_label(kind: str) -> str:
    a_b = perf_range(kind)
    return PERF_LABELS.get(kind) or (f"{a_b[0]} tot {a_b[1]} km/u" + (" (remmen)" if a_b[1] == 0 else "") if a_b else kind)


PERF_WARNING_NL = ("Alleen op een afgesloten terrein of circuit gebruiken, nooit in het verkeer. De tijd komt uit de "
                   "snelheid die de auto via OBD meldt (hele km/u, enkele keren per seconde) en is dus een indicatie, "
                   "geen officiële meting.")


@dataclass(slots=True)
class _Run:
    kind: str
    phase: str = "wacht"          # wacht | bezig
    stood: bool = False
    t0: float = 0.0
    dist: float = 0.0
    vmax: float = 0.0
    max_gap: float = 0.0
    n: int = 0
    splits: list = field(default_factory=list)     # [{m, s, kmh}] from a standing start
    green: float | None = None                     # reaction mode: when the light turns green


class PerfTimers:
    def __init__(self, bus: SignalBus, store_path: Path | None = None, emit: Callable[[str, Any], None] | None = None):
        self.bus = bus
        self.path = Path(store_path) if store_path else None
        self._emit = emit or (lambda *_: None)
        self._runs: dict[str, _Run] = {}
        self._prev: tuple[float, float] | None = None
        self._results: list[dict] = []
        self._last_abort: dict[str, str] = {}
        self.context: Callable[[dict], dict] | None = None    # adds what other parts know about a run (slope of the road)
        self._load()
        self._off = bus.subscribe(self._on_signal)

    def detach(self) -> None:
        self._off()

    # ---- API -----------------------------------------------------------------------------------------------------------------
    @staticmethod
    def polling_hint() -> dict:
        return {"pids": [0x0D, 0x0C], "interval_ms": 50,
                "uitleg_nl": "Voor een nauwkeurige tijd moet de snelheid zo vaak mogelijk binnenkomen: lees alleen snelheid "
                             "en toerental, zo snel de adapter toelaat (zet andere live-waarden even uit)."}

    def arm(self, kind: str = "0-100") -> dict:
        kinds = list(PERF_LABELS) if kind == "alle" else [kind]
        for k in kinds:
            if k not in PERF_LABELS and perf_range(k) is None:
                raise BadRequest(_t("Onbekende meting. Kies 0-100, 80-120, 100-0, kwartmijl, achtste, alle of een eigen bereik zoals 60-140."))
        for k in kinds:
            self._runs[k] = _Run(k)
            self._last_abort.pop(k, None)
        return self.status()

    def set_reaction(self, kind: str, green_t: float) -> dict:
        """Reaction mode: the light turns green at `green_t`; only for a run from standstill that has not started yet."""
        run = self._runs.get(kind)
        if run is None or run.phase != "wacht" or not self._standing(kind):
            raise BadRequest(_t("Reactietijd kan alleen bij een meting vanuit stilstand."))
        run.green = green_t
        return self.status()

    @staticmethod
    def _standing(kind: str) -> bool:
        return kind in ("kwartmijl", "achtste") or (perf_range(kind) or (1, 0))[0] == 0

    def disarm(self, kind: str | None = None) -> dict:
        if kind is None or kind == "alle":
            self._runs.clear()
        else:
            self._runs.pop(kind, None)
        return self.status()

    def status(self) -> dict:
        now_s = self.bus.get("speed")
        return {"armed": [{"kind": k, "label": perf_label(k), "phase": r.phase,
                           "uitleg_nl": self._wait_text(k, r)} for k, r in self._runs.items()],
                "last": self._results[0] if self._results else None, "last_abort": dict(self._last_abort),
                "speed": now_s.value if now_s is not None else None,
                "hint": self.polling_hint(), "warning_nl": PERF_WARNING_NL}

    def results(self, kind: str | None = None, limit: int = 50) -> list[dict]:
        out = [r for r in self._results if kind is None or r["kind"] == kind]
        return out[:max(1, limit)]

    def clear_results(self) -> None:
        self._results = []
        self._save()

    @staticmethod
    def _wait_text(kind: str, r: _Run) -> str:
        if r.phase == "bezig":
            return "Bezig met meten..."
        if PerfTimers._standing(kind):
            return "Sta stil; de tijd start zodra je wegrijdt." if not r.stood else "Klaar: geef gas wanneer je wil starten."
        a, b = perf_range(kind)
        if b:
            return f"Rijd onder {a} km/u en versnel door tot {b}: de tijd start bij {a}."
        return f"Rijd boven {a} km/u en rem dan tot stilstand: de tijd start bij {a}."

    # ---- state machine ------------------------------------------------------------------------------------------------------
    def _on_signal(self, sig: Signal) -> None:
        if sig.key != "speed" or isinstance(sig.value, bool) or not isinstance(sig.value, (int, float)):
            return
        try:
            self._step(sig.t, float(sig.value))
        except Exception:  # noqa: BLE001
            log.exception("prestatiemeting faalde")

    def _step(self, t: float, v: float) -> None:
        prev = self._prev
        self._prev = (t, v)
        if prev is None:
            return
        pt, pv = prev
        if t <= pt:
            return
        gap = t - pt
        for kind in list(self._runs):
            run = self._runs.get(kind)
            if run is None:
                continue
            if run.phase == "wacht" and gap > MAX_START_GAP:
                # a run may not start by interpolating across missing data: the start instant would be invented
                run.stood = False
                continue
            if run.phase == "bezig":
                if gap > 1.5:
                    self._abort(kind, "geen snelheid ontvangen tijdens de meting")
                    continue
                run.max_gap = max(run.max_gap, gap)
                run.n += 1
            if kind in ("kwartmijl", "achtste"):
                self._standing_start(run, pt, pv, t, v, None, QUARTER_MILE_M if kind == "kwartmijl" else EIGHTH_MILE_M)
                continue
            a, b = perf_range(kind)
            if a == 0:
                self._standing_start(run, pt, pv, t, v, float(b), None)
            elif b == 0:
                self._brake(run, pt, pv, t, v, gap, float(a))
            else:
                self._rolling(run, pt, pv, t, v, gap, float(a), float(b))

    def _abort(self, kind: str, why: str) -> None:
        self._runs[kind] = _Run(kind)
        self._last_abort[kind] = why
        self._emit("perf", self.status())

    @staticmethod
    def _split(run: _Run, d_prev: float, pt: float, pv: float, t: float, v: float) -> None:
        for m in SPLITS_M[len(run.splits):]:
            if run.dist < m:
                break
            f = (m - d_prev) / (run.dist - d_prev) if run.dist > d_prev else 1.0
            run.splits.append({"m": m, "s": round(pt + f * (t - pt) - run.t0, 2), "kmh": round(pv + f * (v - pv), 1)})

    def _standing_start(self, run: _Run, pt, pv, t, v, target_v: float | None, target_d: float | None) -> None:
        if run.phase == "wacht":
            if v <= 1.0:
                run.stood = True
            elif run.stood and pv <= 1.0:
                run.phase = "bezig"
                run.t0 = pt + (1.0 - pv) / (v - pv) * (t - pt) if v > pv else pt
                run.vmax = v
                run.max_gap = t - pt
                run.n = 1
                run.dist = (1.0 + v) / 2.0 / 3.6 * (t - run.t0)
                run.splits = []
                self._split(run, 0.0, run.t0, 1.0, t, v)
                self._last_abort.pop(run.kind, None)
                self._emit("perf", self.status())
            return
        # running
        run.vmax = max(run.vmax, v)
        if v < run.vmax - 4.0:
            self._abort(run.kind, "gas losgelaten of snelheid gezakt")
            return
        if t - run.t0 > 60.0:
            self._abort(run.kind, "meting duurde te lang")
            return
        d_prev = run.dist
        run.dist += (pv + v) / 2.0 / 3.6 * (t - pt)
        self._split(run, d_prev, pt, pv, t, v)
        if target_v is not None and v >= target_v:
            f = (target_v - pv) / (v - pv) if v > pv else 1.0
            d_at = d_prev + (pv + target_v) / 2.0 / 3.6 * f * (t - pt)
            self._finish(run, pt + f * (t - pt), target_v, d_at)
        elif target_d is not None and run.dist >= target_d:
            f = (target_d - d_prev) / (run.dist - d_prev) if run.dist > d_prev else 1.0
            self._finish(run, pt + f * (t - pt), pv + f * (v - pv), target_d)

    def _rolling(self, run: _Run, pt, pv, t, v, gap, lo: float, hi: float) -> None:
        if run.phase == "wacht":
            if pv < lo <= v and pv >= lo - 20.0:
                run.phase = "bezig"
                run.t0 = pt + (lo - pv) / (v - pv) * (t - pt)
                run.vmax = v
                run.max_gap = gap
                run.n = 1
                self._last_abort.pop(run.kind, None)
                self._emit("perf", self.status())
                if v >= hi:       # absurdly coarse sampling: do not report
                    self._abort(run.kind, "snelheid kwam te traag binnen")
            return
        run.vmax = max(run.vmax, v)
        if v < lo - 2.0 or v < run.vmax - 4.0:
            self._abort(run.kind, "gas losgelaten of snelheid gezakt")
            return
        if t - run.t0 > 40.0:
            self._abort(run.kind, "meting duurde te lang")
            return
        if v >= hi:
            f = (hi - pv) / (v - pv) if v > pv else 1.0
            self._finish(run, pt + f * (t - pt), hi, None)

    def _brake(self, run: _Run, pt, pv, t, v, gap, top: float) -> None:
        if run.phase == "wacht":
            if pv >= top > v:
                run.phase = "bezig"
                run.t0 = pt + (pv - top) / (pv - v) * (t - pt)
                run.vmax = top
                run.max_gap = gap
                run.n = 1
                run.dist = (top + v) / 2.0 / 3.6 * (t - run.t0)
                self._last_abort.pop(run.kind, None)
                self._emit("perf", self.status())
            return
        if v > pv + 4.0 or v > top + 2.0:
            self._abort(run.kind, "gas gegeven tijdens het remmen")
            return
        if t - run.t0 > 40.0:
            self._abort(run.kind, "meting duurde te lang")
            return
        d_prev = run.dist
        run.dist += (pv + v) / 2.0 / 3.6 * (t - pt)
        if v <= 0.5:
            f = (pv - 0.5) / (pv - v) if pv > v else 1.0
            self._finish(run, pt + f * (t - pt), top, d_prev + (run.dist - d_prev) * f)

    def _finish(self, run: _Run, t_end: float, speed: float, dist: float | None) -> None:
        secs = t_end - run.t0
        res = {"kind": run.kind, "label": perf_label(run.kind), "seconds": round(secs, 2),
               "date": datetime.fromtimestamp(t_end).astimezone().isoformat(timespec="seconds"), "t": t_end,
               "speed_kmh": round(speed, 1), "distance_m": round(dist, 1) if dist is not None else None,
               "resolution_s": round(run.max_gap, 2), "samples": run.n,
               "note_nl": "", "splits": run.splits}
        if run.green is not None:
            res["reaction_s"] = round(run.t0 - run.green, 2)
        if self.context is not None:
            try:
                res.update(self.context({**res, "t0": run.t0}))
            except Exception:  # noqa: BLE001 - an extra must not cost the run
                log.exception("extra gegevens bij de meting ontbreken")
        if run.kind in ("kwartmijl", "achtste"):
            res["note_nl"] = f"Eindsnelheid {advice.n(speed, 0, 'km/u')}."
        if (perf_range(run.kind) or (0, 1))[1] == 0:
            res["note_nl"] = f"Remweg ongeveer {advice.n(dist, 0, 'm')}."
        if run.max_gap > 0.3:
            res["note_nl"] = (res["note_nl"] + " " if res["note_nl"] else "") + (
                f"Let op: de snelheid kwam maar om de {advice.n(run.max_gap, 2, 's')} binnen; de tijd kan zo veel afwijken. "
                "Lees alleen snelheid en toerental voor een nauwkeurigere meting.")
        self._results.insert(0, res)
        del self._results[200:]
        self._runs.pop(run.kind, None)
        self._save()
        self._emit("perf", self.status())

    # ---- storage ----------------------------------------------------------------------------------------------------------------
    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            d = safe_loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(d, dict) or not isinstance(d.get("results", []), list):
                raise ValueError("een andere vorm dan verwacht")
            self._results = [r for r in d.get("results", []) if isinstance(r, dict) and "seconds" in r][:200]
        except (OSError, ValueError) as e:
            log.warning("Prestatie-resultaten onleesbaar (%s): %s", self.path, e)

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(self.path, {"results": self._results})
        except OSError as e:
            log.error("Prestatie-resultaten bewaren mislukt: %s", e)


# ===================================================================================================================
# Live alerts (independent of trips)
# ===================================================================================================================
ALERT_RULE_NAMES = ("oververhitting", "olie_heet", "lv_warn", "lv_danger", "overtoeren")


class AlertMonitor:
    """Warns about overheating, hot oil, low charging voltage and over-revving while the engine runs, whether or not a
    trip is being recorded. Same rules, texts and sustain times as the trip events. Emits ("alert", {...}) when an alert
    fires and again with state "voorbij" once the condition has been gone for 5 s."""

    CLEAR_AFTER = 5.0

    def __init__(self, bus: SignalBus, emit: Callable[[str, Any], None], enabled: Callable[[], bool] = lambda: True,
                 clock: Callable[[], float] = time.time):
        self.bus = bus
        self._emit = emit
        self._enabled = enabled
        self._clock = clock
        self._rules = tuple(r for r in RULES if r.name in ALERT_RULE_NAMES)
        self._since: dict[str, float] = {}
        self._fired: dict[tuple[str, str], float] = {}
        self._active: dict[str, dict] = {}
        self._last_true: dict[str, float] = {}
        self._task: asyncio.Task | None = None
        self._err = 0.0

    def start_ticker(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run(), name="alert-ticker")

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await asyncio.wait_for(task, 3.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                now = time.monotonic()
                if now - self._err > 10:
                    self._err = now
                    log.exception("waarschuwingen-tick faalde")

    def active(self) -> list[dict]:
        return [dict(v) for v in self._active.values()]

    def tick(self, now: float | None = None) -> list[dict]:
        now = self._clock() if now is None else now
        try:
            if not self._enabled():
                return []
        except Exception:  # noqa: BLE001
            log.exception("waarschuwingen-instelling lezen faalde")
            return []
        c = read_signals(self.bus, now)
        on = c["rpm"] is not None and c["rpm"] >= 400
        fired = eval_rules(self._rules, make_ctx(c, on, None), now, self._since, self._fired)
        out = []
        for kind, vals, built in fired:
            ev = {"state": "actief", "t": now, "kind": kind, "severity": built["severity"],
                  "title_nl": built["title_nl"], "advice_nl": built["advice_nl"],
                  "values": {k: _r(v, 2) for k, v in vals.items()}}
            self._active[kind] = ev
            out.append(ev)
            self._safe_emit(ev)
        true_kinds = {r.kind for r in self._rules if r.name in self._since}
        for kind in true_kinds:
            self._last_true[kind] = now
        for kind in list(self._active):
            if kind not in true_kinds and now - self._last_true.get(kind, 0.0) >= self.CLEAR_AFTER:
                ev = dict(self._active.pop(kind), state="voorbij", t=now)
                self._safe_emit(ev)
        return out

    def _safe_emit(self, ev: dict) -> None:
        try:
            self._emit("alert", ev)
        except Exception:  # noqa: BLE001 - a broken listener must not stop the monitor
            log.exception("waarschuwing versturen faalde")
