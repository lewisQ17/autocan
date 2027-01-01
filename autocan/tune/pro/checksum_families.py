"""Which ECU family has which checksum support in AutoCAN, honestly (data only). Sources and licences per row; details in
docs/research/tune-pro-bronnen.md. "checksum": "ja" = verify + fix plug-in, "alleen_controle" = read-only report,
"nee" = nothing (unknown or not ported). Nothing here has been tested on a real car or ECU.

NEW_FAMILY_KEYS lists family keys used by the plug-ins that tune/families.py does not know yet; the integrator may add
FamilyInfo entries for them (owner FLASH). A family key reaches a plug-in through the ECU key of an image (live ident or the
values the human typed), exactly like the existing keys.
"""
from __future__ import annotations

_VW = "https://github.com/bri3d/VW_Flash"
_MOT = "https://github.com/matiss/motronic-checksum"
_MED = "https://github.com/ConnorHowell/medc17-checksum-tool"

NEW_FAMILY_KEYS: dict[str, str] = {
    "simos18_1": "Continental Simos18.1 / 18.6",
    "simos18_10": "Continental Simos18.10",
    "simos18_41": "Continental Simos18.41",
    "simos16": "Continental Simos16",
    "simos12": "Continental Simos12",
    "simos12_2": "Continental Simos12.2",
    "simos10": "Continental Simos10",
    "simos8": "Continental Simos8",
    "dq250_mqb": "VW DSG DQ250 (MQB)",
    "dq381": "VW DSG DQ381",
    "haldex4motion": "VW Haldex Gen5 (4motion)",
    "bosch_edc17": "Bosch EDC17",
    **{f"bosch_motronic_{k}": f"Bosch Motronic BMW DME {k.replace('_', ' software ')}"
       for k in ("157_165", "173", "590_597", "950_167", "990_070", "402_098", "402_599", "403_547", "403_950",
                 "404_689", "405_951", "413_609", "413_623", "413_715", "484_582")},
}


def _row(family, name, checksum, plugin, source, licence, notes_nl):
    return {"family": family, "name": name, "checksum": checksum, "plugin": plugin, "source": source,
            "licence": licence, "notes_nl": notes_nl}


COVERAGE: list[dict] = [
    _row("mm10ja", "Magneti Marelli MM10JA", "nee", None, "docs/research/tune-ecu.md", None,
         "Onbekend: geen openbaar of open-source checksumschema gevonden (zoekopdracht 2026-12-16, opnieuw niets). De tool "
         "die het beeld schrijft (Autotuner, KESS3) moet de checksum corrigeren."),
    _row("sim", "AutoCAN-simulator", "ja", "sim", "autocan/tune/checksum.py", "eigen",
         "CRC32 van de eigen simulator; geen echte ECU."),
    _row("simos18", "Continental Simos18 (indeling volgt uit de lengte van het CAL-blok)", "ja", "vwflash_simos18", _VW,
         "BSD-2-Clause", "CAL-blok: CRC32 + ECM3. Een volledig beeld van 4 MB is dubbelzinnig: kies simos18_1 of simos18_10."),
    _row("simos18_1", "Continental Simos18.1 / 18.6", "ja", "vwflash_simos18_1", _VW, "BSD-2-Clause",
         "Alleen het CAL-blok (CRC32 + ECM3), ook in een volledig beeld van 4 MB. Handtekening/ASW niet."),
    _row("simos18_10", "Continental Simos18.10 / 18.41", "ja", "vwflash_simos18_10", _VW, "BSD-2-Clause",
         "Alleen het CAL-blok (CRC32 + ECM3)."),
    _row("simos16", "Continental Simos16", "ja", "vwflash_simos16", _VW, "BSD-2-Clause", "Alleen het CAL-blok (CRC32 + ECM3)."),
    _row("simos12", "Continental Simos12 / 12.2", "ja", "vwflash_simos12", _VW, "BSD-2-Clause",
         "Alleen het CAL-blok (CRC32 + ECM3)."),
    _row("simos8", "Continental Simos8", "ja", "vwflash_simos8", _VW, "BSD-2-Clause",
         "Alleen het CAL-blok (CRC32 + ECM3), ook in een volledig beeld van 2 MB."),
    _row("simos10", "Continental Simos10", "ja", "vwflash_simos10", _VW, "BSD-2-Clause",
         "Alleen het CAL-blok (CRC32 + ECM3), ook in een volledig beeld van 2 MB."),
    _row("dq250_mqb", "VW DSG DQ250 (MQB)", "ja", "vwflash_dq250_mqb", _VW, "BSD-2-Clause", "CAL- en ASW-blok (JAMCRC)."),
    _row("dq381", "VW DSG DQ381", "ja", "vwflash_dq381", _VW, "BSD-2-Clause", "BOOT-, ASW- en CAL-blok (CRC32)."),
    _row("haldex4motion", "VW Haldex Gen5 (4motion)", "ja", "vwflash_haldex4motion", _VW, "BSD-2-Clause",
         "Losse CAL- of ASW-blokken (16-bitsom); volledig beeld niet."),
    _row("bosch_motronic_*", "Bosch Motronic BMW DME (15 varianten, 32/64 KB)", "ja", "motronic_bmw_*", _MOT, "MIT",
         "Alleen als de herkenningsbytes van de variant kloppen."),
    _row("bosch_med17", "Bosch MED17", "alleen_controle", "medc17_rapport", _MED, "MIT",
         "Rapport van de blokchecksums (CRC32/ADD32/ADD16), geen correctie, geen RSA-controle."),
    _row("bosch_edc17", "Bosch EDC17", "alleen_controle", "medc17_rapport", _MED, "MIT",
         "Rapport van de blokchecksums (CRC32/ADD32/ADD16), geen correctie, geen RSA-controle."),
    _row("bosch_me7", "Bosch ME7.x", "nee", None, "https://github.com/nyetwurk/ME7Sum", None,
         "ME7Sum noemt zich BSD in de README, maar heeft geen licentiebestand; niet overgenomen (heuristische tabelzoeker, "
         "geen testbestanden)."),
    _row("bosch_mg1_md1", "Bosch MG1 / MD1", "nee", None, "docs/research/tune-ecu.md", None,
         "Onbekend: geen open-source schema met vrije licentie gevonden; vaak ook Secure Boot."),
    _row("zf_8hp", "ZF 8HP", "nee", None, "docs/research/tune-ecu.md", None, "Onbekend: niets openbaars gevonden."),
]


def coverage() -> list[dict]:
    return [dict(r) for r in COVERAGE]
