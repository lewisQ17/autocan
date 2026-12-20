"""What the scripts added in v3.2 really DO: each is replayed against a fabricated signal timeline with the engine's own dry run
(which transmits nothing). All values are invented; this proves the logic of the scripts, not anything about a real car.

Also pins the rules every new script must keep: it parses, has a description, a known category, at least one source line (`# bron:`),
reads or notifies only (no `doe`), and every DBC signal it names exists in a bundled database."""
import gzip
import re
from pathlib import Path

import pytest

from autocan.script import dry_run, lint, parse, timeline_from_samples
from autocan.script.library import Library
from autocan.script.library.header import CATEGORY_IDS

LIB = Library()
NEW = sorted(p.stem for p in (Path(__file__).resolve().parents[2] / "autocan/script/library/scripts").glob("*.script")
             if p.stem not in {
                 "accu-logboek", "accu-zwak-bij-stilstand", "achterruitverwarming-bij-kou", "airco-bij-warm-weer", "brandstofcorrectie-ver-weg",
                 "eigen-snelheidsgrens", "elke-rit-opnemen", "ethanol-in-de-tank", "hard-optrekken-markeren", "hard-optrekken", "hard-remmen",
                 "ijsgevaar", "inlaatlucht-te-warm", "katalysator-code", "katalysator-te-heet", "koude-motor-rustig", "laadspanning-te-hoog",
                 "laadspanning-te-laag", "lage-toeren-zware-last", "lang-op-volle-kracht", "lang-stationair", "markeren-bij-hard-remmen",
                 "misfire-code", "mogelijke-klop", "motor-te-warm", "motor-wordt-niet-warm", "motorlampje-kilometers", "nieuwe-foutcode",
                 "nul-naar-honderd", "olietemperatuur-bewaken", "opname-bij-foutcode", "opname-bij-hoge-temperatuur", "opname-bij-lage-accuspanning",
                 "opname-bij-sportief-rijden", "pauze-herinnering", "pit-in-temperaturen", "recent-gewist", "rit-samenvatting-logboek",
                 "rit-start-welkom", "spiegels-inklappen-na-stoppen", "spiegels-omlaag-bij-achteruit", "spiegels-uitklappen-bij-starten",
                 "startspanning-meten", "stationair-kosten", "stoelverwarming-bij-kou", "stuurverwarming-bij-kou", "tank-bijna-leeg",
                 "te-arm-te-rijk-code", "toeren-te-hoog", "topsnelheid-van-de-rit", "track-logboek", "turbo-piek-markeren", "verbruik-logboek",
                 "verbruik-te-hoog", "vol-gas-koude-motor", "zacht-gas-geven"})


def run(sid, rows=(), events=()):
    return dry_run(parse(LIB.get(sid).text), timeline_from_samples(rows) + list(events))


def steady(duration, step=1.0, calm=None, **vals):
    """Samples every `step` s. With `calm`, the first 3 s carry those values (an `als` script reacts to a CHANGE to true)."""
    n = int(duration / step)
    return [{"t": i * step, **(calm if calm and i * step < 3 else vals)} for i in range(n + 1)]


def of(report, kind):
    return [e for e in report["entries"] if e["kind"] == kind]


def melding(report, level=None):
    out = of(report, "melding")
    return [e for e in out if level is None or e.get("note") == f"niveau: {level}"]


def dtc(sid, code, nieuw=True):
    return run(sid, [], [{"t": 1, "event": "foutcode", "code": code, "nieuw": nieuw}, {"t": 5, "event": "start_rit"}])


# ---- rules every new script keeps ----------------------------------------------------------------------------------------------
def test_there_are_at_least_sixty_new_scripts_and_none_was_left_out():
    assert len(NEW) >= 60, len(NEW)
    assert LIB.skipped == {}
    assert len(LIB.all()) >= 116


@pytest.mark.parametrize("sid", NEW)
def test_every_new_script_is_complete_honest_and_read_only(sid):
    ls = LIB.get(sid)
    assert ls is not None, f"{sid} is niet geladen"
    h = ls.header
    assert h.beschrijving and len(h.beschrijving) > 30
    assert h.categorie in CATEGORY_IDS, f"{sid}: onbekende categorie {h.categorie}"
    assert h.moeilijkheid != "onbekend"
    assert h.bron, f"{sid}: geen '# bron:' regel (elke waarde en grens heeft een reden nodig)"
    assert not h.problems, h.problems
    assert not ls.needs.actions, f"{sid}: een nieuw bibliotheekscript stuurt niets naar de auto"
    script = parse(ls.text)
    bad = [d for d in lint(script, actions=(), signals=()) if d.level != "info"]
    assert not bad, bad


def _dbc_signals() -> dict[str, set[str]]:
    base = Path(__file__).resolve().parents[2] / "autocan"
    texts = [gzip.open(p, "rt", encoding="latin-1").read() for p in sorted((base / "vehicles/data/opendbc").glob("*.dbc.gz"))]
    texts += [p.read_text(encoding="latin-1") for p in sorted((base / "dbc").glob("*.dbc"))]
    out: dict[str, set[str]] = {}
    for t in texts:
        cur = None
        for line in t.splitlines():
            m = re.match(r"BO_ \d+ (\w+):", line)
            if m:
                cur = m.group(1)
                out.setdefault(cur, set())
                continue
            m = re.match(r"\s+SG_ (\w+)", line)
            if m and cur:
                out[cur].add(m.group(1))
    return out


def test_every_dbc_signal_a_script_names_exists_in_a_bundled_database():
    db = _dbc_signals()
    seen = 0
    for ls in LIB.all():
        for name in re.findall(r"\bdbc\.(\w+)\.(\w+)", ls.text):
            seen += 1
            assert name[1] in db.get(name[0], set()), f"{ls.id}: dbc.{name[0]}.{name[1]} staat in geen meegeleverde DBC"
    assert seen >= 25


# ---- foutcode-bewakers -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sid,code,words", [
    ("foutcode-tankdop", "P0457", "tankdop"), ("foutcode-lambdasonde-verwarming", "P0141", "zuurstofsensor"),
    ("foutcode-thermostaat", "P0128", "thermostaat"), ("foutcode-turbo-druk", "P0299", "turbodruk"),
    ("foutcode-roetfilter", "P2002", "roetfilter"), ("foutcode-laadsysteem", "P0562", "dynamo"),
    ("foutcode-egr", "P0401", "EGR"), ("foutcode-gaspedaal-sensor", "P0123", "gaspedaal"),
    ("foutcode-koelvloeistofsensor", "P0117", "koelvloeistof"), ("foutcode-communicatie", "U0100", "praten"),
    ("foutcode-rail-druk", "P0087", "brandstofdruk"), ("foutcode-nieuw-uitleg", "P0420", "Foutcodes"),
])
def test_dtc_watchers_react_to_their_codes_and_say_the_code(sid, code, words):
    r = dtc(sid, code)
    m = melding(r)
    assert len(m) == 1 and code in m[0]["text"] and words in m[0]["text"], m


@pytest.mark.parametrize("sid,code", [("foutcode-tankdop", "P0300"), ("foutcode-thermostaat", "P0420"), ("foutcode-roetfilter", "P0128")])
def test_dtc_watchers_ignore_other_codes(sid, code):
    assert not melding(dtc(sid, code))


def test_the_generic_new_code_script_ignores_a_code_that_was_already_known():
    assert not melding(dtc("foutcode-nieuw-uitleg", "P0420", nieuw=False))


def test_the_gas_pedal_watcher_is_an_alarm_and_never_tells_you_to_press_anything():
    m = melding(dtc("foutcode-gaspedaal-sensor", "P2135"), "error")
    assert m and "Rij voorzichtig" in m[0]["text"]


# ---- opnemen bij een gebeurtenis ------------------------------------------------------------------------------------------------
def test_unsteady_idle_starts_a_one_minute_recording_once():
    rows = [{"t": t, "snelheid": 0, "koelvloeistof": 90, "toerental": 800 if (t < 20 or t % 2) else 1100} for t in range(0, 100)]
    r = run("opname-bij-onrustig-stationair", rows)
    assert len(of(r, "start_opname")) == 1 and len(of(r, "stop_opname")) == 1 and of(r, "markeer")


def test_steady_idle_or_cold_engine_does_not_record():
    assert not of(run("opname-bij-onrustig-stationair", steady(40, snelheid=0, koelvloeistof=90, toerental=800)), "start_opname")
    cold = [{"t": t, "snelheid": 0, "koelvloeistof": 30, "toerental": 800 if t % 2 else 1100} for t in range(0, 40)]
    assert not of(run("opname-bij-onrustig-stationair", cold), "start_opname")


def test_full_throttle_records_half_a_minute_and_then_waits_five_minutes():
    r = run("opname-bij-vol-gas", steady(20, calm={"gaspedaal": 10}, gaspedaal=95) + [{"t": 21 + i, "gaspedaal": 95} for i in range(30)])
    assert len(of(r, "start_opname")) == 1 and len(of(r, "stop_opname")) == 1
    assert not of(run("opname-bij-vol-gas", steady(20, gaspedaal=50)), "start_opname")


def test_basic_datalogger_writes_one_line_per_ten_seconds():
    r = run("datalogger-basis-10s", steady(60, snelheid=50, toerental=2000, koelvloeistof=90, motorbelasting=40, accu=14.1))
    logs = of(r, "log")
    assert 5 <= len(logs) <= 7 and "50 km/u" in logs[0]["text"] and "14.1 V" in logs[0]["text"]
    assert not of(run("datalogger-basis-10s", steady(60, toerental=2000)), "log")        # no speed: nothing invented


# ---- opwarmen, afkoelen ------------------------------------------------------------------------------------------------------------
def test_engine_warm_message_comes_once_when_75_degrees_is_passed():
    rows = [{"t": t, "koelvloeistof": 40 + t} for t in range(0, 60)]
    r = run("opwarmen-klaar", rows)
    assert len(melding(r, "ok")) == 1 and "warm" in melding(r)[0]["text"]
    assert not melding(run("opwarmen-klaar", steady(30, koelvloeistof=60)))


def test_no_warming_up_standing_still_only_when_cold_idle_and_not_moving():
    assert len(melding(run("niet-warmdraaien", steady(120, snelheid=0, toerental=900, koelvloeistof=30)))) == 1
    assert not melding(run("niet-warmdraaien", steady(120, snelheid=0, toerental=900, koelvloeistof=80)))
    assert not melding(run("niet-warmdraaien", steady(120, snelheid=40, toerental=2000, koelvloeistof=30)))


def test_turbo_afterrun_needs_real_boost_in_the_last_two_minutes_and_a_standing_car():
    rows = steady(60, snelheid=100, toerental=3000, turbodruk=120) + [{"t": 61 + i, "snelheid": 0, "toerental": 800, "turbodruk": 0} for i in range(10)]
    r = run("turbo-nalopen", rows)
    assert len(melding(r)) == 1 and "30 seconden" in melding(r)[0]["text"]
    assert not melding(run("turbo-nalopen", steady(60, snelheid=100, toerental=3000, turbodruk=10) + [{"t": 61 + i, "snelheid": 0, "toerental": 800, "turbodruk": 0} for i in range(10)]))


def test_cool_down_lap_reminder_after_hot_oil():
    rows = steady(30, snelheid=150, olietemperatuur=120) + [{"t": 31 + i, "snelheid": 40, "olietemperatuur": 118} for i in range(30)]
    assert len(melding(run("circuit-afkoelronde", rows))) == 1 and "118 °C" in melding(run("circuit-afkoelronde", rows))[0]["text"]
    assert not melding(run("circuit-afkoelronde", steady(60, snelheid=40, olietemperatuur=90)))


# ---- brandstof -----------------------------------------------------------------------------------------------------------------
def test_range_estimate_uses_tank_level_and_recent_consumption():
    r = run("actieradius-schatting", steady(11 * 60, step=5, verbruik=8, brandstofniveau=50))
    m = melding(r)
    assert m and "310 km" in m[0]["text"]                            # 50 % of 50 l = 25 l at 8 l/100 km = 312 km, rounded to tens by the script
    assert not melding(run("actieradius-schatting", steady(11 * 60, step=5, brandstofniveau=50)))


def test_low_range_warning_only_below_eighty_km():
    low = run("actieradius-laag", steady(11 * 60, step=5, verbruik=8, brandstofniveau=10))        # 5 l at 8 l/100 = 62 km
    assert len(melding(low, "warn")) >= 1 and "62 km" in melding(low)[0]["text"]
    assert not melding(run("actieradius-laag", steady(11 * 60, step=5, verbruik=8, brandstofniveau=50)))


def test_cost_logbook_computes_from_consumption_and_the_example_price():
    r = run("kosten-per-100-km", steady(11 * 60, step=5, verbruik=8, verbruik_per_uur=6, snelheid=80))
    logs = of(r, "log")
    assert logs and "14.8" in logs[0]["text"] and "11.1" in logs[0]["text"]                       # 8 x 1,85 and 6 x 1,85


def test_speed_and_consumption_note_only_above_130_for_a_minute():
    assert len(melding(run("snelheid-en-verbruik", steady(120, snelheid=145)))) == 1
    assert not melding(run("snelheid-en-verbruik", steady(120, snelheid=120)))


def test_long_trip_start_check_warns_with_less_than_a_quarter_tank():
    ev = [{"t": 0, "event": "start_rit"}]
    assert melding(run("lange-rit-startcheck", steady(30, brandstofniveau=20), ev), "warn")
    r = run("lange-rit-startcheck", steady(30, brandstofniveau=60), ev)
    assert not melding(r) and of(r, "log")


def test_cold_tyre_reminder_only_when_cold():
    ev = [{"t": 0, "event": "start_rit"}]
    assert len(melding(run("banden-kou-herinnering", steady(30, buitentemperatuur=1), ev))) == 1
    assert not melding(run("banden-kou-herinnering", steady(30, buitentemperatuur=15), ev))


def test_long_trip_break_reminder_after_ninety_minutes():
    assert len(melding(run("lange-rit-pauze-eenmalig", [{"t": t, "looptijd_motor": t, "koelvloeistof": 90} for t in range(5300, 5500, 10)]))) == 1
    assert not melding(run("lange-rit-pauze-eenmalig", [{"t": t, "looptijd_motor": t, "koelvloeistof": 90} for t in range(0, 300, 10)]))


# ---- accu en koelsysteem ---------------------------------------------------------------------------------------------------------
def test_battery_trend_warning_needs_a_real_drop_while_driving_below_normal():
    rows = [{"t": t, "toerental": 2000, "accu": 13.4 - 0.002 * t} for t in range(0, 400, 2)]
    assert melding(run("accu-trend-daling", rows), "warn")
    assert not melding(run("accu-trend-daling", [{"t": t, "toerental": 2000, "accu": 14.0} for t in range(0, 400, 2)]))
    assert not melding(run("accu-trend-daling", [{"t": t, "toerental": 0, "accu": 13.4 - 0.002 * t} for t in range(0, 400, 2)]))


def test_battery_health_log_at_the_end_of_a_trip():
    rows = [{"t": t, "accu": 14.0} for t in range(0, 100, 5)] + [{"t": t, "accu": 12.6} for t in range(100, 125)]
    r = run("accu-gezondheid-logboek", rows, [{"t": 0, "event": "start_rit"}, {"t": 122, "event": "einde_rit"}])
    logs = of(r, "log")
    assert len(logs) == 1 and "laagste 12.6 V" in logs[0]["text"] and "hoogste 14 V" in logs[0]["text"] and "gemiddeld 13" in logs[0]["text"], logs     # 4 x 14 V then 12.6 V
    short = run("accu-gezondheid-logboek", [{"t": 0, "accu": 13.9}, {"t": 20, "accu": 14.1}], [{"t": 0, "event": "start_rit"}, {"t": 30, "event": "einde_rit"}])
    assert of(short, "log")                                       # a short trip is enough: no ten-minute window needed


def test_alternator_at_idle_warns_after_two_minutes_below_13_volt():
    assert len(melding(run("dynamo-bij-stationair", steady(300, snelheid=0, toerental=800, accu=12.7)))) >= 1
    assert not melding(run("dynamo-bij-stationair", steady(300, snelheid=0, toerental=800, accu=14.0)))
    assert not melding(run("dynamo-bij-stationair", steady(300, snelheid=60, toerental=2000, accu=12.7)))


def test_early_overheat_warning_for_a_fast_rise_when_already_warm():
    rows = [{"t": t, "koelvloeistof": 96 + t / 10} for t in range(0, 240)]
    r = run("oververhitting-vroeg", rows)
    assert len(melding(r, "warn")) == 1 and of(r, "markeer")
    assert not melding(run("oververhitting-vroeg", steady(240, koelvloeistof=100)))
    assert not melding(run("oververhitting-vroeg", [{"t": t, "koelvloeistof": 50 + t / 10} for t in range(0, 240)]))      # fast rise but still cold


def test_warm_in_traffic():
    assert len(melding(run("oververhitting-in-stilstand", steady(120, snelheid=0, koelvloeistof=105)))) == 1
    assert not melding(run("oververhitting-in-stilstand", steady(120, snelheid=80, koelvloeistof=105)))


def test_peak_temperatures_logged_at_the_end_of_a_trip():
    rows = [{"t": t, "koelvloeistof": 80 + t / 5, "olietemperatuur": 90 + t / 5} for t in range(0, 300, 5)]
    r = run("koelvloeistof-piek-logboek", rows, [{"t": 0, "event": "start_rit"}, {"t": 301, "event": "einde_rit"}])
    assert of(r, "log") and "Hoogste koelvloeistof 139 °C, hoogste olie 149 °C" in of(r, "log")[0]["text"]
    short = run("koelvloeistof-piek-logboek", [{"t": 0, "koelvloeistof": 85}, {"t": 20, "koelvloeistof": 91}], [{"t": 0, "event": "start_rit"}, {"t": 30, "event": "einde_rit"}])
    assert "koelvloeistof 91 °C" in of(short, "log")[0]["text"]                 # a trip of 30 seconds is enough: no ten-minute window needed


# ---- turbo en schakellicht ------------------------------------------------------------------------------------------------------
def test_boost_peak_logged():
    rows = [{"t": t, "turbodruk": 100 if t == 100 else 20} for t in range(0, 300, 5)]
    r = run("turbodruk-piek-logboek", rows, [{"t": 0, "event": "start_rit"}, {"t": 301, "event": "einde_rit"}])
    assert of(r, "log") and "100 kPa" in of(r, "log")[0]["text"]


def test_weak_boost_only_at_full_throttle_and_high_revs():
    assert melding(run("turbo-te-weinig-druk", steady(12, calm={"gaspedaal": 10}, inlaatdruk=110, gaspedaal=95, toerental=4000)), "warn")
    assert not melding(run("turbo-te-weinig-druk", steady(12, inlaatdruk=190, gaspedaal=95, toerental=4000)))
    assert not melding(run("turbo-te-weinig-druk", steady(12, inlaatdruk=110, gaspedaal=30, toerental=4000)))


@pytest.mark.parametrize("sid,rpm", [("schakellicht-benzine", 6200), ("schakellicht-diesel", 4200)])
def test_shift_light_is_an_alarm_with_a_short_cooldown(sid, rpm):
    rows = [{"t": i * 0.1, "toerental": 3000 if i < 5 else rpm} for i in range(0, 80)]
    r = run(sid, rows)
    assert melding(r, "error") and all("Schakel" in m["text"] for m in melding(r)) and len(melding(r)) <= 4
    assert not melding(run(sid, steady(10, toerental=2500)))


# ---- sprint en circuit -----------------------------------------------------------------------------------------------------------
def test_sixty_to_one_twenty_measures_the_time_since_below_sixty():
    rows = [{"t": t, "snelheid": 40 if t < 2 else min(130, 40 + (t - 2) * 6)} for t in range(0, 30)]
    r = run("zestig-naar-honderdtwintig", rows)
    assert len(melding(r, "ok")) == 1 and "60 naar 120" in melding(r)[0]["text"]


def test_hundred_to_zero_measures_the_braking_time():
    rows = steady(4, snelheid=110) + [{"t": 5 + t, "snelheid": max(0, 110 - t * 15)} for t in range(0, 12)]
    r = run("honderd-naar-nul", rows)
    assert len(melding(r, "ok")) == 1 and "100 km/u tot stilstand" in melding(r)[0]["text"]


def test_g_force_peaks_logged():
    rows = [{"t": t, "g_kracht": 0.35 if t == 50 else (-0.6 if t == 100 else 0.0)} for t in range(0, 300, 5)]
    r = run("g-kracht-piek-logboek", rows, [{"t": 0, "event": "start_rit"}, {"t": 301, "event": "einde_rit"}])
    assert of(r, "log") and "0.35 g" in of(r, "log")[0]["text"] and "-0.6 g" in of(r, "log")[0]["text"]


# ---- onderhoud -----------------------------------------------------------------------------------------------------------------
def test_service_reminders_on_odometer_multiples():
    rows = [{"t": t, "kilometerstand": 30120} for t in range(0, 60, 5)]
    assert len(melding(run("onderhoud-kleine-beurt-km", rows))) == 1
    assert len(melding(run("onderhoud-grote-beurt-km", rows))) == 1
    far = [{"t": t, "kilometerstand": 24800} for t in range(0, 60, 5)]
    assert not melding(run("onderhoud-kleine-beurt-km", far)) and not melding(run("onderhoud-grote-beurt-km", far))


def test_engine_hours_reminder_at_multiples_of_250_hours():
    rows = [{"t": t, "motoruren_totaal": 900000 + 600} for t in range(0, 60, 5)]
    m = melding(run("onderhoud-motoruren", rows))
    assert len(m) == 1 and "250" in m[0]["text"]
    assert not melding(run("onderhoud-motoruren", [{"t": t, "motoruren_totaal": 500000} for t in range(0, 60, 5)]))


# ---- elektrisch en hybride --------------------------------------------------------------------------------------------------------
def test_ev_battery_two_levels():
    assert len(melding(run("ev-batterij-laag", steady(60, hybride_accu=15)), "warn")) == 1
    low = run("ev-batterij-laag", steady(60, hybride_accu=8))
    assert melding(low, "error") and melding(low, "warn")
    assert not melding(run("ev-batterij-laag", steady(60, hybride_accu=60)))


def test_ev_trip_log_reports_the_percentage_points_used():
    ev = [{"t": 0, "event": "start_rit"}, {"t": 600, "event": "einde_rit"}]
    rows = [{"t": 0, "hybride_accu": 70}] + [{"t": 20, "hybride_accu": 70}] + [{"t": t, "hybride_accu": 70 - t / 100} for t in range(30, 590, 10)] + [{"t": 599, "hybride_accu": 64}]
    logs = of(run("ev-batterij-rit-logboek", rows, ev), "log")
    assert len(logs) == 2 and "6 procentpunt" in logs[1]["text"]


def test_ev_consumption_estimate():
    rows = [{"t": t, "snelheid": 60, "hybride_accu": 70 - t / 300} for t in range(0, 11 * 60, 5)]       # 2 % in 10 minutes, 60 km/h = 10 km
    logs = of(run("ev-verbruik-schatting", rows), "log")
    assert logs and "ongeveer 12 kWh per 100 km" in logs[0]["text"]                                # 1,2 kWh of 60 over 10 km
    assert not of(run("ev-verbruik-schatting", [{"t": t, "snelheid": 60, "hybride_accu": 70} for t in range(0, 11 * 60, 5)]), "log")


def test_ev_range_estimate_extrapolates_the_last_ten_minutes():
    rows = [{"t": t, "snelheid": 60, "hybride_accu": 70 - t / 60} for t in range(0, 11 * 60, 5)]
    logs = of(run("ev-actieradius-schatting", rows), "log")
    assert logs and re.search(r"ongeveer \d+ km", logs[0]["text"])


def test_ev_12v_battery_check():
    assert len(melding(run("ev-12v-accu-controle", steady(120, snelheid=50, accu=11.9)))) == 1
    assert not melding(run("ev-12v-accu-controle", steady(120, snelheid=50, accu=13.9)))
    assert not melding(run("ev-12v-accu-controle", steady(120, snelheid=0, accu=11.9)))


def test_hybrid_battery_log():
    r = run("hybride-accu-logboek", steady(700, step=10, hybride_accu=55), [{"t": 0, "event": "start_rit"}, {"t": 700, "event": "einde_rit"}])
    assert len(of(r, "log")) >= 3


def test_hybrid_electric_share_counts_seconds_with_the_engine_off():
    rows = [{"t": t, "snelheid": 50, "toerental": 0 if t < 90 else 1500} for t in range(0, 180)]
    r = run("hybride-elektrisch-aandeel", rows, [{"t": 0, "event": "start_rit"}, {"t": 181, "event": "einde_rit"}])
    m = melding(r, "ok")
    assert len(m) == 1 and re.search(r"(4\d|50) %", m[0]["text"]), m


# ---- diesel ------------------------------------------------------------------------------------------------------------------------
def test_dpf_regeneration_notice():
    assert len(melding(run("dpf-regeneratie-bezig", steady(120, roetfilter_temperatuur=600)))) == 1
    assert not melding(run("dpf-regeneratie-bezig", steady(120, roetfilter_temperatuur=300)))


def test_five_short_trips_in_a_row_warn_and_a_long_one_resets_the_counter():
    ev = []
    t = 0
    for _ in range(5):
        ev += [{"t": t, "event": "start_rit"}, {"t": t + 300, "event": "einde_rit"}]
        t += 400
    r = run("korte-ritten-roetfilter", [{"t": 0, "snelheid": 0}, {"t": t + 10, "snelheid": 0}], ev)
    assert len(melding(r, "warn")) == 1 and "5e korte rit" in melding(r)[0]["text"]
    ev2 = []
    t = 0
    for i in range(6):
        length = 1500 if i == 3 else 300
        ev2 += [{"t": t, "event": "start_rit"}, {"t": t + length, "event": "einde_rit"}]
        t += length + 100
    assert not melding(run("korte-ritten-roetfilter", [{"t": 0, "snelheid": 0}, {"t": t + 10, "snelheid": 0}], ev2))


def test_diesel_temperature_log():
    rows = [{"t": t, "roetfilter_temperatuur": 200 + t, "uitlaattemperatuur": 300 + t} for t in range(0, 300, 5)]
    logs = of(run("diesel-temperaturen-logboek", rows, [{"t": 0, "event": "start_rit"}, {"t": 301, "event": "einde_rit"}]), "log")
    assert logs and "Roetfilter hoogstens 495 °C, uitlaat hoogstens 595 °C" in logs[0]["text"]


def test_adblue_two_levels():
    assert len(melding(run("adblue-laag", steady(120, adblue=12)), "warn")) == 1
    assert melding(run("adblue-laag", steady(120, adblue=3)), "error")
    assert not melding(run("adblue-laag", steady(120, adblue=60)))


# ---- merkpakketten (alleen lezen) --------------------------------------------------------------------------------------------------
def test_vw_oil_and_lamp_messages_are_read_from_the_database_signals():
    assert len(melding(run("vw-oliepeil-melding", steady(30, **{"dbc.Motor_26.WIV_Oelmin_Warn": 1})))) == 1
    assert not melding(run("vw-oliepeil-melding", steady(30, **{"dbc.Motor_26.WIV_Oelmin_Warn": 0})))
    assert len(melding(run("vw-roetfilterlampje", steady(30, **{"dbc.Motor_26.MO_Partikel_Lampe": 1})))) == 1
    assert len(melding(run("vw-tankdoplampje", steady(30, **{"dbc.Motor_26.MO_Tankdeckel_Lampe": 1})))) == 1


def test_speedometer_error_logged_per_minute():
    rows = steady(130, step=2, snelheid=100, **{"dbc.Kombi_01.KBI_angez_Geschw": 104})
    logs = of(run("vw-klok-afwijking", rows), "log")
    assert logs and "4 % verschil" in logs[0]["text"]
    rows = steady(130, step=2, snelheid=100, **{"dbc.CLU11.CF_Clu_Vanz": 105})
    assert "5 % verschil" in of(run("hyundai-klok-afwijking", rows), "log")[0]["text"]


WHEELS = {
    "vw-banden-vergelijken": ["dbc.ESP_19.ESP_VL_Radgeschw_02", "dbc.ESP_19.ESP_VR_Radgeschw_02", "dbc.ESP_19.ESP_HL_Radgeschw_02", "dbc.ESP_19.ESP_HR_Radgeschw_02"],
    "toyota-banden-vergelijken": ["dbc.WHEEL_SPEEDS.WHEEL_SPEED_FL", "dbc.WHEEL_SPEEDS.WHEEL_SPEED_FR", "dbc.WHEEL_SPEEDS.WHEEL_SPEED_RL", "dbc.WHEEL_SPEEDS.WHEEL_SPEED_RR"],
    "bmw-banden-vergelijken": ["dbc.WheelSpeeds.Wheel_FL", "dbc.WheelSpeeds.Wheel_FR", "dbc.WheelSpeeds.Wheel_RL", "dbc.WheelSpeeds.Wheel_RR"],
    "byd-banden-vergelijken": ["dbc.WHEEL_SPEED.WHEELSPEED_FL", "dbc.WHEEL_SPEED.WHEELSPEED_FR", "dbc.WHEEL_SPEED.WHEELSPEED_BL", "dbc.WHEEL_SPEED.WHEELSPEED_BR"],
    "volvo-banden-vergelijken": ["dbc.wheelspeed0.WhlSpdLF", "dbc.wheelspeed0.WhlSpdRF", "dbc.wheelspeed1.WhlSpdLR", "dbc.wheelspeed1.WhlSpdRR"],
}


@pytest.mark.parametrize("sid", sorted(WHEELS))
def test_wheel_comparison_flags_a_wheel_that_runs_two_percent_fast_and_ignores_equal_wheels(sid):
    a, b, c, d = WHEELS[sid]
    even = steady(700, step=5, snelheid=90, **{a: 90, b: 90, c: 90, d: 90})
    off = steady(700, step=5, snelheid=90, **{a: 90, b: 90, c: 90, d: 92})
    assert not melding(run(sid, even))
    m = melding(run(sid, off), "warn")
    assert m and "2.2 %" in m[0]["text"]
    assert not melding(run(sid, steady(700, step=5, snelheid=20, **{a: 20, b: 20, c: 20, d: 21})))        # too slow to judge


def test_hyundai_tyre_lamp_and_oil_temperature():
    assert len(melding(run("hyundai-bandenlampje", steady(30, calm={"dbc.TPMS11.TPMS_W_LAMP": 0}, **{"dbc.TPMS11.TPMS_W_LAMP": 1})))) == 1
    assert melding(run("hyundai-olietemperatuur", steady(90, **{"dbc.EMS19.CR_Ems_EngOilTemp": 135})), "error")
    assert not melding(run("hyundai-olietemperatuur", steady(90, **{"dbc.EMS19.CR_Ems_EngOilTemp": 100})))


def test_ford_gradient_and_wheelspin_hint():
    assert len(melding(run("ford-helling-melding", steady(60, **{"dbc.BrakeSnData_3_CG1.HsaRoad_Grad_Est": -14})))) == 1
    assert not melding(run("ford-helling-melding", steady(60, **{"dbc.BrakeSnData_3_CG1.HsaRoad_Grad_Est": 3})))
    calm = {"snelheid": 40, "dbc.BrakeSnData_4_CG1.VehOverGnd_V_Est": 40}
    spin = {"snelheid": 60, "dbc.BrakeSnData_4_CG1.VehOverGnd_V_Est": 40}
    assert len(melding(run("ford-wielspin-aanwijzing", steady(20, calm=calm, **spin)))) == 1
    assert not melding(run("ford-wielspin-aanwijzing", steady(20, **calm)))
