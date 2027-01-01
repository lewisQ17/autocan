"""Dutch script/AI names for SignalBus keys (merged into signals.ALIASES by session/derived.py on import).

Targets are PID keys from kb.pids (checked by tests/drive/test_aliases.py), `afgeleid.*` keys published by
DerivedSignals, or DBC signals of the bundled DBCs (`dbc.<MESSAGE>.<SIGNAL>`, only present when that DBC is loaded and the
monitor runs). A name whose target is never published simply reads as unknown: scripts treat that as "condition false".

DBC-based names come from the community opendbc `fca_giorgio.dbc` (Alfa Romeo Giulia/Stelvio) as bundled in autocan/dbc;
scales that were checked against public recordings of real cars are listed in autocan/dbc/SOURCES.md, the others may be wrong.
"""
from __future__ import annotations

ALIASES_NL: dict[str, str] = {
    # --- from the OBD PIDs (kb.pids keys) ---
    "snelheid": "speed",
    "toerental": "rpm",
    "koelvloeistof": "coolant_temp",
    "motorbelasting": "engine_load",
    "gasklep": "throttle",
    "inlaatdruk": "map",
    "luchtdruk": "baro",
    "luchtmassa": "maf",
    "inlaattemperatuur": "intake_temp",
    "buitentemperatuur": "ambient_temp",
    "olietemperatuur": "oil_temp",
    "brandstofniveau": "fuel_level",
    "ontsteking": "timing_advance",
    "brandstofcorrectie_kort": "stft_b1",
    "brandstofcorrectie_lang": "ltft_b1",
    "koppel": "torque_actual",
    "kilometerstand": "odometer",
    "boordspanning_ecu": "ecu_voltage",
    # --- derived by session/derived.py ---
    "gaspedaal": "afgeleid.gaspedaal",
    "accu": "afgeleid.accu",
    "accuspanning": "afgeleid.accu",
    "versnelling": "afgeleid.versnelling",
    "achteruit": "afgeleid.achteruit",
    "turbodruk": "afgeleid.boost_kpa",
    "verbruik": "afgeleid.verbruik_l100",
    "verbruik_per_uur": "afgeleid.verbruik_lh",
    "vermogen": "afgeleid.vermogen_kw",
    "klop": "afgeleid.klop_indicatie",
    "ontsteking_terugname": "afgeleid.ontsteking_terugname",
    "lambda": "afgeleid.lambda",
    "g_kracht": "afgeleid.versnelling_g",
    "motor_draait": "afgeleid.motor_draait",
    # --- from the bundled DBCs (unverified on a real car) ---
    "rempedaal": "dbc.ABS_3.BRAKE_PEDAL_SWITCH",
    "stuurhoek": "dbc.EPS_1.STEERING_ANGLE",
    "dwarsversnelling": "dbc.ABS_2.LATERAL_ACCEL",
    "lengteversnelling": "dbc.ABS_2.LONG_ACCEL",
    "knipperlicht_links": "dbc.BCM_1.LEFT_TURN_STALK",
    "knipperlicht_rechts": "dbc.BCM_1.RIGHT_TURN_STALK",
    "oliedruk": "dbc.ENGINE_6.OIL_PRESSURE",
    "handrem": "dbc.PARK_BRAKE.PARK_BRAKE_ON",
    "rijstand": "dbc.DRIVE_MODE.DNA_MODE",
}
