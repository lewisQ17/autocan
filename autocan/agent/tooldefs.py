"""Tool definitions of the agent door: names, Dutch descriptions, JSON Schema, minimum level and (for modules without a
Session method yet) the HTTP route the tool stands for. Static data, no heavy imports: the MCP bridge process only
needs this file (plus aiohttp).

Levels (docs/V3.md rule 8). The human sets the level in the Agents screen; no tool can change it:
    0 uit   1 lezen (standaard)   2 + scannen, opnemen en scripts bewaren   3 + scripts aan en geleerde acties sturen
    4 + coderen (nooit veiligheidsrelevante functies)
A tool above the current level is never run for the agent: it becomes a proposal that a human approves.

There is deliberately no tool for: settings, the level, tokens, releasing the noodstop, approving proposals, choosing or
connecting an adapter, sending free CAN frames, UDS write services, the one human test-fire of a learned action,
integrations (MQTT/HTTP push would let data leave), GPS input, file uploads, and safety-relevant coding. NOT_AVAILABLE
lists them for the guide and the Agents screen. Tests pin the complete list (tests/agent/test_tooldefs.py).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

OFF, READ_LEVEL, SAVE_LEVEL, ACT_LEVEL, CODE_LEVEL = 0, 1, 2, 3, 4
MAX_LEVEL = CODE_LEVEL
LEVEL_NAMES = {
    0: ("Uit", "Agents kunnen niets. Er wordt ook geen voorstel gemaakt."),
    1: ("Lezen", "Alles bekijken: gegevens, foutcodes, live waarden, ritten, kennisbank. Niets wijzigt in de auto of de app."),
    2: ("Scannen en bewaren", "Ook scans en opnames starten, scripts bewaren, gegevens opslaan. Nog steeds niets naar de auto sturen."),
    3: ("Acties", "Ook scripts aan- en uitzetten, geleerde acties sturen die jij zelf getest hebt, foutcodes wissen en eigen gegevens verwijderen. "
         "De veiligheidscontrole blijft gelden. Waarschuwingen uitzetten kan nooit."),
    4: ("Coderen", "Ook coderingsplannen maken en toepassen op comfort-modules. Veiligheidsrelevante functies nooit."),
}

READ, SAVE, ACT, CODE = "lezen", "bewaren", "actie", "coderen"
KIND_OF_LEVEL = {1: READ, 2: SAVE, 3: ACT, 4: CODE}

# What an agent can never do, whatever the level, and why. (Shown in the guide and in the Agents screen.)
NOT_AVAILABLE: tuple[tuple[str, str], ...] = (
    ("Instellingen wijzigen (ook 'zenden' en 'schrijven' aanzetten)", "Dat bepaalt alleen de mens, in de app zelf."),
    ("Het agentniveau, sleutels of voorstellen goedkeuren", "Een agent kan zijn eigen rechten niet verhogen."),
    ("De noodstop loslaten", "Alleen een mens geeft de noodstop vrij. Indrukken kan een agent wel."),
    ("Een adapter kiezen of verbinden", "Welke hardware met de auto praat is een keuze van de mens."),
    ("Zelf CAN-berichten of vrije UDS-opdrachten sturen", "Alleen door jou geleerde en getest acties gaan de auto in."),
    ("Een geleerde actie voor het eerst testen", "De eerste testmeting doet een mens met een bevestiging."),
    ("Integraties instellen (MQTT, HTTP-push, InfluxDB)", "Daarmee kunnen autogegevens de computer verlaten."),
    ("Locatie (GPS) in een rit zetten, bestanden uploaden of een zip-export maken", "Dit kan alleen via het scherm."),
    ("Veiligheidsrelevante codering (gordelalarm, rijhulpsystemen, ESC, wettelijke verlichting, video tijdens het rijden)",
     "Die vraagt een extra bevestiging van een mens en is nooit beschikbaar voor agents."),
    ("Tunen: zelf kaarten toepassen, exporteren, stock markeren, grenzen of rollen zetten of een motorcomputer schrijven",
     "Een agent vraagt het met tune_request_action; alleen de mens voert het uit door goed te keuren in de app (docs/V4.md v4.2)."),
    ("Tunen: eigen plug-ins aanzetten of een beeld verwijderen", "Dat beslist alleen de mens, ook niet via een verzoek."),
    ("Tunen pro: klantgegevens van de werkplaats, sensoren instellen of starten, meetbladen of bestanden inlezen, een "
     "signaal bevestigen of een rapport bewaren", "Dat doet alleen de mens in de app; een signaal of kaartdefinitie bewaren kan "
                                                 "een agent wel vragen."),
)

_HEX_ID = r"^(0[xX])?[0-9a-fA-F]{1,8}$"
_SAFE_ID = r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,79}$"
_DTC = r"^[PCBUpcbu][0-3][0-9A-Fa-f]{3}$"
_SHA = {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9]{0,63}$",
        "description": "sha256-id (64 hex-tekens) zoals tune_list_images/defs die geven."}
_LOG_ID = {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}$", "description": "Id uit tune_list_logs."}
_TUNE_EDITS = {"type": "array", "minItems": 1, "maxItems": 2000, "items": {
    "type": "object", "properties": {"table": {"type": "string", "minLength": 1, "maxLength": 200},
                                     "row": {"type": "integer", "minimum": 0, "maximum": 10000},
                                     "col": {"type": "integer", "minimum": 0, "maximum": 10000},
                                     "value": {"type": "number"}, "reason": {"type": "string", "maxLength": 300}},
    "required": ["table", "row", "col", "value"], "additionalProperties": False}}
_PROFILE = {"type": "string", "enum": ["zuinig", "koppel", "levensduur", "standaard"]}
_PROPOSE_EDITS = {**_TUNE_EDITS, "items": {**_TUNE_EDITS["items"], "properties": {
    **_TUNE_EDITS["items"]["properties"], "reason": {"type": "string", "minLength": 3, "maxLength": 300}},
    "required": ["table", "row", "col", "value", "reason"]}}
_AXIS_EDITS = {"type": "array", "maxItems": 2000, "items": {
    "type": "object", "properties": {"table": {"type": "string", "minLength": 1, "maxLength": 200},
                                     "axis": {"type": "string", "enum": ["x", "y"]},
                                     "index": {"type": "integer", "minimum": 0, "maximum": 4096},
                                     "value": {"type": "number"}, "reason": {"type": "string", "maxLength": 300}},
    "required": ["table", "axis", "index", "value"], "additionalProperties": False},
    "description": "As-wijzigingen (docs/V5.md): as blijft strikt stijgend/dalend; meer dan 10 % t.o.v. stock bevestigt "
                   "alleen de mens."}
_PROPOSE_AXIS = {**_AXIS_EDITS, "items": {**_AXIS_EDITS["items"], "properties": {
    **_AXIS_EDITS["items"]["properties"], "reason": {"type": "string", "minLength": 3, "maxLength": 300}},
    "required": ["table", "axis", "index", "value", "reason"]}}
_EDITOR_ID = {"type": "string", "pattern": r"^[0-9a-f]{16}$", "description": "Bewerksessie-id uit tune_editor_start."}
_EDITOR_OPS = ("set", "add", "multiply", "add_pct", "fill", "interp_rows", "interp_cols", "interp_bilinear", "smooth",
               "paste")                                     # = tune/pro/editor.py OPS
_SEL = {"type": "object", "properties": {k: {"type": "integer", "minimum": 0, "maximum": 10000} for k in ("r0", "c0", "r1", "c1")},
        "required": ["r0", "c0", "r1", "c1"], "additionalProperties": False,
        "description": "Selectie (rij/kolom van twee hoeken, vanaf 0). Weglaten = hele tabel."}
_SESSION_ID = {"type": "string", "pattern": r"^ts_[0-9a-f]{12}$", "description": "Werkboek-id uit tune_session_list."}
_REQUEST_ID = {"type": "string", "pattern": r"^tr_[0-9a-f]{12}$", "description": "Verzoek-id uit tune_requests_list."}
_REQUEST_KINDS = ("apply", "export", "mark_stock", "set_limits", "set_roles", "flash", "mapfind_save",
                  "checksum_fix")    # = tune/requests.py KINDS (pinned)
_LOG_COLUMNS = ("rpm", "speed", "load", "map", "boost", "baro", "iat", "ambient", "lambda", "lambda_meas", "lambda_cmd",
                "stft", "ltft", "advance", "klop", "retard", "coolant", "oil", "throttle", "pedal", "gear", "torque", "maf",
                "power_kw", "fuel_lh", "volt")            # = tune/datalog.py COLUMNS (pinned in tests/tune/ai)
_COL_NAME = {"type": "string", "pattern": r"^[a-z][a-z0-9_]{0,23}$"}
# v5 pro areas (docs/V5.md)
_FT_RUN = {"type": "string", "pattern": r"^ft_[0-9a-f]{12}$", "description": "Run-id uit tune_firsttest_new_run."}
_SIG_ID = {"type": "string", "pattern": r"^(tr|pr|rq|pb)_[0-9a-f]{12}$", "description": "Id uit een tune_signals-tool."}
_XW_JOB = {"type": "string", "pattern": r"^xw_[0-9a-f]{12}$", "description": "Opdracht-id uit tune_extern_status."}
_WS_VEHICLE = {"type": "string", "pattern": r"^wv_[0-9a-f]{12}$", "description": "Voertuig-id uit de Werkplaats."}
_DYNO_ID = {"type": "string", "pattern": r"^[0-9a-f]{10}$", "description": "Id uit tune_dyno_runs of tune_dyno_sheets."}
_V6_KEY = {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,79}$", "description": "Modulesleutel uit v6_topology (bv. 18da28f1)."}
_DID_HEX = {"type": "string", "pattern": r"^(0[xX])?[0-9a-fA-F]{4}$"}
_ECU_KEY = {"type": "string", "minLength": 1, "maxLength": 80, "description": "Modulesleutel uit get_vehicle (bv. de motor)."}
_FT_STEPS = ("adapter", "buses", "sgw", "ecus", "obd_pids", "mfr_dids", "idle_log", "drive_log", "health")
_DYNO_STD = {"type": "string", "enum": ["none", "j1349", "din70020"]}


@dataclass(frozen=True, slots=True)
class Route:
    """How a tool without its own Session method reaches the app: the documented HTTP endpoint of its module."""
    method: str
    path: str                                  # "/api/dtc/{code}/advice"
    path_args: tuple[str, ...] = ()
    query_args: tuple[str, ...] = ()
    body: bool = False                         # every other argument becomes the JSON body


@dataclass(frozen=True, slots=True)
class ToolDef:
    name: str
    description: str
    schema: dict
    level: int = READ_LEVEL                    # minimum agent level
    touches_bus: bool = False                  # sends read-only diagnostics to the car: rate limited
    timeout: float = 20.0
    route: Route | None = None
    proposable: bool = True                    # above the level: becomes a proposal (False: simply refused)

    @property
    def kind(self) -> str:
        return KIND_OF_LEVEL[self.level]

    @property
    def title(self) -> str:
        first = self.description.split(". ")[0].rstrip(".")
        return first if len(first) <= 90 else first[:87] + "..."


def _obj(props: dict | None = None, required: tuple[str, ...] = (), extra: bool = False) -> dict:
    return {"type": "object", "properties": props or {}, "required": list(required), "additionalProperties": extra}


_S = {"type": "string"}
NO_ARGS: dict = _obj()
_ID = {"type": "string", "pattern": _SAFE_ID, "description": "Id zoals een lijst-tool die teruggeeft."}
_YES = {"type": "boolean", "enum": [True], "description": "Moet true zijn: een bewuste bevestiging."}
_BODY = _obj(extra=True)                       # body passed on as is; the module validates it
_NOTE = {"type": "string", "maxLength": 200}
_INT = lambda lo, hi: {"type": "integer", "minimum": lo, "maximum": hi}   # noqa: E731


def _t(name: str, description: str, schema: dict | None = None, level: int = READ_LEVEL, *, bus: bool = False,
       timeout: float = 20.0, route: Route | None = None, proposable: bool = True) -> ToolDef:
    return ToolDef(name, description, schema if schema is not None else NO_ARGS, level, bus, timeout, route, proposable)


def _get(path: str, *query: str, args: tuple[str, ...] = ()) -> Route:
    return Route("GET", path, args, tuple(query))


def _post(path: str, *, args: tuple[str, ...] = (), body: bool = True) -> Route:
    return Route("POST", path, args, (), body)


TOOLS: tuple[ToolDef, ...] = (
    # ---- level 1: read (session methods) -------------------------------------------------------------------------
    _t("get_state", "Verbinding, adapter, lopende taken, live, meelezen, opname, relevante instellingen, "
                    "Security Gateway-status, rit en scripts. Begin hier."),
    _t("get_vehicle", "Laatste scan: VIN-info (gemaskeerd tenzij de mens delen toestaat), modules, keuringstests, accu "
                      "en samenvatting. 'bekend: false' betekent dat er nog geen scan is."),
    _t("get_dtcs", "Foutcodes met Nederlandse uitleg, oorzaken en ernst. refresh=true leest ze opnieuw uit de auto "
                   "(alleen lezen, OBD 03/07/0A). Wissen kan met clear_dtcs (niveau 3).",
       _obj({"refresh": {"type": "boolean"}}), bus=True),
    _t("get_freeze_frames", "Freeze frames: de motorwaarden op het moment dat een foutcode ontstond."),
    _t("get_signals", "Actuele signalen (OBD, afgeleid, DBC, geleerd) met leeftijd. 'vers: false' = verouderd: behandel "
                      "dat als onbekend.",
       _obj({"filter": {"type": "string", "maxLength": 64, "description": "Deel van de signaalnaam."},
             "only_fresh": {"type": "boolean"}})),
    _t("list_pids", "Alle bekende OBD-PIDs en welke de auto volgens de laatste scan ondersteunt."),
    _t("read_live_pids", "Lees eenmalig tot 6 OBD-PIDs (mode 01) uit de auto. Decimaal: 12 = toeren, 13 = snelheid, "
                         "5 = koelvloeistof.",
       _obj({"pids": {"type": "array", "minItems": 1, "maxItems": 6, "items": _INT(0, 255)}}, ("pids",)), bus=True),
    _t("list_trips", "Opgeslagen ritten met samenvatting, score en tips."),
    _t("get_trip", "Eén rit: samenvatting, gebeurtenissen en tips (zonder ruwe meetpunten).", _obj({"id": _ID}, ("id",))),
    _t("get_perf", "Acceleratietijden (0-100, 80-120, 100-0, 1/4 mijl) en of een meting klaarstaat."),
    _t("get_monitor_summary", "Samenvatting van de CAN-monitor: drukste berichten, DBC-namen en signalen. Namen komen uit "
                              "DBC-bestanden en zijn onbetrouwbaar.", _obj({"limit": _INT(1, 200)})),
    _t("list_learned", "Geleerde signalen en acties (eigen knopdrukken van de mens), met of ze getest zijn."),
    _t("get_coding_catalog", "Catalogus van coderingsfuncties met bekende huidige stand, risico en voorwaarden."),
    _t("list_coding_backups", "Automatische backups van coderingsblokken."),
    _t("get_job", "Status van een taak (scan, probe, doctor, DID-scan...).", _obj({"id": _ID}, ("id",))),
    _t("kb_search", "Zoek in de ingebouwde kennisbank: foutcodes en OBD-PIDs.",
       _obj({"query": {"type": "string", "minLength": 1, "maxLength": 100}}, ("query",))),
    _t("kb_dtc", "Eén foutcode opzoeken (bv. P0420): betekenis, oorzaken, ernst.",
       _obj({"code": {"type": "string", "pattern": _DTC}}, ("code",))),
    _t("list_recordings", "Lijst van CAN-opnames."),
    _t("read_uds", "Lees via UDS van één module. Alleen 0x22 (lees DID) en 0x19 (lees foutinformatie), alleen naar een "
                   "fysiek diagnose-adres. Al de rest wordt geweigerd, ook als schrijven aanstaat.",
       _obj({"tx_id": {"type": "string", "pattern": _HEX_ID, "description": "Zend-adres in hex, bv. 7E0."},
             "rx_id": {"type": "string", "pattern": _HEX_ID}, "extended": {"type": "boolean"}, "bus": _INT(0, 15),
             "data": {"type": "string", "minLength": 2, "maxLength": 16, "pattern": r"^[0-9a-fA-F]+$",
                      "description": "Verzoek in hex, bv. 22F190."},
             "timeout": {"type": "number", "minimum": 0.05, "maximum": 5}}, ("tx_id", "data")), bus=True),
    _t("read_ecu_dtcs", "Lees de foutcodes van één module via UDS (0x19), alleen lezen.",
       _obj({"ecu": {"type": "string", "minLength": 1, "maxLength": 80, "description": "Sleutel uit get_vehicle."}},
            ("ecu",)), bus=True),
    _t("get_ecu_dids", "Resultaat van de laatste DID-scan van een module.",
       _obj({"ecu": {"type": "string", "minLength": 1, "maxLength": 80}}, ("ecu",))),
    _t("get_sgw", "Security Gateway: instelling van de mens, wat AutoCAN detecteerde en wat dat betekent."),
    _t("get_keuring", "Keuringscontrole: motorlampje, keuringstests, permanente codes en het oordeel."),
    _t("get_history", "Scangeschiedenis per voertuig: nieuwe en verdwenen foutcodes, accutrend."),
    _t("list_scripts", "Opgeslagen scripts, of ze aanstaan, en waarschuwingen."),
    _t("get_script", "Eén script met tekst en fouten.", _obj({"id": _ID}, ("id",))),
    _t("validate_script", "Controleer scripttekst zonder iets te bewaren: fouten per regel en waarschuwingen.",
       _obj({"text": {"type": "string", "minLength": 1, "maxLength": 8000}}, ("text",))),
    _t("get_script_names", "Welke signaal- en actienamen een script mag gebruiken."),
    _t("get_script_examples", "Voorbeeldscripts."),
    _t("get_script_log", "Wat scripts recent deden.", _obj({"n": _INT(1, 200)})),
    _t("dry_run_script", "Laat een script proefdraaien op recente signalen of op een rit/opname. Verstuurt niets.",
       _obj({"id": _ID, "recording": {"type": "string", "maxLength": 120}}, ("id",))),
    _t("get_estop", "Staat de noodstop aan?"),
    _t("list_dbc", "Geladen DBC-bestanden (signaalnamen)."),
    _t("get_app_log", "Laatste regels van het AutoCAN-logboek.", _obj({"n": _INT(1, 500)})),
    _t("get_agent_activity", "Wat agents recent deden (zelfde lijst als het Agents-scherm)."),
    _t("list_proposals", "Eerdere voorstellen van agents en wat de mens ermee deed."),
    _t("press_estop", "Druk de noodstop in: alle scripts en acties stoppen meteen. Alleen een mens geeft hem weer vrij."),

    # ---- level 1: read (modules reached through their documented endpoints) ------------------------------------
    _t("get_vehicle_profile", "Welke auto het is (merk, model, jaar, motor) en uit welke bronnen de waarden komen.",
       route=_get("/api/vehicle/profile")),
    _t("get_manufacturer_values", "Merkspecifieke waarden die de auto werkelijk antwoordt, met bron en zekerheid.",
       route=_get("/api/vehicle/values")),
    _t("list_custom_pids", "Eigen PIDs van de mens.", route=_get("/api/custom-pids")),
    _t("list_car_packs", "Geladen autopakketten.", route=_get("/api/packs")),
    _t("decode_status", "Draait de automatische decodering en hoeveel berichten zijn gezien?",
       route=_get("/api/decode/status")),
    _t("decode_summary", "Gewone-taal samenvatting van wat er te decoderen valt.", route=_get("/api/decode/summary")),
    _t("decode_messages", "Per CAN-bericht wat gevonden is: velden, betekenis en zekerheid.",
       route=_get("/api/decode/messages")),
    _t("decode_changed", "Wat veranderde er de laatste seconden in de CAN-berichten?",
       _obj({"since": {"type": "number", "minimum": 0}}), route=_get("/api/decode/changed", "since")),
    _t("decode_export_dbc", "Gedecodeerde signalen als DBC-tekst (kan lang zijn en wordt dan afgekapt).",
       route=_get("/api/decode/export.dbc")),
    _t("decode_export_json", "Gedecodeerde signalen als JSON (OBDb-stijl).", route=_get("/api/decode/export.json")),
    _t("list_functions", "Functies die in deze auto bestaan, of ze aan of uit staan, risico en hoe je ze aanzet.",
       route=_get("/api/functions")),
    _t("get_function", "Eén functie: stand, hoe dat bekend is, bron, zekerheid en wat je moet doen.",
       _obj({"id": _ID}, ("id",)), route=_get("/api/functions/{id}", args=("id",))),
    _t("get_proxi_view", "De ingelezen proxi-dump byte voor byte met wat elke byte volgens de bronnen kan betekenen.",
       route=_get("/api/functions/proxi")),
    _t("list_script_library", "De scriptbibliotheek: welke scripts bij deze auto passen.",
       route=_get("/api/scripts/library")),
    _t("list_script_packs", "Pakketten scripts in één tik (Dagelijks gebruik, Accu, Diesel ...) en per script of het bij deze auto past.",
       route=_get("/api/scripts/packs")),
    _t("check_script", "Past dit script bij deze auto? Per signaal en per geleerde knop wat ontbreekt, in gewone taal. Bewaart niets.",
       _obj({"text": {"type": "string", "minLength": 1, "maxLength": 8000}}, ("text",)), SAVE_LEVEL, route=_post("/api/scripts/check")),
    _t("get_doctor", "Resultaat van de laatste adapter-check.", route=_get("/api/doctor/run")),
    _t("list_garage", "Auto's in de garage van de mens.", route=_get("/api/garage")),
    _t("list_maintenance", "Onderhoud en herinneringen.", route=_get("/api/maintenance")),
    _t("get_export_catalog", "Wat de mens kan exporteren.", route=_get("/api/export/catalog")),
    _t("get_dyno", "Gemeten vermogen/koppelcurve (schatting).", route=_get("/api/dyno")),
    _t("list_laps", "Rondetijden.", route=_get("/api/laps")),
    _t("get_alerts", "Waarschuwingsdrempels van de mens.", route=_get("/api/alerts")),
    _t("get_mode06", "Mode 06: resultaten van de eigen tests van de auto.", route=_get("/api/mode06")),
    _t("get_dtc_advice", "Mag ik nog rijden met deze foutcode? Oorzaak, gevolg, eerste controles.",
       _obj({"code": {"type": "string", "pattern": _DTC}}, ("code",)), route=_get("/api/dtc/{code}/advice", args=("code",))),

    # ---- level 1: Tunen, read only (docs/V4.md T6) -------------------------------------------------------------
    _t("tune_status", "Tunen: herkende motorcomputer, familie, wat AutoCAN er wel en niet mee kan, grenzen, profielen "
                      "en eerlijke kanttekeningen. Niets is getest op een echte auto.", route=_get("/api/tune/status")),
    _t("tune_families", "Tunen: bekende motorcomputer-families met wat lezen/schrijven kan en met welke tool, met bronnen.",
       route=_get("/api/tune/families")),
    _t("tune_ident", "Tunen: herken de motorcomputer (alleen lezen, UDS 0x22). Geeft familie en zekerheid.",
       _obj({"address": {"type": "string", "pattern": _HEX_ID, "description": "Diagnose-adres in hex (standaard 7E0)."}}),
       bus=True, timeout=30.0),
    _t("tune_list_images", "Tunen: ingelezen kalibratiebeelden (stock en bewerkt).", route=_get("/api/tune/images")),
    _t("tune_list_defs", "Tunen: ingelezen kaartdefinities (XDF, A2L, RomRaider, AutoCAN JSON) met waarschuwingen.",
       route=_get("/api/tune/defs")),
    _t("tune_tables", "Tunen: alle tabellen van een beeld met categorie, rol en of ze verboden zijn.",
       _obj({"image": _SHA, "def": _SHA}, ("image", "def")), route=_get("/api/tune/tables", "image", "def")),
    _t("tune_table", "Tunen: één tabel met waarden, assen en de stockwaarden.",
       _obj({"image": _SHA, "def": _SHA, "name": {"type": "string", "minLength": 1, "maxLength": 200}},
            ("image", "def", "name")), route=_get("/api/tune/table", "image", "def", "name")),
    _t("tune_diff", "Tunen: verschil tussen twee beelden, per tabel en cel.",
       _obj({"a": _SHA, "b": _SHA, "def": _SHA}, ("a", "b")), route=_get("/api/tune/diff", "a", "b", "def")),
    _t("tune_check", "Tunen: controleer wijzigingen tegen de grenzen (stock, profiel, koppelgrens, LSPI, verboden "
                     "tabellen). Past niets toe.",
       _obj({"image": _SHA, "def": _SHA, "edits": {**_TUNE_EDITS, "minItems": 0}, "axis_edits": _AXIS_EDITS,
             "profile": _PROFILE}, ("image", "def"))),
    _t("tune_list_logs", "Tunen: opgenomen datalogs.", route=_get("/api/tune/logs")),
    _t("tune_log_health", "Tunen: gezondheid van een datalog (t.o.v. een stock-log als baseline), met bevindingen.",
       _obj({"id": _LOG_ID, "baseline": _LOG_ID}, ("id",)),
       route=_get("/api/tune/logs/{id}/health", "baseline", args=("id",))),
    _t("tune_live_read", "Tunen live: rijen van de lopende log na een cursor (begin met since=0, geef daarna de cursor uit "
                         "het antwoord terug), met kolommen, eenheden en gebeurtenissen (vol gas begin/einde, klop-indicatie). "
                         "wait = tot zoveel seconden wachten op nieuwe rijen.",
       _obj({"since": _INT(0, 2**53), "max": _INT(1, 600), "wait": {"type": "number", "minimum": 0, "maximum": 10}}),
       timeout=20.0, route=_get("/api/tune/logs/live", "since", "max", "wait")),
    _t("tune_live_now", "Tunen live: de nieuwste meting van de lopende log per kolom, plus de laatste gebeurtenissen.",
       route=_get("/api/tune/logs/now")),
    _t("tune_log_query", "Tunen: lees een stuk van een log: kolommen (komma-gescheiden), tijdvenster in seconden, filter "
                         "zoals pedal>90 and rpm>=3000, max_points. Met min/gem/max over alle passende rijen.",
       _obj({"id": _LOG_ID, "columns": {"type": "string", "maxLength": 400}, "t_from": {"type": "number", "minimum": 0},
             "t_to": {"type": "number", "minimum": 0}, "max_points": _INT(1, 2000),
             "where": {"type": "string", "maxLength": 300}}, ("id",)),
       route=_get("/api/tune/logs/{id}/query", "columns", "t_from", "t_to", "max_points", "where", args=("id",))),
    _t("tune_log_compare", "Tunen: vergelijk twee logs: per vol-gas-stuk min/gem/max en per toerentalvak (500 tpm) het "
                           "verschil B - A van wat beide maten.",
       _obj({"a": _LOG_ID, "b": _LOG_ID}, ("a", "b")), route=_get("/api/tune/logs/compare", "a", "b")),
    _t("tune_proposals", "Tunen: bewaarde voorstellen (profiel en vrije wijzigingen) met hun controles. Een mens past ze toe.",
       route=_get("/api/tune/proposals")),
    _t("tune_session_list", "Tunen: werkboeken (doel, motorcomputer, aantal stappen).", route=_get("/api/tune/sessions")),
    _t("tune_requests_list", "Tunen: jouw verzoeken aan de mens (toepassen, exporteren, stock, grenzen, rollen, schrijven) met "
                             "status, controle bij het vragen en wat de mens besliste.", route=_get("/api/tune/requests")),
    _t("tune_request_status", "Tunen: één verzoek: status (wacht, uitgevoerd, mislukt, geweigerd, verlopen), resultaat en de "
                              "hercontrole bij het goedkeuren.",
       _obj({"id": _REQUEST_ID}, ("id",)), route=_get("/api/tune/requests/{id}", args=("id",))),
    _t("tune_session_get", "Tunen: één werkboek met alle stappen (notities, logs, gezondheid, voorstellen, toepassingen, "
                           "oordelen).", _obj({"id": _SESSION_ID}, ("id",)),
       route=_get("/api/tune/sessions/{id}", args=("id",))),
    _t("tune_session_markdown", "Tunen: een werkboek als markdown-tekst (om te delen of na te lezen).",
       _obj({"id": _SESSION_ID}, ("id",)), route=_get("/api/tune/sessions/{id}/markdown", args=("id",))),

    # ---- level 1: Tunen pro (docs/V5.md), read only -----------------------------------------------------------
    _t("tune_firsttest_status", "Tunen eerste test: de stappen van de zelfdiagnose (alleen lezen) en welke diensten ze sturen.",
       route=_get("/api/tune/pro/firsttest/status")),
    _t("tune_firsttest_report", "Tunen eerste test: het rapport van een run (geredigeerd: chassisnummer deels, geen serienummers, "
                                "geen locatie). Elke stap is geslaagd, mislukt of onbekend, met bewijsregels.",
       _obj({"id": _FT_RUN, "format": {"type": "string", "enum": ["json", "markdown", "both"]}}, ("id",)),
       route=_get("/api/tune/pro/firsttest/runs/{id}/report", "format", args=("id",))),
    _t("tune_mapfind_candidates", "Tunen kaartzoeker: gevonden kandidaat-kaarten van een doorzocht beeld met zekerheid "
                                  "(hoog/middel/laag) en waarom. Een kandidaat is een vermoeden, geen bewezen kaart.",
       _obj({"image": _SHA, "confidence": {"type": "string", "enum": ["hoog", "middel", "laag"]},
             "kind": {"type": "string", "enum": ["2d", "1d"]}, "offset": _INT(0, 100000), "limit": _INT(1, 500)}, ("image",)),
       route=_get("/api/tune/pro/mapfind/candidates", "image", "confidence", "kind", "offset", "limit")),
    _t("tune_mapfind_preview", "Tunen kaartzoeker: de waarden en assen van één kandidaat-kaart.",
       _obj({"image": _SHA, "id": {"type": "string", "pattern": r"^[0-9a-z][0-9a-z\-]{0,63}$"}}, ("image", "id")),
       route=_get("/api/tune/pro/mapfind/preview", "image", "id")),
    _t("tune_editor_packs", "Tunen editor: kaartgroepen (per categorie en rol) van een beeld, om samen te bekijken. Verboden "
                            "tabellen zitten er nooit in.",
       _obj({"image": _SHA, "def": _SHA}, ("image", "def")), route=_get("/api/tune/pro/editor/packs", "image", "def")),
    _t("tune_editor_compare", "Tunen editor: één tabel naast elkaar in 1 tot enkele beelden, met verschil absoluut en in % "
                              "t.o.v. het referentiebeeld. images = id's met komma's.",
       _obj({"def": _SHA, "table": {"type": "string", "minLength": 1, "maxLength": 200},
             "images": {"type": "string", "pattern": r"^[A-Za-z0-9]{1,64}(,[A-Za-z0-9]{1,64}){0,7}$"}, "ref": _SHA},
            ("def", "table", "images")),
       route=_get("/api/tune/pro/editor/compare", "def", "table", "images", "ref")),
    _t("tune_formats", "Tunen formaten: welke bestandsformaten AutoCAN leest en schrijft (bin, Intel HEX, S-record) en welke "
                       "niet (versleutelde tool-bestanden).", route=_get("/api/tune/formats")),
    _t("tune_checksums", "Tunen checksums: welke checksum-plug-ins er zijn, met bron en licentie, en per familie wat AutoCAN "
                         "wel en niet kan controleren of corrigeren.", route=_get("/api/tune/checksums")),
    _t("tune_sensors_status", "Tunen sensoren: ingestelde externe sensoren (breedband-lambda, EGT, eigen CAN-velden) met hun "
                              "laatste waarde. Onbekende protocollen staan als onbekend.", route=_get("/api/tune/pro/sensors")),
    _t("tune_dyno_correction", "Tunen dyno: de luchtcorrectiefactor (SAE J1349 of DIN 70020, indicatief) voor temperatuur, "
                               "luchtdruk en vochtigheid.",
       _obj({"std": _DYNO_STD, "t_c": {"type": "number", "minimum": -40, "maximum": 60},
             "p_kpa": {"type": "number", "minimum": 50, "maximum": 110}, "rh_pct": {"type": "number", "minimum": 0, "maximum": 100}},
            ("t_c", "p_kpa")),
       route=_get("/api/tune/pro/dyno/correction", "std", "t_c", "p_kpa", "rh_pct")),
    _t("tune_dyno_runs", "Tunen dyno: bewaarde vermogensmetingen (schattingen uit een log) met piek en kwaliteit.",
       route=_get("/api/tune/pro/dyno/runs")),
    _t("tune_dyno_sheets", "Tunen dyno: ingelezen meetbladen van een echte rollenbank (door de mens ingelezen).",
       route=_get("/api/tune/pro/dyno/sheets")),
    _t("tune_signals_status", "Tunen signalen: status van het zoeken naar onbekende fabrikantwaarden (DID's): lopende opname, "
                              "sporen, voorstellen en open verzoeken.", route=_get("/api/tune/pro/discover/status")),
    _t("tune_signals_proposals", "Tunen signalen: voorstellen 'deze DID is waarschijnlijk X' met zekerheid en bewijs "
                                 "(correlatie, schaal, vol-gas-stukken).",
       _obj({"status": {"type": "string", "maxLength": 20}, "trace": _SIG_ID}),
       route=_get("/api/tune/pro/discover/proposals", "status", "trace")),
    _t("tune_signals_traces", "Tunen signalen: opgenomen sporen (ruwe DID-bytes naast bekende signalen).",
       route=_get("/api/tune/pro/discover/traces")),
    _t("tune_firsttest_run", "Tunen eerste test: één run met de status van elke stap (geslaagd, mislukt, onbekend, bezig).",
       _obj({"id": _FT_RUN}, ("id",)), route=_get("/api/tune/pro/firsttest/runs/{id}", args=("id",))),
    _t("tune_signals_record_status", "Tunen signalen: de lopende opname (welke module en DID's, hoeveel metingen, wie ze "
                                     "startte).", route=_get("/api/tune/pro/discover/record/status")),
    _t("tune_signals_confirmed", "Tunen signalen: door de mens bevestigde eigen signalen (naam, DID, schaal).",
       route=_get("/api/tune/pro/discover/confirmed")),
    _t("tune_signals_requests", "Tunen signalen: open en afgehandelde verzoeken om een signaal te bevestigen.",
       route=_get("/api/tune/pro/discover/requests")),
    _t("tune_dyno_run", "Tunen dyno: één bewaarde vermogensmeting met de volledige curve.",
       _obj({"id": _DYNO_ID}, ("id",)), route=_get("/api/tune/pro/dyno/runs/{id}", args=("id",))),
    _t("tune_dyno_sheet", "Tunen dyno: één ingelezen meetblad van een rollenbank met alle punten.",
       _obj({"id": _DYNO_ID}, ("id",)), route=_get("/api/tune/pro/dyno/sheets/{id}", args=("id",))),
    _t("tune_editor_session", "Tunen editor: een bewerksessie (werkwaarden, assen, wat veranderd is, ongedaan maken mogelijk). "
                              "Alles leeft in het geheugen; niets is toegepast.",
       _obj({"id": _EDITOR_ID}, ("id",)), route=_get("/api/tune/pro/editor/sessions/{id}", args=("id",))),
    _t("tune_editor_editset", "Tunen editor: de gewijzigde cellen en aspunten van een bewerksessie als wijzigingenlijst.",
       _obj({"id": _EDITOR_ID}, ("id",)), route=_get("/api/tune/pro/editor/sessions/{id}/editset", args=("id",))),
    _t("tune_extern_status", "Tunen schrijven met een extern toestel: wat AutoCAN weet en niet weet, de opdrachten en het advies "
                               "na het schrijven. AutoCAN schrijft die computer niet zelf.",
       route=_get("/api/tune/pro/extwrite/status")),
    _t("tune_extern_job", "Tunen schrijven met een extern toestel: voortgang van één opdracht en de vergelijking vóór/na "
                            "(gelijk, veranderd, niet uitgelezen), geredigeerd. Geen bestand, serienummer of chassisnummer.",
       _obj({"id": _XW_JOB}, ("id",)), route=_get("/api/tune/pro/extwrite/jobs/{id}", args=("id",))),
    _t("tune_eigen_lezen_status", "Tunen eigen leesmethode: de bewaarde leesmethodes (zonder inhoud van sleutelbestanden), "
                                  "welke sleutelbestanden goedgekeurd zijn en de leesactie. Alleen-lezen; proberen en uitlezen "
                                  "kan alleen een mens.",
       route=_get("/api/tune/pro/ownread/status")),
    _t("tune_eigen_lezen_job", "Tunen eigen leesmethode: voortgang van de leesactie (status, fase, voortgang, beeld).",
       route=_get("/api/tune/pro/ownread/job")),
    _t("tune_workshop_history", "Tunen werkplaats: bestandsgeschiedenis van een voertuig, geanonimiseerd (geen klant, "
                                "chassisnummer, nummerplaat of notities).",
       _obj({"id": _WS_VEHICLE}, ("id",)), route=_get("/api/tune/workshop/vehicles/{id}/history", args=("id",))),

    # ---- level 2: scan, record, save (nothing goes to the car but read-only requests) ----------------------------
    _t("tune_extern_request", "Tunen schrijven met een extern toestel: vraag de mens om een bewerkt beeld klaar te zetten. Dit "
                                "dient alleen een verzoek in (soort export); er wordt niets gemaakt tot de mens het goedkeurt.",
       _obj({"image": _SHA, "def": _SHA,
             "reason": {"type": "string", "minLength": 10, "maxLength": 1000}}, ("image", "reason")),
       SAVE_LEVEL, route=_post("/api/tune/pro/extwrite/request")),
    _t("tune_extern_snapshot", "Tunen schrijven met een extern toestel: lees alleen-lezen de identificatie, kalibratie-id (CALID), "
                                 "controlegetal (CVN) en foutcodes van de motorcomputer, vóór of na het schrijven. Wist niets, "
                                 "schrijft niets.",
       _obj({"id": _XW_JOB, "phase": {"type": "string", "enum": ["before", "after"], "pattern": r"^(before|after)$"}}, ("id", "phase")), SAVE_LEVEL, bus=True,
       route=_post("/api/tune/pro/extwrite/jobs/{id}/snapshot/{phase}", args=("id", "phase"), body=False)),
    _t("start_scan", "Start een scan (alleen lezen). deep=true zoekt ook alle modules en hun UDS-foutcodes. Geeft een "
                     "taak terug; volg die met get_job.", _obj({"deep": {"type": "boolean"}}), SAVE_LEVEL, bus=True),
    _t("start_ecu_scan", "Zoek alle modules op de bus (alleen lezen). Geeft een taak terug.",
       _obj({"include_29bit": {"type": "boolean"}, "buses": {"type": "array", "minItems": 1, "maxItems": 8,
                                                              "items": _INT(0, 15)}}), SAVE_LEVEL, bus=True),
    _t("cancel_job", "Stop een lopende taak.", _obj({"id": _ID}, ("id",)), SAVE_LEVEL),
    _t("start_recording", "Start een CAN-opname. Stop met stop_recording.",
       _obj({"note": _NOTE, "max_seconds": _INT(1, 3600)}), SAVE_LEVEL),
    _t("stop_recording", "Stop de lopende opname.", None, SAVE_LEVEL),
    _t("mark_recording", "Zet een markering met notitie in de lopende opname.", _obj({"note": _NOTE}, ("note",)), SAVE_LEVEL),
    _t("start_monitor", "Begin met meelezen van het CAN-verkeer (alleen luisteren).", _obj({"bus": _INT(0, 15)}), SAVE_LEVEL),
    _t("stop_monitor", "Stop het meelezen.", None, SAVE_LEVEL),
    _t("start_live", "Lees doorlopend een lijst PIDs uit voor Alle waarden.",
       _obj({"pids": {"type": "array", "minItems": 1, "maxItems": 32, "items": _INT(0, 255)},
             "interval_ms": _INT(50, 5000)}, ("pids",)), SAVE_LEVEL, bus=True),
    _t("stop_live", "Stop het doorlopend uitlezen.", None, SAVE_LEVEL),
    _t("start_drive_watch", "Lees de waarden voor het rij-scherm (versnelling, turbodruk...) doorlopend uit.", None,
       SAVE_LEVEL, bus=True),
    _t("stop_drive_watch", "Stop het rij-scherm uitlezen.", None, SAVE_LEVEL),
    _t("start_trip", "Start een rit-opname.", None, SAVE_LEVEL),
    _t("stop_trip", "Stop de rit-opname.", None, SAVE_LEVEL),
    _t("arm_perf", "Zet een acceleratiemeting klaar (start zelf bij stilstand).",
       _obj({"kind": {"type": "string", "minLength": 1, "maxLength": 20}}), SAVE_LEVEL, bus=True),
    _t("disarm_perf", "Zet de acceleratiemeting weer uit.", None, SAVE_LEVEL),
    _t("start_battery_test", "Start de accutest (startdip en laadspanning). Geeft een taak terug.", None, SAVE_LEVEL, bus=True),
    _t("start_did_scan", "Zoek welke DIDs een module beantwoordt (alleen lezen, rustig tempo). Geeft een taak terug.",
       _obj({"ecu": {"type": "string", "minLength": 1, "maxLength": 80}, "from_did": _INT(0, 0xFFFF),
             "to_did": _INT(0, 0xFFFF)}, ("ecu",)), SAVE_LEVEL, bus=True),
    _t("start_correlate", "Zoek welke CAN-bytes een bekend signaal volgen. Geeft een taak terug.",
       _obj({"signal": {"type": "string", "minLength": 1, "maxLength": 80}, "seconds": _INT(5, 120)}, ("signal",)),
       SAVE_LEVEL, bus=True),
    _t("learn_start", "Begin een leersessie voor een knop of waarde. De mens moet zelf de knop indrukken.",
       _obj({"name": {"type": "string", "minLength": 1, "maxLength": 80}, "kind": {"type": "string", "enum": ["knop", "waarde"]},
             "bus": _INT(0, 15)}, ("name", "kind")), SAVE_LEVEL),
    _t("learn_mark", "Markeer de fase van een leersessie: rust of actie.",
       _obj({"id": _ID, "phase": {"type": "string", "enum": ["rust", "actie"]}}, ("id", "phase")), SAVE_LEVEL),
    _t("learn_finish", "Sluit een leersessie af en toon de kandidaten.", _obj({"id": _ID}, ("id",)), SAVE_LEVEL),
    _t("learn_save", "Bewaar een kandidaat als signaal of actie. Een actie moet daarna door een mens getest worden.",
       _obj({"id": _ID, "index": _INT(0, 200), "name": {"type": "string", "minLength": 1, "maxLength": 80},
             "as": {"type": "string", "enum": ["signaal", "actie"]}, "max_speed_kmh": {"type": "number", "minimum": 0, "maximum": 30}},
            ("id", "index", "name", "as")), SAVE_LEVEL),
    _t("coding_read", "Lees het coderingsblok van een module (alleen lezen) en bewaar automatisch een backup.",
       _obj({"ecu": {"type": "string", "minLength": 1, "maxLength": 80},
             "did": {"type": "string", "pattern": r"^(0[xX])?[0-9a-fA-F]{4}$"}}, ("ecu", "did")), SAVE_LEVEL, bus=True),
    _t("save_script", "Bewaar een nieuw script. Het staat uit tot een mens (of niveau 3) het aanzet.",
       _obj({"name": {"type": "string", "minLength": 1, "maxLength": 80},
             "text": {"type": "string", "minLength": 1, "maxLength": 8000}}, ("text",)), SAVE_LEVEL),
    _t("update_script", "Wijzig een script dat uitstaat.",
       _obj({"id": _ID, "text": {"type": "string", "minLength": 1, "maxLength": 8000}}, ("id", "text")), SAVE_LEVEL),
    _t("disable_script", "Zet een script uit.", _obj({"id": _ID}, ("id",)), SAVE_LEVEL),
    _t("load_dbc", "Laad een meegeleverd DBC-bestand op naam.",
       _obj({"name": {"type": "string", "minLength": 1, "maxLength": 120}}, ("name",)), SAVE_LEVEL),
    _t("start_vehicle_probe", "Probeer alle kandidaat-commando's voor deze auto (alleen lezen): 'wat deze auto echt "
                              "antwoordt'. Geeft een taak terug.", None, SAVE_LEVEL, bus=True, route=_post("/api/vehicle/probe", body=False)),
    _t("add_custom_pid", "Voeg een eigen PID toe (zie list_custom_pids voor het formaat).", _BODY, SAVE_LEVEL,
       route=_post("/api/custom-pids")),
    _t("decode_start", "Start de automatische decodering (reset=true wist eerst wat al gevonden was).",
       _obj({"reset": {"type": "boolean"}}), SAVE_LEVEL, route=_post("/api/decode/start")),
    _t("decode_stop", "Stop de automatische decodering.", None, SAVE_LEVEL, route=_post("/api/decode/stop", body=False)),
    _t("decode_label", "Geef een gevonden veld een naam; het wordt een signaal 'geleerd.*'.",
       _obj({"bus": _INT(0, 15), "id": _INT(0, 0x1FFFFFFF), "start": _INT(0, 63), "len": _INT(1, 64),
             "x": {"type": "boolean", "description": "29-bit id?"}, "order": {"type": "string", "enum": ["big", "little"]},
             "name": {"type": "string", "minLength": 1, "maxLength": 80}, "unit": {"type": "string", "maxLength": 16}},
            ("bus", "id", "start", "len", "name"), extra=True), SAVE_LEVEL, route=_post("/api/decode/label")),
    _t("decode_action", "Maak van een net geziene verandering een actiekandidaat. Een mens moet haar eerst testen.",
       _obj({"bus": _INT(0, 15), "id": _INT(0, 0x1FFFFFFF), "name": {"type": "string", "minLength": 1, "maxLength": 80},
             "x": {"type": "boolean", "description": "29-bit id?"}, "max_speed_kmh": {"type": "number", "minimum": 0, "maximum": 30},
             "window_s": {"type": "number", "minimum": 1, "maximum": 120}}, ("bus", "id", "name", "window_s"), extra=True),
       SAVE_LEVEL, route=_post("/api/decode/action")),
    _t("import_proxi", "Plak een proxi-dump (hex): AutoCAN toont alleen wat er per byte in staat. Schrijft niets.",
       _obj({"hex": {"type": "string", "minLength": 2, "maxLength": 20000}, "index_base": {"type": "integer", "enum": [0, 1]}},
            ("hex",)), SAVE_LEVEL,
       route=_post("/api/functions/proxi/import")),
    _t("install_library_script", "Zet een script uit de bibliotheek in je scripts (uit).",
       _obj({"id": _ID}, ("id",)), SAVE_LEVEL, route=_post("/api/scripts/library/{id}/install", args=("id",), body=False)),
    _t("install_script_pack", "Zet de scripts van een pakket die bij deze auto passen in je scripts (uit). Wat niet past blijft weg, met reden.",
       _obj({"id": _ID}, ("id",)), SAVE_LEVEL, route=_post("/api/scripts/packs/{id}/install", args=("id",), body=False)),
    _t("run_doctor", "Controleer de adapter stap voor stap (alleen lezen). Geeft een taak terug.", None, SAVE_LEVEL, bus=True,
       route=_post("/api/doctor/run", body=False)),
    _t("add_garage_car", "Voeg een auto aan de garage toe (zie list_garage voor het formaat).", _BODY, SAVE_LEVEL,
       route=_post("/api/garage")),
    _t("add_maintenance", "Voeg onderhoud of een herinnering toe (zie list_maintenance voor het formaat).", _BODY, SAVE_LEVEL,
       route=_post("/api/maintenance")),
    _t("run_dyno", "Doe een vermogensmeting (schatting uit een rit).", _BODY, SAVE_LEVEL, route=_post("/api/dyno/run")),
    _t("add_lap", "Bewaar een rondetijd.", _BODY, SAVE_LEVEL, route=_post("/api/laps")),
    _t("add_bookmark", "Zet een markering met notitie in het logboek.", _obj({"note": _NOTE}, extra=True), SAVE_LEVEL,
       route=_post("/api/log/bookmark")),
    _t("tune_log_start", "Tunen: start een datalog voor tuning-analyse (alleen lezen van signalen), met de kolommen uit "
                         "tune_log_config.",
       _obj({"name": {"type": "string", "minLength": 1, "maxLength": 80}, "hz": {"type": "number", "minimum": 1,
                                                                                 "maximum": 20},
             "note": {"type": "string", "maxLength": 500}}), SAVE_LEVEL,
       route=_post("/api/tune/logs/start")),
    _t("tune_log_config", "Tunen: kies wat de volgende log opneemt: kolommen, frequentie (1-20 Hz), extra signaalsleutels en "
                          "extra fabrikant-DIDs (alleen lezen met 0x22 op een fysiek adres, hoogstens 1 keer per seconde; "
                          "de formule komt uit jouw bron).",
       _obj({"columns": {"type": "array", "minItems": 1, "maxItems": len(_LOG_COLUMNS),
                         "items": {"type": "string", "enum": list(_LOG_COLUMNS)}},
             "hz": {"type": "number", "minimum": 1, "maximum": 20},
             "extra": _obj(extra=True),
             "dids": {"type": "array", "maxItems": 8, "items": _obj({
                 "name": _COL_NAME, "address": {"type": "string", "pattern": _HEX_ID},
                 "did": {"type": "string", "pattern": r"^(0[xX])?[0-9a-fA-F]{4}$"},
                 "expression": {"type": "string", "minLength": 1, "maxLength": 200},
                 "unit": {"type": "string", "maxLength": 16}, "source": {"type": "string", "maxLength": 200},
                 "note": {"type": "string", "maxLength": 300}}, ("name", "address", "did", "expression"))}}),
       SAVE_LEVEL, route=_post("/api/tune/logs/config")),
    _t("tune_log_import", "Tunen: lees een log van een ander programma in als CSV-tekst. Kolommen worden herkend op naam "
                          "(NL/EN/DE) en eenheid; mapping {kop: kolom of \"\"} overschrijft. Rekent alleen exacte eenheden om.",
       _obj({"csv": {"type": "string", "minLength": 10, "maxLength": 900_000}, "name": {"type": "string", "maxLength": 80},
             "mapping": _obj(extra=True), "units": _obj(extra=True), "time_column": {"type": "string", "maxLength": 120},
             "hz": {"type": "number", "minimum": 0.1, "maximum": 1000}, "session": _SESSION_ID}, ("csv",)),
       SAVE_LEVEL, timeout=30.0, route=_post("/api/tune/logs/import")),
    _t("tune_log_note", "Tunen: zet een notitie op tijdstip t (seconden vanaf het begin) in een log.",
       _obj({"id": _LOG_ID, "t": {"type": "number", "minimum": 0}, "text": {"type": "string", "minLength": 1,
                                                                             "maxLength": 500}}, ("id", "t", "text")),
       SAVE_LEVEL, route=_post("/api/tune/logs/{id}/notes", args=("id",))),
    _t("tune_propose_edits", "Tunen: stel vrije wijzigingen voor (tabel, rij, kolom, waarde, reden per cel) en/of "
                             "as-wijzigingen (tabel, as x/y, punt, waarde, reden). AutoCAN controleert ze tegen de grenzen "
                             "en bewaart ze; verboden tabellen worden meteen geweigerd. Alleen een mens past ze toe.",
       _obj({"image": _SHA, "def": _SHA, "edits": {**_PROPOSE_EDITS, "minItems": 0}, "axis_edits": _PROPOSE_AXIS,
             "note": {"type": "string", "maxLength": 500},
             "profile": _PROFILE, "session": _SESSION_ID}, ("image", "def")), SAVE_LEVEL,
       route=_post("/api/tune/edits/propose")),
    _t("tune_session_create", "Tunen: begin een werkboek met een doel (bv. meer koppel tussen 3000 en 4500 tpm).",
       _obj({"goal": {"type": "string", "minLength": 3, "maxLength": 500}, "title": {"type": "string", "maxLength": 120}},
            ("goal",)), SAVE_LEVEL, route=_post("/api/tune/sessions")),
    _t("tune_session_step", "Tunen: voeg een stap toe aan een werkboek: note, log, health, proposal of verdict (goed, "
                            "let_op, stop, onbekend + waarop het steunt). 'Toegepast' zet alleen een mens.",
       _obj({"id": _SESSION_ID, "kind": {"type": "string", "enum": ["note", "log", "health", "proposal", "verdict"]},
             "text": {"type": "string", "maxLength": 2000},
             "ref": {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,95}$"},
             "verdict": {"type": "string", "enum": ["goed", "let_op", "stop", "onbekend"]}}, ("id", "kind")),
       SAVE_LEVEL, route=_post("/api/tune/sessions/{id}/steps", args=("id",))),
    _t("tune_log_stop", "Tunen: stop de lopende datalog.", None, SAVE_LEVEL, route=_post("/api/tune/logs/stop", body=False)),
    _t("tune_request_action", "Tunen: vraag de mens om iets dat alleen een mens uitvoert: apply (wijzigingen of een voorstel -> "
                              "nieuw beeld), export, mark_stock, set_limits, set_roles, flash, mapfind_save (gevonden kaarten als "
                              "definitie) of checksum_fix (nieuw beeld). AutoCAN controleert en bewaart "
                              "precies deze parameters; pas na goedkeuring in de app gebeurt het. Verboden tabellen worden geweigerd.",
       _obj({"kind": {"type": "string", "enum": list(_REQUEST_KINDS)}, "params": _obj(extra=True),
             "reason": {"type": "string", "minLength": 10, "maxLength": 1000}, "session": _SESSION_ID},
            ("kind", "params", "reason")), SAVE_LEVEL, route=_post("/api/tune/requests")),
    _t("tune_preflight", "Tunen: controleer alle schrijfvoorwaarden (T4) voor een beeld, alleen lezen. De lader bevestigen en het "
                         "serienummer overtypen doet alleen de mens bij het goedkeuren.",
       _obj({"image": _SHA, "def": _SHA}, ("image",)), SAVE_LEVEL, bus=True, route=_post("/api/tune/checks/preflight")),
    _t("tune_flash_dry_run", "Tunen: proefrun van een schrijfactie zonder busverkeer: wat er geschreven zou worden en of het beeld "
                             "klopt. Telt nooit als de proefrun van de mens.",
       _obj({"image": _SHA, "def": _SHA}, ("image",)), SAVE_LEVEL, route=_post("/api/tune/checks/dry_run")),
    _t("tune_propose", "Tunen: maak een profielvoorstel (zuinig, koppel, levensduur) als diff met reden per cel. Het "
                       "wordt alleen bewaard; een mens bekijkt en past het toe in de app.",
       _obj({"profile": _PROFILE, "image": _SHA, "def": _SHA}, ("profile", "image", "def")), SAVE_LEVEL,
       route=_post("/api/tune/propose")),

    # ---- level 2: Tunen pro (docs/V5.md): analysis and drafts; nothing goes to the car but read-only requests ----
    _t("tune_firsttest_new_run", "Tunen eerste test: begin een nieuwe zelfdiagnose-run (alleen lezen). Locatie kan een agent "
                                 "nooit aanzetten.",
       _obj({"label": {"type": "string", "maxLength": 80}}), SAVE_LEVEL, route=_post("/api/tune/pro/firsttest/runs")),
    _t("tune_firsttest_step", "Tunen eerste test: voer één stap uit (alleen lezen: OBD 01/02/03/07/09/0A en UDS 0x22). Een "
                              "bitrate-proef doet alleen de mens. Volg het resultaat met tune_firsttest_report.",
       _obj({"id": _FT_RUN, "step": {"type": "string", "enum": list(_FT_STEPS), "pattern": r"^[a-z_]{2,16}$"}, "window_s": {"type": "number", "minimum": 1,
                                                                                              "maximum": 60},
             "seconds": {"type": "number", "minimum": 30, "maximum": 1800,
                         "description": "idle_log: 30-600 s, drive_log: 60-1800 s (de route controleert per stap)."},
             "dids": {"type": "array", "maxItems": 32,
                                                                                  "items": _DID_HEX},
             "ecu": {"type": "string", "maxLength": 80}}, ("id", "step")), SAVE_LEVEL, bus=True,
       route=_post("/api/tune/pro/firsttest/runs/{id}/steps/{step}", args=("id", "step"))),
    _t("tune_firsttest_cancel", "Tunen eerste test: breek de lopende stap van een run af.",
       _obj({"id": _FT_RUN}, ("id",)), SAVE_LEVEL, route=_post("/api/tune/pro/firsttest/runs/{id}/cancel", args=("id",),
                                                               body=False)),
    _t("tune_mapfind_scan", "Tunen kaartzoeker: doorzoek een beeld naar kandidaat-kaarten (assen + tabel erna). Alleen "
                            "rekenwerk op het bestand; niets wordt bewaard behalve in het geheugen.",
       _obj({"image": _SHA, "min_len": _INT(2, 64), "max_len": _INT(2, 64)}, ("image",)), SAVE_LEVEL, timeout=90.0,
       route=_post("/api/tune/pro/mapfind/scan")),
    _t("tune_mapfind_compare", "Tunen kaartzoeker: vergelijk een origineel en een aangepast beeld (even groot): gewijzigde "
                               "gebieden en welke gevonden kaarten ze raken.",
       _obj({"a": _SHA, "b": _SHA}, ("a", "b")), SAVE_LEVEL, timeout=90.0, route=_post("/api/tune/pro/mapfind/compare")),
    _t("tune_mapfind_draft", "Tunen kaartzoeker: maak een kladversie van een kaartdefinitie uit gevonden kaarten (naam per kaart). "
                             "Bewaart niets; altijd categorie 'overig' en zonder rol. Bewaren vraag je met "
                             "tune_request_action kind=mapfind_save.",
       _obj({"image": _SHA, "name": {"type": "string", "maxLength": 160}, "maps": {
           "type": "array", "minItems": 1, "maxItems": 200, "items": _obj({
               "id": {"type": "string", "pattern": r"^[0-9a-z][0-9a-z\-]{0,63}$"},
               "name": {"type": "string", "minLength": 1, "maxLength": 120},
               "scale": {"type": "string", "maxLength": 120}, "unit": {"type": "string", "maxLength": 16}}, ("id", "name"))}},
            ("image", "maps")), SAVE_LEVEL, route=_post("/api/tune/pro/mapfind/export")),
    _t("tune_editor_start", "Tunen editor: open tabellen (of een kaartgroep) van een beeld in een bewerksessie in het "
                            "geheugen. Verboden tabellen blijven dicht. Er wordt niets toegepast.",
       _obj({"image": _SHA, "def": _SHA, "tables": {"type": "array", "minItems": 1, "maxItems": 40,
                                                    "items": {"type": "string", "minLength": 1, "maxLength": 200}},
             "pack": {"type": "string", "maxLength": 80}}, ("image", "def")), SAVE_LEVEL,
       route=_post("/api/tune/pro/editor/sessions")),
    _t("tune_editor_op", "Tunen editor: één bewerking op een selectie: set, add, multiply, add_pct (%), fill, interp_rows, "
                         "interp_cols, interp_bilinear, smooth of paste (Excel-tekst in params.text). Op meerdere tabellen "
                         "tegelijk met 'tables'. Alleen in het geheugen; ongedaan maken kan.",
       _obj({"id": _EDITOR_ID, "table": {"type": "string", "maxLength": 200},
             "tables": {"type": "array", "maxItems": 40, "items": {"type": "string", "minLength": 1, "maxLength": 200}},
             "op": {"type": "string", "enum": list(_EDITOR_OPS)}, "sel": _SEL,
             "params": _obj({"value": {"type": "number"}, "direction": {"type": "string", "enum": ["down", "right"]},
                             "use_axis": {"type": "boolean"}, "kernel": {"type": "string", "maxLength": 20},
                             "iterations": {"type": "integer", "minimum": 1, "maximum": 10},
                             "strength": {"type": "number", "minimum": 0, "maximum": 1},
                             "row": {"type": "integer", "minimum": 0}, "col": {"type": "integer", "minimum": 0},
                             "text": {"type": "string", "maxLength": 200000}})}, ("id", "op")), SAVE_LEVEL,
       route=_post("/api/tune/pro/editor/sessions/{id}/op", args=("id",))),
    _t("tune_editor_axis", "Tunen editor: zet één aspunt (index + value) of de hele as (values) in een bewerksessie. De as "
                           "blijft strikt stijgend/dalend; alleen assen die in het beeld staan zijn aanpasbaar.",
       _obj({"id": _EDITOR_ID, "table": {"type": "string", "minLength": 1, "maxLength": 200},
             "axis": {"type": "string", "enum": ["x", "y"]}, "index": {"type": "integer", "minimum": 0, "maximum": 4096},
             "value": {"type": "number"}, "values": {"type": "array", "maxItems": 4096, "items": {"type": "number"}}},
            ("id", "table", "axis")), SAVE_LEVEL,
       route=_post("/api/tune/pro/editor/sessions/{id}/axis", args=("id",))),
    _t("tune_editor_undo", "Tunen editor: maak de laatste bewerking in een sessie ongedaan.", _obj({"id": _EDITOR_ID}, ("id",)),
       SAVE_LEVEL, route=_post("/api/tune/pro/editor/sessions/{id}/undo", args=("id",), body=False)),
    _t("tune_editor_redo", "Tunen editor: doe de laatst ongedaan gemaakte bewerking opnieuw.", _obj({"id": _EDITOR_ID}, ("id",)),
       SAVE_LEVEL, route=_post("/api/tune/pro/editor/sessions/{id}/redo", args=("id",), body=False)),
    _t("tune_editor_check", "Tunen editor: controleer de wijzigingen van een sessie tegen de grenzen (zoals tune_check).",
       _obj({"id": _EDITOR_ID, "profile": _PROFILE}, ("id",)), SAVE_LEVEL,
       route=_post("/api/tune/pro/editor/sessions/{id}/check", args=("id",))),
    _t("tune_editor_propose", "Tunen editor: bewaar de wijzigingen van een sessie als voorstel (met reden). Toepassen vraag je "
                              "daarna met tune_request_action kind=apply {proposal}; alleen de mens keurt goed.",
       _obj({"id": _EDITOR_ID, "reason": {"type": "string", "minLength": 3, "maxLength": 300},
             "note": {"type": "string", "maxLength": 500}, "profile": _PROFILE, "session": _SESSION_ID}, ("id", "reason")),
       SAVE_LEVEL, route=_post("/api/tune/pro/editor/sessions/{id}/propose", args=("id",))),
    _t("tune_checksum_report", "Tunen checksums: controleer de checksums van een beeld (per blok: klopt, klopt niet of "
                               "onbekend). Past niets aan. Corrigeren vraag je met tune_request_action kind=checksum_fix.",
       _obj({"image": _SHA, "family": {"type": "string", "maxLength": 64}, "plugin": {"type": "string", "maxLength": 64}},
            ("image",)), SAVE_LEVEL, route=_post("/api/tune/checksums/report")),
    _t("tune_checksum_calc", "Tunen checksums: reken één algoritme (bv. crc32, som) uit over een adresbereik [start, end) "
                             "van een beeld. Alleen rekenen.",
       _obj({"image": _SHA, "algorithm": {"type": "string", "minLength": 1, "maxLength": 40},
             "start": {"type": "integer", "minimum": 0, "maximum": 2**32}, "end": {"type": "integer", "minimum": 1, "maximum": 2**32},
             "init": {"type": "integer", "minimum": 0, "maximum": 2**64}}, ("image", "algorithm", "start", "end")), SAVE_LEVEL,
       route=_post("/api/tune/checksums/calc")),
    _t("tune_regions_preview", "Tunen formaten: deel een beeld op in gebieden (naam, start, grootte) en geef per gebied de "
                               "sha256. Bewaart niets; gebieden opslaan doet de mens.",
       _obj({"image": _SHA, "regions": {"type": "array", "minItems": 1, "maxItems": 32, "items": _obj({
           "name": {"type": "string", "minLength": 1, "maxLength": 60}, "start": {"type": "integer", "minimum": 0, "maximum": 2**32},
           "size": {"type": "integer", "minimum": 1, "maximum": 2**32}}, ("name", "start", "size"))}}, ("image", "regions")),
       SAVE_LEVEL, route=_post("/api/tune/formats/split")),
    _t("tune_dyno_analyze", "Tunen dyno: schat vermogen en koppel uit een vol-gas-stuk van een log (gewicht verplicht, helling "
                            "en luchtcorrectie optioneel; indicatief). Bewaart niets.",
       _obj({"log": _LOG_ID, "weight_kg": {"type": "number", "minimum": 300, "maximum": 6000},
             "extra_kg": {"type": "number", "minimum": 0, "maximum": 2000},
             "grade_pct": {"type": "number", "minimum": -15, "maximum": 15}, "std": _DYNO_STD,
             "cda_m2": {"type": "number", "minimum": 0.2, "maximum": 2}, "crr": {"type": "number", "minimum": 0.003, "maximum": 0.05},
             "drivetrain_loss": {"type": "number", "minimum": 0, "maximum": 0.4},
             "env": _obj({"t_c": {"type": "number", "minimum": -40, "maximum": 60},
                          "p_kpa": {"type": "number", "minimum": 50, "maximum": 110},
                          "rh_pct": {"type": "number", "minimum": 0, "maximum": 100}}, ("t_c", "p_kpa"))},
            ("log", "weight_kg")), SAVE_LEVEL, timeout=60.0, route=_post("/api/tune/pro/dyno/analyze")),
    _t("tune_dyno_roadload", "Tunen dyno: schat rolweerstand en luchtweerstand (Crr, CdA) uit een uitrol-log in neutraal.",
       _obj({"log": _LOG_ID, "weight_kg": {"type": "number", "minimum": 300, "maximum": 6000},
             "extra_kg": {"type": "number", "minimum": 0, "maximum": 2000}}, ("log", "weight_kg")), SAVE_LEVEL, timeout=60.0,
       route=_post("/api/tune/pro/dyno/roadload")),
    _t("tune_dyno_average", "Tunen dyno: gemiddelde van twee bewaarde metingen (heen en terug, tegen helling en wind).",
       _obj({"a": _DYNO_ID, "b": _DYNO_ID}, ("a", "b")), SAVE_LEVEL, route=_post("/api/tune/pro/dyno/average")),
    _t("tune_dyno_overlay", "Tunen dyno: leg een meetblad van een rollenbank over een bewaarde meting of een log.",
       _obj({"sheet": _DYNO_ID, "run": _DYNO_ID, "log": _LOG_ID, "weight_kg": {"type": "number", "minimum": 300, "maximum": 6000},
             "basis": {"type": "string", "enum": ["wiel", "motor"]}, "corrected": {"type": "boolean"}, "std": _DYNO_STD},
            ("sheet",)),
       SAVE_LEVEL, timeout=60.0, route=_post("/api/tune/pro/dyno/overlay")),
    _t("tune_signals_probe", "Tunen signalen: lees een lijst fabrikant-DID's één keer uit een module (alleen UDS 0x22, "
                             "hoogstens 64, rustig na elkaar) om te zien welke antwoorden.",
       _obj({"ecu": _ECU_KEY, "dids": {"type": "array", "minItems": 1, "maxItems": 64, "items": _DID_HEX}}, ("ecu", "dids")),
       SAVE_LEVEL, bus=True, timeout=30.0, route=_post("/api/tune/pro/discover/probe")),
    _t("tune_signals_probe_result", "Tunen signalen: het resultaat van een uitlezing (welke DID's antwoordden, met lengte).",
       _obj({"id": _SIG_ID}, ("id",)), route=_get("/api/tune/pro/discover/probe/{id}", args=("id",))),
    _t("tune_signals_record_start", "Tunen signalen: neem tot 8 DID's op naast de bekende signalen (toerental, gaspedaal ...), "
                                    "hoogstens 2 keer per seconde per DID. Alleen lezen.",
       _obj({"ecu": _ECU_KEY, "dids": {"type": "array", "minItems": 1, "maxItems": 8, "items": _DID_HEX},
             "per_did_hz": {"type": "number", "minimum": 0.1, "maximum": 2},
             "refs": {"type": "array", "maxItems": 12, "items": _COL_NAME}, "name": {"type": "string", "maxLength": 80},
             "max_seconds": {"type": "number", "minimum": 5, "maximum": 3600}}, ("ecu", "dids")),
       SAVE_LEVEL, bus=True, route=_post("/api/tune/pro/discover/record/start")),
    _t("tune_signals_record_stop", "Tunen signalen: stop de lopende opname en bewaar het spoor.", None, SAVE_LEVEL,
       route=_post("/api/tune/pro/discover/record/stop", body=False)),
    _t("tune_signals_analyse", "Tunen signalen: zoek in een spoor welke DID op welk bekend signaal lijkt (correlatie, schaal "
                               "a*x+b, vol-gas-stukken) en maak voorstellen met zekerheid.",
       _obj({"trace": _SIG_ID, "refs": {"type": "array", "maxItems": 12, "items": _COL_NAME},
             "min_samples": _INT(10, 100000)}, ("trace",)), SAVE_LEVEL, timeout=60.0,
       route=_post("/api/tune/pro/discover/analyse")),
    _t("tune_signals_request_confirm", "Tunen signalen: vraag de mens om een voorstel als eigen signaal te bewaren (naam + "
                                       "reden). Alleen een mens keurt het goed in de app.",
       _obj({"id": _SIG_ID, "name": _COL_NAME, "reason": {"type": "string", "minLength": 10, "maxLength": 500}},
            ("id", "name", "reason")), SAVE_LEVEL,
       route=_post("/api/tune/pro/discover/proposals/{id}/request", args=("id",))),

    # ---- level 3: switch scripts on, send learned actions, delete ----------------------------------------------
    _t("enable_script", "Zet een script aan. Het mag alleen geleerde en geteste acties sturen, via de veiligheidscontrole.",
       _obj({"id": _ID}, ("id",)), ACT_LEVEL),
    _t("send_learned_action", "Stuur een geleerde actie één keer. Alleen als een mens ze eerder testte; de veiligheidscontrole "
                              "(snelheid, comfortbus, snelheidslimiet, noodstop) beslist.",
       _obj({"id": _ID}, ("id",)), ACT_LEVEL, bus=True),
    _t("clear_dtcs", "Wis de foutcodes (OBD mode 04). Dit wist ook freeze frames en maakt de keuringstests leeg. Alleen bij "
       "stilstand met gekende snelheid; AutoCAN bewaart de codes en freeze frames eerst.",
       _obj({"confirm": _YES}, ("confirm",)), ACT_LEVEL, bus=True, timeout=30.0),
    _t("delete_trip", "Verwijder een rit.", _obj({"id": _ID, "confirm": _YES}, ("id", "confirm")), ACT_LEVEL),
    _t("delete_recording", "Verwijder een opname.", _obj({"name": {"type": "string", "minLength": 1, "maxLength": 120},
                                                           "confirm": _YES}, ("name", "confirm")), ACT_LEVEL),
    _t("delete_script", "Verwijder een script.", _obj({"id": _ID, "confirm": _YES}, ("id", "confirm")), ACT_LEVEL),
    _t("delete_learned", "Verwijder een geleerd signaal of een geleerde actie.", _obj({"id": _ID, "confirm": _YES},
                                                                                       ("id", "confirm")), ACT_LEVEL),
    _t("delete_car_pack", "Verwijder een autopakket.", _obj({"id": _ID, "confirm": _YES}, ("id", "confirm")), ACT_LEVEL,
       route=Route("DELETE", "/api/packs/{id}", ("id",))),
    _t("set_alerts", "Wijzig de waarschuwingsdrempels (zie get_alerts voor het formaat). Zet geen waarschuwingen uit zonder "
                     "dat de mens het vroeg.", _BODY, ACT_LEVEL, route=Route("PUT", "/api/alerts", (), (), True)),

    # ---- level 4: coding (never safety-relevant functions) -----------------------------------------------------
    _t("plan_coding", "Maak een coderingsplan (diff + waarschuwingen) voor een comfort-module. Past niets toe. Weigert "
                      "alles wat veiligheidsrelevant of onbekend is.",
       _obj({"ecu": {"type": "string", "minLength": 1, "maxLength": 80},
             "did": {"type": "string", "pattern": r"^(0[xX])?[0-9a-fA-F]{4}$"},
             "changes": {"type": "array", "minItems": 1, "maxItems": 32, "items": _obj({
                 "byte": _INT(0, 4095), "or": _INT(0, 255), "and": _INT(0, 255), "value": _INT(0, 255)}, ("byte",))},
             "index_base": {"type": "integer", "enum": [0, 1]}}, ("ecu", "did", "changes")), CODE_LEVEL, bus=True, timeout=30.0,
       proposable=True),
    _t("plan_function", "Maak een plan voor een functie uit list_functions (want: aan of uit). Alleen functies die uitdrukkelijk als "
                        "niet veiligheidsrelevant bekendstaan, en alleen op het blok dat een mens bevestigde in Functies > Zoek mijn "
                        "instellingen (een agent bevestigt dat nooit). Past niets toe.",
       _obj({"id": _ID, "want": {"type": "string", "pattern": r"^(aan|uit|[0-9A-Fa-f]{2})$"},
             "ecu": {"type": "string", "minLength": 1, "maxLength": 80},
             "did": {"type": "string", "pattern": r"^(0[xX])?[0-9a-fA-F]{4}$"}, "index_base": {"type": "integer", "enum": [0, 1]}},
            ("id",)), CODE_LEVEL, bus=True, timeout=30.0, route=_post("/api/functions/{id}/plan", args=("id",))),
    _t("apply_coding", "Pas een plan toe dat jijzelf met plan_coding of plan_function maakte: automatische backup, accu-controle "
                       ">= 12,2 V bekend, terugleest en controleert. De bevestiging 'lader aangesloten' kan een agent niet geven.",
       _obj({"plan_id": _ID, "confirm": _YES}, ("plan_id", "confirm")), CODE_LEVEL, bus=True, timeout=90.0),
    _t("restore_coding_backup", "Zet een backup van een coderingsblok terug (herstelweg na een mislukte wijziging).",
       _obj({"id": _ID, "confirm": _YES}, ("id", "confirm")), CODE_LEVEL, bus=True, timeout=90.0),

    # proxi-learn: leren welke byte wat doet uit twee uitlezingen van de eigen auto (schrijft nooit naar de auto)
    _t("list_learned_recipes", "Geleerde proxi-recepten: door de eigenaar zelf geleerd uit twee uitlezingen, of van anderen "
                               "(dan 'niet geverifieerd'). Beschrijft alleen bytes; schrijft niets.",
       route=_get("/api/functions/learned")),
    _t("diff_proxi_dumps", "Vergelijk twee proxi-uitlezingen (hex-tekst, voor en na het wijzigen van één instelling) byte voor byte "
                           "en bit voor bit, met de bytenummering als die te bewijzen is. Bewaart niets.",
       _obj({"before": {"type": "string", "minLength": 2, "maxLength": 60000}, "after": {"type": "string", "minLength": 2, "maxLength": 60000},
             "index_base": {"type": "integer", "enum": [0, 1]}}, ("before", "after"))),
    _t("store_learned_recipe", "Bewaar als concept wat een gewijzigde instelling in de proxi deed (naam + twee uitlezingen). Een mens "
                               "moet het bevestigen; schrijven naar de auto blijft de gewone coderingsstap van een mens.",
       _obj({"name": {"type": "string", "minLength": 3, "maxLength": 120}, "note": {"type": "string", "maxLength": 600},
             "before": {"type": "string", "minLength": 2, "maxLength": 60000}, "after": {"type": "string", "minLength": 2, "maxLength": 60000},
             "indexes": {"type": "array", "maxItems": 32, "items": _INT(0, 8191)}, "index_base": {"type": "integer", "enum": [0, 1]},
             "make": {"type": "string", "maxLength": 60}, "model": {"type": "string", "maxLength": 60},
             "year": _INT(1950, 2100)}, ("name", "before", "after")),
       SAVE_LEVEL, route=_post("/api/functions/learned")),

    # ---- v6 werkplaatstablet (docs/V6.md §3.1): read at level 1; scan, preflight (never a run token), ask for a run and
    # stop a run at level 2. Starting, answering, clearing fault codes and every other change stays with the human.
    _t("v6_status", "Werkplaats: statusbalk (sessie, bus, Security Gateway, accu, adapter, noodstop, modus, lopende functie).",
       route=_get("/api/v6/status")),
    _t("v6_topology", "Werkplaats: alle modules uit de laatste scan met rol, adres, rijkritisch ja/nee en status.",
       route=_get("/api/v6/topology")),
    _t("v6_module", "Werkplaats: één module met identificatie (onderdeelnummer, hard- en software).",
       _obj({"key": _V6_KEY}, ("key",)), route=_get("/api/v6/modules/{key}", args=("key",))),
    _t("v6_module_dtcs", "Werkplaats: de laatst gelezen foutcodes van één module met statusbits.",
       _obj({"key": _V6_KEY}, ("key",)), route=_get("/api/v6/modules/{key}/dtcs", args=("key",))),
    _t("v6_dtc_detail", "Werkplaats: momentopname en uitgebreide gegevens van één foutcode (alleen lezen, 0x19 04/06).",
       _obj({"key": _V6_KEY, "dtc": {"type": "string", "pattern": r"^[0-9a-fA-F]{6}$"}}, ("key", "dtc")),
       bus=True, route=_get("/api/v6/modules/{key}/dtcs/{dtc}/detail", args=("key", "dtc"))),
    _t("v6_recipes", "Werkplaats: service- en actuatorfuncties (gekeurd en eigen) met wat ze doen en of ze uitvoerbaar zijn.",
       _obj({"module": _V6_KEY, "kind": {"type": "string", "enum": ["service", "actuator"]},
             "category": {"type": "string", "pattern": r"^[a-z]{2,20}$"}}),
       route=_get("/api/v6/recipes", "module", "kind", "category")),
    _t("v6_recipe", "Werkplaats: één service- of actuatorfunctie met stappen, voorwaarden en controles.",
       _obj({"id": _ID}, ("id",)), route=_get("/api/v6/recipes/{id}", args=("id",))),
    _t("v6_runs", "Werkplaats: recente functies (runs) met uitkomst.", _obj({"limit": _INT(1, 200)}),
       route=_get("/api/v6/runs", "limit")),
    _t("v6_run", "Werkplaats: voortgang en uitkomst van één run.", _obj({"id": _ID}, ("id",)),
       route=_get("/api/v6/runs/{id}", args=("id",))),
    _t("v6_udslog", "Werkplaats: het UDS-logboek (verzonden en ontvangen diagnoseberichten; toegangsgegevens als xx).",
       _obj({"since": _INT(0, 1 << 40)}), route=_get("/api/v6/udslog", "since")),
    _t("v6_reports", "Werkplaats: voor/na-rapporten (VIN gemaskeerd).", route=_get("/api/v6/reports")),
    _t("v6_report", "Werkplaats: één voor/na-rapport (VIN gemaskeerd).", _obj({"id": _ID}, ("id",)),
       route=_get("/api/v6/report/{id}", args=("id",))),
    _t("v6_scan", "Werkplaats: modulescan starten (alleen lezen). Geeft een job_id.", NO_ARGS,
       SAVE_LEVEL, bus=True, route=_post("/api/v6/topology/scan", body=False)),
    _t("v6_preflight", "Werkplaats: controleer of een functie nu zou mogen (stilstand, accu, kabel, gateway ...). Een agent "
                       "krijgt nooit een goedkeuring om te starten; vraag de functie met v6_request_run.",
       _obj({"recipe_id": _ID, "ecu_key": _V6_KEY, "params": _BODY}, ("recipe_id", "ecu_key")),
       SAVE_LEVEL, route=_post("/api/v6/runs/preflight")),
    _t("v6_request_run", "Werkplaats: vraag de mens om een service- of actuatorfunctie uit te voeren. Er gebeurt niets tot "
                         "de mens in de app goedkeurt en zelf start.",
       _obj({"recipe_id": _ID, "ecu_key": _V6_KEY, "params": _BODY, "reason_nl": {"type": "string", "minLength": 3,
                                                                                    "maxLength": 300}},
            ("recipe_id", "ecu_key", "reason_nl")), SAVE_LEVEL, route=_post("/api/v6/requests")),
    _t("v6_run_stop", "Werkplaats: stop een lopende functie; AutoCAN zet de module netjes terug. Stoppen mag altijd.",
       _obj({"id": _ID, "reason_nl": _NOTE}, ("id",)), SAVE_LEVEL, route=_post("/api/v6/runs/{id}/stop", args=("id",))),
)

BY_NAME: dict[str, ToolDef] = {t.name: t for t in TOOLS}
assert len(BY_NAME) == len(TOOLS), "dubbele toolnaam"


def tools_for_level(level: int) -> list[ToolDef]:
    return [t for t in TOOLS if t.level <= level]


def validate(schema: dict, value: Any, path: str = "invoer") -> str | None:
    """Check `value` against the JSON Schema subset used above. Returns a Dutch error, or None when valid."""
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return f"{path} moet een object zijn."
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                return f"{path}: veld '{key}' ontbreekt."
        for key, item in value.items():
            if key not in props:
                if schema.get("additionalProperties") is False:
                    return f"{path}: onbekend veld '{str(key)[:40]}'."
                continue
            if (err := validate(props[key], item, f"{path}.{key}")) is not None:
                return err
        return None
    if kind == "array":
        if not isinstance(value, list):
            return f"{path} moet een lijst zijn."
        if len(value) < schema.get("minItems", 0):
            return f"{path} heeft te weinig elementen."
        if len(value) > schema.get("maxItems", 1 << 30):
            return f"{path} heeft te veel elementen."
        for i, item in enumerate(value):
            if (err := validate(schema.get("items", {}), item, f"{path}[{i}]")) is not None:
                return err
        return None
    if kind == "string":
        if not isinstance(value, str):
            return f"{path} moet tekst zijn."
        if len(value) < schema.get("minLength", 0):
            return f"{path} is te kort."
        if len(value) > schema.get("maxLength", 1 << 30):
            return f"{path} is te lang."
        if "pattern" in schema and not re.search(schema["pattern"], value):
            return f"{path} heeft een ongeldig formaat."
    elif kind == "boolean":
        if not isinstance(value, bool):
            return f"{path} moet true of false zijn."
    elif kind in ("integer", "number"):
        valid = isinstance(value, int) if kind == "integer" else isinstance(value, (int, float))
        if not valid or isinstance(value, bool) or not math.isfinite(value):
            return f"{path} moet een {'geheel ' if kind == 'integer' else ''}getal zijn."
        if value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf):
            return f"{path} ligt buiten het toegelaten bereik."
    if "enum" in schema and not any(value == e and type(value) is type(e) for e in schema["enum"]):
        return f"{path} moet een van deze zijn: {', '.join(map(str, schema['enum']))}."
    return None
