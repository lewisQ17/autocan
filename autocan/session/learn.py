"""Learning from the user's own car: button presses (rest vs action windows) and signal correlation.

`on_frame` is the only hot path and does O(1) work. Analysis runs on the distinct payloads of each window, so its cost
does not grow with the frame rate.

Counters and checksums are searched in every message because replaying a frame that carries one is wrong or unsafe.
The checksum check covers the CRC-8 SAE J1850 used on Giorgio cars (poly 0x1D, per-message final XOR; see
dbc/SOURCES.md), a plain sum and a plain XOR. A final XOR or a different init value only shifts the result by a
constant at fixed length, so testing "CRC ^ byte is constant" covers them all.
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import bisect
import logging
import math
import time
import uuid
from collections import Counter, deque
from typing import Any, Callable, Iterable

from autocan_native import crc8_j1850  # Rust (native/, the autocan-native package): CRC-8 SAE J1850, poly 0x1D, init 0, no final XOR
from ..core.model import AdapterError, Blocked, CanFrame, NoData
from .errors import BadRequest, NotFound
from .guard import BLOCKING_FLAGS, Guard
from .learned import LearnedStore
from .signals import ALIASES, Signal, SignalBus

log = logging.getLogger("autocan.session.learn")

MIN_PRESSES = 3
MAX_SESSIONS = 8
SESSION_TTL = 1800.0
MAX_IDS = 4096
SEQ_LEN = 1024                  # frames per id kept in order, for the counter search
MAX_DISTINCT_PER_ID = 256       # distinct payloads counted per id per window (a noisy sensor byte must not grow without bound)
PRUNE_EVERY = 30.0              # s between sweeps for sessions nobody finished
ACTION_SEQ_LEN = 256            # frames per id per action window, for capturing the press
MAX_ACTION_FRAMES = 10
REST_STABLE = 0.98              # a bit must hold its value this often at rest
MIN_ACTION_SHARE = 0.03         # share of an action window that must show the changed bit
MAX_CANDIDATES = 30
COUNTER_MIN_SAMPLES = 16
MIN_FRAMES_FOR_ANALYSIS = COUNTER_MIN_SAMPLES   # below this a counter cannot be ruled out, so it stays unknown
MAX_DELAY_MS = 500

MIN_R2 = 0.98
MIN_POINTS = 12
MIN_DISTINCT = 5
MAX_PAIR_GAP = 1.0              # s between a signal sample and the frame paired with it
MIN_CORR_SECONDS, MAX_CORR_SECONDS = 2.0, 120.0
CORR_FRAMES_PER_ID = 5000

FrameKey = tuple[int, int, bool]


# ---- counters and checksums -----------------------------------------------------------------------
def detect_counters(seq: list[bytes]) -> list[tuple[int, int, int]]:
    """Rolling counters as (byte, lsb, width). Returns the widest field per location; widths 2-8 bits within one byte."""
    if len(seq) < COUNTER_MIN_SAMPLES:
        return []
    n = min(len(d) for d in seq)
    found: list[tuple[int, int, int]] = []
    for byte in range(n):
        column = [d[byte] for d in seq]
        hits: list[tuple[int, int]] = []
        for width in range(8, 1, -1):
            mask, modulo = (1 << width) - 1, 1 << width
            for lsb in range(0, 9 - width):
                if any(lsb >= h_lsb and lsb + width <= h_lsb + h_w for h_lsb, h_w in hits):
                    continue
                if _is_counter([(v >> lsb) & mask for v in column], width, modulo):
                    hits.append(_trim_constant_bits(column, lsb, width))
        found += [(byte, lsb, width) for lsb, width in hits]
    return found


def _trim_constant_bits(column: list[int], lsb: int, width: int) -> tuple[int, int]:
    """Narrow a matched field to the bits that actually move, so a neighbouring status bit is not lost with it."""
    moving = 0
    for v in column:
        moving |= v ^ column[0]
    bits = [b for b in range(lsb, lsb + width) if (moving >> b) & 1]
    return (bits[0], bits[-1] - bits[0] + 1) if bits else (lsb, width)


def _is_counter(values: list[int], width: int, modulo: int) -> bool:
    if len(set(values)) < min(modulo, 4):
        return False
    deltas = Counter((b - a) % modulo for a, b in zip(values, values[1:]))
    total = sum(deltas.values())
    step, top = max(deltas.items(), key=lambda kv: kv[1])
    if width < 4:       # the low bits of a smooth value also step regularly: only a strict +1 cycle counts here
        return step == 1 and top / total >= 0.95
    if step != 0 and top / total >= 0.9 and modulo // math.gcd(step, modulo) >= 4:
        return True         # a step that only flips between two values (+8 mod 16) is the low bits of a ramp
    forward = sum(c for d, c in deltas.items() if 1 <= d <= modulo // 4)
    return forward / total >= 0.95 and deltas.get(0, 0) / total < 0.05


def detect_checksum(payloads: Counter[bytes]) -> tuple[str | None, int | None]:
    """("checksum", position), ("checksum_verdacht", position) or (None, None).

    With three or more different bodies a match is convincing. With two, only the last byte is tested and the result
    is a suspicion: it costs at most a refused action, which is the safe direction.
    """
    if len(payloads) < 2 or len({len(d) for d in payloads}) != 1:
        return None, None
    n = len(next(iter(payloads)))
    if n < 2:
        return None, None
    positions = [n - 1, *range(n - 1)]
    for pos in positions:
        bodies = {d[:pos] + d[pos + 1:] for d in payloads}
        if len(bodies) < 2:
            continue
        if len(bodies) == 2 and pos != n - 1:
            continue
        for fn in (lambda b: crc8_j1850(b), lambda b: sum(b) & 0xFF, _xor8):
            if _constant_relation(payloads, pos, fn):
                return ("checksum" if len(bodies) >= 3 else "checksum_verdacht"), pos
    return None, None


def _xor8(b: bytes) -> int:
    v = 0
    for x in b:
        v ^= x
    return v


def _constant_relation(payloads: Counter[bytes], pos: int, fn: Callable[[bytes], int]) -> bool:
    total = sum(payloads.values())
    votes: Counter[int] = Counter()
    for d, c in payloads.items():
        body = d[:pos] if pos > 0 else d[1:]
        votes[fn(body) ^ d[pos]] += c
    return votes.most_common(1)[0][1] / total >= 0.98


# ---- correlation ------------------------------------------------------------------------------------
def _linear_fit(xs: list[float], ys: list[float]) -> tuple[float, float, float] | None:
    n = len(xs)
    sx, sy = sum(xs), sum(ys)
    sxx = sum(x * x for x in xs)
    syy = sum(y * y for y in ys)
    sxy = sum(x * y for x, y in zip(xs, ys))
    dx = n * sxx - sx * sx
    dy = n * syy - sy * sy
    if dx <= 0 or dy <= 0:
        return None
    cov = n * sxy - sx * sy
    scale = cov / dx
    return scale, (sy - scale * sx) / n, (cov * cov) / (dx * dy)


def _fields(n_bytes: int) -> Iterable[tuple[int, int, str, tuple[int, ...]]]:
    """(start_bit, length, byte_order, bytes used) in DBC numbering."""
    for i in range(n_bytes):
        yield i * 8, 8, "little", (i,)
    for i in range(n_bytes - 1):
        yield i * 8, 16, "little", (i, i + 1)
        yield i * 8 + 7, 16, "big", (i, i + 1)


def _field_value(data: bytes, length: int, order: str, used: tuple[int, ...]) -> int:
    if length == 8:
        return data[used[0]]
    a, b = data[used[0]], data[used[1]]
    return a | (b << 8) if order == "little" else (a << 8) | b


def find_correlations(samples: list[tuple[float, float]], frames: dict[FrameKey, list[tuple[float, bytes]]],
                      min_r2: float = MIN_R2) -> list[dict]:
    """Fields (byte, 16-bit LE/BE) that follow a known signal linearly. Each sample is paired with the latest frame."""
    out: list[dict] = []
    samples = sorted(samples)
    ys_all = [v for _, v in samples]
    for key, seq in frames.items():
        seq = sorted(seq, key=lambda p: p[0])
        n = min((len(d) for _, d in seq), default=0)
        if n == 0:
            continue
        times = [t for t, _ in seq]
        idx: list[int] = []
        ys: list[float] = []
        for (t, _), v in zip(samples, ys_all):
            i = bisect.bisect_right(times, t) - 1
            if i >= 0 and t - times[i] <= MAX_PAIR_GAP:
                idx.append(i)
                ys.append(v)
        if len(idx) < MIN_POINTS or len(set(ys)) < 2:
            continue
        counter_bytes = {b for b, _, _ in detect_counters([d for _, d in seq[-SEQ_LEN:]])}
        for start, length, order, used in _fields(n):
            if counter_bytes.intersection(used):
                continue
            if length == 16 and any(len({seq[i][1][u] for i in idx}) == 1 for u in used):
                continue            # one byte is constant: the 8-bit candidate already says this
            xs = [float(_field_value(seq[i][1], length, order, used)) for i in idx]
            if len(set(xs)) < MIN_DISTINCT:
                continue
            fit = _linear_fit(xs, ys)
            if fit is None or fit[2] <= min_r2 or fit[0] == 0:
                continue
            scale, offset, r2 = fit
            out.append({"bus": key[0], "id": key[1], "x": key[2], "start_bit": start, "length": length,
                        "byte_order": order, "scale": round(scale, 6), "offset": round(offset, 6), "r2": round(r2, 5),
                        "points": len(xs), "flags": [], "rest": None, "action": None, "score": round(r2, 5), "dlc": n,
                        "explain": _corr_text(key[1], used, length, order, r2, len(xs))})
    out.sort(key=lambda c: -c["r2"])
    return out[:MAX_CANDIDATES]


def _corr_text(arb: int, used: tuple[int, ...], length: int, order: str, r2: float, n: int) -> str:
    where = f"byte {used[0]}" if length == 8 else (
        f"bytes {used[0]}-{used[1]} ({'laagste byte eerst' if order == 'little' else 'hoogste byte eerst'})")
    return (f"Bericht {arb:X}, {where}: volgt het signaal over {n} metingen (r² {r2:.3f}).".replace("0.", "0,") +
            " Een verband is geen bewijs: controleer het nog met een andere rit.")


# ---- sessions -----------------------------------------------------------------------------------------
class _Window:
    __slots__ = ("phase", "t0", "t1", "counts", "action_seq", "overflow")

    def __init__(self, phase: str, t0: float):
        self.phase = phase
        self.t0 = t0
        self.t1: float | None = None
        self.counts: dict[FrameKey, Counter[bytes]] = {}
        self.action_seq: dict[FrameKey, deque[tuple[float, bytes]]] = {}
        self.overflow = 0           # frames whose payload was new once the id had MAX_DISTINCT_PER_ID of them


class LearnSession:
    def __init__(self, name: str, kind: str, bus: int | None, now: float):
        self.id = uuid.uuid4().hex[:12]
        self.name = name
        self.kind = kind
        self.bus = bus
        self.created = now
        self.windows: list[_Window] = []
        self.current: _Window | None = None
        self.seq: dict[FrameKey, deque[bytes]] = {}
        self.candidates: list[dict] | None = None
        self.captures: list[list[dict]] = []

    @property
    def presses(self) -> int:
        return sum(1 for w in self.windows if w.phase == "actie") + (1 if self.current and self.current.phase == "actie" else 0)

    @property
    def finished(self) -> bool:
        return self.candidates is not None

    def on_frame(self, f: CanFrame) -> None:
        w = self.current
        if w is None or (self.bus is not None and f.bus != self.bus):
            return
        key = (f.bus, f.arb_id, f.extended)
        data = bytes(f.data)
        if key not in self.seq:
            if len(self.seq) >= MAX_IDS:
                return
            self.seq[key] = deque(maxlen=SEQ_LEN)
        self.seq[key].append(data)
        counter = w.counts.setdefault(key, Counter())
        if data in counter or len(counter) < MAX_DISTINCT_PER_ID:
            counter[data] += 1
        else:
            w.overflow += 1         # bounded memory; such an id is a counter/sensor and is flagged from `seq` anyway
        if w.phase == "actie":
            w.action_seq.setdefault(key, deque(maxlen=ACTION_SEQ_LEN)).append((f.ts, data))

    def instructions(self) -> str:
        if self.finished:
            return "Klaar. Kies een kandidaat en bewaar ze."
        if self.kind == "waarde":
            if self.current is None:
                return "Laat de waarde met rust en kies 'Rust'."
            if self.current.phase == "rust":
                return "Kies 'Actie' en verander daarna de waarde een paar keer rustig."
            return "Kies 'Rust' als je klaar bent met veranderen, of 'Afronden' als je genoeg hebt."
        if self.current is None:
            return "Raak de knop niet aan en kies 'Rust'."
        if self.current.phase == "rust":
            return f"Kies 'Actie' en druk dan één keer op de knop ({self.presses} van minstens {MIN_PRESSES} gedaan)."
        if self.presses < MIN_PRESSES:
            return "Laat de knop los en kies opnieuw 'Rust'."
        return "Kies 'Rust' en daarna 'Afronden'."

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind, "bus": self.bus,
                "phase": self.current.phase if self.current else ("klaar" if self.finished else "wacht"),
                "instructions": self.instructions(), "presses": self.presses}


class LearnSessions:
    def __init__(self, store: LearnedStore, guard: Guard, bus: SignalBus, clock: Callable[[], float] = time.time):
        self._store = store
        self._guard = guard
        self._bus = bus
        self._clock = clock
        self._sessions: dict[str, LearnSession] = {}
        self._captures: list[dict[str, Any]] = []
        self._last_prune = clock()

    # ---- hot path ----------------------------------------------------------------------------
    def on_frame(self, f: CanFrame) -> None:
        if f.error or not f.rx:     # our own transmissions must never be learned as a button press
            return
        now = self._clock()
        if now - self._last_prune >= PRUNE_EVERY:
            self._last_prune = now
            self._prune()           # a window left open must not keep growing for ever
        for s in self._sessions.values():
            if not s.finished:
                s.on_frame(f)
        for cap in self._captures:
            key = (f.bus, f.arb_id, f.extended)
            q = cap["frames"].get(key)
            if q is None:
                if len(cap["frames"]) >= MAX_IDS:
                    continue
                q = cap["frames"][key] = deque(maxlen=CORR_FRAMES_PER_ID)
            q.append((f.ts, bytes(f.data)))

    # ---- lifecycle ---------------------------------------------------------------------------
    def _prune(self) -> None:
        now = self._clock()
        for sid in [s.id for s in self._sessions.values() if now - s.created > SESSION_TTL]:
            del self._sessions[sid]
        while len(self._sessions) >= MAX_SESSIONS:
            oldest = min(self._sessions.values(), key=lambda s: s.created)
            del self._sessions[oldest.id]

    def start(self, name: Any, kind: Any, bus: Any = None) -> dict:
        if not isinstance(name, str) or not name.strip():
            raise BadRequest(_t("Geef een naam voor wat je wil aanleren."))
        if kind not in ("knop", "waarde"):
            raise BadRequest(_t("Kies 'knop' of 'waarde'."))
        if bus is not None and (isinstance(bus, bool) or not isinstance(bus, int) or bus < 0):
            raise BadRequest(_t("Ongeldige bus."))
        self._prune()
        s = LearnSession(name.strip(), kind, bus, self._clock())
        self._sessions[s.id] = s
        return s.to_json()

    def _get(self, sid: str) -> LearnSession:
        s = self._sessions.get(sid)
        if s is None:
            raise NotFound(_t("Deze leersessie bestaat niet (meer)."))
        return s

    def get(self, sid: str) -> dict:
        return self._get(sid).to_json()

    def cancel(self, sid: str) -> None:
        self._get(sid)
        del self._sessions[sid]

    def mark(self, sid: str, phase: Any) -> dict:
        s = self._get(sid)
        if s.finished:
            raise BadRequest(_t("Deze leersessie is al afgerond."))
        if phase not in ("rust", "actie"):
            raise BadRequest(_t("Kies 'rust' of 'actie'."))
        now = self._clock()
        self._close_window(s, now)
        s.current = _Window(phase, now)
        return s.to_json()

    @staticmethod
    def _close_window(s: LearnSession, now: float) -> None:
        if s.current is not None:
            s.current.t1 = now
            s.windows.append(s.current)
            s.current = None

    def finish(self, sid: str) -> dict:
        s = self._finish_prepare(sid)
        return self._finish_analyse(s)

    async def finish_async(self, sid: str) -> dict:
        """finish() with the heavy analysis in a worker thread: it grows with the number of distinct payloads and used to
        stall the event loop (heartbeat, trip ticker, monitor flush) for seconds. The windows are closed first, on the loop,
        so the thread reads data nothing writes to any more."""
        s = self._finish_prepare(sid)
        if s.finished:
            return {"candidates": s.candidates}
        return await asyncio.to_thread(self._finish_analyse, s)

    def _finish_prepare(self, sid: str) -> LearnSession:
        s = self._get(sid)
        if s.finished:
            return s
        rest_n = sum(1 for w in s.windows if w.phase == "rust") + (1 if s.current and s.current.phase == "rust" else 0)
        need = MIN_PRESSES if s.kind == "knop" else 1
        if s.presses < need or rest_n < need:
            raise BadRequest(_t("Nog niet genoeg gemeten: minstens {need} keer rust en {need} keer actie nodig (nu {rest_n} en {presses}).", need=need, rest_n=rest_n, presses=s.presses))
        self._close_window(s, self._clock())
        return s

    def _finish_analyse(self, s: LearnSession) -> dict:
        if s.finished:
            return {"candidates": s.candidates}
        rest = [w for w in s.windows if w.phase == "rust"]
        action = [w for w in s.windows if w.phase == "actie"]
        keys = {k for w in s.windows for k in w.counts}
        if not keys:
            raise NoData(_t("Er zijn geen berichten ontvangen. Staat de monitor aan op de juiste bus?"))
        found: list[tuple[dict, list[dict]]] = []
        for key in keys:
            found += (_analyze_button if s.kind == "knop" else _analyze_value)(key, rest, action, list(s.seq.get(key, ())))
        for c, _ in found:
            if self._guard.is_critical_id(c["id"], c["bus"]):
                c["flags"].append("kritiek")
                c["explain"] += " Dit bericht hoort bij een rijkritisch systeem of is een diagnose-adres: AutoCAN kan het alleen meelezen, nooit versturen."
            c["actie_mogelijk"] = s.kind == "knop" and not ("kritiek" in c["flags"] or BLOCKING_FLAGS.intersection(c["flags"]))
        found.sort(key=lambda fc: (not fc[0]["actie_mogelijk"], -fc[0]["score"]))
        found = found[:MAX_CANDIDATES]
        s.candidates = [c for c, _ in found]
        s.captures = [frames for _, frames in found]
        return {"candidates": s.candidates}

    def save(self, sid: str, index: Any, name: Any, as_: Any, max_speed_kmh: Any = None) -> dict:
        s = self._get(sid)
        if not s.finished:
            raise BadRequest(_t("Rond de leersessie eerst af."))
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(s.candidates or []):
            raise BadRequest(_t("Deze kandidaat bestaat niet."))
        c = s.candidates[index]
        if as_ == "signaal":
            return self._store.add_signal(name, c["bus"], c["id"], c["x"], c["start_bit"], c["length"], c["byte_order"],
                                          c.get("scale", 1.0), c.get("offset", 0.0), "", c.get("dlc", 8), c["flags"])
        if as_ != "actie":
            raise BadRequest(_t("Bewaar als 'signaal' of als 'actie'."))
        if s.kind != "knop":
            raise Blocked(_t("Alleen een aangeleerde knopdruk kan een actie worden."))
        if "kritiek" in c["flags"]:
            raise Blocked(_t("Bericht {v} hoort bij een rijkritisch systeem of is een diagnose-adres: dat kan nooit een actie worden.", v=format(c['id'], "X")))
        return self._store.add_action(name, s.captures[index], c["flags"], max_speed_kmh, c["explain"])

    # ---- correlation -------------------------------------------------------------------------
    async def correlate(self, signal: Any, seconds: Any, job: Any = None) -> dict:
        """Watch the traffic next to a known signal, then report fields that follow it. Cancellable."""
        if not isinstance(signal, str) or not signal:
            raise BadRequest(_t("Kies een signaal om mee te vergelijken."))
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not MIN_CORR_SECONDS <= seconds <= MAX_CORR_SECONDS:
            raise BadRequest(_t("De meetduur ligt tussen {MIN_CORR_SECONDS} en {MAX_CORR_SECONDS} seconden.", MIN_CORR_SECONDS=format(MIN_CORR_SECONDS, ".0f"), MAX_CORR_SECONDS=format(MAX_CORR_SECONDS, ".0f")))
        wanted = ALIASES.get(signal, signal)
        samples: list[tuple[float, float]] = []

        def listener(sig: Signal) -> None:
            v = sig.value
            if sig.key == wanted and not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v):
                samples.append((sig.t, float(v)))

        off = self._bus.subscribe(listener)
        cap: dict[str, Any] = {"frames": {}}
        self._captures.append(cap)
        try:
            steps = max(1, int(seconds / 0.25))
            for i in range(steps):
                await asyncio.sleep(seconds / steps)
                if job is not None:
                    job.update(0.9 * (i + 1) / steps, f"Meten: {len(samples)} waarden van {signal}")
        finally:
            off()
            self._captures.remove(cap)
        if len(samples) < MIN_POINTS:
            raise NoData(_t("Te weinig waarden van '{signal}' ontvangen ({v}). Laat dat signaal live meelopen en probeer opnieuw.", signal=signal, v=len(samples)))
        frames = {k: list(q) for k, q in cap["frames"].items()}
        if not frames:
            raise NoData(_t("Er zijn geen berichten ontvangen. Staat de monitor aan op de juiste bus?"))
        found = await asyncio.to_thread(find_correlations, samples, frames)
        for c in found:
            if self._guard.is_critical_id(c["id"], c["bus"]):
                c["flags"].append("kritiek")
            c["actie_mogelijk"] = False
        s = LearnSession(f"verband {signal}", "correlatie", None, self._clock())
        s.candidates = found
        s.captures = [[] for _ in found]
        self._prune()
        self._sessions[s.id] = s
        return {"session": s.id, "signal": signal, "samples": len(samples), "candidates": found}


# ---- button analysis -----------------------------------------------------------------------------------
def _dlc_of(windows: list[_Window], key: FrameKey) -> int:
    lengths: Counter[int] = Counter()
    for w in windows:
        for d, c in w.counts.get(key, {}).items():
            lengths[len(d)] += c
    return lengths.most_common(1)[0][0]


def _only(counts: Counter[bytes] | None, dlc: int) -> Counter[bytes]:
    return Counter({d: c for d, c in (counts or {}).items() if len(d) == dlc})


def _bit(data: bytes, b: int) -> int:
    return (data[b // 8] >> (b % 8)) & 1


def _message_flags(all_counts: Counter[bytes], seq: list[bytes], dlc: int, total: int) -> tuple[list[str], set[int]]:
    """Flags for the whole message and the bits that are counter or checksum and so can never be a button."""
    flags: list[str] = []
    excluded: set[int] = set()
    same_len = [d for d in seq if len(d) == dlc]
    if total < MIN_FRAMES_FOR_ANALYSIS or len(same_len) < MIN_FRAMES_FOR_ANALYSIS:
        flags.append("onvoldoende_data")
    counters = detect_counters(same_len)
    if counters:
        flags.append("teller")
        for byte, lsb, width in counters:
            excluded.update(byte * 8 + lsb + i for i in range(width))
    kind, pos = detect_checksum(all_counts)
    if kind and pos is not None:
        flags.append(kind)
        excluded.update(pos * 8 + i for i in range(8))
    return flags, excluded


def _analyze_button(key: FrameKey, rest: list[_Window], action: list[_Window], seq: list[bytes]) -> list[tuple[dict, list[dict]]]:
    windows = rest + action
    dlc = _dlc_of(windows, key)
    rest_c = [_only(w.counts.get(key), dlc) for w in rest]
    action_c = [_only(w.counts.get(key), dlc) for w in action]
    total = sum(sum(c.values()) for c in rest_c + action_c)
    all_counts: Counter[bytes] = Counter()
    for c in rest_c + action_c:
        all_counts.update(c)
    flags, excluded = _message_flags(all_counts, seq, dlc, total)
    in_rest = sum(1 for c in rest_c if c)
    in_action = sum(1 for c in action_c if c)
    if in_rest == 0 and in_action == len(action):
        return _only_in_action(key, action, action_c, dlc, flags)
    if in_rest < len(rest) or in_action < len(action) or dlc == 0:
        return []
    return _bit_candidates(key, action, rest_c, action_c, dlc, flags, excluded)


def _only_in_action(key: FrameKey, action: list[_Window], action_c: list[Counter[bytes]], dlc: int,
                    flags: list[str]) -> list[tuple[dict, list[dict]]]:
    best = max(range(len(action)), key=lambda i: sum(action_c[i].values()))
    common = action_c[best].most_common(1)[0][0]
    frames = _frames_for(key, [(t, d) for t, d in action[best].action_seq.get(key, ()) if len(d) == dlc])
    same = sum(1 for c in action_c if common in c)
    c = {"bus": key[0], "id": key[1], "x": key[2], "start_bit": 0, "length": dlc * 8, "byte_order": "little",
         "rest": None, "action": int.from_bytes(common, "little"), "score": round(0.8 * same / len(action), 3),
         "flags": [*flags, "alleen_bij_actie"], "frame_rest": None, "frame_action": common.hex(), "dlc": dlc,
         "explain": _with_flag_text(f"Bericht {key[1]:X} verschijnt alleen als je drukt (bij {len(action)} van de {len(action)} keer).", flags)}
    return [(c, frames)]


def _bit_candidates(key: FrameKey, action: list[_Window], rest_c: list[Counter[bytes]], action_c: list[Counter[bytes]],
                    dlc: int, flags: list[str], excluded: set[int]) -> list[tuple[dict, list[dict]]]:
    presses = len(action)
    picked: dict[int, tuple[int, int, float]] = {}      # bit -> (rest value, presses hit, score)
    for b in range(dlc * 8):
        if b in excluded:
            continue
        zeros = sum(c for w in rest_c for d, c in w.items() if not _bit(d, b))
        ones = sum(c for w in rest_c for d, c in w.items() if _bit(d, b))
        rest_v = 1 if ones > zeros else 0
        stability = min(sum(c for d, c in w.items() if _bit(d, b) == rest_v) / sum(w.values()) for w in rest_c)
        if stability < REST_STABLE:
            continue
        shares = [sum(c for d, c in w.items() if _bit(d, b) != rest_v) / sum(w.values()) for w in action_c]
        hits = sum(1 for s in shares if s >= MIN_ACTION_SHARE)
        if hits < max(2, presses - 1):
            continue
        strength = min(1.0, (sum(shares) / presses) / 0.5)
        picked[b] = (rest_v, hits, stability * (hits / presses) * (0.5 + 0.5 * strength))
    out: list[tuple[dict, list[dict]]] = []
    bits = sorted(picked)
    groups: list[list[int]] = []
    for b in bits:
        if groups and b == groups[-1][-1] + 1:
            groups[-1].append(b)
        else:
            groups.append([b])
    rest_all: Counter[bytes] = Counter()
    for w in rest_c:
        rest_all.update(w)
    rest_mode = rest_all.most_common(1)[0][0]
    for group in groups:
        rest_val = sum(picked[b][0] << i for i, b in enumerate(group))
        action_val = ((1 << len(group)) - 1) ^ rest_val
        hits = min(picked[b][1] for b in group)
        score = sum(picked[b][2] for b in group) / len(group)
        wanted = {b: 1 - picked[b][0] for b in group}
        frames, action_mode = _press_frames(key, action, wanted, dlc)
        cand_flags = list(flags)
        if action_mode is not None and "checksum" not in cand_flags and "checksum_verdacht" not in cand_flags and _suspect_last_byte(rest_mode, action_mode):
            cand_flags.append("checksum_verdacht")
        if hits < presses:
            cand_flags.append("niet_bij_elke_druk")
        c = {"bus": key[0], "id": key[1], "x": key[2], "start_bit": group[0], "length": len(group), "byte_order": "little",
             "rest": rest_val, "action": action_val, "score": round(score, 3), "flags": cand_flags,
             "frame_rest": rest_mode.hex(), "frame_action": action_mode.hex() if action_mode else None, "dlc": dlc,
             "explain": _with_flag_text(_bit_text(key[1], group, rest_val, action_val, hits, presses), cand_flags)}
        out.append((c, frames))
    return out


def _press_frames(key: FrameKey, action: list[_Window], wanted: dict[int, int], dlc: int) -> tuple[list[dict], bytes | None]:
    """The frames of the best press in which the changed bits hold their action value, and the most common such payload."""
    best: list[tuple[float, bytes]] = []
    common: Counter[bytes] = Counter()
    for w in action:
        run: list[tuple[float, bytes]] = []
        for t, d in w.action_seq.get(key, ()):
            if len(d) == dlc and all(_bit(d, b) == v for b, v in wanted.items()):
                run.append((t, d))
                common[d] += 1
        if len(run) > len(best):
            best = run
    return _frames_for(key, best), (common.most_common(1)[0][0] if common else None)


def _frames_for(key: FrameKey, seq: list[tuple[float, bytes]]) -> list[dict]:
    frames = []
    prev: float | None = None
    for t, d in seq[:MAX_ACTION_FRAMES]:
        delay = 0 if prev is None else min(MAX_DELAY_MS, max(0, round((t - prev) * 1000)))
        frames.append({"id": key[1], "x": key[2], "bus": key[0], "d": d.hex(), "delay_ms": delay})
        prev = t
    return frames


def _suspect_last_byte(rest: bytes, action: bytes) -> bool:
    """Several bits of the last byte move together with another byte: looks like an unrecognised checksum."""
    if len(rest) != len(action) or len(rest) < 2:
        return False
    flips = bin(rest[-1] ^ action[-1]).count("1")
    other = any(a != b for a, b in zip(rest[:-1], action[:-1]))
    return flips >= 2 and other


def _bit_text(arb: int, group: list[int], rest_val: int, action_val: int, hits: int, presses: int) -> str:
    first = group[0]
    if len(group) == 1:
        where = f"bit {first % 8} van byte {first // 8}"
    else:
        where = f"{len(group)} bits vanaf bit {first % 8} van byte {first // 8}"
    return (f"Bericht {arb:X}, {where}: staat in rust op {rest_val} en wordt {action_val} "
            f"bij {hits} van de {presses} keer drukken.")


_FLAG_NOTES = {
    "teller": "Dit bericht bevat een lopende teller, dus opnieuw afspelen kan niet.",
    "checksum": "Dit bericht bevat een checksum, dus opnieuw afspelen kan niet.",
    "checksum_verdacht": "Dit bericht bevat vermoedelijk een checksum, dus opnieuw afspelen kan niet.",
    "onvoldoende_data": "Te weinig berichten gezien om een teller of checksum uit te sluiten: houd de knop langer in.",
    "niet_bij_elke_druk": "Dit gebeurde niet bij elke druk op de knop.",
}


def _with_flag_text(text: str, flags: list[str]) -> str:
    notes = [_FLAG_NOTES[f] for f in flags if f in _FLAG_NOTES]
    return " ".join([text, *notes])


# ---- value analysis ------------------------------------------------------------------------------------
def _analyze_value(key: FrameKey, rest: list[_Window], action: list[_Window], seq: list[bytes]) -> list[tuple[dict, list[dict]]]:
    dlc = _dlc_of(rest + action, key)
    rest_all: Counter[bytes] = Counter()
    action_all: Counter[bytes] = Counter()
    for w in rest:
        rest_all.update(_only(w.counts.get(key), dlc))
    for w in action:
        action_all.update(_only(w.counts.get(key), dlc))
    if not action_all or not rest_all:
        return []
    all_counts = rest_all + action_all
    flags, excluded = _message_flags(all_counts, seq, dlc, sum(all_counts.values()))
    varying: list[int] = []
    for byte in range(dlc):
        if any(byte * 8 + i in excluded for i in range(8)):
            continue
        if len({d[byte] for d in rest_all}) <= 1 and len({d[byte] for d in action_all}) >= 3:
            varying.append(byte)
    ordered = [d for d in seq if len(d) == dlc]
    out: list[tuple[dict, list[dict]]] = []
    used: set[int] = set()
    for byte in varying:
        if byte in used:
            continue
        if byte + 1 in varying:
            used.update((byte, byte + 1))
            order = _smoother_order(ordered, byte)
            start = byte * 8 if order == "little" else byte * 8 + 7
            length = 16
            text = f"Bericht {key[1]:X}, bytes {byte}-{byte + 1}: veranderen als jij de waarde verandert en staan stil in rust."
        else:
            used.add(byte)
            order, start, length = "little", byte * 8, 8
            text = f"Bericht {key[1]:X}, byte {byte}: verandert als jij de waarde verandert en staat stil in rust."
        distinct = len({d[byte] for d in action_all})
        text += " De schaal is nog niet gekend; gebruik 'Zoek verband' om die te bepalen."
        out.append(({"bus": key[0], "id": key[1], "x": key[2], "start_bit": start, "length": length, "byte_order": order,
                     "rest": None, "action": None, "score": round(min(1.0, distinct / 16), 3), "flags": list(flags),
                     "scale": 1.0, "offset": 0.0, "dlc": dlc, "explain": _with_flag_text(text, flags)}, []))
    return out


def _smoother_order(seq: list[bytes], byte: int) -> str:
    """The byte order with the smaller jumps between consecutive frames is the likelier one."""
    def jumps(order: str) -> int:
        vals = [_field_value(d, 16, order, (byte, byte + 1)) for d in seq]
        return sum(abs(b - a) for a, b in zip(vals, vals[1:]))
    return "little" if jumps("little") <= jumps("big") else "big"


__all__ = ["LearnSessions", "LearnSession", "detect_counters", "detect_checksum", "crc8_j1850", "find_correlations", "AdapterError"]
