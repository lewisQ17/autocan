"""T2: every forbidden keyword set (NL/EN/DE/IT), contextual rules, tricky names, and harmless names."""
from __future__ import annotations

import pytest

from autocan.tune import policy
from autocan.tune.model import CATEGORIES

from cal_helpers import tdef

EMISSIE = [
    # EN
    "EGR valve duty", "EGRVlvPosn", "egrvalve_target", "Exhaust gas recirculation rate", "DPF regeneration request",
    "GPF soot load model", "OPF enable", "Particulate filter limit", "Catalyst heating ignition retard",
    "Cat light-off spark", "Catalytic converter protection", "Readiness monitor flags", "Secondary air pump enable",
    "SAI valve", "EVAP purge duty", "Evaporative leak check", "Canister purge valve", "DTC enable mask P0420",
    "Fault code class", "Error code suppression", "MIL activation delay", "Check engine lamp", "Misfire detection",
    "Emission mode", "NOx sensor", "SCR dosing", "AdBlue tank", "Urea injection", "OBD monitor", "Vapor pressure sensor",
    "Malfunction indicator lamp",
    # NL
    "Uitlaatgasrecirculatie klep", "Roetfilter regeneratie", "Deeltjesfilter belading", "Katalysator opwarmen",
    "Kat opwarmen ontsteking", "Secundaire lucht pomp", "Gereedheidscodes", "Koolfilter spoelen",
    "Tankontluchting klep", "Foutcode masker", "Storingscode vrijgave", "Storingslampje", "Ontstekingsfouten herkenning",
    "Emissienorm", "Uitlaatgasterugvoer",
    # DE
    "AGR Ventil", "Abgasrückführung Sollwert", "Abgasrueckfuehrung Rate", "Ottopartikelfilter Beladung",
    "Rußfilter Regeneration", "Katalysatorheizen", "KatHeizen Zündwinkel", "Sekundärluftpumpe", "Sekundaerluft Ventil",
    "Readinesscode setzen", "Bereitschaftscode", "Tankentlüftungsventil", "Aktivkohlefilter Spülung",
    "Fehlercode Freigabe", "Fehlerspeicher Eintrag", "Motorkontrollleuchte", "Verbrennungsaussetzer Erkennung",
    "Emissionswarnung", "Harnstoffdosierung",
    # IT
    "Ricircolo gas di scarico", "Filtro antiparticolato rigenerazione", "Particolato carico", "FAP pulizia",
    "Catalizzatore riscaldamento", "Aria secondaria pompa", "Spurgo canister", "Vapori carburante",
    "Codice errore abilitazione", "Codice guasto maschera", "Spia avaria motore", "Mancata accensione diagnosi",
    "Prontezza monitor", "Emissioni limite", "Rigenerazione DPF",
]

LAMBDA_FORBIDDEN = [
    "Lambda sensor monitor enable", "LambdaSensorMonitorEnable", "Lambda sensor heater", "Lambda probe diagnosis",
    "O2 sensor switch", "HO2S heater duty", "Oxygen sensor plausibility", "Rear O2 sensor disable",
    "Lambda closed loop enable", "Lambda control", "Lambda controllo", "Lambda part load target", "Lambda trim limit", "Lambda off",
    "Lambdasonde Heizung", "Lambdasondenheizung", "Lambdaregelung Freigabe", "Lambda Teillast Sollwert",
    "Sauerstoffsensor Überwachung", "Lambdasonde abschalten", "Lambda aus",
    "Lambdasonde verwarming", "Zuurstofsensor bewaking", "Lambda regeling deellast", "Lambda uit",
    "Sonda lambda riscaldatore", "Sonda lambda diagnosi", "Lambda disabilitazione", "Lambda carico parziale",
    "Sensore ossigeno monitoraggio",
]

MONITOR_FORBIDDEN = [
    "Knock sensor diagnosis enable", "Monitor disable flags", "Plausibility check off", "Diagnose uitschakelen",
    "Bewaking vrijgave", "Überwachung Abschaltung", "Diagnose Freigabe", "Monitoraggio disabilitazione",
    "Diagnosi interruttore",
]

KILOMETER = [
    "Odometer backup", "ODO value", "Mileage storage", "Total distance counter",
    "Kilometerstand opslag", "Kilometerteller", "Tellerstand", "KM stand",
    "Kilometerzähler Kopie", "Tachostand", "Gesamtkilometer", "Laufleistung", "Wegstreckenzähler",
    "Contachilometri", "Chilometraggio totale", "Km totali", "Percorrenza memoria",
]

IMMO = [
    "Immobilizer code", "Immo off", "Immobiliser enable", "Key learn count", "Transponder ID", "PIN", "PIN code",
    "Security access level", "Seed key table", "SKC", "Anti theft flag",
    "Startonderbreker", "Sleutelcode", "Pincode", "Beveiligingscode", "Antidiefstal",
    "Wegfahrsperre aktiv", "WFS Code", "Startsperre", "Schlüsselanzahl", "Sicherheitszugriff", "Diebstahlschutz",
    "Immobilizzatore", "Chiave numero", "Antifurto", "Codice sicurezza", "Codice PIN",
]

VIN = [
    "VIN", "VIN storage", "Vehicle identification number", "Chassis number", "Frame number",
    "Chassisnummer", "Voertuigidentificatienummer", "Fahrgestellnummer", "Fahrzeugidentifizierungsnummer",
    "Numero di telaio", "Telaio",
]

ALLOWED = [
    ("Lambda WOT target", "brandstof"), ("Lambda target full load", "brandstof"), ("LambdaWotTarget", "brandstof"),
    ("Lambda Vollast Anreicherung", "brandstof"), ("Lambda pieno carico", "brandstof"),
    ("Lambda vollast doel", "brandstof"),
    ("Torque limit", "koppel"), ("Max engine torque", "koppel"), ("Drehmomentbegrenzung", "koppel"),
    ("Coppia massima", "koppel"), ("Koppelbegrenzer", "koppel"),
    ("Boost target", "lucht_turbo"), ("Ladedruck Sollwert", "lucht_turbo"), ("Wastegate duty", "lucht_turbo"),
    ("Ignition base timing", "ontsteking"), ("Knock retard limit", "ontsteking"), ("Zündwinkel Basis", "ontsteking"),
    ("Anticipo accensione", "ontsteking"), ("Ontstekingsvervroeging", "ontsteking"),
    ("Pedal map", "pedaal"), ("Fahrpedal Kennfeld", "pedaal"), ("Gaspedaal", "pedaal"),
    ("Injector dead time", "brandstof"), ("Kraftstoffdruck", "brandstof"),
    ("Rev limiter", "begrenzers"), ("Speed limiter", "begrenzers"), ("Vmax", "begrenzers"),
    ("Coolant fan on temperature", "koeling"), ("Kühlmittel Lüfter", "koeling"),
    ("Shift points", "versnellingsbak"), ("Getriebe Schaltpunkt", "versnellingsbak"),
    ("Some unnamed table", "overig"),
    ("Exhaust gas temperature protection", "overig"), ("Abgastemperatur Bauteilschutz", "overig"),
    ("Torque converter lockup", "koppel"), ("Category axis", "overig"), ("Catch can", "overig"),
    ("Pinion ratio", "overig"), ("Keyboard map", "overig"),
]


@pytest.mark.parametrize("name", EMISSIE)
def test_emission_keywords(name):
    cat, reason = policy.classify(tdef(name))
    assert cat == "verboden_emissie", name
    assert reason and "illegaal" in reason


@pytest.mark.parametrize("name", LAMBDA_FORBIDDEN)
def test_lambda_sensor_switches_are_forbidden(name):
    cat, reason = policy.classify(tdef(name))
    assert cat == "verboden_emissie", name
    assert reason


@pytest.mark.parametrize("name", MONITOR_FORBIDDEN)
def test_monitor_switches_are_forbidden(name):
    assert policy.classify(tdef(name))[0] == "verboden_emissie", name


@pytest.mark.parametrize("name", KILOMETER)
def test_odometer_keywords(name):
    cat, reason = policy.classify(tdef(name))
    assert cat == "verboden_kilometer", name
    assert "fraude" in reason


@pytest.mark.parametrize("name", IMMO)
def test_immobilizer_keywords(name):
    assert policy.classify(tdef(name))[0] == "verboden_immobilizer", name


@pytest.mark.parametrize("name", VIN)
def test_vin_keywords(name):
    assert policy.classify(tdef(name))[0] == "verboden_vin", name


@pytest.mark.parametrize("name,category", ALLOWED)
def test_allowed_names(name, category):
    cat, reason = policy.classify(tdef(name))
    assert reason is None, (name, reason)
    assert cat == category, name


@pytest.mark.parametrize("name", ["Lambda WOT target", "Lambda target full load", "Lambda Vollast Sollwert"])
def test_lambda_wot_with_role_stays_allowed(name):
    assert policy.classify(tdef(name, role="lambda_wot")) == ("brandstof", None)


def test_case_and_accent_insensitive():
    for n in ("egr VALVE", "eGr valve", "ABGASRÜCKFÜHRUNG", "abgasruckfuhrung", "KATALYSATOR", "Sekundärluft"):
        assert policy.classify(tdef(n))[0] == "verboden_emissie", n


def test_keyword_in_description_counts():
    cat, _ = policy.classify(tdef("Map 17", description="Controls the EGR valve"))
    assert cat == "verboden_emissie"


def test_keyword_in_source_id_counts():
    assert policy.classify(tdef("Table 3", source_id="KF_AGR_SOLL"))[0] == "verboden_emissie"


def test_keywords_beat_a_harmless_definition_category():
    """Fail closed: a definition that labels an EGR table as 'brandstof' still gets it forbidden."""
    assert policy.classify(tdef("EGR rate", category="brandstof"))[0] == "verboden_emissie"
    assert policy.classify(tdef("Lambda sensor heater", category="brandstof", role="lambda_wot"))[0] == "verboden_emissie"


def test_unknown_free_text_category_with_emission_word_is_forbidden():
    assert policy.classify(tdef("Table 9", category="Emissions"))[0] == "verboden_emissie"
    assert policy.classify(tdef("Table 9", category="DTC"))[0] == "verboden_emissie"
    assert policy.classify(tdef("Table 9", category="Odometer"))[0] == "verboden_kilometer"


def test_definition_forbidden_category_is_kept():
    for cat in ("verboden_emissie", "verboden_kilometer", "verboden_immobilizer", "verboden_vin"):
        c, reason = policy.classify(tdef("Harmless name", category=cat))
        assert c == cat and reason


def test_known_definition_category_is_kept_when_clean():
    assert policy.classify(tdef("Table 1", category="koeling")) == ("koeling", None)


def test_role_category_fallback():
    assert policy.classify(tdef("Table 1", role="boost_limit")) == ("lucht_turbo", None)
    assert policy.classify(tdef("Table 1", role="rev_limit")) == ("begrenzers", None)


def test_every_result_is_a_known_category():
    for n in EMISSIE + KILOMETER + IMMO + VIN + [a for a, _ in ALLOWED]:
        assert policy.classify(tdef(n))[0] in CATEGORIES


def test_reason_names_the_keyword():
    _, reason = policy.classify(tdef("EGR valve"))
    assert "egr" in reason
    _, reason = policy.classify(tdef("Lambda sensor heater"))
    assert "lambda" in reason.lower()


def test_forbidden_dict_has_all_four_languages():
    for cat, spec in policy.FORBIDDEN.items():
        assert set(spec["keywords"]) == {"nl", "en", "de", "it"}, cat
        assert all(spec["keywords"][lang] for lang in ("nl", "en", "de", "it")), cat
    for words in (policy.LAMBDA_CONTEXT, policy.SWITCH_WORDS, policy.MONITOR_WORDS):
        assert set(words) == {"nl", "en", "de", "it"}


def test_normalize():
    assert policy.normalize("EGRVlvPosn") == "egr vlv posn"
    assert policy.normalize("Abgasrückführung") == policy.normalize("Abgasrueckfuehrung")
    assert policy.normalize("Rußfilter") == "russfilter"
    assert policy.normalize(None) == ""
