"""UDS (ISO 14229-1) names in Dutch: services, negative response codes, standard data identifiers.

Sources: ISO 14229-1 (service ids, NRC table, Annex C data identifier list F180-F19F) as summarised in
Wikipedia "Unified Diagnostic Services" and the public UDS references. All functions are pure and never raise.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# --------------------------------------------------------------------------------------------------
# services
SERVICES: dict[int, tuple[str, str, str]] = {
    # sid: (Dutch name, ISO name, short explanation)
    0x10: ("Diagnosesessie wisselen", "DiagnosticSessionControl", "Schakelt de computer naar een andere sessie (standaard, uitgebreid, programmeren)."),
    0x11: ("Computer herstarten", "ECUReset", "Herstart de computer (reset)."),
    0x14: ("Storingen wissen", "ClearDiagnosticInformation", "Wist opgeslagen storingscodes."),
    0x19: ("Storingen lezen", "ReadDTCInformation", "Leest opgeslagen storingscodes en hun status."),
    0x22: ("Gegevens lezen (DID)", "ReadDataByIdentifier", "Leest een gegeven op nummer (DID), bv. het chassisnummer."),
    0x23: ("Geheugen lezen", "ReadMemoryByAddress", "Leest rechtstreeks uit het geheugen."),
    0x24: ("Schaalinformatie lezen", "ReadScalingDataByIdentifier", "Geeft de eenheid en schaal van een gegeven."),
    0x27: ("Toegang ontgrendelen", "SecurityAccess", "Ontgrendelt beschermde functies met een seed/key-uitwisseling."),
    0x28: ("Communicatie regelen", "CommunicationControl", "Zet communicatie van de computer aan of uit."),
    0x29: ("Authenticatie", "Authentication", "Controleert de identiteit van de tester."),
    0x2A: ("Periodiek gegevens lezen", "ReadDataByPeriodicIdentifier", "Laat de computer een gegeven herhaaldelijk sturen."),
    0x2C: ("Dynamisch gegeven definiëren", "DynamicallyDefineDataIdentifier", "Stelt een eigen gegevensgroep samen."),
    0x2E: ("Gegevens schrijven (DID)", "WriteDataByIdentifier", "Schrijft een gegeven in de computer (wijzigt instellingen)."),
    0x2F: ("Ingangen/uitgangen sturen", "InputOutputControlByIdentifier", "Stuurt een actuator of ingang rechtstreeks aan (test)."),
    0x31: ("Routine uitvoeren", "RoutineControl", "Start, stopt of vraagt de uitslag van een testroutine."),
    0x34: ("Download aanvragen", "RequestDownload", "Begint met het schrijven van software naar de computer."),
    0x35: ("Upload aanvragen", "RequestUpload", "Begint met het lezen van software uit de computer."),
    0x36: ("Gegevens overdragen", "TransferData", "Draagt een blok gegevens over."),
    0x37: ("Overdracht afsluiten", "RequestTransferExit", "Sluit een download of upload af."),
    0x38: ("Bestand overdragen", "RequestFileTransfer", "Draagt bestanden over."),
    0x3D: ("Geheugen schrijven", "WriteMemoryByAddress", "Schrijft rechtstreeks in het geheugen."),
    0x3E: ("Tester aanwezig", "TesterPresent", "Houdt de sessie open (levensteken)."),
    0x83: ("Timing instellen", "AccessTimingParameter", "Past de tijdlimieten van de communicatie aan."),
    0x84: ("Beveiligde overdracht", "SecuredDataTransmission", "Verstuurt versleutelde diagnoseberichten."),
    0x85: ("Storingen vastleggen aan/uit", "ControlDTCSetting", "Zet het opslaan van nieuwe storingscodes aan of uit."),
    0x86: ("Reageren op gebeurtenis", "ResponseOnEvent", "Laat de computer zelf antwoorden bij een gebeurtenis."),
    0x87: ("Verbinding regelen", "LinkControl", "Wijzigt de snelheid van de verbinding."),
    # OBD-II modes (SAE J1979)
    0x01: ("OBD: actuele gegevens", "OBD mode 01", "Leest actuele motorwaarden (PID's)."),
    0x02: ("OBD: freeze frame", "OBD mode 02", "Leest de momentopname bij een storing."),
    0x03: ("OBD: opgeslagen storingen", "OBD mode 03", "Leest bevestigde storingscodes."),
    0x04: ("OBD: storingen wissen", "OBD mode 04", "Wist storingscodes en readiness."),
    0x05: ("OBD: zuurstofsensortests", "OBD mode 05", "Testresultaten van de zuurstofsensor (niet-CAN)."),
    0x06: ("OBD: testresultaten monitoren", "OBD mode 06", "Resultaten van de zelftests motor."),
    0x07: ("OBD: wachtende storingen", "OBD mode 07", "Leest storingen die nog niet bevestigd zijn."),
    0x08: ("OBD: systeem bedienen", "OBD mode 08", "Bedient een systeem op afstand."),
    0x09: ("OBD: voertuiginformatie", "OBD mode 09", "Leest VIN, calibratie-ID's en meer."),
    0x0A: ("OBD: permanente storingen", "OBD mode 0A", "Leest permanente storingscodes."),
}


def service_name(sid: int) -> str:
    """Dutch name of a service id. A response id (request + 0x40) is described as a positive answer; 0x7F as a refusal."""
    sid &= 0xFF
    if sid in SERVICES:
        return SERVICES[sid][0]
    if sid == 0x7F:
        return "Negatief antwoord"
    if sid >= 0x41 and (sid - 0x40) in SERVICES:
        return f"Positief antwoord op: {SERVICES[sid - 0x40][0]}"
    return f"Onbekende dienst 0x{sid:02X}"


def service_info(sid: int) -> dict | None:
    s = SERVICES.get(sid & 0xFF)
    if not s:
        return None
    return {"sid": sid & 0xFF, "name_nl": s[0], "name_en": s[1], "explain_nl": s[2]}


# --------------------------------------------------------------------------------------------------
# negative response codes, ISO 14229-1 table A.1
NRCS: dict[int, tuple[str, str]] = {
    0x10: ("generalReject", "Algemeen geweigerd"),
    0x11: ("serviceNotSupported", "Dienst niet ondersteund door deze computer"),
    0x12: ("subFunctionNotSupported", "Subfunctie niet ondersteund"),
    0x13: ("incorrectMessageLengthOrInvalidFormat", "Bericht heeft een verkeerde lengte of indeling"),
    0x14: ("responseTooLong", "Antwoord zou te lang zijn"),
    0x21: ("busyRepeatRequest", "Computer is bezig: probeer later opnieuw"),
    0x22: ("conditionsNotCorrect", "Voorwaarden niet in orde (bv. motor draait, auto rijdt of spanning te laag)"),
    0x24: ("requestSequenceError", "Verkeerde volgorde van aanvragen"),
    0x25: ("noResponseFromSubnetComponent", "Geen antwoord van een onderliggende computer"),
    0x26: ("failurePreventsExecutionOfRequestedAction", "Een bestaande fout verhindert de actie"),
    0x31: ("requestOutOfRange", "Aanvraag buiten het bereik: bestaat niet in deze computer"),
    0x33: ("securityAccessDenied", "Toegang geweigerd: eerst ontgrendelen (beveiliging)"),
    0x34: ("authenticationRequired", "Authenticatie vereist"),
    0x35: ("invalidKey", "Ongeldige sleutel"),
    0x36: ("exceededNumberOfAttempts", "Te veel pogingen"),
    0x37: ("requiredTimeDelayNotExpired", "Wachttijd nog niet voorbij"),
    0x38: ("secureDataTransmissionRequired", "Beveiligde overdracht vereist"),
    0x39: ("secureDataTransmissionNotAllowed", "Beveiligde overdracht niet toegestaan"),
    0x3A: ("secureDataVerificationFailed", "Controle van beveiligde gegevens mislukt"),
    0x50: ("certificateVerificationFailed-invalidTimePeriod", "Certificaat geweigerd: buiten de geldige periode"),
    0x51: ("certificateVerificationFailed-invalidSignature", "Certificaat geweigerd: handtekening klopt niet"),
    0x52: ("certificateVerificationFailed-invalidChainOfTrust", "Certificaat geweigerd: uitgever niet vertrouwd"),
    0x53: ("certificateVerificationFailed-invalidType", "Certificaat geweigerd: verkeerde soort"),
    0x54: ("certificateVerificationFailed-invalidFormat", "Certificaat geweigerd: verkeerde indeling"),
    0x55: ("certificateVerificationFailed-invalidContent", "Certificaat geweigerd: inhoud klopt niet"),
    0x56: ("certificateVerificationFailed-invalidScope", "Certificaat geweigerd: niet bedoeld voor deze toegang"),
    0x57: ("certificateVerificationFailed-invalidCertificate", "Certificaat geweigerd: ongeldig of ingetrokken"),
    0x58: ("ownershipVerificationFailed", "Eigenaarscontrole mislukt"),
    0x59: ("challengeCalculationFailed", "Berekening van de uitdaging mislukt"),
    0x5A: ("settingAccessRightsFailed", "Toegangsrechten instellen mislukt"),
    0x5B: ("sessionKeyCreationFailed", "Sessiesleutel maken mislukt"),
    0x5C: ("configurationDataUsageFailed", "Configuratiegegevens niet bruikbaar"),
    0x5D: ("deAuthenticationFailed", "Afmelden mislukt"),
    0x70: ("uploadDownloadNotAccepted", "Upload of download niet aanvaard"),
    0x71: ("transferDataSuspended", "Gegevensoverdracht onderbroken"),
    0x72: ("generalProgrammingFailure", "Algemene programmeerfout"),
    0x73: ("wrongBlockSequenceCounter", "Verkeerde blokvolgorde"),
    0x78: ("requestCorrectlyReceived-ResponsePending", "Aanvraag ontvangen, antwoord volgt (even wachten)"),
    0x7E: ("subFunctionNotSupportedInActiveSession", "Subfunctie niet beschikbaar in deze sessie"),
    0x7F: ("serviceNotSupportedInActiveSession", "Dienst niet beschikbaar in deze sessie: probeer de uitgebreide sessie"),
    0x81: ("rpmTooHigh", "Toerental te hoog"),
    0x82: ("rpmTooLow", "Toerental te laag"),
    0x83: ("engineIsRunning", "Motor draait (moet uit zijn)"),
    0x84: ("engineIsNotRunning", "Motor draait niet (moet aan zijn)"),
    0x85: ("engineRunTimeTooLow", "Motor draait nog te kort"),
    0x86: ("temperatureTooHigh", "Temperatuur te hoog"),
    0x87: ("temperatureTooLow", "Temperatuur te laag"),
    0x88: ("vehicleSpeedTooHigh", "Snelheid te hoog (auto moet stilstaan)"),
    0x89: ("vehicleSpeedTooLow", "Snelheid te laag"),
    0x8A: ("throttle/PedalTooHigh", "Gaspedaal te ver ingedrukt"),
    0x8B: ("throttle/PedalTooLow", "Gaspedaal te weinig ingedrukt"),
    0x8C: ("transmissionRangeNotInNeutral", "Versnelling moet in neutraal staan"),
    0x8D: ("transmissionRangeNotInGear", "Versnelling moet in een rijstand staan"),
    0x8F: ("brakeSwitchNotClosed", "Rempedaal moet ingedrukt zijn"),
    0x90: ("shifterLeverNotInPark", "Keuzehendel moet in P staan"),
    0x91: ("torqueConverterClutchLocked", "Koppelomvormer vergrendeld"),
    0x92: ("voltageTooHigh", "Spanning te hoog"),
    0x93: ("voltageTooLow", "Spanning te laag (accu)"),
    0x94: ("resourceTemporarilyNotAvailable", "Hulpbron tijdelijk niet beschikbaar"),
}


def nrc_text(nrc: int) -> str:
    """Dutch text for a negative response code."""
    nrc &= 0xFF
    if nrc in NRCS:
        return NRCS[nrc][1]
    if 0xF0 <= nrc <= 0xFE:
        return "Fabrikantspecifieke weigering"
    if nrc == 0x00:
        return "Positief (geen fout)"
    return f"Onbekende weigering (0x{nrc:02X})"


def nrc_name(nrc: int) -> str:
    """ISO English name of the NRC (for the technical view)."""
    return NRCS.get(nrc & 0xFF, ("unknown", ""))[0]


# --------------------------------------------------------------------------------------------------
# data identifiers
@dataclass(frozen=True, slots=True)
class DidDef:
    did: int
    name_nl: str
    name_en: str
    kind: str           # "ascii" | "date" | "session" | "hex" | "bits"
    explain_nl: str = ""


_D: dict[int, DidDef] = {}


def _d(did: int, nl: str, en: str, kind: str, explain: str = "") -> None:
    _D[did] = DidDef(did, nl, en, kind, explain)


_d(0xF180, "Bootloader-software ID", "bootSoftwareIdentification", "ascii", "Versie van de opstartsoftware (bootloader).")
_d(0xF181, "Toepassingssoftware ID", "applicationSoftwareIdentification", "ascii", "Versie van de hoofdsoftware.")
_d(0xF182, "Toepassingsgegevens ID", "applicationDataIdentification", "ascii", "Versie van de gegevens/calibratie.")
_d(0xF183, "Bootloader-vingerafdruk", "bootSoftwareFingerprint", "hex", "Wie en wanneer de bootloader schreef.")
_d(0xF184, "Software-vingerafdruk", "applicationSoftwareFingerprint", "hex", "Wie en wanneer de software schreef.")
_d(0xF185, "Gegevens-vingerafdruk", "applicationDataFingerprint", "hex", "Wie en wanneer de gegevens schreef.")
_d(0xF186, "Actieve diagnosesessie", "activeDiagnosticSession", "session", "Welke sessie momenteel actief is.")
_d(0xF187, "Onderdeelnummer (fabrikant)", "vehicleManufacturerSparePartNumber", "ascii", "Onderdeelnummer van de fabrikant.")
_d(0xF188, "Softwarenummer (fabrikant)", "vehicleManufacturerECUSoftwareNumber", "ascii", "Softwarenummer van de fabrikant.")
_d(0xF189, "Softwareversie (fabrikant)", "vehicleManufacturerECUSoftwareVersionNumber", "ascii", "Softwareversie van de fabrikant.")
_d(0xF18A, "Leverancier systeem", "systemSupplierIdentifier", "ascii", "Wie de computer gemaakt heeft.")
_d(0xF18B, "Productiedatum computer", "ECUManufacturingDate", "date", "Datum waarop de computer gemaakt is.")
_d(0xF18C, "Serienummer computer", "ECUSerialNumber", "ascii", "Serienummer van de computer.")
_d(0xF18D, "Ondersteunde functionele eenheden", "supportedFunctionalUnits", "bits", "Welke functiegroepen de computer ondersteunt.")
_d(0xF18E, "Onderdeelnummer assemblage", "vehicleManufacturerKitAssemblyPartNumber", "ascii", "Nummer van het samenstel.")
_d(0xF190, "Chassisnummer (VIN)", "VIN", "ascii", "Het 17-tekens chassisnummer van de auto.")
_d(0xF191, "Hardwarenummer (fabrikant)", "vehicleManufacturerECUHardwareNumber", "ascii", "Hardwarenummer van de computer (fabrikant).")
_d(0xF192, "Hardwarenummer (leverancier)", "systemSupplierECUHardwareNumber", "ascii", "Hardwarenummer van de leverancier.")
_d(0xF193, "Hardwareversie (leverancier)", "systemSupplierECUHardwareVersionNumber", "ascii", "Hardwareversie van de leverancier.")
_d(0xF194, "Softwarenummer (leverancier)", "systemSupplierECUSoftwareNumber", "ascii", "Softwarenummer van de leverancier.")
_d(0xF195, "Softwareversie (leverancier)", "systemSupplierECUSoftwareVersionNumber", "ascii", "Softwareversie van de leverancier.")
_d(0xF1A5, "Typecode van de module", "moduleTypeCode", "hex", "Code die zegt welke soort computer dit is. Gebruikt door Alfa Romeo, Fiat en Jeep; afgeleid, niet bevestigd.")
_d(0xF196, "Typegoedkeuringsnummer", "exhaustRegulationOrTypeApprovalNumber", "ascii", "Emissie-typegoedkeuringsnummer.")
_d(0xF197, "Systeemnaam of motortype", "systemNameOrEngineType", "ascii", "Naam van het systeem of motortype.")
_d(0xF198, "Werkplaats- of testercode", "repairShopCodeOrTesterSerialNumber", "ascii", "Wie het laatst programmeerde.")
_d(0xF199, "Programmeerdatum", "programmingDate", "date", "Datum van de laatste programmering.")
_d(0xF19A, "Calibratie-werkplaatscode", "calibrationRepairShopCodeOrCalibrationEquipmentSerialNumber", "ascii", "Wie het laatst kalibreerde.")
_d(0xF19B, "Calibratiedatum", "calibrationDate", "date", "Datum van de laatste calibratie.")
_d(0xF19C, "Calibratiesoftware-nummer", "calibrationEquipmentSoftwareNumber", "ascii", "Software van de calibratieapparatuur.")
_d(0xF19D, "Installatiedatum computer", "ECUInstallationDate", "date", "Datum van inbouw.")
_d(0xF19E, "ODX-bestand", "ODXFile", "ascii", "Naam van het diagnosebestand (ODX).")
_d(0xF19F, "Entiteit", "Entity", "ascii", "Identificatie van de entiteit.")
_d(0xF1A0, "Fabrikantspecifiek ID (F1A0)", "vehicleManufacturerSpecific", "ascii", "Door de fabrikant gedefinieerd.")

_SESSIONS = {0x01: "Standaardsessie", 0x02: "Programmeersessie", 0x03: "Uitgebreide sessie", 0x04: "Veiligheidssessie"}
_BCD = re.compile(r"^\d+$")


def did(did_: int) -> DidDef | None:
    """Standard data identifier info (F180-F1A0), or None. Manufacturer DIDs F1A1-F1EF give a generic entry."""
    d = _D.get(did_ & 0xFFFF)
    if d is not None:
        return d
    x = did_ & 0xFFFF
    if 0xF1A1 <= x <= 0xF1EF:
        return DidDef(x, f"Fabrikantspecifiek ID (0x{x:04X})", "vehicleManufacturerSpecific", "ascii",
                      "Door de fabrikant gedefinieerd; betekenis niet standaard.")
    return None


def did_name(did_: int) -> str:
    d = did(did_)
    return d.name_nl if d else f"Gegeven 0x{did_ & 0xFFFF:04X}"


def _clean_ascii(data: bytes) -> str | None:
    """ASCII text of a data field, or None when it does not look like text."""
    t = data.rstrip(b"\x00\xff ")
    t = t.lstrip(b"\x00")
    if not t:
        return ""
    if all(0x20 <= c < 0x7F for c in t):
        return t.decode("ascii").strip()
    return None


def _hex(data: bytes) -> str:
    return data.hex(" ").upper() if data else "–"


def _bcd_date(data: bytes) -> str | None:
    h = data.hex()
    if not _BCD.match(h):
        return None
    if len(data) == 4:
        y, m, d = h[:4], h[4:6], h[6:8]
    elif len(data) == 3:
        y, m, d = "20" + h[:2], h[2:4], h[4:6]
    else:
        return None
    if not (1 <= int(m) <= 12 and 1 <= int(d) <= 31):
        return None
    return f"{y}-{m}-{d}"


def decode_did(did_: int, data: bytes) -> str:
    """Readable text for the data of a DID. Never raises; unknown/garbled data is shown as hex (plus text when printable)."""
    try:
        data = bytes(data or b"")
        d = did(did_)
        if not data:
            return "–"
        kind = d.kind if d else "hex"
        if kind == "session":
            return _SESSIONS.get(data[0], f"Sessie 0x{data[0]:02X}")
        if kind == "date":
            return _bcd_date(data) or _hex(data)
        if kind == "bits":
            return _hex(data)
        txt = _clean_ascii(data)
        if kind == "ascii":
            return txt if txt else _hex(data)
        if txt and len(txt) >= 3:
            return f"{_hex(data)} ({txt})"
        return _hex(data)
    except Exception:  # defensive: UI must never break on odd data
        return data.hex() if isinstance(data, (bytes, bytearray)) else "?"


def session_name(kind: int) -> str:
    return _SESSIONS.get(kind & 0xFF, f"Sessie 0x{kind & 0xFF:02X}")
