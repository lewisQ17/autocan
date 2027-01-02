"""Voor/na-werkplaatsrapport: foutcodes en accu voor en na, uitgevoerde handelingen, afdrukbaar als losse HTML (A4)."""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import html
import json
import logging
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.service.report")
ID_RE = re.compile(r"^[a-f0-9]{12}$")
MAX_REPORTS = 100
ENDS_NL = {"waarschijnlijk": "Waarschijnlijk:", "mogelijk": "Mogelijk:", "onbekend": "Niet gevonden:", "goed": "In orde:"}
NOT_TESTED_NL = "Niet getest op een echte auto: alle functies zijn alleen op de simulator geprobeerd."


def mask_vin(vin: Any) -> str:
    """Eerste 3 + 8 sterren + laatste 6 (bij een VIN van 17 tekens)."""
    if not isinstance(vin, str) or len(vin.strip()) < 11:
        return "onbekend"
    v = vin.strip().upper()
    return v[:3] + "*" * max(0, len(v) - 9) + v[-6:]


class WorkshopReport:
    def __init__(self, session: Any, home: Path | str | None = None, clock=time.time):
        self.s = session
        if home is None:
            from ..session.paths import home as _home
            home = _home()
        self.dir = Path(home) / "service" / "reports"
        self._clock = clock

    def _path(self, rid: str) -> Path:
        if not isinstance(rid, str) or not ID_RE.match(rid):
            raise NotFound(_t("Dit rapport bestaat niet."))
        return self.dir / f"{rid}.json"

    def _save(self, rep: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        write_text_durable(self._path(rep["id"]), json.dumps(rep, ensure_ascii=False, indent=1, sort_keys=True))

    def _load(self, rid: str) -> dict:
        try:
            return safe_loads(self._path(rid).read_text("utf-8"))
        except (OSError, ValueError) as e:
            raise NotFound(_t("Dit rapport bestaat niet.")) from e

    # ---- snapshots ----------------------------------------------------------------------------------------
    async def _snapshot(self) -> dict:
        v = getattr(self.s, "vehicle", None) or {}
        mods = []
        modules = getattr(getattr(self.s, "v6", None), "modules", None)
        for e in v.get("ecus") or []:
            dtcs = None
            if modules is not None and e.get("tx_id") is not None:
                try:
                    r = await modules.dtcs(e["key"])
                    dtcs = [{"code": d["code"], "title_nl": d.get("title_nl") or ""} for d in (r.get("dtcs") if isinstance(r, dict) else r.dtcs)]
                except Exception as ex:  # noqa: BLE001 - dan de gegevens van de laatste scan
                    log.info("rapport: foutcodes lezen van %s mislukt (%s), laatste scan gebruikt", e.get("key"), ex)
            if dtcs is None:
                src = (e.get("dtcs") or {})
                seen = list(src.get("uds") or []) + list(src.get("stored") or [])
                dtcs = [{"code": d.get("code"), "title_nl": d.get("title_nl") or ""} for d in seen if d.get("code")]
            mods.append({"key": e.get("key"), "name": e.get("name"), "dtcs": dtcs})
        batt = None
        try:
            b = self.s.bus.get("afgeleid.accu") or self.s.bus.get("battery_v")
            batt = float(b.value) if b is not None and b.value is not None else None
        except Exception:  # noqa: BLE001
            batt = None
        return {"t": self._clock(), "battery_v": batt, "modules": mods}

    @staticmethod
    def _car_nl(v: dict) -> str:
        info = v.get("vin_info") or {}
        parts = [info.get("manufacturer"), info.get("model"), str(info.get("year") or "") or None]
        return " ".join(p for p in parts if p) or "onbekende auto"

    # ---- life cycle ---------------------------------------------------------------------------------------
    async def start(self, label: str) -> dict:
        lab = (label or "").strip()[:100]
        if not lab:
            raise BadRequest(_t("Geef het rapport een naam (bijvoorbeeld de klacht)."))
        if len(list(self.dir.glob("*.json")) if self.dir.is_dir() else []) >= MAX_REPORTS:
            raise BadRequest(_t("Er zijn veel rapporten. Verwijder eerst oude bestanden uit de rapportenmap."))
        v = getattr(self.s, "vehicle", None) or {}
        rep = {"id": uuid.uuid4().hex[:12], "label": lab, "started": self._clock(), "finished": None, "vin_masked": mask_vin(v.get("vin")),
               "car_nl": self._car_nl(v), "before": await self._snapshot(), "after": None, "actions": [],
               "diff": {"fixed": [], "new": [], "still": []}}
        self._save(rep)
        return rep

    @staticmethod
    def diff(before: dict, after: dict | None) -> dict:
        b = {d["code"] for m in before["modules"] for d in m["dtcs"]}
        a = {d["code"] for m in (after or {"modules": []})["modules"] for d in m["dtcs"]}
        return {"fixed": sorted(b - a), "new": sorted(a - b), "still": sorted(a & b)}

    def _actions(self, started: float, finished: float) -> list[dict]:
        eng = getattr(getattr(self.s, "v6", None), "engine", None)
        if eng is None:
            return []
        try:
            jobs = eng.history(started, finished)
        except Exception:  # noqa: BLE001
            return []
        out = []
        for j in jobs:
            g = (lambda k: j.get(k)) if isinstance(j, dict) else (lambda k: getattr(j, k, None))
            out.append({"recipe_name_nl": g("recipe_name_nl"), "module_name": g("module_name"), "state": g("state"), "started": g("started"),
                        "ended": g("ended"), "verify": [{"text_nl": x.get("text_nl"), "result": x.get("result")} for x in (g("verify") or [])]})
        return out

    async def finish(self, rid: str) -> dict:
        rep = self._load(rid)
        if rep.get("finished"):
            raise BadRequest(_t("Dit rapport is al afgesloten."))
        rep["after"] = await self._snapshot()
        rep["finished"] = self._clock()
        rep["actions"] = self._actions(rep["started"], rep["finished"])
        rep["diff"] = self.diff(rep["before"], rep["after"])
        rep |= self._looked_at(rep["started"], rep["finished"])
        self._save(rep)
        return rep

    def _looked_at(self, started: float, finished: float) -> dict:
        """Guided fault finding done during the job, and the calibration list and own values of the car (autocan/v9/knowledge)."""
        finder, book = getattr(self.s, "faultfinding", None), getattr(self.s, "carbook", None)
        car = ((getattr(getattr(self.s, "extras", None), "garage", None) and self.s.extras.garage.active()) or {}).get("id")
        return {"findings": finder.results(started, finished) if finder else [],
                "car_values": book.lines(car) if book and car else [], "adas": book.adas_lines(car) if book else []}

    def get(self, rid: str) -> dict:
        return self._load(rid)

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if self.dir.is_dir() else []:
            try:
                r = safe_loads(p.read_text("utf-8"))
                out.append({k: r.get(k) for k in ("id", "label", "started", "finished", "vin_masked", "car_nl")})
            except (OSError, ValueError):
                continue
        return out

    # ---- printable ----------------------------------------------------------------------------------------
    def to_html(self, rid: str) -> str:
        r = self._load(rid)
        e = html.escape

        def when(t):
            return datetime.fromtimestamp(t).strftime("%d-%m-%Y %H:%M") if t else "nog niet afgesloten"

        def mods(snap):
            if not snap:
                return "<p>Nog niet afgesloten.</p>"
            rows = []
            for m in snap["modules"]:
                codes = "".join(f"<li><span class=m>{e(str(d['code']))}</span> {e(d.get('title_nl') or '')}</li>" for d in m["dtcs"]) or "<li>Geen foutcodes</li>"
                rows.append(f"<h4>{e(str(m['name'] or m['key']))}</h4><ul>{codes}</ul>")
            batt = f"{snap['battery_v']:.1f} V" if snap.get("battery_v") is not None else "onbekend"
            return f"<p>Accu: {e(batt)} - {e(when(snap['t']))}</p>" + "".join(rows)

        def checks(a):
            return "; ".join(f"{x.get('text_nl')}: {x.get('result')}" for x in a.get("verify", []))

        acts = "".join(
            f"<tr><td>{e(str(a.get('recipe_name_nl') or ''))}</td><td>{e(str(a.get('module_name') or ''))}</td><td>{e(str(a.get('state') or ''))}</td>"
            f"<td>{e(checks(a))}</td></tr>" for a in r.get("actions", [])) or "<tr><td colspan=4>Geen handelingen uitgevoerd.</td></tr>"
        found = "".join(
            f"<h4>{e(str(f.get('title_nl') or ''))}</h4><ul>" + "".join(
                f"<li>{e(str(x.get('text_nl') or ''))} <b>{e(str(x.get('answer_nl') or ''))}</b>"
                + "".join(f"<br>{e(str(v.get('label_nl') or ''))}: {e(str(v.get('text') or ''))}" for v in x.get("values") or []) + "</li>" for x in f.get("trail") or [])
            + f"</ul><p><b>{e(ENDS_NL.get(f.get('end'), ''))}</b> {e(str(f.get('text_nl') or ''))}</p>" for f in r.get("findings") or [])
        found = f"<h2>Stap voor stap uitgezocht</h2>{found}" if found else ""
        if r.get("adas"):
            found += "<h2>Rijhulp nagekeken</h2><ul>" + "".join(
                f"<li><b>{e(a['title_nl'])}</b><br>Gedaan: {e(', '.join(a['done']) or 'geen')}<br>Nog open: {e(', '.join(a['open']) or 'geen')}</li>" for a in r["adas"]) + "</ul>"
        if r.get("car_values"):
            found += "<h2>Gegevens van deze auto</h2><ul>" + "".join(f"<li>{e(v['label_nl'])}: {e(v['value'])}</li>" for v in r["car_values"]) + "</ul>"
        d = r["diff"]
        li = lambda xs: ", ".join(e(x) for x in xs) or "geen"  # noqa: E731
        return f"""<!DOCTYPE html><html lang="nl"><head><meta charset="utf-8"><title>Werkplaatsrapport {e(r['label'])}</title>
<style>
:root{{--ink:#1a1d21;--dim:#555b63;--line:#c9ced4;--bg:#fff}}
*{{box-sizing:border-box}} body{{font:13px/1.5 system-ui,sans-serif;color:var(--ink);background:var(--bg);margin:0;padding:16mm}}
h1{{font-size:20px;margin:0 0 4px}} h2{{font-size:15px;margin:18px 0 6px;border-bottom:1px solid var(--line);padding-bottom:3px}} h4{{margin:8px 0 2px;font-size:13px}}
ul{{margin:0 0 4px;padding-left:18px}} table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}}
.m{{font-family:ui-monospace,monospace}} .dim{{color:var(--dim)}} .cols{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}
.warn{{border-left:3px solid var(--dim);padding:4px 8px;margin-top:14px}}
@page{{size:A4;margin:12mm}} @media print{{body{{padding:0}} h2{{break-after:avoid}} .cols>div{{break-inside:avoid}}}}
</style></head><body>
<h1>Werkplaatsrapport: {e(r['label'])}</h1>
<p class="dim">{e(r['car_nl'])} - chassisnummer <span class="m">{e(r['vin_masked'])}</span><br>Gestart {e(when(r['started']))} - afgesloten {e(when(r['finished']))}</p>
<h2>Foutcodes voor en na</h2>
<p>Opgelost: {li(d['fixed'])}. Nieuw: {li(d['new'])}. Nog aanwezig: {li(d['still'])}.</p>
<div class="cols"><div><h3>Voor</h3>{mods(r['before'])}</div><div><h3>Na</h3>{mods(r['after'])}</div></div>
<h2>Uitgevoerde handelingen</h2>
<table><thead><tr><th>Handeling</th><th>Module</th><th>Uitkomst</th><th>Controles</th></tr></thead><tbody>{acts}</tbody></table>
{found}
<p class="warn">{e(NOT_TESTED_NL)}</p>
</body></html>"""
