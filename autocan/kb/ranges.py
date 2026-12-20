"""Documented rules of thumb ("richtwaarden") that let the UI say "ziet er normaal uit / afwijkend / onbekend" per live value.

Principles (docs/V3.md "unknown stays unknown", docs/research/wishes.md section 9 wish "Live-data met normaalbereik"):

* A verdict exists ONLY when a documented range exists AND the situation it applies to is known. No range, an unknown
  situation (engine state, warm or not, fuel type) or no value = "onbekend", always with a plain reason. Never a guess.
* Ranges depend on the situation. A coolant value of 40 degC is normal in the first minutes and odd after twenty minutes of
  driving; idle rpm only counts when the engine idles and is warm. The situation is derived from other live values by
  :func:`context_states`.
* Every range cites where the number comes from. All numbers are the ones already written in ``kb/_pid_texts.py`` (SAE J1979
  explanations, written for a healthy petrol car), ``kb/advice.py`` (thresholds and their sources) and the glossary of the UI
  (accu 12,4-12,7 V / 13,5-14,7 V). They are rules of thumb, NOT manufacturer limits; a value just outside is not a defect.
* Ranges marked ``petrol_only`` are only used when the fuel type is known to be petrol: a diesel has no throttle plate
  restriction, so its manifold pressure and throttle at idle look "abnormal" next to a petrol rule while being healthy.
* Nothing here has been verified on a real car.

The same rules are evaluated in the browser (``web/js/widgets.js`` ``assess``); ``tests/kb/test_kb_ranges.py`` and
``tests/web_v31c`` run the same cases through both so they cannot drift apart.
"""
from __future__ import annotations

from typing import Any

NORMAAL, AFWIJKEND, ONBEKEND = "normaal", "afwijkend", "onbekend"
VERDICT_TEXT = {NORMAAL: "Ziet er normaal uit", AFWIJKEND: "Afwijkend", ONBEKEND: "Onbekend"}

# ---- situations -------------------------------------------------------------------------------------------------------
ENGINE_RUNNING_RPM = 400.0     # below this the engine is not running (cranking or off)
ENGINE_OFF_RPM = 50.0          # at or below this with a value present: contact on, engine off
IDLE_MAX_RPM = 1300.0
IDLE_MAX_KMH = 1.0
DRIVING_MIN_KMH = 5.0
WARM_COOLANT_C = 75.0          # coolant at or above this counts as warmed up ...
WARM_RUNTIME_S = 900.0         # ... or the engine has been running for 15 minutes

STATE_NL = {
    "draait": "de motor draait",
    "opgewarmd": "de motor is warm",
    "stationair": "de motor draait stationair",
    "rijdt": "de auto rijdt",
    "motor_uit": "de motor staat uit (contact aan)",
}


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf") else None


def context_states(values: dict) -> set[str]:
    """Which situations hold, from ``{"rpm", "speed", "coolant", "run_time"}`` (None / missing = unknown).

    Unknown inputs never create a state: no rpm means nothing is known about the engine at all.
    """
    rpm, speed = _num(values.get("rpm")), _num(values.get("speed"))
    coolant, run = _num(values.get("coolant")), _num(values.get("run_time"))
    out: set[str] = set()
    if rpm is None:
        return out
    if rpm <= ENGINE_OFF_RPM:
        out.add("motor_uit")
        return out
    if rpm < ENGINE_RUNNING_RPM:
        return out                       # cranking or stalling: no honest statement
    out.add("draait")
    if (coolant is not None and coolant >= WARM_COOLANT_C) or (run is not None and run >= WARM_RUNTIME_S):
        out.add("opgewarmd")
    if speed is not None:
        if speed <= IDLE_MAX_KMH and rpm <= IDLE_MAX_RPM:
            out.add("stationair")
        if speed >= DRIVING_MIN_KMH:
            out.add("rijdt")
    return out


def _R(when, lo=None, hi=None, *, inside=NORMAAL, low_nl="", high_nl="", note_nl=""):
    return {"when": list(when), "lo": lo, "hi": hi, "inside": inside, "low_nl": low_nl, "high_nl": high_nl, "note_nl": note_nl}


def _E(key, pid, label, unit, rules, source, *, petrol_only=False, why_none_nl=""):
    return {"key": key, "pid": pid, "label_nl": label, "unit": unit, "rules": rules, "source_nl": source,
            "petrol_only": petrol_only, "why_none_nl": why_none_nl}


_TRIM_LOW = ("De computer haalt brandstof weg: het mengsel was te rijk. Blijft dit zo, laat het nakijken; één meting zegt weinig.")
_TRIM_HIGH = ("De computer voegt brandstof toe: het mengsel was te arm, vaak door extra lucht (lek) of te weinig brandstof. "
              "Blijft dit zo, laat het nakijken; één meting zegt weinig.")
_SRC_PID = "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs')"

RANGES: dict[str, dict] = {r["key"]: r for r in (
    _E("coolant_temp", 0x05, "Koelvloeistoftemperatuur", "°C", [
        _R(["draait", "opgewarmd"], 70, 108,
           low_nl="Een warme motor blijft hier onder de normale temperatuur: vaak een thermostaat die open blijft, of een sensor die iets anders meldt.",
           high_nl="Dit is warmer dan normaal. Wordt het nog warmer, stop dan en laat de motor afkoelen.",
           note_nl="Een warme motor zit meestal rond 90 °C."),
        _R(["draait"], None, 108, inside=ONBEKEND,
           high_nl="Dit is warmer dan normaal, ook voor een motor die net gestart is. Wordt het nog warmer, stop dan en laat de motor afkoelen.",
           note_nl="De motor is nog aan het opwarmen: er is nu geen ondergrens, alleen een bovengrens."),
    ], f"{_SRC_PID}: warme motor 85-105 °C, onder 70 °C blijft de thermostaat open, boven 110 °C oververhitting; bovengrens 108 °C uit kb.advice (OVERHEAT_WARN_C)."),
    _E("oil_temp", 0x5C, "Motorolietemperatuur", "°C", [
        _R(["draait"], None, 130,
           high_nl="De olie is langdurig te heet als dit zo blijft. Rij rustiger tot de temperatuur zakt.",
           note_nl="Koude olie bij het starten is normaal: rij rustig tot de olie warm is."),
    ], f"{_SRC_PID}: warme motor 85-120 °C, boven 130 °C langdurig te heet."),
    _E("rpm", 0x0C, "Toerental", "tpm", [
        _R(["stationair", "opgewarmd"], 650, 900,
           low_nl="Het stationair toerental ligt lager dan gebruikelijk. Onrustig of laag stationair kan door een vuil gasklephuis, een luchtlek of ontsteking komen.",
           high_nl="Het stationair toerental ligt hoger dan gebruikelijk. Airco, lichten of een koude start kunnen dit tijdelijk verhogen."),
    ], f"{_SRC_PID}: stationair meestal 650-900 tpm.", petrol_only=True),
    _E("engine_load", 0x04, "Motorbelasting", "%", [
        _R(["stationair", "opgewarmd"], None, 50,
           high_nl="Stationair is dit hoger dan gebruikelijk; een luchtlek of een sterk belaste motor (airco, koplampen, dynamo) kan dit geven."),
    ], f"{_SRC_PID}: stationair meestal 15-35 %, boven 50 % wijst op een probleem.", petrol_only=True),
    _E("map", 0x0B, "Inlaatdruk (MAP)", "kPa", [
        _R(["stationair", "opgewarmd"], None, 60,
           high_nl="Stationair is er dan minder onderdruk dan gebruikelijk: een luchtlek of een vastzittende klep kan dit geven."),
    ], f"{_SRC_PID}: stationair 25-45 kPa, boven 60 kPa wijst op een lek of vastzittende klep.", petrol_only=True),
    _E("throttle", 0x11, "Gaskleppositie", "%", [
        _R(["stationair", "opgewarmd"], None, 15,
           high_nl="Stationair staat de gasklep verder open dan gebruikelijk."),
    ], f"{_SRC_PID}: stationair 2-6 % (elektronische kleppen soms 10-15 %).", petrol_only=True),
    *(_E(key, pid, label, "%", [_R(["draait", "opgewarmd"], -10, 10, low_nl=_TRIM_LOW, high_nl=_TRIM_HIGH)],
         f"{_SRC_PID}: schommelt rond 0 %, meestal tussen -10 en +10 %.", petrol_only=True)
      for key, pid, label in ((("stft_b1", 0x06, "Korte brandstofcorrectie bank 1")), ("ltft_b1", 0x07, "Lange brandstofcorrectie bank 1"),
                              ("stft_b2", 0x08, "Korte brandstofcorrectie bank 2"), ("ltft_b2", 0x09, "Lange brandstofcorrectie bank 2"))),
    # v3.2: three more entries, numbers copied from the "normaal" sentence of kb/_pid_texts.py (tests/kb/test_kb_ranges32.py pins that).
    _E("timing_advance", 0x0E, "Ontstekingsvervroeging", "°", [
        _R(["stationair", "opgewarmd"], 5, 20,
           low_nl="Stationair staat de ontsteking minder vroeg dan gebruikelijk. De computer neemt terug bij hitte of klopverbranding.",
           high_nl="Stationair staat de ontsteking vroeger dan gebruikelijk."),
    ], f"{_SRC_PID}: stationair ongeveer 5-20 graden.", petrol_only=True),
    _E("abs_load", 0x43, "Absolute belasting", "%", [
        _R(["stationair", "opgewarmd"], 15, 30,
           low_nl="Stationair is er minder lucht per slag dan gebruikelijk.",
           high_nl="Stationair is er meer lucht per slag dan gebruikelijk; een sterk belaste motor (airco, lichten) kan dit geven."),
    ], f"{_SRC_PID}: stationair 15-30 %.", petrol_only=True),
    _E("fuel_rate", 0x5E, "Brandstofverbruik motor", "L/u", [
        _R(["stationair", "opgewarmd"], 0.7, 1.5,
           low_nl="Stationair gebruikt de motor minder dan gebruikelijk.",
           high_nl="Stationair gebruikt de motor meer dan gebruikelijk; airco, lichten of een koude start kunnen dit tijdelijk verhogen."),
    ], f"{_SRC_PID}: stationair 0,7-1,5 L/u.", petrol_only=True),
    _E("ecu_voltage", 0x42, "Accu", "V", [
        _R(["draait"], 13.5, 14.7,
           low_nl=("De dynamo laadt minder dan gebruikelijk. Sommige auto's laden bewust minder als de accu vol is, dus één lage meting zegt weinig; "
                   "blijft het onder 13 V, laat de accu en dynamo nakijken."),
           high_nl="Dit is hoger dan gebruikelijk; blijft het boven 15 V, laat de laadregelaar nakijken."),
        _R(["motor_uit"], 12.4, 12.8,
           low_nl="Een rustende accu hoort rond 12,4 tot 12,8 V te staan. Lager kan een zwakke of net gebruikte accu zijn.",
           high_nl="Direct na een rit of lading kan de spanning even hoger staan; dit zakt vanzelf."),
    ], f"{_SRC_PID}: motor uit 12,4-12,8 V, motor aan 13,5-14,7 V (zelfde cijfers als het woordenlijst-item 'Accu'; kb.advice: laadspanning hangt af van de laadstrategie)."),
    # Values with a situation we cannot judge: no verdict, but a plain reason (shown instead of a made-up range).
    _E("dpf_temp", 0x7C, "Roetfiltertemperatuur", "°C", [], "kb.pids (PID 7C): normaal 150-400 °C, tijdens regeneratie 550-650 °C.",
       why_none_nl="Tijdens een regeneratie wordt het roetfilter bewust 550 tot 650 °C heet. Een hoge waarde is dan normaal en we weten niet of er nu een regeneratie bezig is."),
    _E("dpf_diff_pressure_b1", 0x7A, "Roetfilter drukverschil", "kPa", [], "kb.pids (PID 7A): enkele kPa stationair, hoog bij een vol filter.",
       why_none_nl="Er is geen vaste grens: de waarde stijgt als het filter vol roet zit en daalt na een regeneratie. Kijk naar het verloop, niet naar één getal."),
    _E("intake_temp", 0x0F, "Inlaatluchttemperatuur", "°C", [], "kb.pids (PID 0F): tussen buitentemperatuur en ongeveer 15-30 °C erboven.",
       why_none_nl="Dit hangt af van de buitentemperatuur, en die weten we niet altijd. Vergelijk met de buitentemperatuur: het hoort iets hoger te zijn."),
)}

# Derived / manufacturer keys that measure the same quantity as a PID.
ALIASES = {"afgeleid.accu": "ecu_voltage", "module_voltage": "ecu_voltage"}
BY_PID = {r["pid"]: r for r in RANGES.values() if r["pid"] is not None}


def range_for(key: str | None = None, pid: int | None = None) -> dict | None:
    """The range entry for a PID number or key (aliases allowed), else None."""
    if pid is not None and pid in BY_PID:
        return BY_PID[pid]
    if key:
        key = ALIASES.get(key, key)
        if key in RANGES:
            return RANGES[key]
    return None


def _fmt(v: float, unit: str) -> str:
    s = f"{v:.1f}".rstrip("0").rstrip(".").replace(".", ",") if abs(v - round(v)) > 1e-9 else str(int(round(v)))
    return f"{s} {unit}".strip()


def range_text(rule: dict, unit: str) -> str:
    lo, hi = rule.get("lo"), rule.get("hi")
    if lo is not None and hi is not None:
        return f"{_fmt(lo, '')} tot {_fmt(hi, unit)}"
    if hi is not None:
        return f"hoogstens {_fmt(hi, unit)}"
    return f"minstens {_fmt(lo, unit)}"


_CONTEXT_PHRASE = {
    ("draait", "opgewarmd"): "een warme motor",
    ("stationair", "opgewarmd"): "een warme motor in stationair",
    ("draait",): "een draaiende motor",
    ("motor_uit",): "een motor die uit staat (contact aan)",
}


def _context_nl(when: list[str]) -> str:
    """Plain words for the situation a rule applies to, e.g. 'een warme motor in stationair'."""
    return _CONTEXT_PHRASE.get(tuple(when)) or (" en ".join(STATE_NL[w] for w in when) if when else "elke situatie")


#: why a range for a plain petrol engine says nothing for another kind of car (the same sentences are in web/js/widgets.js)
PETROL_ONLY_WHY = {
    "diesel": "Deze richtwaarde geldt voor een benzinemotor. Bij een diesel ziet dit er anders uit, dus we oordelen niet.",
    "hybride": "Deze richtwaarde geldt voor een gewone benzinemotor. Bij een hybride staat de motor regelmatig stil of loopt hij anders, dus we oordelen niet.",
    "elektrisch": "Een elektrische auto heeft geen verbrandingsmotor, dus deze richtwaarde geldt niet.",
    "": "Deze richtwaarde geldt voor een benzinemotor en we weten niet zeker of dit een benzine of diesel is, dus we oordelen niet.",
}


def assess(key: str | None, value: Any, values: dict | None = None, *, pid: int | None = None, fuel: str | None = None) -> dict:
    """Plain verdict for one value.

    ``values``: the situation inputs, see :func:`context_states`. ``fuel``: "benzine" | "diesel" | "hybride" | "elektrisch" | None (unknown).
    Returns ``{verdict, label_nl, why_nl, range_nl, context_nl, direction, source_nl}``; ``verdict`` is "onbekend" unless a
    documented range applies to a known situation.
    """
    e = range_for(key, pid)
    out = {"verdict": ONBEKEND, "label_nl": VERDICT_TEXT[ONBEKEND], "why_nl": "", "range_nl": None, "context_nl": None,
           "direction": None, "source_nl": None}
    v = _num(value)
    if e is None:
        out["why_nl"] = "Hiervoor hebben we geen richtwaarde, dus we zeggen er niets over."
        return out
    out["source_nl"] = e["source_nl"]
    if v is None:
        out["why_nl"] = "Er is nog geen waarde."
        return out
    if not e["rules"]:
        out["why_nl"] = e["why_none_nl"] or "Hiervoor hebben we geen vaste richtwaarde."
        return out
    if e["petrol_only"] and fuel != "benzine":
        out["why_nl"] = PETROL_ONLY_WHY.get(fuel or "", PETROL_ONLY_WHY[""])
        return out
    states = context_states(values or {})
    rule = next((r for r in e["rules"] if all(w in states for w in r["when"])), None)
    if rule is None:
        first = e["rules"][0]
        known = "We weten nu niet of dat zo is." if not states else "Dat is nu niet het geval."
        out["context_nl"] = _context_nl(first["when"])
        out["range_nl"] = range_text(first, e["unit"])
        out["why_nl"] = f"De richtwaarde ({out['range_nl']}) geldt voor {out['context_nl']}. {known}"
        return out
    out["context_nl"] = _context_nl(rule["when"])
    out["range_nl"] = range_text(rule, e["unit"])
    lo, hi = rule["lo"], rule["hi"]
    if lo is not None and v < lo:
        out.update(verdict=AFWIJKEND, direction="laag")
    elif hi is not None and v > hi:
        out.update(verdict=AFWIJKEND, direction="hoog")
    else:
        out["verdict"] = rule["inside"]
    out["label_nl"] = VERDICT_TEXT[out["verdict"]]
    if out["verdict"] == AFWIJKEND:
        side = rule["low_nl"] if out["direction"] == "laag" else rule["high_nl"]
        out["why_nl"] = (f"Richtwaarde {out['range_nl']} voor {out['context_nl']}. Dit is {'lager' if out['direction'] == 'laag' else 'hoger'}. "
                         f"{side} Een richtwaarde is geen grens van de fabrikant: licht afwijken hoeft niets te betekenen.").replace("  ", " ")
    elif out["verdict"] == NORMAAL:
        out["why_nl"] = f"Binnen de richtwaarde ({out['range_nl']}) voor {out['context_nl']}. {rule['note_nl']}".strip()
    else:
        out["why_nl"] = f"{rule['note_nl']} Daarom zeggen we nog niet of dit normaal is.".strip()
    return out


def all_ranges() -> list[dict]:
    """JSON-ready list of every range entry (also served by ``GET /api/kb/understanding``)."""
    return [dict(r) for r in RANGES.values()]


def pid_entry(pid: int) -> dict | None:
    """The entry for ``/api/pids`` (additive field ``ranges``); None when this PID has no documented range."""
    e = BY_PID.get(pid)
    return dict(e) if e else None
