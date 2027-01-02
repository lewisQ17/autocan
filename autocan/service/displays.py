"""Eigen live-displays: kanalen uit meerdere modules (DID + schaal) of bestaande signalen, grafiek, opnemen en afspelen.

Alleen lezen (0x22 via session.v6.modules.read_dids). Totaal maximaal 20 verzoeken per seconde, 16 kanalen per display.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import asyncio
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any

from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.service.displays")

MAX_DISPLAYS = 30
MAX_CHANNELS = 16
MAX_REQ_PER_S = 20
MAX_SAMPLES = 20_000
MAX_RECORDINGS = 30
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
DID_RE = re.compile(r"^0x[0-9A-Fa-f]{4}$")
LAYOUTS = ("tabel", "grafiek", "beide")
SOURCES = ("did", "pid", "signal")


def decode_channel(ch: dict, data: bytes | None) -> Any:
    """Lineair op een byte-stuk, of ruwe hex zonder schaal. None bij geen of te korte data."""
    if data is None:
        return None
    sc = ch.get("scale")
    if not sc:
        return data.hex().upper()
    start, ln = int(sc["start"]), int(sc["len"])
    if ln < 1 or start < 0 or start + ln > len(data):
        return None
    raw = int.from_bytes(data[start:start + ln], "big", signed=bool(sc.get("signed")))
    return round(raw * float(sc.get("factor", 1)) + float(sc.get("offset", 0)), 6)


def _num(v: Any, label: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(v) > 1e12:
        raise BadRequest(_t("{label} moet een getal zijn.", label=label))
    return float(v)


def validate_display(d: Any, did: str | None = None) -> dict:
    if not isinstance(d, dict):
        raise BadRequest(_t("Ongeldig display."))
    rid = did or d.get("id")
    if not isinstance(rid, str) or not ID_RE.match(rid):
        raise BadRequest(_t("Het display heeft een geldig nummer nodig."))
    name = str(d.get("name") or "").strip()[:60]
    if not name:
        raise BadRequest(_t("Geef het display een naam."))
    rate = d.get("rate_hz", 2)
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 1 <= rate <= 10:
        raise BadRequest(_t("De snelheid ligt tussen 1 en 10 keer per seconde."))
    layout = d.get("layout", "beide")
    if layout not in LAYOUTS:
        raise BadRequest(_t("Kies tabel, grafiek of beide."))
    chans = d.get("channels")
    if not isinstance(chans, list) or not 1 <= len(chans) <= MAX_CHANNELS:
        raise BadRequest(_t("Een display heeft 1 tot {MAX_CHANNELS} kanalen.", MAX_CHANNELS=MAX_CHANNELS))
    out, ids = [], set()
    for i, c in enumerate(chans, 1):
        if not isinstance(c, dict):
            raise BadRequest(_t("Kanaal {i} is ongeldig.", i=i))
        cid = c.get("id")
        if not isinstance(cid, str) or not ID_RE.match(cid) or cid in ids:
            raise BadRequest(_t("Kanaal {i} heeft een uniek nummer nodig.", i=i))
        ids.add(cid)
        src = c.get("source")
        if src not in SOURCES:
            raise BadRequest(_t("Kanaal {i}: kies DID, PID of signaal.", i=i))
        ch = {"id": cid, "source": src, "module_key": None, "did": None, "signal_key": None,
              "label_nl": str(c.get("label_nl") or "").strip()[:60] or f"Kanaal {i}", "unit": (str(c["unit"])[:12] if c.get("unit") else None),
              "scale": None}
        if src == "did":
            if not isinstance(c.get("module_key"), str) or not c["module_key"] or len(c["module_key"]) > 60:
                raise BadRequest(_t("Kanaal {i}: kies een module.", i=i))
            if not isinstance(c.get("did"), str) or not DID_RE.match(c["did"]):
                raise BadRequest(_t("Kanaal {i}: de DID moet er zo uitzien: 0x1234.", i=i))
            ch["module_key"], ch["did"] = c["module_key"], "0x" + c["did"][2:].upper()
        else:
            if not isinstance(c.get("signal_key"), str) or not c["signal_key"] or len(c["signal_key"]) > 80:
                raise BadRequest(_t("Kanaal {i}: kies een signaal.", i=i))
            ch["signal_key"] = c["signal_key"]
        sc = c.get("scale")
        if sc is not None:
            if not isinstance(sc, dict):
                raise BadRequest(_t("Kanaal {i}: de schaal is ongeldig.", i=i))
            start, ln = sc.get("start"), sc.get("len")
            if any(isinstance(x, bool) or not isinstance(x, int) for x in (start, ln)) or not 0 <= start <= 255 or not 1 <= ln <= 4:
                raise BadRequest(_t("Kanaal {i}: begin 0-255 en lengte 1-4 bytes.", i=i))
            ch["scale"] = {"start": start, "len": ln, "signed": bool(sc.get("signed")), "factor": _num(sc.get("factor", 1), "De factor"),
                           "offset": _num(sc.get("offset", 0), "De afwijking")}
        out.append(ch)
    return {"id": rid, "name": name, "rate_hz": rate, "layout": layout, "channels": out}


def request_rate(d: dict) -> float:
    mods = {c["module_key"] for c in d["channels"] if c["source"] == "did"}
    return len(mods) * d["rate_hz"]


class DisplayStore:
    def __init__(self, home: Path | str):
        self.dir = Path(home) / "service" / "displays"
        self.file = self.dir / "displays.json"

    def _all(self) -> dict[str, dict]:
        try:
            d = safe_loads(self.file.read_text("utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def list(self) -> list[dict]:
        return sorted(self._all().values(), key=lambda d: d["name"].lower())

    def get(self, did: str) -> dict:
        d = self._all().get(did)
        if d is None:
            raise NotFound(_t("Dit display bestaat niet."))
        return d

    def put(self, did: str, body: Any) -> dict:
        d = validate_display(body, did)
        if request_rate(d) > MAX_REQ_PER_S:
            raise BadRequest(_t("Dit display vraagt te veel: {v} verzoeken per seconde, het maximum is {MAX_REQ_PER_S}. Verlaag de snelheid of gebruik minder modules.", v=format(request_rate(d), "g"), MAX_REQ_PER_S=MAX_REQ_PER_S))
        allv = self._all()
        if did not in allv and len(allv) >= MAX_DISPLAYS:
            raise BadRequest(_t("Er zijn al {MAX_DISPLAYS} displays. Verwijder er eerst een.", MAX_DISPLAYS=MAX_DISPLAYS))
        allv[did] = d
        self.dir.mkdir(parents=True, exist_ok=True)
        write_text_durable(self.file, json.dumps(allv, ensure_ascii=False, indent=1, sort_keys=True))
        return d

    def delete(self, did: str) -> None:
        allv = self._all()
        if did not in allv:
            raise NotFound(_t("Dit display bestaat niet."))
        del allv[did]
        write_text_durable(self.file, json.dumps(allv, ensure_ascii=False, indent=1, sort_keys=True))

    # ---- recordings ---------------------------------------------------------------------------------------
    @property
    def rec_dir(self) -> Path:
        return self.dir / "recordings"

    def _rec_path(self, rid: str) -> Path:
        if not isinstance(rid, str) or not ID_RE.match(rid):
            raise NotFound(_t("Deze opname bestaat niet."))
        return self.rec_dir / f"{rid}.jsonl"

    def recordings(self) -> list[dict]:
        out = []
        for p in sorted(self.rec_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True) if self.rec_dir.is_dir() else []:
            try:
                head = json.loads(p.open("r", encoding="utf-8").readline())
                out.append({"id": p.stem, "display_id": head["display"]["id"], "name": head["display"]["name"], "started": head["t"]})
            except (OSError, ValueError, KeyError):
                continue
        return out

    def recording(self, rid: str) -> dict:
        try:
            lines = self._rec_path(rid).read_text("utf-8").splitlines()
            head = json.loads(lines[0])
            return {"display": head["display"], "samples": [json.loads(x) for x in lines[1:] if x.strip()]}
        except (OSError, ValueError, IndexError, KeyError) as e:
            raise NotFound(_t("Deze opname bestaat niet.")) from e


class DisplayRunner:
    def __init__(self, session: Any, store: DisplayStore, clock=time.time):
        self.s = session
        self.store = store
        self._clock = clock
        self._tasks: dict[str, asyncio.Task] = {}
        self._rec: dict[str, dict] = {}

    def running(self) -> list[str]:
        return [k for k, t in self._tasks.items() if not t.done()]

    def _total_rate(self, extra: dict | None = None) -> float:
        tot = 0.0
        for did in self.running():
            try:
                tot += request_rate(self.store.get(did))
            except NotFound:
                pass
        return tot + (request_rate(extra) if extra else 0)

    async def start(self, did: str) -> dict:
        d = self.store.get(did)
        if did in self.running():
            return {"running": True, "id": did}
        if self._total_rate(d) > MAX_REQ_PER_S:
            raise BadRequest(_t("Alle displays samen vragen meer dan {MAX_REQ_PER_S} verzoeken per seconde. Stop eerst een ander display.", MAX_REQ_PER_S=MAX_REQ_PER_S))
        self._tasks[did] = asyncio.create_task(self._loop(d), name=f"v6-display-{did}")
        return {"running": True, "id": did}

    async def stop(self, did: str) -> dict:
        t = self._tasks.pop(did, None)
        if t is not None and not t.done():
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self.record_stop(did)
        return {"running": False, "id": did}

    async def stop_all(self) -> None:
        for did in list(self._tasks):
            await self.stop(did)

    async def sample(self, d: dict) -> dict:
        values: dict[str, Any] = {}
        errors: dict[str, str] = {}
        by_mod: dict[str, list[dict]] = {}
        for c in d["channels"]:
            if c["source"] == "did":
                by_mod.setdefault(c["module_key"], []).append(c)
            else:
                try:
                    sig = self.s.bus.get(c["signal_key"])
                    values[c["id"]] = sig.value if sig is not None else None
                    if sig is None:
                        errors[c["id"]] = "Dit signaal is er nu niet."
                except Exception:  # noqa: BLE001
                    values[c["id"]] = None
                    errors[c["id"]] = "Dit signaal is niet te lezen."
        modules = self.s.v6.modules
        for key, chans in by_mod.items():
            dids = sorted({int(c["did"], 16) for c in chans})
            try:
                got = await modules.read_dids(key, dids, source="display")
            except Exception as e:  # noqa: BLE001
                for c in chans:
                    values[c["id"]] = None
                    errors[c["id"]] = str(e) or "Lezen mislukt."
                continue
            for c in chans:
                r = got.get(int(c["did"], 16))
                if isinstance(r, (bytes, bytearray)):
                    values[c["id"]] = decode_channel(c, bytes(r))
                    if values[c["id"]] is None:
                        errors[c["id"]] = "De schaal past niet op deze data."
                else:
                    values[c["id"]] = None
                    errors[c["id"]] = (str(r) if r is not None else "Geen antwoord.") or "Geen antwoord."
        return {"display_id": d["id"], "t": round(self._clock(), 3), "values": values, "errors": errors}

    async def _loop(self, d: dict) -> None:
        period = 1.0 / d["rate_hz"]
        try:
            while True:
                t0 = time.monotonic()
                payload = await self.sample(d)
                self.s.emit("v6_live", payload)
                rec = self._rec.get(d["id"])
                if rec is not None and rec["n"] < MAX_SAMPLES:
                    rec["fh"].write(json.dumps({"t": payload["t"], "values": payload["values"]}) + "\n")
                    rec["fh"].flush()
                    rec["n"] += 1
                await asyncio.sleep(max(0.0, period - (time.monotonic() - t0)))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("display %s gestopt door een fout", d["id"])

    # ---- recording ----------------------------------------------------------------------------------------
    def record_start(self, did: str) -> dict:
        d = self.store.get(did)
        if did in self._rec:
            return {"recording": True, "recording_id": self._rec[did]["id"]}
        if len(list(self.store.rec_dir.glob("*.jsonl")) if self.store.rec_dir.is_dir() else []) >= MAX_RECORDINGS:
            raise BadRequest(_t("Er zijn al {MAX_RECORDINGS} opnames. Verwijder eerst een oude opname.", MAX_RECORDINGS=MAX_RECORDINGS))
        self.store.rec_dir.mkdir(parents=True, exist_ok=True)
        rid = uuid.uuid4().hex[:12]
        fh = open(self.store._rec_path(rid), "w", encoding="utf-8")
        fh.write(json.dumps({"t": self._clock(), "display": d}) + "\n")
        fh.flush()
        self._rec[did] = {"id": rid, "fh": fh, "n": 0}
        return {"recording": True, "recording_id": rid}

    def record_stop(self, did: str) -> dict:
        rec = self._rec.pop(did, None)
        if rec is None:
            return {"recording": False, "recording_id": None}
        try:
            rec["fh"].close()
        except OSError:
            pass
        return {"recording": False, "recording_id": rec["id"], "samples": rec["n"]}
