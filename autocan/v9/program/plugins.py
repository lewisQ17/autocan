"""Third-party decoders (docs/PLUGINS.md): one Python file in <home>/plugins that turns frames or values into new values.

The trust path of tune/plugins.py: nothing runs until a human approved this exact file (sha256, signed with the key of this computer), and a
changed file is off again. Before that AutoCAN only reads the text and shows what the file imports; it never runs it to find out.

A plug-in is handed copies: frames as plain data, values as a read-only mapping. No adapter, no session, no way to send. Be honest about
the limit of that: it is Python inside AutoCAN, so an approved file has the rights of AutoCAN itself. That is why a human approves it.

Every plug-in works in its own thread behind a short queue: a slow one loses frames, a stuck or failing one is switched off, and the
monitor never waits for it. Its values are published as `plug.<name>.<key>`, so they can never pose as a value of the car.
"""
from __future__ import annotations

import ast
import asyncio
import hashlib
import json
import logging
import math
import queue
import re
import sys
import threading
import time
import types
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable

from ...safejson import loads as safe_loads
from ...core.model import CanFrame
from ...i18n import t as _t
from ...session.durable import write_text_durable
from ...session.errors import BadRequest, NotFound
from ...tune.image import ImageStore
from ...tune.plugins import _read_safe

log = logging.getLogger("autocan.program.plugins")

DIR, APPROVED, PURPOSE = "plugins", "goedgekeurd.json", "program-plugins"
MAX_FILE, MAX_FILES, MAX_KEYS = 512 * 1024, 32, 64
QUEUE, STUCK_S, MAX_ERRORS = 500, 5.0, 20
_FILE = re.compile(r"^[a-z0-9][a-z0-9_]{0,40}\.py$")
LOAD_S = 5.0                       # a plug-in that needs longer to start is not used
_KEY = re.compile(r"^[a-z0-9_]{1,40}$")


@dataclass(frozen=True, slots=True)
class Frame:
    """What a plug-in sees of one message."""
    t: float
    bus: int
    id: int
    extended: bool
    data: bytes


def look(data: bytes) -> dict:
    """What the file says about itself, read from its text only."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        return {"doc": "", "imports": [], "problem": _t("Dit is geen geldig Python-bestand ({e}).", e=type(e).__name__)}
    names = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            names.add((n.module or ".").split(".")[0])
    return {"doc": (ast.get_docstring(tree) or "")[:600], "imports": sorted(names), "problem": None}


class Running:
    """One approved plug-in at work."""

    def __init__(self, name: str, obj: Any, publish: Any, snapshot: Any):
        self.name, self.obj = name, obj
        self.frame = getattr(obj, "frame", None)
        self.values = getattr(obj, "values", None)
        ids = getattr(obj, "ids", None)
        self.ids = frozenset(int(i) for i in ids) if ids else None
        every = getattr(obj, "every", 1.0)
        self.every = max(0.5, float(every)) if isinstance(every, (int, float)) and not isinstance(every, bool) else 1.0
        self._publish, self._snapshot = publish, snapshot
        self.q: queue.Queue = queue.Queue(QUEUE)
        self.dropped = self.errors = self.made = 0
        self.keys: set[str] = set()
        self.problem: str | None = None
        self.busy_since: float | None = None
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._work, name=f"plug-{name}", daemon=True)

    @property
    def on(self) -> bool:
        return self.problem is None and not self._halt.is_set()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass

    def feed(self, f: CanFrame) -> None:
        """Monitor observer: O(1), never waits."""
        if self.frame is None or (self.ids is not None and f.arb_id not in self.ids) or not self.on:
            return
        try:
            self.q.put_nowait(Frame(f.ts, f.bus, f.arb_id, f.extended, bytes(f.data)))
        except queue.Full:
            self.dropped += 1
            self.check_stuck()

    def check_stuck(self) -> None:
        since = self.busy_since
        if since is not None and time.monotonic() - since > STUCK_S:
            self._off(_t("Dit onderdeel antwoordt niet meer en staat daarom uit."))

    def _off(self, why: str) -> None:
        if self.problem is None:
            self.problem = why
            self._halt.set()
            log.warning("plug-in %s: %s", self.name, why)

    def _work(self) -> None:
        due, row = time.monotonic(), 0
        while not self._halt.is_set():
            wait = max(0.0, due - time.monotonic()) if self.values is not None else 1.0
            try:
                item = self.q.get(timeout=wait) if wait > 0 else self.q.get_nowait()
            except queue.Empty:
                item = None
                if self.values is None or time.monotonic() < due:
                    continue
            if self._halt.is_set():
                return
            self.busy_since = time.monotonic()
            try:
                if item is None:
                    due = time.monotonic() + self.every
                    out = self.values(self._snapshot())
                else:
                    out = self.frame(item)
                if not self._halt.is_set():
                    self._take(out)
                row = 0
            except Exception as e:  # noqa: BLE001 - someone else's code; AutoCAN goes on
                self.errors += 1
                row += 1
                if row >= MAX_ERRORS:
                    self._off(_t("Dit onderdeel gaf telkens een fout ({e}) en staat daarom uit.", e=type(e).__name__))
            finally:
                self.busy_since = None

    def _take(self, out: Any) -> None:
        """[(key, value), (key, value, unit), (key, value, unit, label)] or {key: value}; anything else is left out."""
        if out is None:
            return
        rows = [(k, v) for k, v in out.items()] if isinstance(out, Mapping) else out
        if not isinstance(rows, Iterable) or isinstance(rows, (str, bytes)):
            raise TypeError("geen lijst")
        for row in list(rows)[:MAX_KEYS]:
            key, value, unit, label = (*row, "", "")[:4] if len(row) < 4 else row[:4]
            key = str(key).lower()
            if not _KEY.match(key) or (key not in self.keys and len(self.keys) >= MAX_KEYS):
                continue
            if isinstance(value, float) and not math.isfinite(value) or not isinstance(value, (bool, int, float, str)):
                continue
            self.keys.add(key)
            self.made += 1
            self._publish(f"plug.{self.name}.{key}", value[:200] if isinstance(value, str) else value, str(unit)[:12], str(label)[:60] or key.replace("_", " "))

    def to_json(self) -> dict:
        self.check_stuck()
        return {"values": sorted(self.keys), "made": self.made, "dropped": self.dropped, "errors": self.errors, "problem": self.problem}


class TooSlow(BadRequest):
    pass


async def _in_own_thread(work: Callable[[], Any], name: str) -> None:
    """Someone else's code never runs on the event loop: it could stop the whole program, with the emergency stop. Raises what it raises."""
    loop, done = asyncio.get_running_loop(), asyncio.Event()
    got: list[BaseException] = []

    def run() -> None:
        try:
            work()
        except BaseException as e:  # noqa: BLE001 - also SystemExit
            got.append(e if isinstance(e, Exception) else RuntimeError(type(e).__name__))
        try:
            loop.call_soon_threadsafe(done.set)
        except RuntimeError:                                        # the program stopped in between
            pass
    threading.Thread(target=run, name=name, daemon=True).start()
    try:
        await asyncio.wait_for(done.wait(), LOAD_S)
    except TimeoutError:
        raise TooSlow(_t("Dit bestand start niet binnen {n} seconden. Het blijft uit.", n=f"{LOAD_S:g}")) from None
    if got:
        raise got[0]


class Plugins:
    def __init__(self, session: Any):
        self.s = session
        self.dir = Path(session.home) / DIR
        self.running: dict[str, Running] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._starting: asyncio.Task | None = None
        self._turn: dict[str, int] = {}                             # goes up with every change to a file: what was loading before that is dropped

    # ---- approval ----
    def _approved(self) -> dict[str, str]:
        try:
            d = safe_loads((self.dir / APPROVED).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        files = d.get("files") if isinstance(d, dict) else None
        if not isinstance(files, dict) or not ImageStore(self.s.home).check_sig(PURPOSE, files, d.get("mac")):
            if files:
                log.warning("plug-ins: de goedkeuringen hebben geen geldige handtekening en tellen niet")
            return {}
        return files

    def _save(self, files: dict[str, str]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        write_text_durable(self.dir / APPROVED, json.dumps({"files": files, "mac": ImageStore(self.s.home).sign(PURPOSE, files)}, indent=1))

    def _files(self) -> list[tuple[str, bytes | None, str | None]]:
        if not self.dir.is_dir() or self.dir.is_symlink():
            return []
        out = []
        for p in sorted(self.dir.glob("*.py"))[:MAX_FILES]:
            if not _FILE.match(p.name):
                out.append((p.name, None, _t("De naam mag alleen kleine letters, cijfers en _ bevatten.")))
                continue
            data, why = _read_safe(p)
            out.append((p.name, data, why) if data is None or len(data) <= MAX_FILE else (p.name, None, _t("Dit bestand is te groot.")))
        return out

    def to_json(self) -> dict:
        ok, items = self._approved(), []
        for name, data, why in self._files():
            sha = hashlib.sha256(data).hexdigest() if data is not None else None
            run = self.running.get(name[:-3])
            info = look(data) if data is not None else {"doc": "", "imports": [], "problem": why}
            items.append({"file": name, "sha256": sha, "bytes": len(data) if data is not None else None, **info,
                          "approved": sha is not None and ok.get(name) == sha, "changed": name in ok and ok[name] != sha, "on": bool(run and run.on),
                          **({"run": run.to_json()} if run else {})})
        return {"items": items, "folder": str(self.dir)}

    def add(self, name: Any, data: bytes) -> dict:
        """Keep a file that the human chose. It stays off until it is approved."""
        name = str(name or "").lower().replace("-", "_").replace(" ", "_")
        if not _FILE.match(name):
            raise BadRequest(_t("De naam mag alleen kleine letters, cijfers en _ bevatten en eindigt op .py."))
        if not data or len(data) > MAX_FILE:
            raise BadRequest(_t("Dit bestand is leeg of te groot."))
        problem = look(data)["problem"]
        if problem:
            raise BadRequest(problem)
        if len(self._files()) >= MAX_FILES and not (self.dir / name).exists():
            raise BadRequest(_t("Er staan al {n} bestanden. Verwijder er eerst een.", n=MAX_FILES))
        self._halt(name)
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / (name + ".tmp")
        tmp.write_bytes(data)
        tmp.chmod(0o600)
        tmp.replace(self.dir / name)
        return self.to_json()

    async def approve(self, name: Any, sha: Any) -> dict:
        data = next((d for n, d, _ in self._files() if n == name), None)
        if data is None:
            raise NotFound(_t("Dit bestand bestaat niet of mag niet gebruikt worden."))
        if hashlib.sha256(data).hexdigest() != sha:
            raise BadRequest(_t("Het bestand is intussen veranderd. Bekijk het opnieuw en keur het dan goed."))
        await self._load(name, data)
        self._save({**self._approved(), name: sha})                 # only what has proven to start, so that a file that hangs is not tried at every start
        return self.to_json()

    def switch_off(self, name: Any) -> dict:
        self._halt(str(name))
        self._save({k: v for k, v in self._approved().items() if k != name})
        return self.to_json()

    def remove(self, name: Any) -> dict:
        if not isinstance(name, str) or not _FILE.match(name) or not (self.dir / name).is_file():
            raise NotFound(_t("Dit bestand bestaat niet of mag niet gebruikt worden."))
        self.switch_off(name)
        (self.dir / name).unlink(missing_ok=True)
        return self.to_json()

    # ---- running ----
    def _publish(self, key: str, value: Any, unit: str, label: str) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self.s.bus.publish, key, value, unit, "plug", label, time.time())
            except RuntimeError:                                    # the loop closed in between
                pass

    def _snapshot(self) -> Mapping[str, tuple]:
        # a worker thread reads while the event loop publishes: the copy itself is one step
        return MappingProxyType({k: (v.value, v.unit, v.t) for k, v in self.s.bus._values.copy().items()})

    async def _load(self, name: str, data: bytes) -> None:
        self._halt(name)
        turn = self._turn[name]
        stem, sha = name[:-3], hashlib.sha256(data).hexdigest()
        modname = f"autocan_plug_{stem}_{sha[:8]}"
        log.warning("plug-in laden: %s (sha256 %s)", name, sha)
        mod = types.ModuleType(modname)
        mod.__file__ = str(self.dir / name)
        sys.modules[modname] = mod
        try:
            await _in_own_thread(lambda: exec(compile(data, mod.__file__, "exec"), mod.__dict__), f"plug-in {stem} laden")   # noqa: S102 - approved by a human, pinned by its hash, read once
            if self._turn[name] != turn or self._loop is None:
                raise BadRequest(_t("Het bestand is intussen veranderd. Bekijk het opnieuw en keur het dan goed."))
            obj = getattr(mod, "PLUGIN", None)
            if obj is None or not (callable(getattr(obj, "frame", None)) or callable(getattr(obj, "values", None))):
                raise BadRequest(_t("PLUGIN ontbreekt, of heeft geen frame() of values()."))
            run = Running(stem, obj, self._publish, self._snapshot)
        except TooSlow:
            sys.modules.pop(modname, None)
            raise
        except Exception as e:  # noqa: BLE001 - a broken file must not stop AutoCAN
            sys.modules.pop(modname, None)
            log.warning("plug-in %s kon niet starten", name, exc_info=True)
            raise BadRequest(_t("{name} kon niet starten: {why}", name=name, why=str(e) if isinstance(e, BadRequest) else type(e).__name__)) from None
        self.running[stem] = run
        if run.frame is not None:
            self.s.agg.observers.append(run.feed)
        run.start()

    def _halt(self, name: str) -> None:
        self._turn[name] = self._turn.get(name, 0) + 1
        run = self.running.pop(name[:-3], None)
        if run is not None:
            run.stop()
            if run.feed in self.s.agg.observers:
                self.s.agg.observers.remove(run.feed)

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._starting = self._loop.create_task(self._start_all(), name="plug-ins")          # the screen does not wait for it

    async def _start_all(self) -> None:
        for name, data, _why in self._files() if self._approved() else []:
            sha = hashlib.sha256(data).hexdigest() if data is not None else None
            if data is not None and self._approved().get(name) == sha:              # asked again every time: loading one takes a while
                try:
                    await self._load(name, data)
                except TooSlow as e:
                    log.warning("%s", e)
                    self._save({k: v for k, v in self._approved().items() if (k, v) != (name, sha)})
                except BadRequest as e:
                    log.warning("%s", e)

    def stop(self) -> None:
        if self._starting is not None:
            self._starting.cancel()
        for stem in list(self.running):
            self._halt(stem + ".py")
        self._loop = None
