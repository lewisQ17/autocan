"""Insights: battery test, inspection (keuring) check, scan history per VIN and the printable garage report.

Read-only: it only looks at the SignalBus and at the `Vehicle` dict of a finished scan. Nothing is transmitted.

Battery thresholds (rules of thumb, checked 2026-11):
* ~9.6 V minimum during cranking is the usual load-test pass line at 21 degC (e.g. Red Seal battery/starting/charging
  guide: https://open-exam-prep.com/study-guides/ca-red-seal-automotive-service-tech/electrical-electronics-a/battery-starting-charging).
  Cold weather and AGM/start-stop batteries read lower; we only say "let op" in the grey zone.
* Rested 12 V lead-acid: ~12.6-12.9 V full, ~12.2-12.4 V about half; readings right after driving are inflated by surface
  charge (https://www.bluettipower.com/blogs/knowledge/normal-car-battery-voltage, https://www.repairsmith.com).
* Charging voltage depends on ECU strategy (smart alternator), so low values are "let op", not "defect"
  (https://www.elektroda.com/qa,car-battery-multimeter-test.html).
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
import statistics
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..safejson import loads as safe_loads
from ..kb import dtc as kb_dtc
from ..kb import vin as kb_vin
from .durable import write_text_durable
from .signals import Signal, SignalBus

log = logging.getLogger("autocan.session.insights")

VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
MAX_SCANS = 200
VOLT_KEYS = ("ecu_voltage", "systeem.accu")
RANK = {"goed": 0, "waarschijnlijk goed": 0, "let op": 1, "slecht": 2}


def _nl(v: Any, d: int = 1, unit: str = "") -> str:
    if v is None or isinstance(v, bool):
        return "–"
    try:
        s = f"{float(v):.{d}f}".replace(".", ",")
    except (TypeError, ValueError):
        return "–"
    return f"{s} {unit}".rstrip() if unit else s


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def _atomic_write(path: Path, data: Any) -> None:
    write_text_durable(path, json.dumps(data, ensure_ascii=False, indent=1))


# ===================================================================================================================
# Battery analysis (pure)
# ===================================================================================================================
def analyze_battery(samples: list[tuple[float, float, float | None]], now: float | None = None) -> dict:
    """samples = [(t, volts, rpm or None)] in time order. Returns the verdict with Dutch lines.

    Phases: rest (engine off) -> crank dip (voltage falls below rest while rpm < 500 / not yet running) -> running.
    Running starts at the first sample with rpm >= 500, or (rpm unknown) with volts >= 13.2 after a lower value.
    A part that cannot be measured stays unknown: no number is invented.
    """
    s = [x for x in samples if x[1] is not None and 3.0 < x[1] < 40.0]
    res: dict[str, Any] = {"samples": len(s), "rust": None, "start": None, "laden": None, "beperkingen": [],
                           "t": now if now is not None else time.time()}
    res["datum"] = _iso(res["t"])
    lines: list[str] = []
    if not s:
        res.update(verdict="onbekend", lines=["Er kwamen geen spanningsmetingen binnen. Controleer of de verbinding "
                                              "actief is en of de auto de boordspanning (PID 42) of de adapter de "
                                              "accu meldt."])
        return res
    run_i = None
    for i, (t, v, rpm) in enumerate(s):
        if rpm is not None and rpm >= 500:
            run_i = i
            break
        if rpm is None and i > 0 and v >= 13.2 and min(x[1] for x in s[:i]) < 13.0:
            run_i = i
            break
    pre = s[:run_i] if run_i is not None else s
    t_run = s[run_i][0] if run_i is not None else None
    ranks: list[int] = []

    # --- rest voltage
    rest_pool = [x for x in pre if t_run is None or x[0] < t_run - 8.0]
    if not rest_pool and pre and t_run is None:
        rest_pool = pre
    if rest_pool and statistics.median(x[1] for x in rest_pool) >= 13.0:
        rest_pool = []              # a charging voltage is not a rest voltage: the engine was already running
    if rest_pool:
        rest_v = statistics.median(x[1] for x in rest_pool)
        if rest_v >= 12.5:
            o = "goed"
        elif rest_v >= 12.2:
            o = "let op"
        else:
            o = "slecht"
        res["rust"] = {"volt": round(rest_v, 2), "oordeel": o}
        ranks.append(RANK[o])
        lines.append({"goed": f"Rustspanning {_nl(rest_v, 2, 'V')}: de accu is goed geladen.",
                      "let op": f"Rustspanning {_nl(rest_v, 2, 'V')}: de accu is maar half tot driekwart geladen. Rijd "
                                "een lange rit of laad hem op.",
                      "slecht": f"Rustspanning {_nl(rest_v, 2, 'V')}: de accu is bijna leeg. Laad hem op en laat hem testen."}[o])
        res["beperkingen"].append("Net gereden? Dan is de rustspanning te hoog (oppervlaktelading); wacht een half uur "
                                  "met de motor uit voor een eerlijke waarde.")
    else:
        rest_v = None
        lines.append("Rustspanning niet gemeten: de motor draaide al bij het begin van de test.")

    # --- crank dip
    if run_i is not None:
        ref = rest_v if rest_v is not None else max(x[1] for x in pre) if pre else None
        win = [x for x in pre if x[0] >= t_run - 8.0]
        dips = [x for x in win if ref is not None and x[1] < ref - 0.4]
        if dips:
            vmin = min(x[1] for x in dips)
            gaps = [b[0] - a[0] for a, b in zip(dips, dips[1:]) if b[0] > a[0]]
            interval = statistics.median(gaps) if gaps else None
            coarse = len(dips) < 3 or (interval is not None and interval > 0.5)
            if vmin >= 10.0:
                o = "waarschijnlijk goed" if coarse else "goed"
            elif vmin >= 9.6:
                o = "let op"
            else:
                o = "slecht"
            res["start"] = {"min_volt": round(vmin, 2), "oordeel": o, "metingen_in_dip": len(dips),
                            "interval_s": round(interval, 2) if interval else None}
            ranks.append(RANK[o])
            txt = {"goed": "de accu houdt de startstroom goed vol.",
                   "waarschijnlijk goed": "de accu houdt de startstroom waarschijnlijk goed vol.",
                   "let op": "grenswaarde (rond 9,6 tot 10 V): de accu begint te verouderen of is koud/half leeg.",
                   "slecht": "te laag (onder 9,6 V): de accu is zwak of de aansluitingen zijn slecht."}[o]
            lines.append(f"Laagste spanning tijdens starten {_nl(vmin, 2, 'V')}: {txt}")
            if coarse:
                res["beperkingen"].append(
                    "Er kwamen te weinig metingen binnen tijdens het starten"
                    + (f" (om de {_nl(interval, 2, 's')})" if interval else "")
                    + "; de echte startdip duurt minder dan een seconde en kan lager zijn dan gemeten. Meet alleen "
                      "spanning en toerental, zo snel als de adapter toelaat.")
        else:
            lines.append("De startdip is niet gemeten (te weinig metingen per seconde of de motor was al aan). "
                         "Start de motor binnen de testtijd en laat alleen deze waarden meten.")
    else:
        lines.append("De motor is tijdens de test niet gestart: startdip en laden niet gemeten.")

    # --- charging
    if run_i is not None:
        run = [x for x in s[run_i:] if x[0] >= t_run + 10.0]
        if len(run) >= 3 and run[-1][0] - run[0][0] >= 5.0:
            med = statistics.median(x[1] for x in run)
            lo, hi = min(x[1] for x in run), max(x[1] for x in run)
            if med > 15.0:
                o = "slecht"
            elif med > 14.9:
                o = "let op"
            elif med >= 13.4:
                o = "goed"
            elif med >= 12.8:
                o = "let op"
            else:
                o = "slecht"
            res["laden"] = {"mediaan": round(med, 2), "min": round(lo, 2), "max": round(hi, 2), "oordeel": o}
            ranks.append(RANK[o])
            lines.append({
                "goed": f"Laadspanning {_nl(med, 2, 'V')} bij draaiende motor: de dynamo laadt normaal.",
                "let op": f"Laadspanning {_nl(med, 2, 'V')} bij draaiende motor: buiten het gewone bereik (13,4 tot 14,9 V). "
                          "Een slimme dynamo kan de spanning bewust laag houden; herhaal de test na een lange rit.",
                "slecht": (f"Laadspanning {_nl(med, 2, 'V')} bij draaiende motor: te hoog, laat de laadregeling nakijken."
                           if med > 15.0 else
                           f"Laadspanning {_nl(med, 2, 'V')} bij draaiende motor: de accu wordt nauwelijks geladen. Laat "
                           "dynamo, riem en accupolen controleren."),
            }[o])
        else:
            lines.append("Laden niet gemeten: de motor draaide te kort na het starten (minstens ongeveer 15 seconden nodig).")
    if not ranks:
        verdict = "onbekend"
    else:
        worst = max(ranks)
        verdict = {0: "goed", 1: "let op", 2: "slecht"}[worst]
    res.update(verdict=verdict, lines=lines)
    if verdict != "onbekend":
        lines.append("Dit is een indicatie op basis van spanning, geen capaciteitstest; een garage kan de accu met een "
                     "belastingstester echt beoordelen.")
    return res


# ===================================================================================================================
class Insights:
    BATTERY_PIDS: list[int] = [0x42, 0x0C]          # control module voltage + rpm; poll fast during the test

    def __init__(self, home: Path, bus: SignalBus, clock: Callable[[], float] = time.time):
        self.home = Path(home)
        self.bus = bus
        self._clock = clock
        self.hist_dir = self.home / "history"
        self.battery_path = self.home / "battery.json"
        for d in (self.home, self.hist_dir):
            try:
                d.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                log.error("Map %s niet aan te maken: %s", d, e)

    # ---- battery ------------------------------------------------------------------------------------------------------
    def last_battery(self) -> dict | None:
        try:
            return safe_loads(self.battery_path.read_text(encoding="utf-8")).get("last")
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.warning("Accutest-resultaat onleesbaar: %s", e)
            return None

    async def battery_test(self, duration_s: float = 60.0, progress: Callable[[float, str], None] | None = None,
                           run_after_start_s: float = 20.0) -> dict:
        """Collect voltage samples until the engine has run `run_after_start_s` seconds or `duration_s` is over.

        Cancel-safe: the subscription is always removed. The result is stored as the last battery test."""
        samples: list[tuple[float, float, float | None]] = []
        state: dict[str, Any] = {"src": None, "run_t": None, "min_v": None}

        def note(sig: Signal) -> None:
            if sig.key not in VOLT_KEYS or isinstance(sig.value, bool) or not isinstance(sig.value, (int, float)):
                return
            if state["src"] is None:
                state["src"] = sig.key
            elif state["src"] != sig.key:
                return                                  # never mix the ECU's voltage with the adapter's
            rpm = self.bus.fresh("rpm", 1.5, now=sig.t)
            rpm = float(rpm) if isinstance(rpm, (int, float)) and not isinstance(rpm, bool) else None
            v = float(sig.value)
            samples.append((sig.t, v, rpm))
            if state["min_v"] is None or v < state["min_v"]:
                state["min_v"] = v
            if state["run_t"] is None and ((rpm is not None and rpm >= 500) or
                                           (rpm is None and v >= 13.2 and state["min_v"] is not None and state["min_v"] < 13.0)):
                state["run_t"] = sig.t

        off = self.bus.subscribe(note)
        try:
            for k in VOLT_KEYS:
                cur = self.bus.get(k)
                if cur is not None and self._clock() - cur.t < 3.0:
                    note(cur)
                    break
            t0 = time.monotonic()
            while True:
                el = time.monotonic() - t0
                if el >= duration_s:
                    break
                if state["run_t"] is not None and samples and samples[-1][0] - state["run_t"] >= run_after_start_s:
                    break
                if progress is not None:
                    txt = ("Wacht op de motorstart: start de motor nu." if state["run_t"] is None else
                           "Motor draait: laadspanning wordt gemeten...")
                    try:
                        progress(min(0.95, el / duration_s), txt)
                    except Exception:  # noqa: BLE001
                        log.exception("voortgang accutest faalde")
                await asyncio.sleep(0.1)
        finally:
            off()
        res = analyze_battery(samples, self._clock())
        res["bron"] = {"ecu_voltage": "boordspanning van de motorcomputer (PID 42)",
                       "systeem.accu": "adapter (accu via de OBD-poort)"}.get(state["src"] or "", None)
        self._store_battery(res)
        if progress is not None:
            try:
                progress(1.0, "Klaar")
            except Exception:  # noqa: BLE001
                log.exception("voortgang accutest faalde")
        return res

    def _store_battery(self, res: dict) -> None:
        try:
            old: list = []
            try:
                old = safe_loads(self.battery_path.read_text(encoding="utf-8")).get("history", [])
            except (OSError, ValueError):
                old = []
            head = {"t": res["t"], "datum": res["datum"], "verdict": res["verdict"],
                    "rust": (res.get("rust") or {}).get("volt"), "start": (res.get("start") or {}).get("min_volt"),
                    "laden": (res.get("laden") or {}).get("mediaan")}
            _atomic_write(self.battery_path, {"last": res, "history": ([head] + old)[:30]})
        except OSError as e:
            log.error("Accutest bewaren mislukt: %s", e)

    # ---- keuring ------------------------------------------------------------------------------------------------------
    @staticmethod
    def _codes(vehicle: dict | None) -> dict[str, list[str]]:
        out: dict[str, set[str]] = {"stored": set(), "pending": set(), "permanent": set(), "uds": set()}
        for ecu in (vehicle or {}).get("ecus") or []:
            d = ecu.get("dtcs") or {}
            for kind in out:
                for x in d.get(kind) or []:
                    code = x.get("code") if isinstance(x, dict) else x
                    if isinstance(code, str) and code:
                        out[kind].add(code)
        return {k: sorted(v) for k, v in out.items()}

    @staticmethod
    def _is_deep(vehicle: dict | None) -> bool:
        """True when the scan went beyond the OBD engine ECU: modules found over UDS have source 'uds'."""
        return any(isinstance(e, dict) and e.get("source") == "uds" for e in (vehicle or {}).get("ecus") or [])

    @staticmethod
    def _value(vehicle: dict, key: str) -> float | None:
        for v in vehicle.get("values") or []:
            if isinstance(v, dict) and v.get("key") == key and isinstance(v.get("value"), (int, float)) \
                    and not isinstance(v.get("value"), bool):
                return float(v["value"])
        return None

    def keuring(self, vehicle: dict | None) -> dict:
        """Verdict for an OBD inspection: motorlampje, fault codes and readiness monitors from the last scan."""
        if not vehicle:
            return {"verdict": "onbekend", "checks": [],
                    "lines": ["Nog geen scan gedaan. Maak eerst een scan van de auto, dan kan de keuring-check de "
                              "gegevens beoordelen."]}
        lines: list[str] = []
        checks: list[dict] = []
        bad = False
        unknown = False
        mil = vehicle.get("mil")
        if mil is True:
            bad = True
            lines.append("Het motorlampje brandt. Bij een OBD-controle is een brandend lampje in de regel "
                         "een reden tot afkeuring (de regels verschillen per land en keuringsstation).")
        elif mil is False:
            lines.append("Het motorlampje brandt niet.")
        else:
            unknown = True
            lines.append("Of het motorlampje brandt is niet uitgelezen.")
        checks.append({"naam": "Motorlampje", "ok": (mil is False) if mil is not None else None})
        codes = self._codes(vehicle)
        n_perm, n_stored, n_pend = len(codes["permanent"]), len(codes["stored"]), len(codes["pending"])
        if n_perm:
            bad = True
            lines.append(f"{n_perm} permanente foutcode(s): {', '.join(codes['permanent'])}. Die kunnen niet gewist worden; "
                         "ze verdwijnen pas na een herstelling en een geslaagde controle-rit van de auto zelf.")
        if n_stored:
            bad = True
            lines.append(f"{n_stored} opgeslagen foutcode(s): {', '.join(codes['stored'])}. Laat de oorzaak herstellen "
                         "voor de keuring.")
        if n_pend:
            bad = True
            lines.append(f"{n_pend} mogelijke foutcode(s) (nog niet bevestigd): {', '.join(codes['pending'])}. Ze kunnen "
                         "terugkomen; laat ze nakijken.")
        if not (n_perm or n_stored or n_pend):
            lines.append("Geen foutcodes in het motormanagement gevonden (OBD-modes 03, 07 en 0A).")
        checks.append({"naam": "Foutcodes", "ok": not (n_perm or n_stored or n_pend)})
        # Codes of the other modules (ABS, airbag, body ...) come from the deep scan only. They count: an airbag or ABS
        # fault is a reason for rejection in many places, and a verdict that ignores them would be a false green.
        n_uds = len(codes["uds"])
        deep = self._is_deep(vehicle)
        if n_uds:
            bad = True
            lines.append(f"{n_uds} foutcode(s) in andere modules (ABS, airbag, carrosserie of motor): {', '.join(codes['uds'])}. "
                         "Laat ze nakijken voor de keuring.")
            checks.append({"naam": "Andere modules", "ok": False})
        elif deep:
            checks.append({"naam": "Andere modules", "ok": True})
        else:
            lines.append("De andere modules (ABS, airbag, carrosserie) zijn niet beoordeeld: doe een diepe scan om ook hun "
                         "foutcodes mee te tellen.")
            checks.append({"naam": "Andere modules", "ok": None})
        ready = vehicle.get("readiness") or []
        avail = [r for r in ready if isinstance(r, dict) and r.get("available")]
        if not avail:
            unknown = True
            lines.append("De keuringstests zijn niet uitgelezen of de auto meldt er geen.")
            checks.append({"naam": "Keuringstests", "ok": None})
        else:
            inc = [r.get("name") or r.get("name_nl") for r in avail if r.get("complete") is False]
            if inc:
                bad = True
                lines.append(f"{len(avail) - len(inc)} van {len(avail)} keuringstests klaar; nog niet klaar: {', '.join(inc)}. "
                             "Die worden pas klaar na gewoon rijden in meerdere ritten (koude start, stadsverkeer en een "
                             "constante rit op de weg). Foutcodes wissen zet ze terug op 'niet klaar'.")
            else:
                lines.append(f"Alle {len(avail)} keuringstests zijn klaar.")
            checks.append({"naam": "Keuringstests", "ok": not inc})
        km = self._value(vehicle, "dist_since_clear")
        if km is not None and km < 100:
            lines.append(f"De foutcodes zijn pas {_nl(km, 0, 'km')} geleden gewist; keuringstests hebben meestal meer kilometers nodig.")
        verdict = "niet klaar" if bad else ("onbekend" if unknown else "klaar")
        if verdict == "klaar":
            lines.append("Op basis van de OBD-gegevens van deze scan zijn er geen bezwaren bij een OBD-controle. "
                         + ("" if deep else "Codes van ABS, airbag en andere modules zijn niet gecontroleerd. ")
                         + "Dit is een indicatie, geen uitspraak van het keuringsstation.")
        return {"verdict": verdict, "lines": lines, "checks": checks}

    # ---- history ---------------------------------------------------------------------------------------------------------
    @staticmethod
    def _vin_of(vehicle: dict) -> str | None:
        v = vehicle.get("vin")
        if isinstance(v, str):
            v = v.strip().upper()
            if VIN_RE.match(v):
                return v
        return None

    def _hist_path(self, vin: str | None) -> Path:
        return self.hist_dir / f"{vin or 'onbekend'}.json"

    def _read_hist(self, path: Path) -> dict:
        try:
            d = safe_loads(path.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("scans"), list):
                return d
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("Scan-historiek %s onleesbaar: %s", path.name, e)
        return {"vin": None, "scans": []}

    def record_scan(self, vehicle: dict | None) -> dict | None:
        """Store a finished scan in the per-VIN history and return it with its diff against the previous scan."""
        if not vehicle:
            return None
        vin = self._vin_of(vehicle)
        codes = self._codes(vehicle)
        all_codes = sorted({c for v in codes.values() for c in v})
        ready = [r for r in (vehicle.get("readiness") or []) if isinstance(r, dict) and r.get("available")]
        rpm = self.bus.fresh("rpm", 5.0, now=self._clock())
        running = (rpm >= 400) if isinstance(rpm, (int, float)) and not isinstance(rpm, bool) else None
        now = self._clock()
        entry = {"t": now, "datum": _iso(now), "mil": vehicle.get("mil"), "dtc_count": vehicle.get("dtc_count"),
                 "codes": codes, "alle_codes": all_codes,
                 "battery_v": vehicle.get("battery_v"), "motor_draait": running,
                 "odometer_km": self._value(vehicle, "odometer"),
                 "zelftests": f"{sum(1 for r in ready if r.get('complete'))}/{len(ready)}" if ready else None,
                 "ecus": len(vehicle.get("ecus") or []),
                 "diep": self._is_deep(vehicle)}
        path = self._hist_path(vin)
        d = self._read_hist(path)
        d["vin"] = vin
        prev = d["scans"][-1] if d["scans"] else None
        entry["diff"] = self._diff(prev, entry)
        if (prev is not None and prev.get("alle_codes") == all_codes and prev.get("mil") == entry["mil"]
                and prev.get("zelftests") == entry["zelftests"] and now - float(prev.get("t", 0)) < 120.0):
            entry["diff"] = prev.get("diff") or entry["diff"]
            d["scans"][-1] = entry
        else:
            d["scans"].append(entry)
        d["scans"] = d["scans"][-MAX_SCANS:]
        try:
            _atomic_write(path, d)
        except OSError as e:
            log.error("Scan-historiek bewaren mislukt: %s", e)
        return entry

    @staticmethod
    def _code_ref(code: str) -> dict:
        try:
            return {"code": code, "title_nl": kb_dtc.describe(code).title_nl}
        except Exception:  # noqa: BLE001 - texts are a nicety; the code itself is what matters
            log.exception("DTC-uitleg voor %s faalde", code)
            return {"code": code, "title_nl": ""}

    def _diff(self, prev: dict | None, cur: dict) -> dict:
        if prev is None:
            return {"eerste_scan": True, "nieuw": [], "verdwenen": [], "tekst_nl": "Eerste scan van deze auto."}
        # Only compare what both scans looked at: a quick scan reads the engine ECU, a deep scan many more modules, so
        # codes that appear in the deeper scan were not "new", they were not looked for before.
        a, b = set(prev.get("alle_codes") or []), set(cur.get("alle_codes") or [])
        prev_deep, cur_deep = bool(prev.get("diep")), bool(cur.get("diep"))
        if prev_deep != cur_deep or (prev.get("ecus") or 0) != (cur.get("ecus") or 0):
            uds_a, uds_b = set((prev.get("codes") or {}).get("uds") or []), set((cur.get("codes") or {}).get("uds") or [])
            if not prev_deep or not cur_deep:
                a, b = a - uds_a, b - uds_b
        new, gone = sorted(b - a), sorted(a - b)
        parts = []
        if prev_deep != cur_deep:
            parts.append("Een snelle scan en een diepe scan zijn niet volledig vergelijkbaar: alleen de gemeenschappelijke "
                         "foutcodes zijn vergeleken")
        if new:
            parts.append("Nieuw: " + ", ".join(new))
        if gone:
            parts.append("Verdwenen: " + ", ".join(gone))
        if not new and not gone:
            parts.append("Geen verandering in foutcodes")
        if prev.get("mil") is not None and cur.get("mil") is not None and prev["mil"] != cur["mil"]:
            parts.append("Motorlampje " + ("gaat nu branden" if cur["mil"] else "brandt niet meer"))
        o1, o2 = prev.get("odometer_km"), cur.get("odometer_km")
        if isinstance(o1, (int, float)) and isinstance(o2, (int, float)) and o2 >= o1:
            parts.append(f"{_nl(o2 - o1, 0, 'km')} gereden sinds vorige scan")
        return {"eerste_scan": False, "nieuw": [self._code_ref(c) for c in new],
                "verdwenen": [self._code_ref(c) for c in gone], "tekst_nl": ". ".join(parts) + "."}

    @staticmethod
    def _battery_trend(scans: list[dict]) -> dict:
        pts = [(s["t"], s["battery_v"], s.get("motor_draait")) for s in scans
               if isinstance(s.get("battery_v"), (int, float)) and not isinstance(s.get("battery_v"), bool)]
        out: dict[str, Any] = {"punten": [{"t": t, "v": v, "motor_draait": r} for t, v, r in pts], "tekst_nl": None}
        same = [p for p in pts if p[2] is False]            # engine-off readings are comparable with each other
        if len(same) >= 2:
            d = same[-1][1] - same[0][1]
            out["tekst_nl"] = (f"Rustspanning {_nl(same[0][1], 2, 'V')} → {_nl(same[-1][1], 2, 'V')} "
                               f"({'+' if d >= 0 else '−'}{_nl(abs(d), 2, 'V')}) sinds {_iso(same[0][0])[:10]}.")
        elif pts:
            out["tekst_nl"] = ("Te weinig vergelijkbare metingen (motor uit) voor een trend; "
                               f"laatste waarde {_nl(pts[-1][1], 2, 'V')}.")
        return out

    def history(self) -> dict:
        vins = []
        try:
            files = sorted(self.hist_dir.glob("*.json"))
        except OSError as e:
            log.error("Historiek lezen mislukt: %s", e)
            files = []
        for p in files:
            d = self._read_hist(p)
            scans = d.get("scans") or []
            if not scans:
                continue
            vin = d.get("vin")
            label = None
            if vin:
                try:
                    info = kb_vin.decode(vin)
                    label = " ".join(x for x in (info.get("manufacturer"), str(info.get("model_year") or "")) if x) or None
                except Exception:  # noqa: BLE001
                    log.exception("VIN-uitleg faalde")
            vins.append({"vin": vin, "label": label, "aantal": len(scans), "scans": list(reversed(scans)),
                         "battery_trend": self._battery_trend(scans)})
        vins.sort(key=lambda v: v["scans"][0].get("t", 0), reverse=True)
        return {"vins": vins}

    # ---- report ---------------------------------------------------------------------------------------------------------
    def report_html(self, vehicle: dict | None, trips: list[dict] | None = None, perf: list[dict] | None = None) -> str:
        """A self-contained printable HTML page for a garage (no scripts, no external files)."""
        e = html.escape
        now = self._clock()
        veh = vehicle or {}
        vin = self._vin_of(veh) if veh else None
        info = veh.get("vin_info") or {}
        if vin and not info:
            try:
                info = kb_vin.decode(vin)
            except Exception:  # noqa: BLE001
                log.exception("VIN-uitleg faalde")
                info = {}
        k = self.keuring(vehicle)
        parts: list[str] = []

        def sec(title: str, body: str) -> None:
            parts.append(f"<section><h2>{e(title)}</h2>{body}</section>")

        def ul(items: list[str]) -> str:
            return "<ul>" + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul>" if items else ""

        rows = [("VIN", vin or "onbekend"), ("Merk", info.get("manufacturer") or "onbekend"),
                ("Modeljaar", str(info.get("model_year") or "onbekend")),
                ("Protocol", veh.get("protocol") or "onbekend"),
                ("Accu bij scan", _nl(veh.get("battery_v"), 2, "V") if veh.get("battery_v") is not None else "niet gemeten"),
                ("Scan van", _iso(veh["scanned_at"]) if isinstance(veh.get("scanned_at"), (int, float)) else "geen scan")]
        sec("Voertuig", "<table class=kv>" + "".join(f"<tr><th>{e(a)}</th><td>{e(b)}</td></tr>" for a, b in rows) + "</table>")
        summ = veh.get("summary") or {}
        if summ:
            sec("Samenvatting van de scan", f"<p><b>{e(str(summ.get('title', '')))}</b></p>" + ul([str(x) for x in summ.get("lines") or []]))
        cls = {"klaar": "ok", "niet klaar": "bad", "onbekend": "unk"}[k["verdict"]]
        sec("Keuring-check", f"<p class='verdict {cls}'>{e(k['verdict'].upper())}</p>" + ul(k["lines"]))
        # fault codes
        trows = []
        for ecu in veh.get("ecus") or []:
            for kind, lst in (ecu.get("dtcs") or {}).items():
                for x in lst or []:
                    code = x.get("code") if isinstance(x, dict) else str(x)
                    title = (x.get("title_nl") if isinstance(x, dict) else None) or self._code_ref(code)["title_nl"]
                    sev = x.get("severity", "") if isinstance(x, dict) else ""
                    trows.append(f"<tr><td>{e(str(code))}</td><td>{e(str(ecu.get('name') or ecu.get('key') or ''))}</td>"
                                 f"<td>{e(kind)}</td><td>{e(str(title))}</td><td>{e(str(sev))}</td></tr>")
        sec("Foutcodes", ("<table><tr><th>Code</th><th>Module</th><th>Soort</th><th>Betekenis</th><th>Ernst</th></tr>"
                          + "".join(trows) + "</table>") if trows else "<p>Geen foutcodes gevonden.</p>")
        ready = [r for r in veh.get("readiness") or [] if isinstance(r, dict) and r.get("available")]
        if ready:
            sec("Keuringstests", "<table><tr><th>Test</th><th>Status</th></tr>" + "".join(
                f"<tr><td>{e(str(r.get('name') or r.get('name_nl')))}</td><td>{'klaar' if r.get('complete') else 'niet klaar'}</td></tr>"
                for r in ready) + "</table>")
        bt = self.last_battery()
        if bt:
            sec("Accutest", f"<p><b>{e(str(bt.get('verdict', '')).upper())}</b> ({e(str(bt.get('datum', '')))})</p>" + ul(bt.get("lines") or []))
        # history
        h = self._read_hist(self._hist_path(vin))
        if h["scans"]:
            last = h["scans"][-1]
            body = f"<p>{e(str((last.get('diff') or {}).get('tekst_nl', '')))}</p>"
            body += "<table><tr><th>Datum</th><th>Foutcodes</th><th>Lampje</th><th>Accu</th><th>Verandering</th></tr>" + "".join(
                f"<tr><td>{e(str(s.get('datum', ''))[:16].replace('T', ' '))}</td><td>{e(', '.join(s.get('alle_codes') or []) or '–')}</td>"
                f"<td>{'aan' if s.get('mil') else 'uit' if s.get('mil') is False else '–'}</td><td>{e(_nl(s.get('battery_v'), 1, 'V'))}</td>"
                f"<td>{e(str((s.get('diff') or {}).get('tekst_nl', '')))}</td></tr>" for s in reversed(h["scans"][-8:])) + "</table>"
            sec("Eerdere scans van deze auto", body)
        if trips:
            tr = []
            for t in trips[:10]:
                s = t.get("summary") or {}
                sc = (s.get("score") or {}).get("totaal")
                fuel = s.get("fuel") or {}
                tr.append(f"<tr><td>{e(_iso(t['started'])[:16].replace('T', ' ')) if isinstance(t.get('started'), (int, float)) else ''}</td>"
                          f"<td>{e(_nl(s.get('distance_km'), 1, 'km'))}</td><td>{e(_nl((s.get('duration_s') or 0) / 60.0, 0, 'min'))}</td>"
                          f"<td>{e(str(sc) if sc is not None else '–')}</td>"
                          f"<td>{e(_nl(fuel.get('l100'), 1, 'l/100') + ' (schatting)') if fuel.get('l100') is not None else '–'}</td></tr>")
            sec("Laatste ritten", "<table><tr><th>Start</th><th>Afstand</th><th>Duur</th><th>Score</th><th>Verbruik</th></tr>" + "".join(tr) + "</table>")
        if perf:
            sec("Prestatiemetingen", "<table><tr><th>Meting</th><th>Tijd</th><th>Datum</th></tr>" + "".join(
                f"<tr><td>{e(str(p.get('label', p.get('kind'))))}</td><td>{e(_nl(p.get('seconds'), 2, 's'))}</td>"
                f"<td>{e(str(p.get('date', ''))[:10])}</td></tr>" for p in perf[:8]) + "</table>")
        parts.append("<footer>Gemaakt door AutoCAN op " + e(_iso(now)[:16].replace("T", " ")) +
                     " uit gegevens die de auto via de OBD-poort meldt. Het is een hulpmiddel en geen vervanging van een "
                     "diagnose door een garage.</footer>")
        css = ("body{font:14px/1.45 system-ui,sans-serif;margin:24px auto;max-width:820px;color:#111;padding:0 16px}"
               "h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:22px 0 6px;border-bottom:1px solid #999;padding-bottom:2px}"
               "table{border-collapse:collapse;width:100%;margin:6px 0}th,td{border:1px solid #bbb;padding:4px 7px;text-align:left;vertical-align:top}"
               "th{background:#eee}table.kv th{width:30%}.verdict{display:inline-block;font-weight:700;padding:3px 12px;border:2px solid}"
               ".ok{color:#0a6b2d}.bad{color:#b00020}.unk{color:#8a5a00}footer{margin-top:24px;font-size:12px;color:#555}"
               "section{break-inside:avoid}.hint{color:#555;font-size:12px}@media print{body{margin:0;max-width:none}.hint{display:none}}")
        return ("<!doctype html><html lang=nl-BE><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                f"<title>AutoCAN-rapport</title><style>{css}</style></head><body><h1>AutoCAN-rapport</h1>"
                "<p class=hint>Afdrukken: gebruik Ctrl+P (Cmd+P op Mac) of 'Opslaan als PDF'.</p>"
                + "".join(parts) + "</body></html>")
