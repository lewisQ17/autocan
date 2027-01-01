"""Aankoopcontrole: what can an OBD scan tell a buyer about a second-hand car, and what can it not?

Research behind it (docs/research/wishes.md section 9, beginner wish 6): buyers want to see "readiness, recently cleared, pending codes".
The classic trick of a shady seller is to clear the fault codes just before the sale: the lamp goes out, the list of codes is empty. What a
clearing cannot hide are the counters the engine computer resets AT THE SAME TIME:
* the self-tests ("readiness monitors", PID 01) go back to "not complete" and need days of normal driving to finish again;
* "distance travelled since codes cleared" (PID 0x31) and "warm-up cycles since codes cleared" (PID 0x30) restart from zero
  (SAE J1979 / ISO 15031-5; Wikipedia "OBD-II PIDs" lists both); "time since codes cleared" (PID 0x4E) too.
A battery disconnect or a software update can reset the same things, so a low number is an indication to ask questions, never proof of fraud.
A warm-up cycle is, according to the OBD norm, a trip in which the coolant warmed up at least 22 degC and reached at least 70 degC.

Rules this module follows (docs/V3.md): plain Dutch nl-BE for people who know nothing about cars; unknown stays unknown (a value the car did
not report is never replaced by a guess); the verdict never says "veilig" or "goed", only "geen opvallende aanwijzingen" and always says what
it cannot see; nothing here has been tested on a real car, and it says so. Read-only: it only looks at the last scan, the SignalBus, the scan
history and the garage. It transmits nothing.
"""
from __future__ import annotations

import html
import logging
import re
import time
from datetime import datetime
from typing import Any, Callable

from .common import nl, num

log = logging.getLogger("autocan.extras.purchase")

LEVEL_RANK = {"ok": 0, "off": 0, "warn": 1, "crit": 2}
STATE_LEVEL = {"goed": "ok", "let_op": "warn", "slecht": "crit", "onbekend": "off"}
RECENT_KM = 100.0                 # fewer km than this since the last clearing: "recent" (our own rule of thumb, not a norm)
RECENT_WARMUPS = 10               # fewer warm-ups than this: "recent" (own rule of thumb)
PID_MAX_KM = 65535.0              # PID 0x31 / 0x21 are 16-bit: this value means "this or more"
PID_MAX_WARMUPS = 255.0           # PID 0x30 is 8-bit
ODO_TOLERANCE_KM = 100.0          # two odometer readings closer than this (or 1 %) count as the same reading
ODO_TOLERANCE_REL = 0.01
MAX_CLAIMED_KM = 5_000_000
SIGNAL_MAX_AGE_S = 900.0
BATTERY_BAD_PCT = 70.0            # the usual limit of a manufacturer's battery warranty
BATTERY_WORN_PCT = 80.0
VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

CANNOT_SEE_NL = [
    "Hoe de auto er van buiten en onderaan uitziet: ongevalschade, roest, opnieuw gespoten delen, uitlekkende olie, banden en remmen. Daar "
    "meet de OBD-poort niets van.",
    "Problemen die de motorcomputer nog niet heeft opgemerkt. Een fout die nog geen foutcode gaf, zie je hier niet.",
    "Of de kilometerteller in het dashboard is aangepast. Veel auto's geven hun kilometerstand niet door aan de OBD-poort, en dan is er "
    "niets om mee te vergelijken. In België helpt het Car-Pass-document: dat is verplicht bij de verkoop van een tweedehandsauto.",
    "De geschiedenis van de auto: onderhoud, herstellingen, vorige eigenaars. Vraag het onderhoudsboekje en de facturen.",
    "Of een foutcode vroeger is opgelost of alleen is gewist. We zien alleen wat de auto nu meldt en wat AutoCAN eerder van deze auto zag.",
]
DISCLAIMER_NL = ("Dit is een hulpmiddel en geen keuring en geen garantie. AutoCAN leest alleen wat de auto via de OBD-poort meldt. "
                 "De uitkomst kan fout of onvolledig zijn. "
                 "Laat een auto die je wil kopen altijd ook door een garage nakijken.")


def _km(v: Any) -> str:
    return nl(v, 0, "km")


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def _lc_first(text: str) -> str:
    """"Kilometerteller via de OBD-poort (A6)" -> "kilometerteller via de OBD-poort (A6)": only the first letter drops, abbreviations stay."""
    t = str(text or "")
    return t[:1].lower() + t[1:]


def _vin_ok(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    v = re.sub(r"[\s\-]", "", v).upper()
    return v if VIN_RE.match(v) else None


def clean_claimed(body: Any) -> float | None:
    """The kilometre reading the seller (or the dashboard) claims; optional. Raises BadRequest in Dutch."""
    if not isinstance(body, dict):
        return None
    return num(body.get("claimed_km"), "De kilometerstand van de verkoper", 0, MAX_CLAIMED_KM)


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and abs(f) != float("inf") else None


class PurchaseCheck:
    """Builds the report from collaborators passed in as callables, so it can be tested without a car."""

    def __init__(self, vehicle: Callable[[], dict | None], signals: Callable[[], dict] | None = None,
                 history: Callable[[], dict] | None = None, garage_car: Callable[[], dict | None] | None = None,
                 clock: Callable[[], float] = time.time):
        self._vehicle = vehicle
        self._signals = signals
        self._history = history
        self._garage = garage_car
        self._clock = clock

    # ---- inputs ---------------------------------------------------------------------------------------------------------
    def _values(self, veh: dict) -> dict[str, float]:
        """PID values from the last scan (key -> number); a fresh live value fills in what the scan did not read."""
        out: dict[str, float] = {}
        for v in veh.get("values") or []:
            if isinstance(v, dict) and v.get("ok", True) and isinstance(v.get("key"), str):
                f = _num(v.get("value"))
                if f is not None:
                    out.setdefault(v["key"], f)
        for key, s in self._live().items():
            if key not in out:
                f = _num(s.get("v"))
                if f is not None:
                    out[key] = f
        return out

    def _live(self) -> dict[str, dict]:
        if self._signals is None:
            return {}
        try:
            snap = (self._signals() or {}).get("values") or {}
        except Exception:  # noqa: BLE001
            log.exception("signalen lezen voor de aankoopcontrole faalde")
            return {}
        now = self._clock()
        out = {}
        for k, s in snap.items():
            if isinstance(s, dict) and isinstance(s.get("t"), (int, float)) and abs(now - s["t"]) <= SIGNAL_MAX_AGE_S:
                out[k] = s
        return out

    def _earlier_scans(self, vin: str | None, scanned_at: float | None) -> list[dict]:
        """Scans of the same car that AutoCAN stored before this one, newest first."""
        if self._history is None or not vin:
            return []
        try:
            data = self._history() or {}
        except Exception:  # noqa: BLE001
            log.exception("scangeschiedenis lezen faalde")
            return []
        for v in data.get("vins") or []:
            if v.get("vin") == vin:
                scans = [s for s in v.get("scans") or [] if isinstance(s, dict) and isinstance(s.get("t"), (int, float))]
                if scanned_at is not None:
                    scans = [s for s in scans if s["t"] < scanned_at - 2.0]
                else:
                    scans = scans[1:]
                return scans
        return []

    # ---- the checks -----------------------------------------------------------------------------------------------------
    @staticmethod
    def _finding(fid: str, title: str, state: str, detail: str, ask: str | None = None, facts: dict | None = None) -> dict:
        return {"id": fid, "title_nl": title, "state": state, "level": STATE_LEVEL[state], "detail_nl": detail, "ask_nl": ask,
                "facts": facts or {}}

    def _check_mil(self, veh: dict) -> dict:
        mil = veh.get("mil")
        if mil is True:
            return self._finding("mil", "Motorlampje", "slecht",
                                 "Het motorlampje brandt. De motorcomputer heeft dus een probleem gevonden dat "
                                 "niet is opgelost.", "Vraag waarom het lampje brandt en wat het herstellen kost.", {"mil": True})
        if mil is False:
            return self._finding("mil", "Motorlampje", "goed", "Het motorlampje brandt niet. Dat zegt alleen dat er nu geen probleem "
                                 "gemeld wordt, niet dat er nooit een probleem was (zie ook 'Foutcodes gewist?').", None, {"mil": False})
        return self._finding("mil", "Motorlampje", "onbekend", "Of het motorlampje brandt, is niet uitgelezen. Doe eerst een scan.",
                             None, {"mil": None})

    def _check_codes(self, veh: dict) -> tuple[dict, dict]:
        stored, pending, perm, uds = set(), set(), set(), set()
        for ecu in veh.get("ecus") or []:
            d = ecu.get("dtcs") or {} if isinstance(ecu, dict) else {}
            for kind, pool in (("stored", stored), ("pending", pending), ("permanent", perm), ("uds", uds)):
                for x in d.get(kind) or []:
                    code = x.get("code") if isinstance(x, dict) else x
                    if isinstance(code, str) and code:
                        pool.add(code)
        codes = {"stored": sorted(stored), "pending": sorted(pending), "permanent": sorted(perm), "other_modules": sorted(uds)}
        facts = dict(codes)
        have_codes_info = bool(veh.get("ecus")) or veh.get("dtc_count") is not None
        if not have_codes_info:
            return self._finding("codes", "Foutcodes", "onbekend", "De foutcodes zijn niet uitgelezen. Doe eerst een scan.", None, facts), codes
        parts, state, ask = [], "goed", None
        if perm:
            state = "slecht"
            parts.append(f"Permanente foutcode(s): {', '.join(sorted(perm))}. Een permanente code kan je niet wissen: ze verdwijnt pas als de auto zelf "
                         "na een herstelling controleert dat het probleem weg is. Een verkoper kan ze dus niet verbergen en ze wijst op een echt, "
                         "onopgelost probleem.")
            ask = "Vraag wat er aan de hand is en laat het eerst herstellen of verreken het in de prijs."
        if stored:
            state = "slecht"
            parts.append(f"Opgeslagen foutcode(s): {', '.join(sorted(stored))}. Dat zijn problemen die de motorcomputer bevestigd heeft.")
            ask = ask or "Vraag wat de codes betekenen en wat herstellen kost (zie het scherm Foutcodes voor uitleg)."
        if pending:
            state = state if state == "slecht" else "let_op"
            parts.append(f"Mogelijke foutcode(s) die nog niet bevestigd zijn: {', '.join(sorted(pending))}. Ze kunnen terugkomen.")
            ask = ask or "Vraag of de verkoper de codes kent en laat ze nakijken."
        if not parts:
            parts.append("Geen foutcodes gevonden in het motormanagement. Dat betekent niet dat er nooit een code was: ze kunnen gewist zijn.")
        return self._finding("codes", "Foutcodes", state, " ".join(parts), ask, facts), codes

    def _check_other_modules(self, veh: dict, codes: dict) -> dict:
        deep = any(isinstance(e, dict) and e.get("source") == "uds" for e in veh.get("ecus") or [])
        if codes["other_modules"]:
            return self._finding("modules", "Andere modules (ABS, airbag, ...)", "slecht",
                                 f"Foutcode(s) in andere modules: {', '.join(codes['other_modules'])}. Bij ABS of airbag is dat ook een veiligheidskwestie.",
                                 "Vraag wat er aan de hand is en laat het nakijken voor je koopt.", {"deep": True, "codes": codes["other_modules"]})
        if deep:
            return self._finding("modules", "Andere modules (ABS, airbag, ...)", "goed",
                                 "In de andere modules die AutoCAN kon lezen, staan geen foutcodes. Modules die niet antwoordden, zijn niet bekeken.",
                                 None, {"deep": True})
        return self._finding("modules", "Andere modules (ABS, airbag, ...)", "onbekend",
                             "Alleen de motorcomputer is bekeken. ABS, airbag en andere modules niet: doe een diepe scan om ook hun "
                             "foutcodes te zien.", None, {"deep": False})

    def _check_readiness(self, veh: dict, codes_clean: bool) -> tuple[dict, dict]:
        mons = [r for r in veh.get("readiness") or [] if isinstance(r, dict) and r.get("available")]
        info: dict[str, Any] = {"available": len(mons), "complete": sum(1 for r in mons if r.get("complete")), "incomplete": [],
                                "incomplete_continuous": []}
        if not mons:
            return self._finding("readiness", "Keuringstests", "onbekend",
                                 "De auto meldt geen keuringstests (of ze zijn niet uitgelezen).", None, info), info
        inc = [r for r in mons if r.get("complete") is False]
        info["incomplete"] = [r.get("name_nl") or r.get("name") for r in inc]
        info["incomplete_continuous"] = [r.get("name_nl") or r.get("name") for r in inc if r.get("group") == "gemeenschappelijk"]
        if not inc:
            return self._finding("readiness", "Keuringstests", "goed",
                                 f"Alle {len(mons)} keuringstests zijn klaar. De motorcomputer heeft dus al een tijd normaal gedraaid zonder dat de "
                                 "tests gewist zijn.", None, info), info
        names = ", ".join(info["incomplete"])
        explain = ("De motorcomputer test zichzelf tijdens het rijden. Na het wissen van foutcodes of het loskoppelen van de accu beginnen "
                   "die tests opnieuw en zijn ze pas klaar na enkele dagen normaal rijden.")
        many = len(inc) >= 3 or bool(info["incomplete_continuous"])
        state = "slecht" if many and codes_clean else "let_op"
        extra = ""
        if many and codes_clean:
            extra = (" Samen met de lege lijst foutcodes is dit het typische beeld van een auto waarvan de foutcodes kort voor de verkoop "
                     "gewist zijn. Dat is een aanwijzing, geen bewijs.")
        elif len(inc) < 3 and not info["incomplete_continuous"]:
            extra = " Eén of twee tests die niet klaar zijn, komt ook voor bij gewone auto's (sommige tests wachten op bijzondere omstandigheden)."
        return self._finding("readiness", "Keuringstests", state,
                             f"{len(mons) - len(inc)} van {len(mons)} keuringstests klaar; nog niet klaar: {names}. {explain}{extra}",
                             "Vraag of de accu losgekoppeld is of de foutcodes gewist zijn, en wanneer.", info), info

    def _check_cleared(self, veh: dict, vals: dict[str, float], codes: dict, readiness: dict, odo_km: float | None) -> tuple[dict, dict]:
        d, w, tm, dm = vals.get("dist_since_clear"), vals.get("warmups"), vals.get("time_since_clear"), vals.get("dist_mil")
        info = {"dist_since_clear_km": d, "warmups": w, "time_since_clear_min": tm, "dist_mil_km": dm}
        title = "Foutcodes gewist of accu losgekoppeld?"
        if d is None and w is None and tm is None:
            return self._finding("cleared", title, "onbekend",
                                 "Deze auto meldt niet hoeveel kilometer er gereden is sinds de foutcodes het laatst gewist werden (of de accu "
                                 "losgekoppeld werd). Veel auto's doen dat wel; deze niet, of de waarde werd niet gelezen. Daardoor kunnen we "
                                 "hier niets over zeggen. Kijk vooral naar de keuringstests hierboven.", None, info), info
        parts: list[str] = []
        state = "goed"
        ask = None
        if d is not None:
            parts.append(f"Sinds de laatste keer wissen is er {_km(d)} gereden" if d < PID_MAX_KM else
                         f"Sinds de laatste keer wissen is er minstens {_km(PID_MAX_KM)} gereden (de teller zit vol)")
        if w is not None:
            parts.append(f"en de motor is {nl(w, 0)} keer volledig warm geworden" if w < PID_MAX_WARMUPS else
                         f"en de motor is minstens {nl(PID_MAX_WARMUPS, 0)} keer volledig warm geworden (de teller zit vol)")
        if tm is not None:
            hours = tm / 60.0
            parts.append(f"(motor aan: {nl(hours, 1, 'uur')})" if hours >= 1 else f"(motor aan: {nl(tm, 0, 'min')})")
        text = " ".join(parts) + "."
        recent = (d is not None and d < RECENT_KM) or (w is not None and w < RECENT_WARMUPS)
        inconsistent = (d is not None and odo_km is not None and PID_MAX_KM > d > odo_km + ODO_TOLERANCE_KM)
        if inconsistent:
            state = "slecht"
            text += (f" Dat is meer dan de kilometerstand ({_km(odo_km)}): dat kan niet kloppen. Mogelijk is de motorcomputer of de kilometerteller "
                     "vervangen of aangepast.")
            ask = "Vraag of er een module vervangen is, en laat het in het Car-Pass-document of de facturen nakijken."
        elif recent:
            state = "slecht" if (not codes["stored"] and not codes["permanent"] and readiness.get("incomplete")) else "let_op"
            text += (" Dat is nog maar kort. De foutcodes zijn dus pas geleden gewist, of de accu is losgekoppeld, of de motorcomputer kreeg "
                     "nieuwe software. Dat kan een gewone herstelling zijn.")
            if state == "slecht":
                text += " Omdat er nu geen foutcodes staan en keuringstests nog niet klaar zijn, past dit bij een auto waarvan de codes net gewist zijn."
            ask = "Vraag wat er onlangs aan de auto gedaan is en vraag de factuur."
        elif d is not None and odo_km is not None and abs(d - odo_km) <= ODO_TOLERANCE_KM:
            text += " Dat is bijna even veel als de hele kilometerstand: de teller is dus waarschijnlijk nooit gewist sinds de auto nieuw is."
        else:
            text += " Dat is lang genoeg om aan te nemen dat de foutcodes niet net voor de verkoop gewist zijn."
        if dm is not None and dm > 0:
            text += f" Het motorlampje heeft gebrand tijdens {_km(dm)} rijden sinds de laatste keer wissen."
            if state == "goed":
                state = "let_op"
                ask = ask or "Vraag waarom het lampje gebrand heeft."
        return self._finding("cleared", title, state, text, ask, info), info

    def _odometer(self, veh: dict, vals: dict[str, float], claimed: float | None, earlier: list[dict]) -> tuple[dict, dict]:
        srcs: list[dict] = []
        if (v := vals.get("odometer")) is not None:
            srcs.append({"id": "obd", "label_nl": "Kilometerteller via de OBD-poort (standaardwaarde A6)", "km": round(v, 1)})
        for key, s in self._live().items():
            if key.startswith("mfr.") and ("odometer" in key.lower() or "kilometer" in str(s.get("label") or "").lower()):
                f, unit = _num(s.get("v")), str(s.get("u") or "").lower()
                if f is not None and unit in ("km", "kilometer"):
                    srcs.append({"id": key, "label_nl": f"Kilometerstand volgens {s.get('label') or key} (fabrikantwaarde)", "km": round(f, 1)})
        car = self._garage() if self._garage else None
        if car and _num(car.get("km")) is not None and car.get("km_source") not in ("obd",):
            srcs.append({"id": "garage", "label_nl": "Kilometerstand die jij in de garage hebt ingevuld", "km": float(car["km"])})
        if claimed is not None:
            srcs.append({"id": "claimed", "label_nl": "Kilometerstand volgens de verkoper", "km": float(claimed)})
        prev_km = next((s["odometer_km"] for s in earlier if _num(s.get("odometer_km")) is not None), None)
        info: dict[str, Any] = {"sources": srcs, "agree": None, "claimed_km": claimed, "earlier_km": prev_km}
        title = "Kilometerstand"
        if not srcs:
            return self._finding("odometer", title, "onbekend",
                                 "Deze auto geeft zijn kilometerstand niet door via de OBD-poort, en er is niets ingevuld om mee te vergelijken. "
                                 "De kilometerstand kan hier dus niet gecontroleerd worden. Vraag het Car-Pass-document (verplicht bij verkoop in "
                                 "België) of de onderhoudsfacturen.", "Vul hierboven de kilometerstand van de verkoper in om hem te vergelijken.",
                                 info), info
        bad: list[str] = []
        for i in range(len(srcs)):
            for j in range(i + 1, len(srcs)):
                a, b = srcs[i]["km"], srcs[j]["km"]
                if abs(a - b) > max(ODO_TOLERANCE_KM, ODO_TOLERANCE_REL * max(a, b)):
                    bad.append(f"{srcs[i]['label_nl']} ({_km(a)}) en {srcs[j]['label_nl']} ({_km(b)}) "
                               f"verschillen {_km(abs(a - b))}")
        rollback = None
        cur = next((s["km"] for s in srcs if s["id"] in ("obd",) or s["id"].startswith("mfr.")), None)
        if cur is not None and prev_km is not None and cur < prev_km - 1:
            rollback = (f"AutoCAN las bij een eerdere scan van deze auto {_km(prev_km)}; nu meldt de auto {_km(cur)}. Een teller loopt niet terug.")
        info["differences"] = bad
        info["rollback_nl"] = rollback
        if rollback:
            info["agree"] = False
            return self._finding("odometer", title, "slecht", rollback + (" " + "; ".join(bad) + "." if bad else ""),
                                 "Vraag het Car-Pass-document en de onderhoudsfacturen.", info), info
        if bad:
            info["agree"] = False
            return self._finding("odometer", title, "slecht", "De kilometerstanden komen niet overeen: " + "; ".join(bad) + ". Dat kan een "
                                 "vergissing of een vervangen dashboard zijn, maar ook een aangepaste teller.",
                                 "Vraag het Car-Pass-document en de onderhoudsfacturen om de stand te controleren.", info), info
        if len(srcs) == 1:
            s0 = srcs[0]
            return self._finding("odometer", title, "onbekend" if s0["id"] != "obd" else "let_op",
                                 f"Er is één bron: {_lc_first(s0['label_nl'])} ({_km(s0['km'])}). Eén bron kan niet vergeleken worden: als de "
                                 "teller aangepast is, kan dat hier niet opvallen.",
                                 "Vul de kilometerstand van de verkoper in om te vergelijken, en vraag het Car-Pass-document.", info), info
        info["agree"] = True
        return self._finding("odometer", title, "goed", f"{len(srcs)} bronnen komen overeen (rond {_km(srcs[0]['km'])}). Dat is geruststellend, "
                             "maar het sluit niet uit dat ze allemaal dezelfde (aangepaste) waarde overnemen.", None, info), info

    def _check_traction_battery(self, veh: dict) -> dict | None:
        """Electric and hybrid cars: the health of the drive battery. None for every other car."""
        b = veh.get("traction_battery")
        if not isinstance(b, dict):
            return None
        cells = b.get("cells") if isinstance(b.get("cells"), dict) else {}      # the cells measured on the health card (v9/health)
        title, soh, values = "Gezondheid van de aandrijfaccu", b.get("soh"), b.get("values") or []
        warranty = "Vraag tot wanneer en tot welk percentage de garantie op de aandrijfaccu loopt, en laat dat op papier zien."
        facts = {"soh": soh, "values": values, "basis": b.get("basis"), "cells": cells or None}
        if cells.get("verdict") in ("slecht", "let op"):
            return self._finding("traction_battery", title, cells["verdict"].replace(" ", "_"), cells["text"], "Vraag een accurapport van de merkgarage. " + warranty, facts)
        if soh is None and values:
            return self._finding("traction_battery", title, "onbekend",
                                 f"De auto geeft cijfers die elkaar tegenspreken: van {nl(values[0], 0, '%')} tot {nl(values[-1], 0, '%')}. "
                                 "Daar kan je niet op voortgaan.", "Vraag een accurapport van de merkgarage.", facts)
        if soh is None:
            return self._finding("traction_battery", title, "onbekend",
                                 "Deze auto gaf de gezondheid van de grote accu niet door. Die accu is het duurste onderdeel van de auto.",
                                 "Vraag een accurapport van de merkgarage.", facts)
        source = "Dat cijfer komt van de accucomputer zelf; AutoCAN kan het niet nameten."
        said = f"De accu heeft volgens de auto nog {nl(soh, 0, '%')} van de capaciteit van toen hij nieuw was. "
        if soh < BATTERY_BAD_PCT:
            return self._finding("traction_battery", title, "slecht", said + "Dat is laag: je rijdt merkbaar minder ver. " + source, warranty, facts)
        if soh < BATTERY_WORN_PCT:
            return self._finding("traction_battery", title, "let_op", said + "De accu is al duidelijk versleten. " + source, warranty, facts)
        return self._finding("traction_battery", title, "goed", said + source, None, facts)

    def _check_vin(self, veh: dict) -> dict:
        main = _vin_ok(veh.get("vin"))
        seen: dict[str, list[str]] = {}
        for ecu in veh.get("ecus") or []:
            if not isinstance(ecu, dict):
                continue
            for item in ecu.get("identification") or []:
                if isinstance(item, dict) and item.get("did") in (0xF190, "F190", "f190", "09 02") and _vin_ok(item.get("value")):
                    seen.setdefault(_vin_ok(item["value"]), []).append(str(ecu.get("name") or ecu.get("key") or "module"))
        info = {"vin": main, "modules": {k: v for k, v in seen.items()}}
        if main is None and not seen:
            return self._finding("vin", "Chassisnummer", "onbekend", "Het chassisnummer (VIN) is niet uitgelezen.", None, info)
        others = [v for v in seen if main and v != main]
        if others:
            names = "; ".join(f"{', '.join(seen[v])}: {v}" for v in others)
            return self._finding("vin", "Chassisnummer", "let_op",
                                 f"Het chassisnummer in de motorcomputer ({main}) is niet hetzelfde als in andere modules ({names}). Dat kan duiden op een "
                                 "module uit een andere auto (bijvoorbeeld na een herstelling).",
                                 "Vraag of er modules vervangen zijn en vergelijk het chassisnummer met de inschrijvingspapieren.", info)
        v = main or next(iter(seen))
        return self._finding("vin", "Chassisnummer", "goed", f"Chassisnummer {v}. Vergelijk het met de inschrijvingspapieren en het plaatje op de auto.",
                             None, info)

    def _check_history(self, earlier: list[dict], codes: dict, readiness: dict) -> dict | None:
        if not earlier:
            return None
        prev = earlier[0]
        prev_codes = set(prev.get("alle_codes") or [])
        now_codes = set(codes["stored"]) | set(codes["pending"]) | set(codes["permanent"])
        gone = sorted(prev_codes - now_codes)
        when = _iso(prev["t"])[:10]
        info = {"scan_date": when, "gone": gone, "earlier_scans": len(earlier)}
        if gone and not now_codes and readiness.get("incomplete"):
            return self._finding("history", "Eerdere scan van deze auto in AutoCAN", "slecht",
                                 f"Bij een scan op {when} stonden er foutcodes ({', '.join(gone)}). Nu staan er geen meer, en er zijn keuringstests die niet "
                                 "klaar zijn. De codes zijn dus waarschijnlijk gewist in plaats van hersteld.",
                                 "Vraag wat er hersteld is en vraag de factuur.", info)
        if gone:
            return self._finding("history", "Eerdere scan van deze auto in AutoCAN", "let_op",
                                 f"Bij een scan op {when} stonden er foutcodes ({', '.join(gone)}) die nu weg zijn. Dat kan een herstelling zijn.",
                                 "Vraag of dit hersteld is en of er een factuur is.", info)
        return self._finding("history", "Eerdere scan van deze auto in AutoCAN", "goed",
                             f"AutoCAN zag deze auto al eerder (laatst op {when}). Sindsdien zijn er geen foutcodes verdwenen.", None, info)

    # ---- verdict ---------------------------------------------------------------------------------------------------------------
    def run(self, claimed_km: float | None = None) -> dict:
        veh = self._vehicle()
        now = self._clock()
        if not veh or not (veh.get("scanned_at") or veh.get("ecus") or veh.get("values") or veh.get("readiness")):
            return {"available": False, "verdict": "onvoldoende", "level": "off", "generated_at": now,
                    "headline_nl": "Nog niet te beoordelen: er is nog geen scan van de auto.",
                    "summary_nl": ["Verbind met de auto die je wil kopen en doe een diepe scan. Daarna zie je hier wat de auto verklapt."],
                    "findings": [], "cannot_see_nl": CANNOT_SEE_NL, "ask_seller_nl": [], "disclaimer_nl": DISCLAIMER_NL,
                    "scan": None, "odometer": {"sources": [], "agree": None, "claimed_km": claimed_km}}
        vals = self._values(veh)
        vin = _vin_ok(veh.get("vin"))
        scanned_at = veh.get("scanned_at") if isinstance(veh.get("scanned_at"), (int, float)) else None
        earlier = self._earlier_scans(vin, scanned_at)
        f_mil = self._check_mil(veh)
        f_codes, codes = self._check_codes(veh)
        clean = f_codes["state"] == "goed"
        f_ready, ready = self._check_readiness(veh, clean)
        f_odo, odo = self._odometer(veh, vals, claimed_km, earlier)
        trusted = [s["km"] for s in odo["sources"] if s["id"] not in ("claimed",)]
        odo_km = max(trusted) if trusted else None
        f_clear, cleared = self._check_cleared(veh, vals, codes, ready, odo_km)
        findings = [f_mil, f_codes, f_ready, f_clear, f_odo, self._check_other_modules(veh, codes), self._check_vin(veh)]
        f_batt = self._check_traction_battery(veh)
        if f_batt:
            findings.insert(3, f_batt)
        f_hist = self._check_history(earlier, codes, ready)
        if f_hist:
            findings.append(f_hist)
        bad = [f for f in findings if f["state"] == "slecht"]
        warn = [f for f in findings if f["state"] == "let_op"]
        key_unknown = [f for f in (f_mil, f_codes, f_ready) if f["state"] == "onbekend"]
        if bad:
            verdict, level = "waarschuwing", "crit"
            headline = "Duidelijke aanwijzingen dat er iets niet in orde is. Vraag uitleg voor je beslist."
        elif warn:
            verdict, level = "let_op", "warn"
            headline = "Een paar punten om na te vragen voor je koopt."
        elif len(key_unknown) >= 2:
            verdict, level = "onvoldoende", "off"
            headline = "Nog niet te beoordelen: een belangrijk deel van de gegevens is niet uitgelezen."
        else:
            verdict, level = "geen_aanwijzingen", "ok"
            headline = "Geen opvallende aanwijzingen gevonden. Dat is geen garantie."
        summary = []
        if bad:
            summary.append("Dit valt op: " + "; ".join(_lc_first(f["title_nl"]).rstrip("?.!") for f in bad) + ".")
        if warn:
            summary.append("Om na te vragen: " + "; ".join(_lc_first(f["title_nl"]).rstrip("?.!") for f in warn) + ".")
        if verdict == "geen_aanwijzingen":
            summary.append("Op basis van wat de auto via de OBD-poort meldt, valt er niets op. Kijk hieronder wat we niet kunnen zien.")
        # What stays unknown is listed once, under "Wat we controleerden" (badge Onbekend) and "Wat dit niet kan zien"; not a third time here.
        asks = []
        for f in findings:
            if f["ask_nl"] and f["state"] in ("slecht", "let_op", "onbekend") and f["ask_nl"] not in asks:
                asks.append(f["ask_nl"])
        cannot = list(CANNOT_SEE_NL)
        if f_ready["state"] == "onbekend":
            cannot.insert(0, "De keuringstests: deze auto meldt ze niet of ze zijn niet gelezen.")
        info = veh.get("vin_info") or {}
        return {"available": True, "verdict": verdict, "level": level, "headline_nl": headline, "summary_nl": summary, "findings": findings,
                "codes": codes, "readiness": ready, "cleared": cleared, "odometer": odo, "ask_seller_nl": asks, "cannot_see_nl": cannot,
                "disclaimer_nl": DISCLAIMER_NL, "generated_at": now,
                "scan": {"at": scanned_at, "deep": any(isinstance(e, dict) and e.get("source") == "uds" for e in veh.get("ecus") or []),
                         "vin": vin, "make": info.get("manufacturer"), "year": info.get("model_year"), "protocol": veh.get("protocol")}}

    # ---- printable -------------------------------------------------------------------------------------------------------------
    @staticmethod
    def report_html(res: dict) -> str:
        e = html.escape
        mark = {"ok": "ok", "warn": "warn", "crit": "bad", "off": "unk"}
        word = {"goed": "geen bezwaar", "let_op": "let op", "slecht": "valt op", "onbekend": "onbekend"}
        parts = [f"<p class='verdict {mark.get(res.get('level'), 'unk')}'>{e(res.get('headline_nl') or '')}</p>"]
        parts += [f"<p>{e(s)}</p>" for s in res.get("summary_nl") or []]
        sc = res.get("scan") or {}
        if sc:
            rows = [("Chassisnummer", sc.get("vin") or "niet gelezen"), ("Merk", sc.get("make") or "onbekend"),
                    ("Modeljaar", str(sc.get("year") or "onbekend")),
                    ("Scan van", _iso(sc["at"])[:16].replace("T", " ") if isinstance(sc.get("at"), (int, float)) else "onbekend"),
                    ("Soort scan", "volledig (ook andere modules)" if sc.get("deep") else "alleen motorcomputer")]
            parts.append("<h2>De auto</h2><table class=kv>" + "".join(f"<tr><th>{e(a)}</th><td>{e(b)}</td></tr>" for a, b in rows) + "</table>")
        if res.get("findings"):
            parts.append("<h2>Wat we controleerden</h2><table><tr><th>Controle</th><th>Uitkomst</th><th>Uitleg</th></tr>" + "".join(
                f"<tr><td>{e(f['title_nl'])}</td><td class='{mark.get(f['level'], 'unk')}'><b>{e(word.get(f['state'], f['state']))}</b></td>"
                f"<td>{e(f['detail_nl'])}</td></tr>" for f in res["findings"]) + "</table>")
        odo = res.get("odometer") or {}
        if odo.get("sources"):
            parts.append("<h2>Kilometerstanden</h2><table><tr><th>Bron</th><th>Stand</th></tr>" + "".join(
                f"<tr><td>{e(s['label_nl'])}</td><td>{e(_km(s['km']))}</td></tr>" for s in odo["sources"]) + "</table>")
        if res.get("ask_seller_nl"):
            parts.append("<h2>Vragen aan de verkoper</h2><ul>" + "".join(f"<li>{e(a)}</li>" for a in res["ask_seller_nl"]) + "</ul>")
        parts.append("<h2>Wat dit niet kan zien</h2><ul>" + "".join(f"<li>{e(a)}</li>" for a in res.get("cannot_see_nl") or []) + "</ul>")
        parts.append(f"<footer>{e(res.get('disclaimer_nl') or DISCLAIMER_NL)}<br>Gemaakt door AutoCAN op "
                     f"{e(_iso(res.get('generated_at') or time.time())[:16].replace('T', ' '))}.</footer>")
        css = ("body{font:14px/1.45 system-ui,sans-serif;margin:24px auto;max-width:820px;color:#111;padding:0 16px}h1{font-size:22px;margin:0 0 4px}"
               "h2{font-size:16px;margin:22px 0 6px;border-bottom:1px solid #999;padding-bottom:2px}table{border-collapse:collapse;width:100%;margin:6px 0}"
               "th,td{border:1px solid #bbb;padding:4px 7px;text-align:left;vertical-align:top}th{background:#eee}table.kv th{width:30%}"
               ".verdict{font-weight:700;padding:6px 12px;border:2px solid;display:block}.ok{color:#0a6b2d}.bad{color:#b00020}.warn{color:#8a5a00}"
               ".unk{color:#444}footer{margin-top:24px;font-size:12px;color:#555}.hint{color:#555;font-size:12px}@media print{body{margin:0;max-width:none}.hint{display:none}}")
        return ("<!doctype html><html lang=nl-BE><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                f"<title>Aankoopcontrole</title><style>{css}</style></head><body><h1>Aankoopcontrole</h1>"
                "<p class=hint>Afdrukken: Ctrl+P (Cmd+P op Mac) of 'Opslaan als PDF'.</p>" + "".join(parts) + "</body></html>")
