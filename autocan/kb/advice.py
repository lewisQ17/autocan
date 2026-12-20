"""Dutch (nl-BE) driving advice: thresholds, event texts and trip tips ("wat had beter gekund").

Pure data and string functions, no I/O. The thresholds are rules of thumb for a modern turbo petrol engine, NOT
manufacturer limits; the texts say "richtwaarde" where it matters. Nothing here has been verified on a real car.

Threshold sources (checked 2026-11):
* Hard acceleration / braking: fleet-telematics defaults for passenger cars are about 0.37 g (3.6 m/s2) accelerating and
  0.38 g (3.7 m/s2) braking (GPS Insight "Defining Thresholds for Your Fleet", https://help.gpsinsight.com/best-practice/
  defining-thresholds-for-your-fleet/); Geotab's least sensitive defaults are 0.43 g / 0.61 g
  (https://www.geotab.com/blog/what-is-g-force/). We use the sensitive end of the commonly used range.
* Battery: ~9.6 V minimum under load at 21 degC is the usual load-test pass line (e.g. https://open-exam-prep.com
  battery/starting/charging study guide); a rested healthy 12 V lead-acid battery reads ~12.6-12.9 V.
  Charging voltage varies with ECU strategy (smart alternator), so low readings are phrased as "let op", not as a fault.
* Fuel: stoichiometric air-fuel ratio 14.7 (E0 petrol) and about 14.1 for E10 (ethanol lowers it), 14.5 for diesel;
  densities ~745-750 g/l petrol, ~832 g/l diesel (Wikipedia "Air-fuel ratio"/"Gasoline"); estimates are labelled "schatting".
* Low-speed pre-ignition (LSPI) in direct-injection turbo engines is associated with high load at low rpm, which is why
  "lugging" is flagged for this engine type.
"""
from __future__ import annotations

from typing import Any, Callable

# ---- thresholds (used by session/drive.py) --------------------------------------------------------------------------
HARD_ACCEL_MS2 = 3.5
HARD_BRAKE_MS2 = -3.7
FIRM_ACCEL_MS2 = 2.0            # "stevig" (counted in the calm-score, no event)
COOLANT_COLD_C = 70.0           # below this the engine counts as cold in the trip statistics ("koude motor"); any engine with a coolant temperature
COLD_EVENT_C = 60.0             # cold-engine-too-hard event below this coolant temperature
COLD_EVENT_RPM = 3500.0
COLD_EVENT_PEDAL = 80.0
LUGGING_RPM = 1300.0
LUGGING_LOAD = 70.0
LUGGING_MIN_SPEED = 20.0
OVERREV_RPM = 6000.0
OVERHEAT_WARN_C = 108.0
OVERHEAT_DANGER_C = 115.0
OIL_WARN_C = 145.0
LOW_VOLT_WARN = 12.6            # engine running
LOW_VOLT_DANGER = 12.0
TRIM_WARN = 15.0                # % (short + long term, bank 1)
TRIM_DANGER = 25.0
BOOST_LOW_MAP_KPA = 140.0       # absolute MAP at full pedal and >= 3000 rpm
BOOST_LOW_PEDAL = 85.0
BOOST_LOW_RPM = 3000.0
KNOCK_EVENT = 0.6
LONG_IDLE_S = 180.0
HIGH_SPEED_KMH = 130.0
HIGH_RPM_SHARE = 3500.0         # rpm above this counts as "hoog toerental" in the economy score
ECO_IDLE_SHARE = 0.10
MIN_SCORE_KM = 1.0
MIN_SCORE_S = 90.0

SEVERITIES = ("info", "let op", "ernstig")
SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}


def n(v: Any, dec: int = 0, unit: str = "") -> str:
    """Dutch number text (decimal comma). Unknown (None / not a number) gives a dash, never a made-up number."""
    if isinstance(v, bool) or v is None:
        return "–"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "–"
    if f != f or f in (float("inf"), float("-inf")):
        return "–"
    s = str(int(round(f))) if dec <= 0 else f"{f:.{dec}f}".replace(".", ",")
    return f"{s} {unit}".rstrip() if unit else s


def _g(values: dict, k: str) -> Any:
    return values.get(k)


# ---- event texts ------------------------------------------------------------------------------------------------------
# Each builder returns (severity, title_nl, advice_nl) from the numbers measured at the moment of the event.
def _koud_hard(v: dict) -> tuple[str, str, str]:
    return ("let op", "Koude motor te hard belast",
            f"Je gaf veel gas of hoge toeren ({n(_g(v, 'rpm'), 0, 'tpm')}, gaspedaal {n(_g(v, 'pedal'), 0, '%')}) terwijl de "
            f"koelvloeistof pas {n(_g(v, 'coolant'), 0, '°C')} was. Koude olie smeert minder goed. Wacht met hard rijden tot "
            "de koelvloeistof rond 80 °C is en hou tot dan het toerental onder ongeveer 3000 tpm (richtwaarde).")


def _lugging(v: dict) -> tuple[str, str, str]:
    return ("let op", "Te lage toeren bij veel gas (lugging)",
            f"De motor draaide maar {n(_g(v, 'rpm'), 0, 'tpm')} bij {n(_g(v, 'load'), 0, '%')} belasting. Zo'n lage toeren met "
            "veel gas is zwaar voor een turbomotor (kans op onregelmatige verbranding). Laat de automaat terugschakelen "
            "(iets steviger gas of de paddle links) of geef minder gas.")


def _hard_optrekken(v: dict) -> tuple[str, str, str]:
    return ("info", "Hard opgetrokken",
            f"Optrekken met ongeveer {n(_g(v, 'accel'), 1, 'm/s²')}. Flink optrekken kost veel brandstof en slijtage. "
            "Geef geleidelijk gas en laat de automaat vroeg doorschakelen; dat is zachter voor de aandrijving en "
            "zuiniger.")


def _hard_remmen(v: dict) -> tuple[str, str, str]:
    return ("info", "Hard geremd",
            f"Remmen met ongeveer {n(abs(_g(v, 'accel')) if isinstance(_g(v, 'accel'), (int, float)) else None, 1, 'm/s²')}. "
            "Kijk verder vooruit en laat de auto eerst uitrollen: dat spaart remmen en brandstof, en het is veiliger voor "
            "wie achter je rijdt.")


def _overtoeren(v: dict) -> tuple[str, str, str]:
    return ("let op", "Overtoeren",
            f"Toerental {n(_g(v, 'rpm'), 0, 'tpm')}, vlak bij de begrenzer (ongeveer 6200 tpm volgens één bron). Schakel "
            "eerder op; bij handmatig schakelen niet terugschakelen naar een te lage versnelling bij hoge snelheid.")


def _oververhitting(v: dict) -> tuple[str, str, str]:
    c = _g(v, "coolant")
    sev = "ernstig" if isinstance(c, (int, float)) and c >= OVERHEAT_DANGER_C else "let op"
    base = (f"Koelvloeistof {n(c, 0, '°C')}. ")
    if sev == "ernstig":
        return (sev, "Motor te heet",
                base + "Zet de auto veilig stil en laat de motor afkoelen voor je verder rijdt. Open de dop van het "
                       "koelsysteem nooit als de motor heet is. Controleer het koelvloeistofpeil en laat het koelsysteem nakijken.")
    return (sev, "Motortemperatuur hoog",
            base + "Neem gas terug en rijd rustiger tot de temperatuur zakt. Blijft het hoog, laat het koelsysteem "
                   "(peil, ventilator, thermostaat) nakijken.")


def _olie_heet(v: dict) -> tuple[str, str, str]:
    return ("let op", "Olietemperatuur hoog",
            f"Olie {n(_g(v, 'oil'), 0, '°C')}. Rijd rustiger of laat de motor even uitlopen zonder hoge belasting; "
            "lang heet rijden verouderd de olie sneller.")


def _lage_spanning(v: dict) -> tuple[str, str, str]:
    u = _g(v, "volts")
    sev = "ernstig" if isinstance(u, (int, float)) and u < LOW_VOLT_DANGER else "let op"
    return (sev, "Lage laadspanning",
            f"Bij draaiende motor was de boordspanning {n(u, 1, 'V')}. Normaal is ongeveer 13,5 tot 14,8 V; auto's met "
            "een slimme dynamo laten de spanning soms even zakken om brandstof te sparen. Blijft het onder 12,6 V "
            "terwijl de motor draait, laat dan de accu en de dynamo testen.")


def _brandstofcorrectie(v: dict) -> tuple[str, str, str]:
    t = _g(v, "trim")
    pos = isinstance(t, (int, float)) and t > 0
    sev = "ernstig" if isinstance(t, (int, float)) and abs(t) >= TRIM_DANGER else "let op"
    what = ("De motor geeft extra brandstof om het mengsel te corrigeren (mengsel te arm: bv. valse lucht, lek "
            "in inlaat, te lage brandstofdruk)." if pos else
            "De motor haalt brandstof weg om het mengsel te corrigeren (mengsel te rijk: bv. vuile of defecte "
            "injector, verkeerde sensorwaarde).")
    return (sev, "Brandstofcorrectie buiten bereik",
            f"Totale correctie {n(t, 0, '%')} (kort {n(_g(v, 'stft'), 0, '%')}, lang {n(_g(v, 'ltft'), 0, '%')}). {what} "
            "Laat de foutcodes uitlezen als dit blijft terugkomen.")


def _weinig_turbo(v: dict) -> tuple[str, str, str]:
    return ("let op", "Te weinig turbodruk",
            f"Bij vol gas en {n(_g(v, 'rpm'), 0, 'tpm')} bleef de inlaatdruk op {n(_g(v, 'map'), 0, 'kPa')} "
            "(een gezonde turbo haalt hier veel meer). Mogelijke oorzaken: lek in de persleiding, wastegate of "
            "drukregeling, vuil luchtfilter. Het kan ook tijdelijk beperkt vermogen zijn; laat het bij herhaling nakijken.")


def _klop(v: dict) -> tuple[str, str, str]:
    return ("let op", "Mogelijke klop (indirecte aanwijzing)",
            f"De ontsteking werd {n(_g(v, 'retard'), 1, '°')} teruggenomen onder belasting. Dit is een INDIRECTE "
            "aanwijzing: standaard-OBD meldt geen echte klop, en schakelen of hitte geven soms hetzelfde beeld. Tank "
            "indien mogelijk hoogwaardiger brandstof (98), vermijd lage toeren met veel gas en let op of het "
            "herhaaldelijk gebeurt.")


def _lang_stationair(v: dict) -> tuple[str, str, str]:
    return ("info", "Lang stationair gedraaid",
            f"De motor draaide {n((_g(v, 'seconds') or 0) / 60.0, 0, 'min')} stil. Zet de motor uit bij wachten langer dan "
            "ongeveer een minuut; stationair draaien kost brandstof en geeft niets terug.")


def _hoge_snelheid(v: dict) -> tuple[str, str, str]:
    return ("info", "Hoge snelheid",
            f"Je reed {n(_g(v, 'speed'), 0, 'km/u')} aanhoudend. De luchtweerstand (en dus het verbruik) stijgt snel "
            "met het kwadraat van de snelheid: 120 in plaats van 140 km/u scheelt ongeveer een kwart aan "
            "luchtweerstand (rekenregel, geen meting).")


def _koude_rit(v: dict) -> tuple[str, str, str]:
    return ("info", "Motor nooit warm geworden",
            f"Deze rit duurde {n((_g(v, 'seconds') or 0) / 60.0, 0, 'min')} en de koelvloeistof bleef onder "
            f"{n(_g(v, 'max_coolant'), 0, '°C')}. Korte ritten met een koude motor geven meer slijtage, meer "
            "verbruik en condens in olie en uitlaat. Combineer korte ritjes of rijd af en toe een langere rit.")


BUILDERS: dict[str, Callable[[dict], tuple[str, str, str]]] = {
    "koud_hard": _koud_hard, "lugging": _lugging, "hard_optrekken": _hard_optrekken, "hard_remmen": _hard_remmen,
    "overtoeren": _overtoeren, "oververhitting": _oververhitting, "olie_heet": _olie_heet,
    "lage_laadspanning": _lage_spanning, "brandstofcorrectie": _brandstofcorrectie, "weinig_turbodruk": _weinig_turbo,
    "klop_mogelijk": _klop, "lang_stationair": _lang_stationair, "hoge_snelheid": _hoge_snelheid, "koude_rit": _koude_rit,
}


def build_event(kind: str, values: dict | None = None) -> dict:
    """{kind, severity, title_nl, advice_nl} for an event kind and the numbers measured at that moment."""
    v = dict(values or {})
    fn = BUILDERS.get(kind)
    if fn is None:
        return {"kind": kind, "severity": "info", "title_nl": kind.replace("_", " ").capitalize(), "advice_nl": ""}
    sev, title, advice = fn(v)
    return {"kind": kind, "severity": sev, "title_nl": title, "advice_nl": advice}


# ---- score explanation --------------------------------------------------------------------------------------------------
SCORE_WEIGHTS = {"rustig": 0.35, "motor_zorg": 0.40, "zuinig": 0.25}
SCORE_NAMES = {"rustig": "Rustig rijden", "motor_zorg": "Zorg voor de motor", "zuinig": "Zuinig rijden"}
SCORE_INTRO_NL = ("De score start voor elk onderdeel op 100 en trekt punten af voor concrete dingen die gebeurden in de rit. "
                  "Het totaal is een gewogen gemiddelde (rustig 35 %, motorzorg 40 %, zuinig 25 %). Het is een "
                  "richtlijn, geen meting van veilig rijden.")


def tips_from_stats(stats: dict) -> list[tuple[int, str]]:
    """Extra tips from trip statistics as (priority, text); higher priority first. Unknown stats give no tip."""
    out: list[tuple[int, str]] = []
    idle = stats.get("idle_share")
    if isinstance(idle, (int, float)) and idle >= 0.15:
        out.append((6, f"{n(idle * 100, 0, '%')} van de rit stond de motor stil te draaien. Motor uit bij langer wachten bespaart "
                       "direct brandstof."))
    cold = stats.get("cold_share")
    if isinstance(cold, (int, float)) and cold >= 0.5 and (stats.get("duration_s") or 0) < 15 * 60:
        out.append((5, "Het grootste deel van de rit reed je met een koude motor. Dit is de slechtste situatie voor "
                       "slijtage en verbruik; neem waar mogelijk de langere rit of combineer ritjes."))
    fast = stats.get("fast_share")
    if isinstance(fast, (int, float)) and fast >= 0.1:
        out.append((4, f"{n(fast * 100, 0, '%')} van de tijd reed je sneller dan {n(HIGH_SPEED_KMH, 0, 'km/u')}. Elke 10 km/u minder "
                       "scheelt merkbaar in verbruik."))
    hi = stats.get("high_rpm_share")
    if isinstance(hi, (int, float)) and hi >= 0.15:
        out.append((4, "Je reed vaak op hoog toerental. Eerder opschakelen (rond 2000 tot 2500 tpm bij licht gas) "
                       "verlaagt verbruik en geluid."))
    l100 = stats.get("l100")
    if isinstance(l100, (int, float)) and l100 > 11:
        out.append((3, f"Geschat verbruik {n(l100, 1, 'l/100 km')}. Stadsritten en korte ritten geven dit snel; "
                       "rustig optrekken en anticiperen drukt het."))
    return sorted(out, key=lambda x: -x[0])
