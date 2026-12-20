"""DecodeManager: automatic decoding on the event loop's terms.

`on_frame` is the monitor observer and only appends to a bounded list. Every TICK the batch goes to one dedicated worker
thread (`Engine.process`), so nothing heavier than an append and a dict lookup ever runs on the loop; the thread gets a
time budget and yields the GIL between messages. The single worker also serialises `capture`, so engine state has one owner.
Measured numbers: tests/decode/test_performance.py.

The loop owns the finished results, the changed feed and the OBD references. Saving a label or an action goes through
session/learned.py (LearnedStore.add_signal / add_action) and thereby the Guard; an action still needs the human test fire.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from ..core.model import CanFrame, OBD_FUNCTIONAL_11
from ..session.errors import BadRequest, NotFound
from ..session.signals import Signal, SignalBus
from . import correlate, export, texts
from .bits import make_run
from .engine import Engine, Update
from .fingerprint import DbcCatalog

log = logging.getLogger("autocan.decode")

TICK = 0.25                     # s between batches
BUDGET = 0.04                   # s of analysis per batch; a message that does not fit waits for the next one
PENDING_MAX = 60_000            # frames between two batches before dropping (20 s of 3000 frames/s if the worker stalls)
FEED_LEN = 2000
FEED_DEFAULT_S = 10.0
REF_LEN = 1200
REF_EVERY_S = 5.0
WINDOW_MIN, WINDOW_MAX, WINDOW_DEFAULT = 0.5, 60.0, 5.0
STOP_WAIT = 2.0


def is_diagnostic(arb_id: int, extended: bool) -> bool:
    """Diagnostic request/answer traffic: request-driven, so it would pollute the flip rates (datasources.md 9.6).

    Narrower than session.core.is_diag_id on purpose: 0x700-0x7DE stays, because a car may broadcast there (opendbc's
    Giorgio DBC has a message at 0x749)."""
    if extended:
        return (arb_id >> 16) in (0x18DA, 0x18DB)
    return arb_id == OBD_FUNCTIONAL_11 or 0x7E0 <= arb_id <= 0x7EF


class DecodeManager:
    def __init__(self, bus: SignalBus, learned: Any, guard: Any, *, catalog: DbcCatalog | None = None,
                 sgw_status: Callable[[], dict] | None = None, monitor_on: Callable[[], bool] | None = None,
                 gateway_make: Callable[[], bool | None] | None = None, clock: Callable[[], float] = time.time):
        self._bus = bus
        self._learned = learned
        self._guard = guard
        self._clock = clock
        self._sgw_status = sgw_status
        self._monitor_on = monitor_on
        self._gateway_make = gateway_make          # True: make with a documented Security Gateway; False: another known make; None: unknown
        self._catalog = catalog if catalog is not None else DbcCatalog()
        self._engine = Engine(self._catalog)
        self._pool: ThreadPoolExecutor | None = None
        self._pending: list[CanFrame] = []
        self._dropped = 0
        self._diag_skipped = 0
        self._running = False
        self._started_at: float | None = None
        self._task: asyncio.Task | None = None
        self._inflight: asyncio.Future | None = None
        self._unsub: Callable[[], None] | None = None
        self._results: dict[tuple[int, int, bool], dict] = {}
        self._feed: deque[dict] = deque(maxlen=FEED_LEN)
        self._refs: dict[str, deque[tuple[float, float]]] = {k: deque(maxlen=REF_LEN) for k in correlate.REFERENCES}
        self._next_refs = 0.0
        self._last: Update = Update()
        self._errors = 0

    # ---- hot path -----------------------------------------------------------------------------
    def on_frame(self, f: CanFrame) -> None:
        if not self._running or f.error or not f.rx:
            return
        if is_diagnostic(f.arb_id, f.extended):
            self._diag_skipped += 1
            return
        if len(self._pending) >= PENDING_MAX:
            self._dropped += 1
            return
        self._pending.append(f)

    def _on_signal(self, s: Signal) -> None:
        q = self._refs.get(s.key)
        if q is not None and isinstance(s.value, (int, float)) and not isinstance(s.value, bool):
            q.append((s.t, float(s.value)))

    # ---- lifecycle ----------------------------------------------------------------------------
    async def start(self) -> dict:
        if self._task is None or self._task.done():
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="autocan-decode")
            self._running = True
            self._started_at = self._clock()
            self._unsub = self._bus.subscribe(self._on_signal)
            self._task = asyncio.create_task(self._run(), name="decode")
        return self.status()

    async def stop(self) -> dict:
        self._running = False
        task, self._task = self._task, None
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._drain_worker()
        return self.status()

    async def _drain_worker(self) -> None:
        fut = self._inflight
        if fut is not None and not fut.done():
            await asyncio.wait({fut}, timeout=STOP_WAIT)

    async def close(self) -> None:
        await self.stop()
        pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)

    def reset(self) -> None:
        """Forget everything (another car). Results of a batch still in the worker are ignored by `_apply`."""
        self._engine = Engine(self._catalog)
        self._pending = []
        self._results = {}
        self._feed.clear()
        self._last = Update()
        self._dropped = self._diag_skipped = 0
        for q in self._refs.values():
            q.clear()

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(TICK)
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - analysis must never take the session down
                self._errors += 1
                if self._errors in (1, 100) or self._errors % 1000 == 0:
                    log.exception("automatisch ontcijferen: fout in een batch (%d keer)", self._errors)

    async def _tick(self) -> None:
        loop = asyncio.get_running_loop()
        frames, self._pending = self._pending, []
        refs = None
        now = self._clock()
        if now >= self._next_refs:
            self._next_refs = now + REF_EVERY_S
            refs = {k: list(q) for k, q in self._refs.items() if q}
        engine = self._engine
        assert self._pool is not None
        fut = loop.run_in_executor(self._pool, engine.process, frames, refs, BUDGET)
        self._inflight = fut
        up = await fut
        if engine is self._engine:
            self._apply(up)

    def _apply(self, up: Update) -> None:
        self._results.update(up.results)
        self._feed.extend(up.events)
        self._last = up

    # ---- read side ----------------------------------------------------------------------------
    def status(self) -> dict:
        frames = self._last.frames
        return {"running": self._running, "frames": frames, "ids": self._last.ids, "dropped": self._dropped + self._last.dropped,
                "diagnose_overgeslagen": self._diag_skipped, "dbc": self._last.matches, "note": self._note()}

    def _note(self) -> str | None:
        on = self._monitor_on() if self._monitor_on is not None else self._running
        since = self._clock() - self._started_at if self._started_at is not None and self._running else 0.0
        effective = None
        if self._sgw_status is not None:
            try:
                effective = self._sgw_status().get("effective")
            except Exception:  # noqa: BLE001 - no gateway knowledge is just "unknown"
                log.exception("gateway-status niet leesbaar")
        gw = None
        if self._gateway_make is not None:
            try:
                gw = self._gateway_make()
            except Exception:  # noqa: BLE001
                log.exception("merk niet leesbaar")
        return texts.gateway_note(self._last.frames, since, effective, bool(on), gw)

    def messages(self) -> dict:
        items = sorted(self._results.values(), key=lambda m: (m["bus"], m["x"], m["id"]))
        out = []
        for m in items:
            labels = [lab for lab in (self._label_of(f) for f in m["fields"]) if lab]
            # `understood`: we can say in plain words what is in it; `label_nl`: that plain name (never a raw DBC name)
            out.append({**m, "understood": bool(labels or any(f.get("meaning_nl") for f in m["fields"])),
                        "label_nl": labels[0] if labels else None})
        return {"items": out}

    @staticmethod
    def _label_of(f: dict) -> str | None:
        """A plain Dutch name for one field, or None when we only have a raw name (NEW_MSG_AB, ABS_1) or nothing."""
        if f.get("matched_signal"):
            ref = correlate.REFERENCES.get(f["matched_signal"])
            return ref.label_nl if ref else None
        if f.get("name") and f.get("value") is not None and f.get("kind") in ("waarde", "vlag"):
            return texts.label_nl(f["name"])
        return None

    def summary(self) -> dict:
        """"Herkend" means we can say what it is in plain words. A message that only has a name in a DBC (NEW_MSG_AB, ABS_1) is
        counted as not understood, however it is listed: the summary must not claim more than we know."""
        items = list(self._results.values())
        counts = {"bekend": 0, "gevonden": 0, "onbekend": 0}
        named_only = 0
        can_read: list[str] = []
        for m in items:
            labels = [lab for lab in (self._label_of(f) for f in m["fields"]) if lab]
            cat = m["category"]
            if cat == "bekend" and not labels and not any(f.get("meaning_nl") for f in m["fields"]):
                cat = "onbekend"
                named_only += 1
            counts[cat] = counts.get(cat, 0) + 1
            for label in labels:
                if label not in can_read:
                    can_read.append(label)
        note = self._note()
        return {"text": texts.summary_text(counts["bekend"], counts["gevonden"], counts["onbekend"], can_read, note),
                "total": len(items), "known": counts["bekend"], "found": counts["gevonden"], "unknown": counts["onbekend"],
                "named_only": named_only, "can_read": can_read, "note": note}

    def changed(self, since: Any = None) -> dict:
        now = self._clock()
        if since is None:
            cut = now - FEED_DEFAULT_S
        elif isinstance(since, bool) or not isinstance(since, (int, float)):
            raise BadRequest("'since' moet een tijdstip in seconden zijn.")
        else:
            cut = float(since)
        return {"now": round(now, 3), "items": [e for e in self._feed if e["t"] > cut]}

    def bitflips(self, bus: Any, arb_id: Any, x: Any = None) -> dict:
        """Cumulative flip count per bit of one message (heatmap in the CAN monitor)."""
        key = self._key(bus, arb_id, x)
        out = self._engine.bitflips(key)
        if out is None:
            raise NotFound(f"Bericht {key[1]:X} op bus {key[0]} is nog niet gezien.")
        return out

    # ---- labelling and actions ----------------------------------------------------------------
    def _key(self, bus: Any, arb_id: Any, x: Any) -> tuple[int, int, bool]:
        if isinstance(bus, bool) or not isinstance(bus, int) or isinstance(arb_id, bool) or not isinstance(arb_id, int):
            raise BadRequest("Geef 'bus' en 'id' als getallen.")
        if x is not None and not isinstance(x, bool):
            raise BadRequest("'x' moet true of false zijn.")
        options = [k for k in self._results if k[0] == bus and k[1] == arb_id and (x is None or k[2] == x)]
        if not options:
            raise NotFound(f"Bericht {arb_id:X} op bus {bus} is nog niet gezien.")
        if len(options) > 1:
            raise BadRequest("Dit id bestaat als 11-bit en als 29-bit: geef 'x' mee.")
        return options[0]

    def label(self, body: dict) -> dict:
        key = self._key(body.get("bus"), body.get("id"), body.get("x"))
        msg = self._results[key]
        start, length = body.get("start"), body.get("len")
        if isinstance(start, bool) or not isinstance(start, int) or isinstance(length, bool) or not isinstance(length, int):
            raise BadRequest("Geef 'start' en 'len' als gehele getallen.")
        match = next((f for f in msg["fields"] if f["start"] == start and f["len"] == length
                      and (body.get("order") is None or f["order"] == body.get("order"))), None)
        order = body.get("order") or (match["order"] if match else "big")
        if make_run(start, length, order, msg["dlc"]) is None:
            raise BadRequest("Dit veld past niet in dit bericht.")
        unit = body.get("unit")
        if unit is not None and not isinstance(unit, str):
            raise BadRequest("'unit' moet tekst zijn.")
        if unit is None:
            unit = match["unit"] if match else ""
        return self._learned.add_signal(body.get("name"), key[0], key[1], key[2], start, length, order,
                                        match["scale"] if match else 1.0, match["offset"] if match else 0.0, unit[:16],
                                        msg["dlc"], ["automatisch"])

    async def action(self, body: dict) -> dict:
        key = self._key(body.get("bus"), body.get("id"), body.get("x"))
        window = body.get("window_s", WINDOW_DEFAULT)
        if isinstance(window, bool) or not isinstance(window, (int, float)) or not WINDOW_MIN <= window <= WINDOW_MAX:
            raise BadRequest(f"Kies een tijdvenster tussen {WINDOW_MIN:g} en {WINDOW_MAX:g} seconden.")
        if self._pool is None:
            raise BadRequest("Het ontcijferen is niet gestart.")
        loop = asyncio.get_running_loop()
        got = await loop.run_in_executor(self._pool, self._engine.capture, key, float(window))
        if got is None:
            raise BadRequest(f"Dit bericht veranderde niet in de laatste {window:g} seconden. Druk nog eens en probeer opnieuw.")
        explain = f"Opgenomen uit het bericht {key[1]:X} net nadat het veranderde. Moet eerst één keer getest worden door een mens."
        item = self._learned.add_action(body.get("name"), got["frames"], got["flags"], body.get("max_speed_kmh"), explain)
        return {"action": item, "changed_bits": got["changed_bits"], "test_nodig": True}

    # ---- export -------------------------------------------------------------------------------
    def export_dbc(self) -> str:
        return export.to_dbc(list(self._results.values()))

    def export_json(self) -> dict:
        return export.to_obdb(list(self._results.values()))


def make_manager(session: Any) -> DecodeManager:
    """Build the manager from a Session's collaborators (the only place that knows those attribute names)."""
    return DecodeManager(session.bus, session.learned, session.guard, sgw_status=session.sgw.status,
                         catalog=DbcCatalog(hide_sim=lambda: not getattr(session, "dev_tools", False)),
                         monitor_on=lambda: bool(getattr(session, "monitor_running", False)),
                         gateway_make=lambda: session.gateway_make())
