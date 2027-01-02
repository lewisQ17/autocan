"""VehicleManager: ties the profile resolver, probe, poller, custom PIDs and packs together behind injected collaborators.

Collaborators (all injected so the manager is testable without a Session):
  home            Path        data directory (<home>/vehicles, <home>/packs)
  bus             SignalBus   where manufacturer values are published as `mfr.<id>`
  get_adapter     () -> Adapter | None
  get_vehicle     () -> dict | None        last scan (`Session.vehicle`)
  sgw_status      () -> dict | None        `SgwDetector.status()`
  jobs            JobRunner   for the probe job (kind "probe")
  seen_ids        () -> list[int] | None   CAN ids seen on the monitor (for the DBC fingerprint), optional
  on_state        () -> None  called when the poller starts/stops
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable

from ..safejson import loads as safe_loads
from ..core.adapter import Adapter
from ..session.durable import quarantine, write_text_durable
from ..session.errors import BadRequest
from ..session.jobs import Job, JobRunner
from ..session.signals import SignalBus
from .commands import Command, Signal
from .condition import hold_reason
from .custom_pids import CustomPidStore
from .importers import ImportResult, parse_import
from .labels import ECU_TYPE_NL
from .obdb import ObdbBundle
from .packs import PackStore
from .poller import MfrPoller
from .probe import Prober, _counts
from .profile import Facts, Profile, ProfileResolver, facts_from_vehicle

log = logging.getLogger("autocan.vehicles.manager")

VALUE_MAX_AGE = 15.0
_VIN_FILE = re.compile(r"[^A-Z0-9]")


MODEL_ENOUGH = 30                       # so many questions known for the model itself: the long list of the make is then asked only on request


class VehicleManager:
    def __init__(self, home: Path, bus: SignalBus, get_adapter: Callable[[], Adapter | None],
                 get_vehicle: Callable[[], dict | None], sgw_status: Callable[[], dict] | None, jobs: JobRunner,
                 seen_ids: Callable[[], list[int] | None] | None = None, on_state: Callable[[], None] | None = None,
                 bundle: ObdbBundle | None = None):
        self.dir = Path(home) / "vehicles"
        self.bus = bus
        self._get_vehicle = get_vehicle
        self._get_adapter = get_adapter
        self._sgw = sgw_status
        self.jobs = jobs
        self.bundle = bundle or ObdbBundle()
        self.customs = CustomPidStore(self.dir / "custom_pids.json")
        self.packs = PackStore(Path(home) / "packs")
        self._seen = seen_ids
        self.resolver = ProfileResolver(self.bundle, self.packs, self.customs.commands,
                                        (lambda: self._seen() or []) if seen_ids else None)
        self.prober = Prober(get_adapter, sgw_status, hold=lambda cmd: hold_reason(cmd, self.bus))
        self.poller = MfrPoller(get_adapter, bus, on_state, sgw_status)
        self._choice = self._load_choice()
        self._rev = 0
        self._cache: tuple[tuple, Profile] | None = None
        self._probe: dict | None = None
        self._probe_vin: str | None = "?"

    @classmethod
    def from_session(cls, session: Any) -> "VehicleManager":
        """Wire to the real Session (`session.home`, `.bus`, `.conn`, `.vehicle`, `.sgw`, `.jobs`, `.agg`, `.mark_state`)."""
        def seen() -> list[int] | None:
            try:
                rows = session.agg.table()           # MonitorAggregator rows: {bus, id, x, ...}
            except Exception:  # noqa: BLE001 - the fingerprint is optional
                return None
            return [r["id"] for r in rows] if rows else None
        return cls(session.home, session.bus, lambda: session.conn.connected_adapter(), lambda: session.vehicle,
                   lambda: session.sgw.status(), session.jobs, seen, getattr(session, "mark_state", None))

    # ---- user's choice (model / year / engine) -----------------------------------------------
    def _load_choice(self) -> dict:
        p = self.dir / "choice.json"
        try:
            d = safe_loads(p.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            quarantine(p)
            return {}

    def set_choice(self, body: dict) -> dict:
        """The user tells AutoCAN what the car is. Only make/model/year/engine; empty value clears one."""
        if not isinstance(body, dict):
            raise BadRequest("Verwacht een JSON-object met make, model, year en/of engine.")
        new = dict(self._choice)
        for k in ("make", "model", "engine"):
            if k in body:
                v = body[k]
                if v in (None, ""):
                    new.pop(k, None)
                elif isinstance(v, str) and len(v.strip()) <= 80:
                    new[k] = v.strip()
                else:
                    raise BadRequest(f"'{k}' moet tekst zijn van hoogstens 80 tekens.")
        if "year" in body:
            y = body["year"]
            if y in (None, ""):
                new.pop("year", None)
            elif isinstance(y, int) and not isinstance(y, bool) and 1950 <= y <= 2100:
                new["year"] = y
            else:
                raise BadRequest("Het modeljaar moet een jaartal tussen 1950 en 2100 zijn.")
        self._choice = new
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text_durable(self.dir / "choice.json", json.dumps(new, ensure_ascii=False))
        except OSError:
            log.exception("keuze bewaren mislukt")
        self.invalidate()
        return self.profile_json()

    def invalidate(self) -> None:
        self._rev += 1
        self._cache = None

    # ---- profile -----------------------------------------------------------------------------
    def facts(self) -> Facts:
        return facts_from_vehicle(self._get_vehicle(), self._choice)

    def profile(self) -> Profile:
        f = self.facts()
        key = (f.vin, f.make, f.model, f.year, f.engine, f.fuel, tuple(f.ecu_names), self._rev,
               len(self.customs.list()), len(self.packs.all()))
        if self._cache is None or self._cache[0] != key:
            self._cache = (key, self.resolver.resolve(f))
        return self._cache[1]

    def profile_json(self) -> dict:
        p = self.profile()
        j = p.to_json()
        pr = self.probe_result()
        j["probe"] = ({"t": pr["t"], "complete": pr["complete"], "counts": pr["counts"], "stopped": pr.get("stopped")} if pr else None)
        j["poll"] = self.poller.status()
        return j

    # ---- probe -------------------------------------------------------------------------------
    def _probe_path(self, vin: str | None) -> Path:
        return self.dir / f"probe-{_VIN_FILE.sub('', (vin or 'onbekend').upper()) or 'onbekend'}.json"

    def probe_result(self) -> dict | None:
        vin = self.facts().vin
        if self._probe is not None and self._probe_vin == vin:
            return self._probe
        self._probe_vin = vin
        try:
            self._probe = safe_loads(self._probe_path(vin).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._probe = None
        return self._probe

    def start_probe(self, body: dict | None = None) -> Job:
        """Job kind 'probe'. Candidates: `keys` when given, else what is known for this very model. The list of the make is over a thousand
        questions long (minutes on a real car): it is asked along when little is known for the model, else only with part="merk"."""
        body = body or {}
        part = body.get("part")
        if part not in (None, "merk"):
            raise BadRequest("'part' mag enkel 'merk' zijn.")
        prof = self.profile()
        cmds = [c for c in prof.commands]
        keys = body.get("keys")
        if keys is not None:
            if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
                raise BadRequest("'keys' moet een lijst met waarde-sleutels zijn.")
            wanted = set(keys)
            cmds = [c for c in cmds if any(s.key in wanted for s in c.signals)]
        general = [c for c in cmds if c.layer == "obdb_make"] if keys is None else []
        left, earlier = 0, {}
        if part == "merk":
            cmds, earlier = general, dict((self.probe_result() or {}).get("commands") or {})
        elif len(cmds) - len(general) >= MODEL_ENOUGH:
            cmds, left = [c for c in cmds if c.layer != "obdb_make"], len(general)
        if not cmds:
            raise BadRequest("Er zijn geen waarden om te proberen. Kies eerst merk en model, of voeg eigen PID's toe.")
        vin = prof.facts.vin

        async def run(job: Job) -> None:
            await self.prober.run(job, cmds, on_partial=lambda r: self._save_probe(r, vin, left, earlier))

        return self.jobs.start("probe", run)

    def _save_probe(self, result: dict, vin: str | None, left: int, earlier: dict) -> None:
        result["vin"], result["make_left"] = vin, left
        if earlier:
            result["commands"] = {**earlier, **result["commands"]}
            result["counts"] = _counts(result["commands"])
        self._probe, self._probe_vin = result, vin
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text_durable(self._probe_path(vin), json.dumps(result, ensure_ascii=False))
        except OSError:
            log.exception("proefresultaat bewaren mislukt")

    async def probe_own(self, job: Any) -> list[dict]:
        """Ask, inside a job that is already running, every value of AutoCAN's own list for this engine (or of the model when there is none).
        Kept with the other probe results. Returns [{id, name, unit, header, command, state, value, text, confidence}]."""
        prof = self.profile()
        cmds = [c for c in prof.commands if c.layer == "ingebouwd"] or [c for c in prof.commands if c.layer != "obdb_make"]
        if not cmds:
            return []
        before = self.probe_result() or {}
        res = await self.prober.run(job, cmds)
        asked = dict(res["commands"])
        self._save_probe(res, prof.facts.vin, int(before.get("make_left") or 0), dict(before.get("commands") or {}))
        out = []
        for c in cmds:
            e = asked.get(c.key) or {"state": "niet geprobeerd"}
            for s in c.signals:
                v = (e.get("signals") or {}).get(s.id) or {}
                out.append({"id": s.id, "name": s.label_nl or s.name, "unit": v.get("unit") or "", "header": c.hdr, "command": c.pid.hex().upper(), "state": e["state"],
                            "value": v.get("value"), "text": v.get("text"), "ok": v.get("state") == "ok", "confidence": s.confidence})
        return out

    # ---- values ------------------------------------------------------------------------------
    def _sig_state(self, cmd: Command, sig: Signal, probe: dict | None) -> tuple[bool | None, str, dict]:
        """(available, state text, probe entry) for one signal."""
        e = (probe or {}).get("commands", {}).get(cmd.key)
        if cmd.unsupported:
            return False, "niet verstuurbaar", e or {}
        if e is None:
            return None, "niet geprobeerd", {}
        st = e.get("state")
        if st == "antwoordt":
            ss = (e.get("signals") or {}).get(sig.id) or {}
            if ss.get("state") == "ok":
                return True, "antwoordt", e
            return True, f"antwoordt, maar de waarde klopt niet met het formaat ({ss.get('state', 'onbekend')})", e
        return False, st, e

    def values(self, *, available_only: bool = False, group: str | None = None, q: str | None = None, limit: int = 500) -> dict:
        prof = self.profile()
        probe = self.probe_result()
        now = time.time()
        items = []
        for c, s in prof.signals():
            if s.hidden:
                continue
            avail, state, entry = self._sig_state(c, s, probe)
            if available_only and avail is not True:
                continue
            if group and s.group_nl.lower() != group.lower():
                continue
            label = s.label_nl or s.name
            if q and q.lower() not in f"{label} {s.name} {s.id}".lower():
                continue
            sig = self.bus.get(s.key)
            fresh = sig is not None and now - sig.t <= max(VALUE_MAX_AGE, self.bus.ttl(s.key))
            conf = s.confidence
            ss = (entry.get("signals") or {}).get(s.id) if entry else None
            if avail and ss and ss.get("state") == "ok" and not s.formula_doubt and conf in ("likely", "uncertain", "unverified"):
                conf = "answered"
            items.append({"key": s.key, "label_nl": label, "label_en": s.name, "label_translated": s.label_nl is not None,
                          "ecu": ECU_TYPE_NL.get(c.ecu_type or "", "") or f"module {c.hdr or '?'}", "ecu_address": c.ecu_label(),
                          "unit": (sig.unit if fresh else None) or (ss or {}).get("unit") or "", "value": sig.value if fresh else None,
                          "group": s.group_nl or "Overig", "source": s.source, "confidence": conf, "reason": s.reason,
                          "available": avail, "state": state, "command": c.key, "interval_s": c.interval(),
                          "general": c.layer == "obdb_make",
                          "standard": c.service == 0x01,            # the same value the normal OBD list already shows (mode 01)
                          "age_s": round(now - sig.t, 1) if sig is not None else None})
        rank = {True: 0, None: 1, False: 2}
        # what is known for this model or comes from the user stands before the long general list of the make, which the limit may cut off
        items.sort(key=lambda i: (rank[i["available"]], i.pop("general"), i["group"], i["label_nl"].lower()))
        total = len(items)
        extra = [i for i in items if not i["standard"]]
        return {"items": items[:max(1, limit)], "total": total, "truncated": total > limit,
                # the count the screens quote: values that are NOT already part of the normal OBD list (mode 01), and how many of those answered
                "extra_total": len(extra), "extra_answered": sum(1 for i in extra if i["available"] is True),
                "probed": probe is not None, "polling": self.poller.running}

    # ---- poller ------------------------------------------------------------------------------
    def select_commands(self, body: dict) -> list[Command]:
        prof = self.profile()
        probe = self.probe_result()
        keys = body.get("keys")
        if body.get("all_available") is True:
            return [c for c in prof.commands if (probe or {}).get("commands", {}).get(c.key, {}).get("state") == "antwoordt"]
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            raise BadRequest("Geef 'keys' (een lijst waarde-sleutels, bijvoorbeeld mfr.alfaromeo_atf_t) of 'all_available': true.")
        wanted = set(keys)
        cmds = [c for c in prof.commands if any(s.key in wanted for s in c.signals)]
        known = {s.key for c in cmds for s in c.signals}
        missing = sorted(wanted - known)
        if missing:
            raise BadRequest(f"Onbekende waarde(n) voor deze auto: {', '.join(missing[:5])}.")
        return cmds

    async def poll_start(self, body: dict) -> dict:
        return await self.poller.start(self.select_commands(body or {}))

    async def poll_stop(self) -> dict:
        await self.poller.stop()
        return self.poller.status()

    # ---- custom PIDs / packs -------------------------------------------------------------------
    def custom_list(self) -> dict:
        return {"pids": self.customs.list(), "max": 3000}

    def custom_add(self, body: dict) -> dict:
        if isinstance(body, dict) and isinstance(body.get("pids"), list):
            added, skipped = self.customs.add_many(body["pids"])
            self.invalidate()
            return {"added": added, "skipped": skipped}
        e = self.customs.add(body)
        self.invalidate()
        return {"added": [e], "skipped": []}

    def custom_update(self, pid_id: str, body: dict) -> dict:
        e = self.customs.update(pid_id, body)
        self.invalidate()
        return e

    def custom_delete(self, pid_id: str) -> dict:
        self.customs.delete(pid_id)
        self.invalidate()
        return {"ok": True}

    def import_file(self, filename: str, data: bytes) -> dict:
        res: ImportResult = parse_import(filename, data)
        if res.pack is not None:
            pack = self.packs.add(res.pack)
            self.invalidate()
            return {"format": res.format, "pack": pack["id"], "added": 0, "skipped": [], "notes": res.notes}
        added, skipped = self.customs.add_many(res.entries)
        self.invalidate()
        return {"format": res.format, "added": len(added), "skipped": res.skipped + skipped, "notes": res.notes}

    def custom_export(self, fmt: str) -> dict:
        """The user's own values as a file: `autocan` (JSON, can be imported again) or `torque` (CSV, only what Torque can express)."""
        from .custom_export import to_autocan_json, to_torque_csv
        entries = self.customs.list()
        if not entries:
            raise BadRequest("Er zijn nog geen eigen waarden om te exporteren.")
        stamp = time.strftime("%Y%m%d")
        if fmt == "autocan":
            return {"name": f"autocan-eigen-waarden-{stamp}.json", "type": "application/json", "text": to_autocan_json(entries),
                    "exported": len(entries), "skipped": []}
        if fmt == "torque":
            text, skipped = to_torque_csv(entries)
            if len(skipped) == len(entries):
                raise BadRequest("Geen enkele eigen waarde kan als Torque-CSV: " + skipped[0]["reason"])
            return {"name": f"autocan-eigen-waarden-{stamp}-torque.csv", "type": "text/csv", "text": text,
                    "exported": len(entries) - len(skipped), "skipped": skipped}
        raise BadRequest("Kies als formaat 'torque' (CSV) of 'autocan' (JSON).")

    def packs_json(self) -> dict:
        f = self.facts()
        prof = self.profile()
        return {"packs": [self.packs.summary(p, f.make, prof.model_name or f.model, f.year, f.engine, self.bundle.find_make)
                          for p in self.packs.all()]}

    def pack_add(self, pack: Any) -> dict:
        p = self.packs.add(pack)
        self.invalidate()
        return self.packs.summary(p)

    def pack_delete(self, pack_id: str) -> dict:
        self.packs.delete(pack_id)
        self.invalidate()
        return {"ok": True}

    # ---- attribution -------------------------------------------------------------------------
    def attribution(self, full: bool = False) -> dict:
        from .attribution import build
        return build(self.bundle, self.profile().attribution, full)

    async def shutdown(self) -> None:
        await self.poller.stop(notify=False)
