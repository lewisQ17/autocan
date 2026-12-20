"""What the library scripts really DO: each is replayed against a fabricated signal timeline with the engine's own dry run
(which transmits nothing). All values are invented; this proves the logic of the scripts, not anything about a real car."""
import pytest

from autocan.script import dry_run, parse, timeline_from_samples
from autocan.script.library import Library

LIB = Library()


def run(sid, rows=(), events=(), lookup=None):
    text = LIB.get(sid).text
    timeline = timeline_from_samples(rows) + list(events)
    return dry_run(parse(text), timeline, lookup=lookup)


def steady(duration, step=1.0, calm=None, **vals):
    """Samples every `step` s. With `calm`, the first 3 s carry those values: an `als` script only reacts to a CHANGE to true
    (the engine never fires on the very first value it sees), so these scripts need a quiet start."""
    n = int(duration / step)
    return [{"t": i * step, **(calm if calm and i * step < 3 else vals)} for i in range(n + 1)]


def of(report, kind):
    return [e for e in report["entries"] if e["kind"] == kind]


def melding(report, level=None):
    out = of(report, "melding")
    return [e for e in out if level is None or e.get("note") == f"niveau: {level}"]


# ---- motor beschermen --------------------------------------------------------------------------------------------------
def test_motor_te_warm_waarschuwt_en_geeft_daarna_alarm():
    rows = steady(20, koelvloeistof=100) + steady(40, koelvloeistof=108)[:1] + \
        [{"t": 21 + i, "koelvloeistof": 107} for i in range(15)] + [{"t": 40 + i, "koelvloeistof": 112} for i in range(15)]
    r = run("motor-te-warm", rows)
    assert len(melding(r, "warn")) == 1 and "107" in melding(r, "warn")[0]["text"]
    assert len(melding(r, "error")) == 1
    assert len(of(r, "markeer")) == 1


def test_motor_te_warm_zonder_signaal_doet_niets_en_verzint_niets():
    r = run("motor-te-warm", steady(30, snelheid=50))
    assert melding(r) == [] and r["ok"]


def test_koude_motor_rustig_alleen_bij_koud_en_hoge_toeren():
    assert melding(run("koude-motor-rustig", steady(30, koelvloeistof=40, toerental=4200)))
    assert not melding(run("koude-motor-rustig", steady(30, koelvloeistof=40, toerental=2000)))
    assert not melding(run("koude-motor-rustig", steady(30, koelvloeistof=90, toerental=4200)))


def test_vol_gas_koude_motor():
    assert melding(run("vol-gas-koude-motor", steady(10, koelvloeistof=40, gaspedaal=95)))
    assert not melding(run("vol-gas-koude-motor", steady(10, koelvloeistof=90, gaspedaal=95)))


def test_olietemperatuur_te_heet_en_te_koud():
    assert melding(run("olietemperatuur-bewaken", steady(40, olietemperatuur=135)), "error")
    assert melding(run("olietemperatuur-bewaken", steady(20, olietemperatuur=40, toerental=3500)), "warn")
    assert not melding(run("olietemperatuur-bewaken", steady(60, olietemperatuur=100, toerental=3500)))


def test_lage_toeren_zware_last():
    ok = run("lage-toeren-zware-last", steady(10, toerental=1100, motorbelasting=85, snelheid=40))
    assert len(melding(ok)) == 1
    assert not melding(run("lage-toeren-zware-last", steady(10, toerental=2500, motorbelasting=85, snelheid=40)))


def test_mogelijke_klop_noemt_zichzelf_indirect():
    r = run("mogelijke-klop", steady(6, klop=0.9))
    assert len(melding(r)) == 1 and "indirect" in melding(r)[0]["text"]


def test_katalysator_te_heet_en_lang_op_volle_kracht():
    assert melding(run("katalysator-te-heet", steady(10, katalysatortemperatuur=950)), "error")
    assert len(melding(run("lang-op-volle-kracht", steady(90, motorbelasting=95)))) == 1


# ---- accu --------------------------------------------------------------------------------------------------------------
def test_laadspanning_te_laag_twee_niveaus():
    r = run("laadspanning-te-laag", steady(60, accu=12.6, toerental=1500))
    assert len(melding(r, "warn")) == 1 and not melding(r, "error")
    r2 = run("laadspanning-te-laag", steady(40, accu=11.4, toerental=1500))
    assert melding(r2, "error")
    assert not melding(run("laadspanning-te-laag", steady(60, accu=14.2, toerental=1500)))
    assert not melding(run("laadspanning-te-laag", steady(60, accu=12.6, toerental=0)))     # motor uit: andere regel


def test_laadspanning_te_hoog():
    assert melding(run("laadspanning-te-hoog", steady(20, accu=15.6, toerental=2000)), "error")


def test_accu_zwak_bij_stilstand_alleen_met_motor_uit():
    uit = steady(40, accu=12.0, motor_draait=False)
    aan = steady(40, accu=12.0, motor_draait=True)
    assert len(melding(run("accu-zwak-bij-stilstand", uit))) == 1
    assert not melding(run("accu-zwak-bij-stilstand", aan))
    assert not melding(run("accu-zwak-bij-stilstand", steady(40, accu=12.6, motor_draait=False)))


def test_startspanning_noteert_de_laagste_waarde():
    rows = [{"t": i * 0.5, "accu": 12.6, "toerental": 0} for i in range(6)]
    rows += [{"t": 3 + i * 0.5, "accu": 10.3 if i == 0 else 13.9, "toerental": 150 if i == 0 else 850} for i in range(0, 14)]
    r = run("startspanning-meten", rows)
    logs = of(r, "log")
    assert len(logs) == 1 and "10.3" in logs[0]["text"]


def test_accu_logboek_per_rit():
    rows = steady(25 * 60, step=15, accu=13.9)
    ev = [{"t": 0, "event": "start_rit"}, {"t": 25 * 60, "event": "einde_rit"}]
    logs = of(run("accu-logboek", rows, ev), "log")
    assert len(logs) >= 4 and "begonnen" in logs[0]["text"] and "afgelopen" in logs[-1]["text"]


# ---- brandstof ---------------------------------------------------------------------------------------------------------
def test_lang_stationair():
    assert len(melding(run("lang-stationair", steady(4 * 60, snelheid=0, toerental=800)))) == 1
    assert not melding(run("lang-stationair", steady(4 * 60, snelheid=40, toerental=800)))
    assert not melding(run("lang-stationair", steady(60, snelheid=0, toerental=800)))


def test_tank_bijna_leeg():
    r = run("tank-bijna-leeg", steady(40, brandstofniveau=6))
    assert melding(r, "warn") and melding(r, "error")
    assert not melding(run("tank-bijna-leeg", steady(40, brandstofniveau=50)))


def test_verbruik_hoog_en_zacht_gas_en_ethanol():
    assert melding(run("verbruik-te-hoog", steady(60, verbruik=19, snelheid=60)))
    assert not melding(run("verbruik-te-hoog", steady(60, verbruik=7, snelheid=60)))
    assert melding(run("zacht-gas-geven", steady(10, gaspedaal=90, snelheid=50)))
    assert not melding(run("zacht-gas-geven", steady(10, gaspedaal=90, snelheid=120)))
    assert melding(run("ethanol-in-de-tank", steady(20, ethanol=85)))
    assert not melding(run("ethanol-in-de-tank", steady(20, ethanol=5)))


def test_verbruik_logboek_na_vijf_minuten():
    r = run("verbruik-logboek", steady(11 * 60, step=2, snelheid=70, toerental=2000, verbruik=6.5))
    logs = of(r, "log")
    assert len(logs) >= 2 and "70" in logs[0]["text"]


def test_stationair_kosten_pas_na_twee_minuten():
    r = run("stationair-kosten", steady(4 * 60, step=2, snelheid=0, motor_draait=True, verbruik_per_uur=0.9))
    assert melding(r) and "0.9" in melding(r)[0]["text"]
    assert not melding(run("stationair-kosten", steady(60, step=2, snelheid=0, motor_draait=True, verbruik_per_uur=0.9)))


# ---- onderhoud ---------------------------------------------------------------------------------------------------------
def test_foutcode_scripts():
    ev = lambda code, nieuw=True: [{"t": 1, "event": "foutcode", "code": code, "nieuw": nieuw}, {"t": 5, "event": "start_rit"}]
    r = run("nieuwe-foutcode", [], ev("P0301"))
    assert "P0301" in melding(r)[0]["text"] and of(r, "markeer")
    assert "P0420" in melding(run("katalysator-code", [], ev("P0420")))[0]["text"]
    assert not melding(run("katalysator-code", [], ev("P0301")))
    assert "P0302" in melding(run("misfire-code", [], ev("P0302")))[0]["text"]
    assert melding(run("te-arm-te-rijk-code", [], ev("P0171")))[0]["text"].count("arm") >= 1
    assert "rijk" in melding(run("te-arm-te-rijk-code", [], ev("P0172")))[0]["text"]
    assert not melding(run("nieuwe-foutcode", [], ev("P0301", nieuw=False)))


def test_brandstofcorrectie_ver_van_nul():
    assert melding(run("brandstofcorrectie-ver-weg", steady(8 * 60, step=5, brandstofcorrectie_lang=21)))
    assert melding(run("brandstofcorrectie-ver-weg", steady(8 * 60, step=5, brandstofcorrectie_lang=-19)))
    assert not melding(run("brandstofcorrectie-ver-weg", steady(8 * 60, step=5, brandstofcorrectie_lang=3)))


def test_motor_wordt_niet_warm():
    r = run("motor-wordt-niet-warm", steady(20 * 60, step=5, looptijd_motor=1200, koelvloeistof=55, snelheid=80))
    assert len(melding(r)) == 1
    assert not melding(run("motor-wordt-niet-warm", steady(20 * 60, step=5, looptijd_motor=1200, koelvloeistof=88, snelheid=80)))
    assert not melding(run("motor-wordt-niet-warm", steady(20 * 60, step=5, looptijd_motor=300, koelvloeistof=55, snelheid=80)))


def test_motorlampje_en_recent_gewist():
    assert melding(run("motorlampje-kilometers", steady(30, km_met_motorlampje=120)))
    assert not melding(run("motorlampje-kilometers", steady(30, km_met_motorlampje=0)))
    assert melding(run("recent-gewist", steady(30, km_sinds_wissen=12)))
    assert not melding(run("recent-gewist", steady(30, km_sinds_wissen=900)))


# ---- rijstijl en track -------------------------------------------------------------------------------------------------
def test_hard_optrekken_en_remmen():
    assert melding(run("hard-optrekken", steady(5, calm=dict(g_kracht=0.0), g_kracht=0.5)))
    assert not melding(run("hard-optrekken", steady(5, g_kracht=0.1)))
    r = run("hard-remmen", steady(5, calm=dict(g_kracht=0.0), g_kracht=-0.6))
    assert melding(r) and of(r, "markeer")


def test_eigen_snelheidsgrens_en_pauze():
    assert len(melding(run("eigen-snelheidsgrens", steady(60, snelheid=135)))) == 1
    assert not melding(run("eigen-snelheidsgrens", steady(60, snelheid=100)))
    assert melding(run("pauze-herinnering", steady(10, looptijd_motor=7300)))


def test_nul_naar_honderd_benadert_de_tijd():
    rows = steady(5, step=0.25, snelheid=0)
    rows += [{"t": 5 + 0.25 * i, "snelheid": min(120, 3.125 * i)} for i in range(1, 60)]     # 100 km/u na 8 s
    r = run("nul-naar-honderd", rows)
    m = melding(r)
    assert len(m) == 1 and "benadering" in m[0]["text"]
    seconds = float(m[0]["text"].split("in ongeveer ")[1].split(" ")[0])
    assert 7.0 <= seconds <= 9.0
    assert of(r, "markeer") and of(r, "log")


def test_nul_naar_honderd_telt_niet_zonder_stilstand_of_na_lange_tijd():
    assert not melding(run("nul-naar-honderd", steady(60, snelheid=110)))                 # nooit stilgestaan
    slow = steady(5, step=0.25, snelheid=0) + [{"t": 5 + i, "snelheid": min(120, 3 * i)} for i in range(1, 50)]
    assert not melding(run("nul-naar-honderd", slow))                                       # meer dan 30 s


def test_topsnelheid_van_de_rit():
    rows = [{"t": i, "snelheid": v} for i, v in enumerate([0, 20, 60, 90, 140, 120, 80, 30, 0])]
    ev = [{"t": 0, "event": "start_rit"}, {"t": 12, "event": "einde_rit"}]
    logs = of(run("topsnelheid-van-de-rit", rows, ev), "log")
    assert len(logs) == 1 and "140" in logs[0]["text"]


def test_topsnelheid_zonder_beginstand_blijft_onbekend():
    rows = [{"t": i, "snelheid": v} for i, v in enumerate([60, 90, 140, 120])]
    logs = of(run("topsnelheid-van-de-rit", rows, [{"t": 10, "event": "einde_rit"}]), "log")
    assert logs and "onbekend" in logs[0]["text"]


def test_pit_in_en_markeren():
    assert melding(run("pit-in-temperaturen", steady(10, koelvloeistof=110)), "error")
    r = run("pit-in-temperaturen", steady(10, koelvloeistof=95, olietemperatuur=130))
    assert melding(r, "error") and "olie" in melding(r, "error")[0]["text"].lower()
    assert of(run("hard-optrekken-markeren", steady(5, calm=dict(g_kracht=0.0, snelheid=70), g_kracht=0.6, snelheid=70)), "markeer")
    assert of(run("turbo-piek-markeren", steady(5, calm=dict(turbodruk=0), turbodruk=80)), "markeer")


def test_track_logboek_elke_seconde():
    r = run("track-logboek", steady(10, snelheid=90, toerental=4000, gaspedaal=70, koelvloeistof=92))
    assert len(of(r, "log")) >= 5
    assert not of(run("track-logboek", steady(10, snelheid=30, toerental=4000, gaspedaal=70, koelvloeistof=92)), "log")


# ---- opnames -----------------------------------------------------------------------------------------------------------
def test_elke_rit_opnemen_start_en_stop():
    r = run("elke-rit-opnemen", [{"t": 0, "snelheid": 0}, {"t": 40, "snelheid": 0}], [{"t": 0, "event": "start_rit"}, {"t": 30, "event": "einde_rit"}])
    assert [e["kind"] for e in r["entries"] if e["kind"] in ("start_opname", "stop_opname")] == ["start_opname", "stop_opname"]


def test_opname_bij_foutcode_loopt_twee_minuten():
    r = run("opname-bij-foutcode", [{"t": 0, "snelheid": 50}, {"t": 200, "snelheid": 50}],
            [{"t": 1, "event": "foutcode", "code": "P0300", "nieuw": True}])
    kinds = [e["kind"] for e in r["entries"] if e["kind"] in ("start_opname", "stop_opname", "markeer")]
    assert kinds == ["start_opname", "markeer", "stop_opname"]


def test_opname_bij_hoge_temperatuur_start_en_stopt_later():
    rows = steady(20, calm=dict(koelvloeistof=92), koelvloeistof=108) + [{"t": 21 + i, "koelvloeistof": 92} for i in range(100)]
    r = run("opname-bij-hoge-temperatuur", rows)
    kinds = [e["kind"] for e in r["entries"] if e["kind"] in ("start_opname", "stop_opname")]
    assert kinds == ["start_opname", "stop_opname"]


def test_opname_bij_sportief_rijden_en_lage_accu():
    rows = steady(20, calm=dict(toerental=2000, snelheid=60), toerental=5200, snelheid=90) + [{"t": 21 + i, "toerental": 2000, "snelheid": 60} for i in range(150)]
    kinds = [e["kind"] for e in run("opname-bij-sportief-rijden", rows)["entries"] if e["kind"].endswith("opname")]
    assert kinds == ["start_opname", "stop_opname"]
    r = run("opname-bij-lage-accuspanning", steady(30, calm=dict(accu=14, toerental=1500), accu=12.1, toerental=1500) + [{"t": 400, "accu": 14, "toerental": 1500}])
    assert [e["kind"] for e in r["entries"] if e["kind"].endswith("opname")] == ["start_opname", "stop_opname"]


def test_markeren_bij_hard_remmen_en_rit_in_het_logboek():
    assert of(run("markeren-bij-hard-remmen", steady(5, calm=dict(g_kracht=0.0, snelheid=80), g_kracht=-0.7, snelheid=80)), "markeer")
    r = run("rit-samenvatting-logboek", steady(5, koelvloeistof=88, accu=14.0),
            [{"t": 0, "event": "start_rit"}, {"t": 4, "event": "einde_rit"}])
    logs = of(r, "log")
    assert len(logs) == 2 and "onbekend" in logs[0]["text"]       # buitentemperatuur was niet bekend: geen verzonnen getal


# ---- comfort -----------------------------------------------------------------------------------------------------------
LEARNED = {n: {"name": n, "max_speed_kmh": 30} for n in
           ("spiegels_omlaag", "spiegels_terug", "spiegels_inklappen", "spiegels_uitklappen", "stoelverwarming_aan",
            "achterruitverwarming_aan", "stuurverwarming_aan", "airco_aan")}


def test_spiegels_omlaag_bij_achteruit_met_en_zonder_geleerde_actie():
    rows = steady(6, calm=dict(achteruit=False, snelheid=4), achteruit=True, snelheid=4)
    r = run("spiegels-omlaag-bij-achteruit", rows, lookup=LEARNED.get)
    doe = of(r, "doe")
    assert [e["text"] for e in doe] == ["spiegels_omlaag"] and not doe[0].get("note")
    r2 = run("spiegels-omlaag-bij-achteruit", rows, lookup=lambda n: None)
    assert "Zou geweigerd" in of(r2, "doe")[0]["note"]
    r3 = run("spiegels-omlaag-bij-achteruit", steady(6, calm=dict(achteruit=False, snelheid=50), achteruit=True, snelheid=50), lookup=LEARNED.get)
    assert of(r3, "doe") == []                                    # boven 15 km/u is de voorwaarde zelf al onwaar


def test_spiegels_terug_zodra_het_achteruit_klaar_is():
    rows = steady(6, calm=dict(achteruit=False, snelheid=3), achteruit=True, snelheid=3) + [{"t": 7 + i, "achteruit": False, "snelheid": 3} for i in range(3)]
    assert [e["text"] for e in of(run("spiegels-omlaag-bij-achteruit", rows, lookup=LEARNED.get), "doe")] == \
        ["spiegels_omlaag", "spiegels_terug"]


@pytest.mark.parametrize("sid,rows,action", [
    ("spiegels-inklappen-na-stoppen", steady(20, calm=dict(motor_draait=True, snelheid=0), motor_draait=False, snelheid=0), "spiegels_inklappen"),
    ("spiegels-uitklappen-bij-starten", steady(10, calm=dict(motor_draait=False, snelheid=0), motor_draait=True, snelheid=0), "spiegels_uitklappen"),
    ("stoelverwarming-bij-kou", steady(10, calm=dict(buitentemperatuur=2, motor_draait=False, snelheid=0), buitentemperatuur=2, motor_draait=True, snelheid=0), "stoelverwarming_aan"),
    ("achterruitverwarming-bij-kou", steady(10, calm=dict(buitentemperatuur=1, motor_draait=False, snelheid=0), buitentemperatuur=1, motor_draait=True, snelheid=0), "achterruitverwarming_aan"),
    ("stuurverwarming-bij-kou", steady(10, calm=dict(buitentemperatuur=2, motor_draait=False, snelheid=0), buitentemperatuur=2, motor_draait=True, snelheid=0), "stuurverwarming_aan"),
    ("airco-bij-warm-weer", steady(10, calm=dict(buitentemperatuur=30, motor_draait=False, snelheid=0), buitentemperatuur=30, motor_draait=True, snelheid=0), "airco_aan"),
])
def test_comfort_acties_gaan_alleen_door_als_de_actie_bestaat(sid, rows, action):
    done = of(run(sid, rows, lookup=LEARNED.get), "doe")
    assert [e["text"] for e in done] == [action] and not done[0].get("note")
    refused = of(run(sid, rows, lookup=lambda n: None), "doe")
    assert refused and "geweigerd" in refused[0]["note"]


def test_comfort_doet_niets_als_de_voorwaarde_niet_klopt():
    assert not of(run("stoelverwarming-bij-kou", steady(10, calm=dict(buitentemperatuur=18, motor_draait=False, snelheid=0), buitentemperatuur=18, motor_draait=True, snelheid=0), lookup=LEARNED.get), "doe")
    assert not of(run("spiegels-inklappen-na-stoppen", steady(20, calm=dict(motor_draait=True, snelheid=0), motor_draait=True, snelheid=0), lookup=LEARNED.get), "doe")


def test_ijsgevaar_en_welkom():
    assert melding(run("ijsgevaar", steady(20, buitentemperatuur=1.5)), "warn")
    assert not melding(run("ijsgevaar", steady(20, buitentemperatuur=12)))
    r = run("rit-start-welkom", steady(3, koelvloeistof=85, accu=14.1), [{"t": 1, "event": "start_rit"}])
    assert melding(r, "ok") and "Goede rit" in melding(r, "ok")[0]["text"]


def test_inlaatlucht_en_overtoeren():
    assert melding(run("inlaatlucht-te-warm", steady(90, inlaattemperatuur=70)))
    r = run("toeren-te-hoog", steady(4, toerental=6500))
    assert melding(r) and of(r, "markeer")
    assert not melding(run("toeren-te-hoog", steady(4, toerental=3000)))


def test_waarschuwingen_werken_ook_als_de_situatie_al_bestaat_bij_het_verbinden():
    """State warnings use `zolang`: an `als` never fires on the first value it sees, which would hide an engine that is
    ALREADY too hot when AutoCAN connects."""
    r = run("motor-te-warm", steady(30, koelvloeistof=112))
    assert melding(r, "error")
    assert melding(run("ijsgevaar", steady(20, buitentemperatuur=-2)))
    assert melding(run("tank-bijna-leeg", steady(40, brandstofniveau=5)))


def test_trage_signalen_gelden_niet_te_snel_als_onbekend():
    """Slow-changing PIDs are polled every few seconds: scripts that read them carry a longer `verouderd na`."""
    assert parse(LIB.get("motor-te-warm").text).stale_after >= 10
    assert parse(LIB.get("brandstofcorrectie-ver-weg").text).stale_after >= 30
    r = run("motor-te-warm", steady(60, step=7, koelvloeistof=112))        # one sample per 7 s
    assert melding(r, "error")
