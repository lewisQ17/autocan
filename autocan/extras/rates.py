"""Per-channel sample rate (the Hz the user really gets) and smarter batching hints for live polling.

`RateTracker` listens to the SignalBus (cheap: one deque append per value) and reports per channel how often a fresh value
arrived over the last seconds. A channel that went quiet reports `hz: None` (unknown), never a stale number.

`batching_hints()` is a pure function: given the PIDs the user (or a feature) wants, what the adapter is, and what was
measured, it says how to poll more cleverly. It is advice for session/live.py + session/core.py (INTEGRATOR owns those); nothing
here changes polling by itself. The numbers about other apps are anecdotes from docs/research/wishes.md section 4.1 and are
labelled as such: there is no controlled benchmark.
"""
from __future__ import annotations

import math
import time
from collections import deque
from typing import Callable

from ..protocols.obd import MAX_PIDS_PER_REQUEST
from ..session.signals import Signal, SignalBus
from .common import nl

WINDOW_S = 10.0
STALE_S = 5.0
KEEP = 64
MAX_KEYS = 3000

# How often a channel is worth reading. Temperatures have a large thermal mass and change over seconds to minutes; the
# rest follows the driver. (General physics, not a measured table: `rationale_nl` says so.)
SLOW_KEYS = {"coolant_temp", "intake_temp", "oil_temp", "ambient_temp", "fuel_level", "odometer", "ecu_voltage", "stft_b1",
             "ltft_b1", "stft_b2", "ltft_b2", "baro"}
FAST_KEYS = {"speed", "rpm", "pedal_d", "pedal_e", "throttle", "throttle_rel", "map", "maf", "engine_load"}
PID_KEYS = {0x0D: "speed", 0x0C: "rpm", 0x11: "throttle", 0x49: "pedal_d", 0x4A: "pedal_e", 0x0B: "map", 0x10: "maf",
            0x04: "engine_load", 0x05: "coolant_temp", 0x0F: "intake_temp", 0x5C: "oil_temp", 0x2F: "fuel_level",
            0x42: "ecu_voltage", 0xA6: "odometer", 0x46: "ambient_temp", 0x06: "stft_b1", 0x07: "ltft_b1"}

# What each feature needs from the car at what rate (used by the doctor and by the hints).
FEATURE_PIDS: dict[str, dict] = {
    "tijden": {"pids": [0x0D, 0x0C], "min_hz": 8, "name_nl": "0-100 en andere tijden"},
    "dyno": {"pids": [0x0D, 0x0C, 0x49], "min_hz": 8, "name_nl": "Virtuele dyno"},
    "rit": {"pids": [0x0D, 0x0C, 0x05], "min_hz": 1, "name_nl": "Rit opnemen en rijscore"},
    "live": {"pids": [0x0D, 0x0C], "min_hz": 3, "name_nl": "Alle waarden"},
}


class RateTracker:
    def __init__(self, bus: SignalBus, clock: Callable[[], float] = time.time):
        self._bus = bus
        self._clock = clock
        self._t: dict[str, deque] = {}
        self._label: dict[str, tuple[str, str]] = {}
        self._off: Callable[[], None] | None = None

    def start(self) -> None:
        if self._off is None:
            self._off = self._bus.subscribe(self._on)

    def stop(self) -> None:
        if self._off is not None:
            self._off()
            self._off = None

    def _on(self, sig: Signal) -> None:
        d = self._t.get(sig.key)
        if d is None:
            if len(self._t) >= MAX_KEYS:
                return
            d = self._t[sig.key] = deque(maxlen=KEEP)
        if not d or sig.t != d[-1]:                 # several writers publishing the same instant count once
            d.append(sig.t)
        if sig.key not in self._label:
            self._label[sig.key] = (sig.label or sig.key, sig.unit)

    def rate(self, key: str, now: float | None = None) -> float | None:
        now = self._clock() if now is None else now
        d = self._t.get(key)
        if not d or now - d[-1] > STALE_S:
            return None
        pts = [t for t in d if now - t <= WINDOW_S]
        if len(pts) < 2 or pts[-1] - pts[0] <= 0:
            return None
        return (len(pts) - 1) / (pts[-1] - pts[0])

    def report(self, now: float | None = None, prefix: str | None = None) -> dict:
        now = self._clock() if now is None else now
        out = []
        for key in sorted(self._t):
            if prefix and not key.startswith(prefix):
                continue
            d = self._t[key]
            hz = self.rate(key, now)
            label, unit = self._label.get(key, (key, ""))
            out.append({"key": key, "label": label, "unit": unit, "hz": round(hz, 2) if hz is not None else None,
                        "n": len(d), "age_s": round(now - d[-1], 2) if d else None, "quiet": bool(d) and now - d[-1] > STALE_S})
        live = [c["hz"] for c in out if c["hz"] is not None]
        return {"channels": out, "total_hz": round(sum(live), 1) if live else None,
                "note_nl": ("Hoe vaak per seconde een waarde echt binnenkomt (over de laatste 10 s). Een kanaal dat stil is "
                            "toont geen getal. Meer waarden tegelijk lezen betekent dat elke waarde minder vaak vernieuwt.")}


def _pid_key(p: int) -> str:
    return PID_KEYS.get(p, f"pid_{p:02x}")


def _is_fast(p: int) -> bool:
    return _pid_key(p) in FAST_KEYS


def batching_hints(pids: list[int], *, fast: list[int] | None = None, interval_ms: int | None = None,
                   adapter: dict | None = None, round_ms: float | None = None, measured_hz: dict[str, float] | None = None,
                   features: list[str] | None = None) -> dict:
    """Advice for live polling. `adapter` is AdapterInfo.to_json(); `round_ms` the measured time of one polling round.

    Returns {plan: {fast, slow, groups, requests_per_round, slow_rounds}, expected_hz: {fast, slow}, suggestions: [...]}.
    Every suggestion carries `verified` (False = from an anecdote or from the datasheet but not tried by us) and `source`.
    """
    pids = list(dict.fromkeys(int(p) for p in pids))
    extra = (adapter or {}).get("extra") or {}
    is_stn = bool(extra.get("stn"))
    clone = bool(extra.get("clone"))
    transport = (adapter or {}).get("transport")
    wanted: list[int] = []
    for f in features or []:
        for p in FEATURE_PIDS.get(f, {}).get("pids", []):
            if p not in wanted:
                wanted.append(p)
    base_fast = fast if fast is not None else [p for p in pids if _is_fast(p)]
    fast_set = list(dict.fromkeys([p for p in base_fast if p in pids] + [p for p in wanted if p in pids]))
    missing = [p for p in wanted if p not in pids]
    slow = [p for p in pids if p not in fast_set]
    size = MAX_PIDS_PER_REQUEST
    groups: list[list[int]] = [fast_set[i:i + size] for i in range(0, len(fast_set), size)]
    slow_per_round = size
    slow_rounds = math.ceil(len(slow) / slow_per_round) if slow else 0
    req_per_round = len(groups) + (1 if slow else 0)
    per_request_ms = (round_ms / req_per_round) if round_ms and req_per_round else None
    fast_hz = (1000.0 / round_ms) if round_ms else None
    slow_hz = (fast_hz / slow_rounds) if (fast_hz and slow_rounds) else None
    sugg: list[dict] = []

    def add(sid: str, text: str, verified: bool, source: str, impact: str = "middel") -> None:
        sugg.append({"id": sid, "text_nl": text, "verified": verified, "source": source, "impact": impact})

    if missing:
        names = ", ".join(f"{_pid_key(p)} (PID {p:02X})" for p in missing)
        add("ontbreekt", f"Voor {', '.join(FEATURE_PIDS[f]['name_nl'].lower() for f in (features or []) if f in FEATURE_PIDS)} ontbreekt nog: "
            f"{names}. Zonder die waarde is het resultaat onzekerder of niet te berekenen.", True, "FEATURE_PIDS", "groot")
    if len(pids) > size and not fast_set:
        add("kies_snel", f"Je leest {len(pids)} waarden. Kies de 2 à 3 waarden die snel moeten (bv. snelheid en toerental) en "
            "laat de rest (temperaturen, brandstofpeil) langzaam meedraaien: die veranderen toch maar traag.", True,
            "eigen ontwerp (LivePoller.fast)", "groot")
    if fast_set and len(fast_set) > size:
        add("snel_te_groot", f"{len(fast_set)} snelle waarden passen niet in één verzoek (maximaal {size} per verzoek op CAN). "
            f"Beperk de snelle groep tot {size}, dan is elke ronde één verzoek.", True, "protocols/obd.py MAX_PIDS_PER_REQUEST", "groot")
    if slow:
        add("rouleer", f"De {len(slow)} langzame waarden wisselen elkaar af: ze vernieuwen om de {slow_rounds} ronde(s)"
            + (f" (ongeveer {nl(slow_hz, 1)} keer per seconde)" if slow_hz else "") + ".", True, "LivePoller._due", "klein")
    if transport in ("bluetooth", "ble"):
        add("bt_batch", "Bluetooth voegt vertraging toe aan elk verzoek: bundel waarden in één verzoek (tot 6 PID's) in plaats "
            "van elk apart; dat levert meer vernieuwingen per seconde dan een snellere adapter.", False,
            "algemene ervaring; geen benchmark gevonden (docs/research/wishes.md 4.1)", "groot")
    if clone:
        add("kloon", "Deze adapter lijkt een kloon: houd het aantal waarden laag en verwacht minder vernieuwingen; sommige klonen "
            "bevriezen bij lange antwoorden (alleen Bluetooth, volgens het FORScan-forum, niet door ons geverifieerd).",
            False, "docs/research/wishes.md 2.3", "middel")
    if is_stn:
        add("stn_groepen", "Deze adapter heeft een STN-chip. OBDLink-hardware kan volgens een RaceChrono-forumbericht ongeveer "
            "17 kanalen met ~45 Hz uitlezen via dynamische PID-groepen (ST-commando's); AutoCAN gebruikt die nog niet. Dit is "
            "een anekdote, geen meting.", False, "docs/research/wishes.md 4.1 (racechrono.com forum)", "groot")
    elif extra.get("chip") == "ELM327":
        add("elm_timing", "Bij ELM327-adapters bepaalt de wachttijd per verzoek veel: een SparkFun-gebruiker haalde door "
            "ATAT0 + een korte ATST van ~400 ms naar ~10 ms per PID. AutoCAN gebruikt adaptieve timing (ATAT1); een kortere vaste "
            "wachttijd kan sneller zijn maar mist trage antwoorden. Anekdote, niet door ons getest.", False,
            "docs/research/wishes.md 4.1 (community.sparkfun.com)", "middel")
        add("elm_antwoorden", "ELM327 kan sneller teruggeven als je er bij het verzoek bij zegt hoeveel antwoorden je verwacht "
            "(één extra hex-cijfer na de PID). Staat in de datasheet, door ons nog niet geprobeerd; handig bij auto's met één "
            "motorcomputer.", False, "ELM327 datasheet (niet zelf nagelezen)", "klein")
    if fast_hz is not None and fast_hz < 3 and fast_set:
        add("traag", f"Een ronde duurt nu {nl(round_ms, 0, 'ms')}: de snelle waarden vernieuwen maar {nl(fast_hz, 1)} keer per "
            "seconde. Zet andere live-waarden even uit voor een snelle meting (0-100, dyno).", True, "gemeten", "groot")
    if interval_ms and round_ms and interval_ms < round_ms * 0.9:
        add("interval", f"Het ingestelde interval ({interval_ms} ms) is korter dan wat de adapter haalt ({nl(round_ms, 0)} ms): "
            "een lager interval versnelt niets.", True, "gemeten", "klein")
    slow_hz_named = {_pid_key(p): None for p in slow}
    return {"plan": {"fast": fast_set, "slow": slow, "groups": groups, "requests_per_round": req_per_round,
                     "slow_rounds": slow_rounds, "per_request_ms": round(per_request_ms, 1) if per_request_ms else None},
            "expected_hz": {"fast": round(fast_hz, 2) if fast_hz else None, "slow": round(slow_hz, 2) if slow_hz else None},
            "missing_pids": missing, "suggestions": sugg, "measured_hz": measured_hz or {}, "slow_keys": list(slow_hz_named),
            "rationale_nl": ("Temperaturen en brandstofpeil veranderen traag (seconden tot minuten); snelheid, toerental en "
                             "gaspedaal veranderen binnen een tiende van een seconde. Algemene natuurkunde, geen gemeten tabel.")}


def feature_rate_ok(feature: str, hz: float | None) -> str:
    """goed | beperkt | onbekend for a feature given the per-channel Hz of its fastest signal."""
    need = FEATURE_PIDS.get(feature, {}).get("min_hz")
    if hz is None or need is None:
        return "onbekend"
    if hz >= need:
        return "goed"
    return "beperkt"
