"""What kind of car is this, and what does AutoCAN really know about it? Make-neutral: no make is the default.

Two layers:

* :func:`traits` (cheap, pure, from the last scan): the make, the kind of drive (petrol/diesel/hybrid/electric, read from what the
  car itself answers to OBD PID 51), and *which values this car actually answered*. The screens build their gauges from it: a
  car that never gave an engine speed gets no engine-speed gauge, an electric car no coolant tile. Unknown stays unknown: before
  a scan every ``has`` entry is ``None`` and the screens keep their general layout.
* :func:`knowledge` (``GET /api/car``): per area (extra values, CAN files, trouble-code explanations, functions) what is in
  the repository for this make, in plain Dutch, including an honest "nothing for your make yet, this still works" line. Nothing
  here has been tried on a real car.

Every number comes from a data file in the repository (OBDb signal sets, opendbc, DTC packs, function recipes); nothing is
invented. Which makes have data in which area is looked up in those files, not written down here.
"""
from __future__ import annotations

import logging
import re
from typing import Any

log = logging.getLogger("autocan.session.carinfo")

#: values the screens ask for, as keys of the scan result (`vehicle.values[].key`, kb/pids.py) -> short name used by the UI
ASKED = {
    "rpm": "rpm", "speed": "speed", "coolant_temp": "coolant", "oil_temp": "oil", "intake_temp": "intake", "fuel_level": "fuel_level",
    "map": "map", "timing_advance": "timing", "engine_load": "load", "throttle": "throttle", "ecu_voltage": "voltage",
    "maf": "maf", "baro": "baro", "hybrid_batt_life": "hv_battery", "fuel_rate": "fuel_rate", "odometer": "odometer",
    "ambient_temp": "ambient", "lambda_s1": "lambda", "lambda_commanded": "lambda", "gear_ratio": "gear",
}

_HYBRID = re.compile(r"hybride|tweebrandstof op elektriciteit", re.I)


def _text_of(values: list[dict], key: str) -> str | None:
    for v in values:
        if isinstance(v, dict) and v.get("key") == key and isinstance(v.get("text"), str):
            return v["text"]
    return None


def powertrain_of(fuel_text: str | None, engine_type: str | None = None) -> tuple[str | None, str | None]:
    """(``ice`` | ``hybrid`` | ``ev`` | None, fuel word) from the car's own PID 51 answer ("Benzine", "Hybride benzine", "Elektrisch")."""
    t = (fuel_text or "").strip()
    low = t.lower()
    if not low or low.startswith("niet beschikbaar") or low.startswith("gereserveerd"):
        return None, None
    if low == "elektrisch":
        return "ev", "elektrisch"
    if _HYBRID.search(low):
        if "diesel" in low:
            return "hybrid", "diesel"
        return "hybrid", "benzine" if "benzine" in low or "elektrisch en verbrandingsmotor" not in low else None
    if "diesel" in low:
        return "ice", "diesel"
    if "benzine" in low:
        return "ice", "benzine"
    if any(w in low for w in ("lpg", "cng", "aardgas", "propaan", "ethanol", "methanol")):
        return "ice", low.split()[0]
    return None, None


POWERTRAIN_NL = {"ice": "verbrandingsmotor", "hybrid": "hybride", "ev": "elektrisch"}


def traits(vehicle: dict | None) -> dict:
    """The make-neutral facts of the car from the last scan. Everything unknown is ``None``, never a guess."""
    v = vehicle if isinstance(vehicle, dict) else {}
    info = v.get("vin_info") if isinstance(v.get("vin_info"), dict) else {}
    values = [x for x in (v.get("values") or []) if isinstance(x, dict)]
    scanned = bool(v) and bool(values)
    keys = {x.get("key") for x in values}
    powertrain, fuel = powertrain_of(_text_of(values, "fuel_type"), _text_of(values, "engine_type"))
    has: dict[str, bool | None] = {}
    for name in set(ASKED.values()):
        has[name] = any(k in keys for k, n in ASKED.items() if n == name) if scanned else None
    if powertrain == "ev":                      # an electric car has no engine speed, coolant loop, fuel or intake air to report
        for name in ("rpm", "coolant", "oil", "intake", "fuel_level", "map", "timing", "maf", "lambda", "fuel_rate", "gear"):
            has[name] = False
    # An electric car often answers no fuel type at all. When the scan got NO engine value (no speed-of-engine, coolant, intake pressure,
    # air flow) but did get the level of a big battery, that fits an electric car; it is a likelihood, never stated as a fact.
    engine_values = any(has.get(n) for n in ("rpm", "coolant", "map", "maf", "fuel_level", "timing", "intake"))
    likely_ev = bool(scanned and powertrain is None and not engine_values and has.get("hv_battery"))
    return {"scanned": scanned, "likely_ev": likely_ev, "make": info.get("manufacturer") or None, "model": info.get("model") or None,
            "year": info.get("model_year") if isinstance(info.get("model_year"), int) else None,
            "powertrain": powertrain, "powertrain_nl": POWERTRAIN_NL.get(powertrain or ""), "fuel": fuel,
            "has": has, "answers": sorted(k for k in keys if isinstance(k, str))}


# ---- knowledge per area ---------------------------------------------------------------------------------------------
def _dbc_makes() -> dict[str, list[str]]:
    """Bundled opendbc files by make word, from the file names ("toyota_prius_2010_pt" -> toyota). No file names a make it is not."""
    from ..vehicles import dbcs
    out: dict[str, list[str]] = {}
    for item in dbcs.catalog():
        name = item["name"].lower().removesuffix(".dbc")
        word = re.split(r"[_\-]", name)[0]
        word = {"vw": "volkswagen", "gm": "gm", "fca": "fca", "luxgen": "luxgen"}.get(word, word)
        out.setdefault(word, []).append(item["name"].removesuffix(".dbc"))
    return out


def _make_words(make: str | None) -> set[str]:
    words = {w for w in re.split(r"[^a-z]+", (make or "").lower()) if w}      # "Mercedes-Benz" -> mercedes, benz
    if "volkswagen" in words:
        words.add("vw")
    if "alfa" in words:
        words.add("fca")                                    # the one FCA file in the bundle is Alfa Romeo's platform
    if {"chrysler", "dodge", "jeep", "ram", "fiat"} & words:
        words |= {"chrysler", "fca"}                        # same group: related platforms, said so in the text
    if {"chevrolet", "gmc", "buick", "cadillac"} & words:
        words.add("gm")
    return words


def dbc_files_for(make: str | None) -> list[str]:
    """Names of bundled CAN description files whose name starts with this make (or with its group). May be empty."""
    if not make:
        return []
    by = _dbc_makes()
    names: list[str] = []
    for w in sorted(_make_words(make)):
        names += by.get(w, [])
    return sorted(set(names))


def _nl(n: Any) -> str:
    """9342 -> "9.342": one way to write a count on every screen (the same grouping as names.js countNum)."""
    return f"{n:,}".replace(",", ".") if isinstance(n, int) and not isinstance(n, bool) else str(n)


def _plural(n: int, one: str, many: str) -> str:
    return f"{_nl(n)} {one if n == 1 else many}"


def _row(key: str, title: str, state: str, text: str, **extra: Any) -> dict:
    return {"key": key, "title_nl": title, "state": state, "text_nl": text, **extra}


def knowledge(session: Any, app: Any = None) -> dict:
    """The full picture for ``GET /api/car``. Never raises: an area that cannot be read is reported as unknown."""
    t = traits(getattr(session, "vehicle", None))
    make = t["make"]
    name = make or "je auto"
    rows: list[dict] = []

    # 1. the standard part: works for every make
    rows.append(_row("standaard", "Standaard foutcodes en waarden", "ja",
                     "Voor elke auto die de Europese OBD-norm volgt kan AutoCAN foutcodes lezen en de gewone waarden tonen "
                     "(snelheid, temperatuur, accu en wat de auto verder meldt). Dit hoeft niet per merk uitgezocht te zijn."))

    # 2. extra values (OBDb signal sets)
    profile: dict = {}
    try:
        profile = session.vehicles.profile_json() if getattr(session, "vehicles", None) is not None else {}
    except Exception:  # noqa: BLE001 - one area failing never hides the others
        log.exception("profiel niet leesbaar voor /api/car")
    chain = [c for c in (profile.get("source_chain") or []) if isinstance(c, dict)]
    model_n = sum(int(c.get("commands") or 0) for c in chain if c.get("kind") in ("obdb_model", "model_engine"))
    make_n = sum(int(c.get("commands") or 0) for c in chain if c.get("kind") == "obdb_make")
    # the same counts the Live screen quotes (values that are not already in the normal OBD list), plus what the research found
    vals: dict = {}
    try:
        vals = session.vehicles.values(limit=1) if getattr(session, "vehicles", None) is not None else {}
    except Exception:  # noqa: BLE001
        log.exception("fabrikantswaarden niet leesbaar voor /api/car")
    known, got, probed = vals.get("extra_total"), vals.get("extra_answered"), bool(vals.get("probed"))
    if not make:
        rows.append(_row("waarden", "Extra waarden van het merk", "onbekend", "Zodra de auto gelezen is (Thuis, Scan), zien we welke extra waarden we voor het merk kennen."))
    elif (model_n or make_n) and probed and isinstance(known, int):
        which = "voor jouw model" if model_n else f"die bij {name} horen"
        if got:
            rows.append(_row("waarden", "Extra waarden van het merk", "ja", f"Onderzoek gedaan: jouw auto geeft {_plural(got, 'extra waarde', 'extra waarden')} door, "
                             f"van de {known} die we {which} kennen (uit de open lijst van OBDb). Die staan bij Alle waarden onder 'Waarden van de fabrikant'.", count=got))
        else:
            rows.append(_row("waarden", "Extra waarden van het merk", "nee", f"Onderzoek gedaan: van de {known} extra waarden die we {which} kennen (uit de open lijst van OBDb) "
                             "geeft jouw auto er geen door. Dat is geen fout: de standaardwaarden werken wel, en meer is er via de OBD-poort dan niet te lezen.", count=0))
    elif model_n:
        rows.append(_row("waarden", "Extra waarden van het merk", "ja", f"{_plural(known if isinstance(known, int) else model_n, 'extra waarde', 'extra waarden')} voor jouw model, uit de open lijst van OBDb. "
                         "Of jouw auto ze echt geeft, zie je pas na 'Onderzoek mijn auto' bij Ontdekken.", count=model_n))
    elif make_n:
        rows.append(_row("waarden", "Extra waarden van het merk", "beperkt", f"{_plural(known if isinstance(known, int) else make_n, 'extra waarde', 'extra waarden')} die bij {name} horen, uit de open lijst van OBDb, "
                         "maar nog niet voor jouw model. Welke jouw auto echt geeft, zie je na 'Onderzoek mijn auto' bij Ontdekken.", count=make_n))
    else:
        rows.append(_row("waarden", "Extra waarden van het merk", "nee", f"Voor {name} hebben we geen extra waarden. Alleen de standaardwaarden van de OBD-poort; die werken wel.", count=0))

    # 3. CAN description file
    files = dbc_files_for(make)
    matched = None
    try:
        for m in (session.decode.status().get("dbc") or []):
            if isinstance(m, dict):
                matched = m
                break
    except Exception:  # noqa: BLE001
        log.exception("decodeer-status niet leesbaar voor /api/car")
    if matched:
        rows.append(_row("can", "Berichten op de auto ontcijferen", "ja",
                         f"Op de bus is het bestand '{matched.get('name')}' herkend: {matched.get('ids_matched')} van de {matched.get('ids_seen')} soorten berichten komen erin voor. "
                         "Dat zegt dat de berichten er ook in staan, niet dat elke schaal klopt.", file=matched.get("name")))
    elif files:
        rows.append(_row("can", "Berichten op de auto ontcijferen", "beperkt",
                         f"AutoCAN heeft {_plural(len(files), 'bestand', 'bestanden')} van auto's van dezelfde fabrikant (soms van een ander model). Zet 'meekijken' aan (Ontdekken); dan blijkt of er één past bij jouw auto. "
                         "Past er geen, dan zoekt AutoCAN zelf uit welke berichten er veranderen.", files=files[:6]))
    else:
        rows.append(_row("can", "Berichten op de auto ontcijferen", "beperkt" if make else "onbekend",
                         (f"Er zit geen bestand met de naam van {name} in AutoCAN, maar auto's van verschillende merken delen soms een bestand. " if make else "") +
                         "Zet 'meekijken' aan (Ontdekken): AutoCAN zoekt dan een bestand dat past, en anders zelf uit welke berichten er veranderen "
                         "en of er zo een snelheid of toerental in zit. Dat lukt niet altijd.", files=[]))

    # 4. explanations of trouble codes
    from ..kb import dtc as kb_dtc
    from ..kb import dtc_packs
    generic = kb_dtc.count_generic()
    make_codes = dtc_packs._make_key(make) is not None
    stats = dtc_packs.stats()
    if make_codes:
        rows.append(_row("codes", "Foutcodes uitgelegd", "ja",
                         f"Uitleg in gewone taal voor {_nl(generic)} standaard-foutcodes, plus {_nl(stats['fca_codes'])} merkcodes voor {name} uit een open lijst (Engelse titels, automatisch vertaald)."))
    else:
        rows.append(_row("codes", "Foutcodes uitgelegd", "beperkt" if make else "ja",
                         f"Uitleg in gewone taal voor {_nl(generic)} standaard-foutcodes. "
                         + (f"Voor de merkcodes van {name} (de P1xxx-, B-, C- en U-codes) hebben we geen lijst; zo'n code toont AutoCAN dan met wat de algemene lijst ervan weet, "
                            "en zegt erbij als niemand weet wat de fabrikant ermee bedoelt." if make else
                            "Voor merkcodes (P1xxx, B, C, U) hangt het van het merk af; zodra de auto gelezen is, staat hier wat er voor jouw merk is.")))

    # 5. functions
    fn: dict = {}
    try:
        from ..functions.routes import FUNCTIONS_KEY
        mgr = app[FUNCTIONS_KEY] if app is not None and FUNCTIONS_KEY in app else None
        fn = mgr.list_functions(human=True) if mgr is not None else {}
    except Exception:  # noqa: BLE001
        log.exception("functies niet leesbaar voor /api/car")
    items = [i for i in (fn.get("items") or []) if isinstance(i, dict)]
    tools = sorted({str(x.get("tool_nl")) for x in (fn.get("tools") or []) if isinstance(x, dict) and x.get("tool_nl")})
    reads = bool(fn.get("reads_in_car"))
    if items and reads:
        rows.append(_row("functies", "Functies aanzetten", "ja",
                         f"{_plural(len(items), 'functie', 'functies')} gevonden voor {name}, met waar de beschrijving vandaan komt en hoe je het doet"
                         + (f" (met {', '.join(tools)})." if tools else ".") + " Of een functie nu aan of uit staat, weten we pas na een uitlezing van de auto.", count=len(items)))
    elif items:
        rows.append(_row("functies", "Uitleg over functies", "beperkt",
                         f"{_plural(len(items), 'functie', 'functies')} beschreven voor {name}, elk met bron en risico. AutoCAN kan voor dit merk zelf niets uitlezen of aanzetten: "
                         + (f"dat doe je met {' of '.join(tools)}." if tools else "dat doe je met het programma dat bij je merk hoort."), count=len(items)))
    else:
        rows.append(_row("functies", "Functies aanzetten", "nee" if make else "onbekend",
                         (f"Voor {name} hebben we nog geen kant-en-klare recepten. " if make else "") +
                         "Je kunt wel een uitlezing van een ander programma plakken; AutoCAN laat dan per byte zien wat erin staat. Meer doet AutoCAN hier niet zonder bron.", count=0))

    # 6. what is different for this kind of drive
    notes: list[str] = []
    if t["powertrain"] == "ev":
        notes.append("Elektrische auto: er is geen motortoerental, koelvloeistof van een motor, brandstofpeil of uitlaat. AutoCAN toont die dingen dan ook niet en geeft er geen oordeel over.")
    elif t["likely_ev"]:
        notes.append("Deze auto geeft geen motorwaarden door (geen toerental, koelvloeistof of brandstofpeil), wel het niveau van een grote accu. Dat past bij een elektrische auto. "
                     "Zeker weten we het niet, want de auto meldt zijn brandstoftype niet. AutoCAN toont geen motormeters en geeft er geen oordeel over.")
    elif t["powertrain"] == "hybrid":
        notes.append("Hybride: de benzinemotor staat regelmatig uit tijdens het rijden. Een toerental van 0 is dan normaal en geen storing.")
    elif t["fuel"] == "diesel":
        notes.append("Diesel: er is geen ontstekingstijdstip en geen klopindicatie. Het roetfilter wordt apart getoond.")
    missing = [lab for name_, lab in (("rpm", "toerental"), ("coolant", "koelvloeistoftemperatuur"), ("fuel_level", "brandstofpeil"), ("oil", "olietemperatuur")) if t["has"].get(name_) is False]
    if t["scanned"] and missing and t["powertrain"] != "ev" and not t["likely_ev"]:
        notes.append("Deze auto geeft via de OBD-poort niet door: " + ", ".join(missing) + ". AutoCAN laat die dingen weg in plaats van er een streepje te zetten.")

    extra = [r["title_nl"].lower() for r in rows if r["key"] != "standaard" and r["state"] in ("ja", "beperkt")]
    if make and extra:
        summary = f"Voor jouw {make} kent AutoCAN: " + "; ".join(extra) + "."
    elif make:
        summary = f"Voor jouw {make} kent AutoCAN alleen de standaardwaarden en standaardfoutcodes. Die werken wel, ze zijn voor elk merk hetzelfde."
    else:
        summary = "Lees eerst je auto (Thuis, Scan). Dan zien we hier wat AutoCAN over jouw merk weet."
    return {"traits": t, "make": make, "model": t["model"], "year": t["year"], "rows": rows, "notes_nl": notes, "summary_nl": summary,
            "disclaimer_nl": "Alles komt uit open lijsten en eigenaarsverhalen en is nog nooit op een echte auto geprobeerd door AutoCAN."}
