"""The analysis state of automatic decoding. Runs on ONE worker thread only (see manager.py); nothing here awaits or blocks.

`process()` folds a batch of frames (linear, cheap), then analyses as many messages as the time budget allows and hands
back only finished, never-mutated JSON. Times are frame timestamps, so a replay or a test can run faster than real time.
"""
from __future__ import annotations

import logging
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Iterable

from ..core.model import CanFrame
from ..session.learn import detect_counters
from . import correlate, segment, texts
from .bits import Run, byte_bit, iter_bits, make_run, position, swapped, to_signed
from .fingerprint import DbcCatalog, DbcMatch
from .segment import Found

log = logging.getLogger("autocan.decode.engine")

MAX_IDS = 1024                  # protection against a flood of random ids
MAX_DLC = 64
SEQ_LEN = 512                   # consecutive frames kept per id
COARSE_DT = 0.25                # s between samples of the long series
COARSE_LEN = 1200               # 5 min at COARSE_DT
SETTLE_S = 5.0                  # a message's first seconds never count as "something changed"
NOISY_RATE = 0.3                # flips/s above which a bit is ordinary movement, not an event
QUIET_S = 0.2
DEBOUNCE_S = 0.25
MAX_EVENTS_PER_BATCH = 200
MAX_BIT_EVENTS_PER_FRAME = 4
FP_FIRST_S, FP_EVERY_S = 3.0, 10.0
FP_MIN_IDS = 5
REWIND_S = 60.0
CORR_EVERY_S = 15.0
MIN_FRAMES_CAPTURE = 16
CAPTURE_FRAMES = 10
MAX_CAPTURE_DELAY_MS = 500
_KIND_BY_NAME = {"COUNTER": "teller", "XCOUNTER": "teller", "CHECKSUM": "checksum", "XCHECKSUM": "checksum"}


@dataclass
class Update:
    results: dict[tuple[int, int, bool], dict] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    frames: int = 0
    ids: int = 0
    dropped: int = 0
    events_dropped: int = 0
    matches: list[dict] = field(default_factory=list)
    fold_s: float = 0.0
    analyse_s: float = 0.0
    analysed: int = 0


class _State:
    __slots__ = ("key", "bus", "id", "x", "dlc", "n", "total", "last", "first_t", "last_t", "flips", "last_flip", "seq", "coarse",
                 "next_coarse", "noise", "found", "watch", "category", "name", "known", "corr", "next_analyse", "next_corr",
                 "other", "hz", "hz_n", "hz_t", "ev_last", "rendered_n")

    def __init__(self, f: CanFrame, dlc: int):
        self.key = (f.bus, f.arb_id, f.extended)
        self.bus, self.id, self.x = f.bus, f.arb_id, f.extended
        self.total = 0
        self.other: Counter[int] = Counter()
        self.found: list[Found] = []
        self.watch: list[Found] = []
        self.category = "onbekend"
        self.name: str | None = None
        self.known = False
        self.corr: dict[tuple[int, int, str], correlate.Match] = {}
        self.hz, self.hz_n, self.hz_t = 0.0, 0, f.ts
        self.ev_last: dict[str, float] = {}
        self.rendered_n = -1
        self.reset(dlc, f.ts)

    def reset(self, dlc: int, t: float) -> None:
        self.dlc = dlc
        self.n = 0
        self.last: int | None = None
        self.first_t, self.last_t = t, t
        self.flips = [0] * (dlc * 8)
        self.last_flip = [t - 3600.0] * (dlc * 8)
        self.seq: deque[tuple[float, int]] = deque(maxlen=SEQ_LEN)
        self.coarse: deque[tuple[float, int]] = deque(maxlen=COARSE_LEN)
        self.next_coarse = t
        self.noise = 0
        self.next_analyse = t + 1.0
        self.next_corr = t + CORR_EVERY_S


class Engine:
    def __init__(self, catalog: DbcCatalog | None = None):
        self.catalog = catalog if catalog is not None else DbcCatalog()
        self.ids: dict[tuple[int, int, bool], _State] = {}
        self.frames = 0
        self.dropped = 0
        self.t = 0.0
        self.matches: dict[int, DbcMatch] = {}
        self._known: dict[tuple[int, int, bool], tuple[str, list[Found]]] = {}
        self._next_fp: float | None = None
        self._fp_seen = 0
        self._events_dropped = 0
        self._ref_bins: dict[str, dict[int, float]] = {}

    # ---- folding ------------------------------------------------------------------------------
    def fold(self, frames: Iterable[CanFrame], out: list[dict]) -> None:
        ids = self.ids
        from_bytes = int.from_bytes
        for f in frames:
            data = f.data
            dlc = len(data)
            if not 0 < dlc <= MAX_DLC:
                continue
            key = (f.bus, f.arb_id, f.extended)
            st = ids.get(key)
            if st is None:
                if len(ids) >= MAX_IDS:
                    self.dropped += 1
                    continue
                st = ids[key] = _State(f, dlc)
            self.frames += 1
            st.total += 1
            t = f.ts
            if t > self.t:
                self.t = t
            elif t < self.t - REWIND_S:
                self._rewind(t)
            if dlc != st.dlc:                  # one id, two lengths: follow the one that is really in use
                st.other[dlc] += 1
                if st.other[dlc] > max(8, st.n):
                    st.other.clear()
                    st.reset(dlc, t)
                    st.found, st.watch = [], []
                continue
            v = from_bytes(data, "big")
            st.n += 1
            st.last_t = t
            st.seq.append((t, v))
            if t >= st.next_coarse:
                st.coarse.append((t, v))
                st.next_coarse = t + COARSE_DT
            prev = st.last
            st.last = v
            if prev is None or prev == v:
                continue
            x = v ^ prev
            flips, last_flip, noise = st.flips, st.last_flip, st.noise
            settled = t - st.first_t >= SETTLE_S
            news = 0
            while x:
                low = x & -x
                p = low.bit_length() - 1
                flips[p] += 1
                if settled and not noise & low and t - last_flip[p] >= QUIET_S:
                    news |= low
                last_flip[p] = t
                x ^= low
            if news:
                self._emit(st, prev, v, news, t, out)

    def _rewind(self, t: float) -> None:
        """Time jumped back (a replay started over). Timers are measured in frame time, so they start over too."""
        self.t = t
        self._next_fp = None
        for st in self.ids.values():
            st.next_analyse, st.next_corr, st.next_coarse = 0.0, 0.0, t
            st.first_t, st.last_t = t, t
            st.last_flip = [t - 3600.0] * (st.dlc * 8)
            st.hz_n, st.hz_t = st.n, t

    def _emit(self, st: _State, prev: int, v: int, news: int, t: float, out: list[dict]) -> None:
        dlc = st.dlc
        old_le, new_le = swapped(prev, dlc), swapped(v, dlc)
        for fd in st.watch:
            if not news & fd.run.mask:
                continue
            news &= ~fd.run.mask
            if fd.kind == "waarde" and fd.run.mask & st.noise:     # the top bit of a climbing value: movement, not an event
                continue
            if _continuous(fd, st):                                # odometer, speed, targets: always moving, never "a press"
                continue
            label = fd.name or f"{fd.run.start}|{fd.run.length}"
            a, b = fd.value(prev, old_le), fd.value(v, new_le)
            if a == b:
                continue
            name = fd.name or fd.meaning or f"veld {label}"
            self._event(st, label, a, b, f"Bericht {st.id:X}: {name} ging van {a} naar {b}.", t, out)
        for _ in range(MAX_BIT_EVENTS_PER_FRAME):
            if not news:
                break
            low = news & -news
            news ^= low
            p = low.bit_length() - 1
            byte, bit = byte_bit(p, dlc)
            label = f"bit {byte * 8 + bit}"
            a, b = (prev >> p) & 1, (v >> p) & 1
            self._event(st, label, a, b, f"Bericht {st.id:X}: bit {bit} van byte {byte} ging van {a} naar {b}.", t, out)

    def _event(self, st: _State, label: str, a, b, desc: str, t: float, out: list[dict]) -> None:
        if t - st.ev_last.get(label, -1e12) < DEBOUNCE_S:
            return
        st.ev_last[label] = t
        if len(out) >= MAX_EVENTS_PER_BATCH:
            self._events_dropped += 1
            return
        out.append({"t": round(t, 3), "bus": st.bus, "id": st.id, "x": st.x, "field": label, "from": a, "to": b, "desc": desc})

    # ---- analysis -----------------------------------------------------------------------------
    def process(self, frames: list[CanFrame], refs: dict[str, list[tuple[float, float]]] | None = None,
                budget: float | None = None) -> Update:
        up = Update()
        t0 = time.perf_counter()
        self.fold(frames, up.events)
        t1 = time.perf_counter()
        up.fold_s = t1 - t0
        if refs is not None:
            self._ref_bins = correlate.reference_bins(refs)
        self._fingerprint(up)
        deadline = None if budget is None else t1 + budget
        due = sorted((st for st in self.ids.values() if st.n and st.next_analyse <= self.t), key=lambda s: s.next_analyse)
        for st in due:
            if deadline is not None and time.perf_counter() > deadline:
                break
            self._analyse(st)
            if self._ref_bins:
                self._correlate(st)
            up.analysed += 1
            time.sleep(0)                      # hand the GIL to the event loop between messages
        for st in self.ids.values():
            if st.total != st.rendered_n:
                up.results[st.key] = self._render(st)
                st.rendered_n = st.total
        up.frames, up.ids, up.dropped, up.events_dropped = self.frames, len(self.ids), self.dropped, self._events_dropped
        up.matches = [m.to_json() for m in self.matches.values()]
        up.analyse_s = time.perf_counter() - t1
        return up

    def _analyse(self, st: _State) -> None:
        st.next_analyse = self.t + (2.0 if st.n < 500 else 5.0 if st.n < 5000 else 20.0)
        known = self._known.get(st.key)
        if known is not None and known[1][0].run.dlc == st.dlc:
            st.known, st.name, st.found, st.category = True, known[0], known[1], "bekend"
        else:
            samples = [v for _, v in st.seq]
            long_samples = [v for _, v in st.coarse]
            st.found = segment.analyse(st.dlc, st.flips, st.n, samples, long_samples)
            st.known, st.name = False, None
            st.category = "gevonden" if any(f.kind != "constant" for f in st.found) else "onbekend"
        st.watch = [f for f in st.found if f.kind != "constant"]
        elapsed = max(1.0, st.last_t - st.first_t)
        noise = 0
        for p, c in enumerate(st.flips):
            if c / elapsed > NOISY_RATE:
                noise |= 1 << p
        for f in st.watch:
            if f.kind in ("teller", "checksum"):
                noise |= f.run.mask
        st.noise = noise

    def _correlate(self, st: _State) -> None:
        if st.known or st.last_t < st.next_corr:
            return
        st.next_corr = st.last_t + CORR_EVERY_S
        coarse = list(st.coarse)
        if len(coarse) < correlate.MIN_BINS:
            return
        little = [swapped(v, st.dlc) for _, v in coarse]
        fresh: dict[tuple[int, int, str], correlate.Match] = {}
        for f in st.found:
            if f.kind != "waarde":
                continue
            series = []
            for (t, v), le in zip(coarse, little):
                raw = f.run.raw(v, le)
                series.append((t, float(to_signed(raw, f.run.length) if f.signed else raw)))
            m = correlate.best_match_bins(series, self._ref_bins)
            if m is not None:
                fresh[f.run.key] = m
        st.corr = fresh

    # ---- rendering ----------------------------------------------------------------------------
    def _render(self, st: _State) -> dict:
        dt = st.last_t - st.hz_t
        if dt >= 1.0:
            st.hz = (st.n - st.hz_n) / dt
            st.hz_n, st.hz_t = st.n, st.last_t
        elif st.hz == 0.0 and dt > 0 and st.n > 1:
            st.hz = (st.n - st.hz_n) / dt
        fields = []
        last = st.last if st.last is not None else 0
        little = swapped(last, st.dlc)
        for f in st.found:
            m = st.corr.get(f.run.key)
            scale, offset, unit, meaning, conf, signal = f.scale, f.offset, f.unit, f.meaning, f.confidence, None
            if m is not None:
                scale, offset, unit, signal, conf = m.scale, m.offset, m.unit, m.key, m.confidence
                meaning = texts.correlation_meaning(m.label_nl, m.r2, m.n, m.tentative)
            if f.is_float or (f.mux is not None and f.mux[0].raw(last, little) not in f.mux[1]):
                value = None
            else:
                raw = f.run.raw(last, little)
                if f.signed:
                    raw = to_signed(raw, f.run.length)
                value = raw if scale == 1.0 and offset == 0.0 else round(raw * scale + offset, 6)
            item = {"start": f.run.start, "len": f.run.length, "order": f.run.order, "signed": f.signed, "kind": f.kind,
                    "value": value, "scale": scale, "offset": offset, "unit": unit, "meaning_nl": meaning,
                    "confidence": conf, "matched_signal": signal, "source": f.source, "name": f.name}
            if f.enum is not None:
                item["enum"] = f.enum
            if f.mux is not None:
                item["mux"] = True
                item["mux_ids"] = sorted(int(v) for v in f.mux[1])
                item["mux_by"] = list(f.mux[0].key)
            fields.append(item)
        return {"bus": st.bus, "id": st.id, "x": st.x, "hz": round(st.hz, 1), "name": st.name, "category": st.category,
                "fields": fields, "dlc": st.dlc, "frames": st.total, "d": last.to_bytes(st.dlc, "big").hex()}

    # ---- DBC fingerprint ----------------------------------------------------------------------
    def _fingerprint(self, up: Update) -> None:
        if len(self.ids) < FP_MIN_IDS or not self.t:
            return
        if self._next_fp is None:
            self._next_fp = self.t + FP_FIRST_S
            return
        if self.t < self._next_fp:
            return
        self._next_fp = self.t + FP_EVERY_S
        if len(self.ids) == self._fp_seen:
            return
        self._fp_seen = len(self.ids)
        try:
            matches = self.catalog.best({k: st.dlc for k, st in self.ids.items()})
        except Exception:  # noqa: BLE001 - decoding goes on blind without a DBC
            log.exception("DBC-vingerafdruk mislukt")
            return
        if {b: (m.name, m.certain) for b, m in matches.items()} == {b: (m.name, m.certain) for b, m in self.matches.items()}:
            self.matches = matches
            return
        self.matches = matches
        self._known = {}
        for bus, m in matches.items():
            self._load_known(bus, m)
        for st in self.ids.values():
            st.next_analyse = 0.0

    def _load_known(self, bus: int, m: DbcMatch) -> None:
        db = self.catalog.load(m.path)
        if db is None:
            return
        estimates = DbcCatalog.estimates(m.path)
        for msg in db.messages:
            key = (bus, msg.frame_id, bool(msg.is_extended_frame))
            st = self.ids.get(key)
            dlc = st.dlc if st is not None else msg.length
            if dlc != msg.length:
                continue
            found = self._known_fields(msg, dlc, m, estimates)
            if found:
                self._known[key] = (msg.name, found)

    @staticmethod
    def _known_fields(msg, dlc: int, m: DbcMatch, estimates: set[tuple[int, str]]) -> list[Found]:
        runs = {s.name: make_run(s.start, s.length, "big" if s.byte_order == "big_endian" else "little", dlc) for s in msg.signals}
        raw_id = msg.frame_id | (0x80000000 if msg.is_extended_frame else 0)
        out = []
        for s in msg.signals:
            run = runs[s.name]
            if run is None:
                continue
            kind = _KIND_BY_NAME.get(s.name.upper()) or ("vlag" if s.length == 1 or s.is_multiplexer else "waarde")
            label = texts.label_nl(s.name)
            guess = (raw_id, s.name) in estimates or (msg.frame_id, s.name) in estimates
            meaning = label.capitalize() if label else None
            if meaning and guess:
                meaning += " (schaal is een schatting)"
            nameless = s.name.upper().startswith(("UNKNOWN", "NEW_SIGNAL"))      # the DBC only says "somebody found a signal here"
            conf = (0.3 if nameless else 0.4 if label is None and kind == "waarde" else 0.6 if guess or not m.certain else 0.85)
            mux = None
            sel = runs.get(s.multiplexer_signal) if s.multiplexer_signal else None
            if sel is not None and s.multiplexer_ids:
                mux = (sel, set(s.multiplexer_ids))
            out.append(Found(run, kind, signed=bool(s.is_signed), scale=float(s.scale or 1), offset=float(s.offset or 0),
                             unit=s.unit or "", name=s.name, meaning=meaning, confidence=conf, source=f"dbc:{m.name}",
                             mux=mux, is_float=bool(s.is_float)))
        return out

    # ---- cumulative bit flips (heatmap) --------------------------------------------------------
    def bitflips(self, key: tuple[int, int, bool]) -> dict | None:
        """How often every bit of one message changed since it was first seen (the READ/Cabana-style flip heatmap). Read-only."""
        st = self.ids.get(key)
        if st is None:
            return None
        flips = list(st.flips)                                    # a copy: the analysis thread keeps counting
        elapsed = max(1.0, st.last_t - st.first_t)
        bits = []
        for p, c in enumerate(flips):
            byte, bit = byte_bit(p, st.dlc)
            bits.append({"byte": byte, "bit": bit, "flips": c, "rate": round(c / elapsed, 3)})
        bits.sort(key=lambda b: (b["byte"], -b["bit"]))
        return {"bus": st.bus, "id": st.id, "x": st.x, "dlc": st.dlc, "frames": st.n, "seconds": round(elapsed, 1),
                "max_flips": max(flips) if flips else 0, "bits": bits}

    # ---- capture for a learned action ---------------------------------------------------------
    def capture(self, key: tuple[int, int, bool], window_s: float) -> dict | None:
        """The frames of the change seen most recently in the last `window_s` seconds, with the flags the guard needs.

        None when the message did not change in that window."""
        st = self.ids.get(key)
        if st is None or not st.seq:
            return None
        entries = list(st.seq)
        cut = st.last_t - window_s
        before = [v for t, v in entries if t < cut]
        recent = [(t, v) for t, v in entries if t >= cut]
        if not recent:
            return None
        keep = ~st.noise
        base = Counter(v & keep for v in before).most_common(1)[0][0] if before else recent[0][1] & keep
        run: list[tuple[float, int]] = []
        for t, v in reversed(recent):
            if (v & keep) != base:
                if run and run[-1][1] & keep != v & keep:      # a different state: only the latest press is captured
                    break
                run.append((t, v))
            elif run:
                break
        if not run:
            return None
        run.reverse()
        frames, prev = [], None
        for t, v in run[:CAPTURE_FRAMES]:
            delay = 0 if prev is None else min(MAX_CAPTURE_DELAY_MS, max(0, round((t - prev) * 1000)))
            frames.append({"id": st.id, "x": st.x, "bus": st.bus, "d": v.to_bytes(st.dlc, "big").hex(), "delay_ms": delay})
            prev = t
        flags: list[str] = []
        payloads = [v.to_bytes(st.dlc, "big") for _, v in entries]
        if len(payloads) < MIN_FRAMES_CAPTURE:
            flags.append("onvoldoende_data")
        if detect_counters(payloads[-segment.COUNTER_WINDOW:]) or any(f.kind == "teller" for f in st.found):
            flags.append("teller")
        if segment.find_checksum(Counter(payloads[-segment.CHECKSUM_WINDOW:]), list(range(st.dlc - 1, -1, -1))) is not None \
                or any(f.kind == "checksum" for f in st.found):
            flags.append("checksum")
        if any(_continuous(f, st) for f in st.found):
            flags.append("doorlopende_waarde")     # replaying the frame would also replay a stale measurement (odometer, speed...)
        changed = 0
        for _, v in run:
            changed |= (v & keep) ^ base
        return {"frames": frames, "flags": flags, "changed_bits": [dict(zip(("byte", "bit"), byte_bit(p, st.dlc))) for p in _bits(changed)]}


CONTINUOUS_MIN_BITS = 5          # a "waarde" field this wide or wider can be a measurement; shorter ones are switch positions
CONTINUOUS_MIN_FLIPS = 4         # ... when one of its bits has changed this often: a constant setting (backlight level) is not
CONTINUOUS_WIDE_BITS = 12        # a really wide field (odometer, range) that changed twice is a measurement already
CONTINUOUS_WIDE_FLIPS = 2


def _continuous(f: Found, st: "_State") -> bool:
    """A value that keeps moving by itself (odometer, speed, a set speed). Short fields, named enums and fields that hold still
    are switch positions or settings, not a measurement."""
    if f.kind != "waarde" or f.run.length < CONTINUOUS_MIN_BITS or f.enum is not None:
        return False
    need = CONTINUOUS_WIDE_FLIPS if f.run.length >= CONTINUOUS_WIDE_BITS else CONTINUOUS_MIN_FLIPS
    return any(st.flips[p] >= need for p in iter_bits(f.run.mask) if p < len(st.flips))


def _bits(mask: int) -> list[int]:
    out = []
    while mask:
        low = mask & -mask
        out.append(low.bit_length() - 1)
        mask ^= low
    return out
