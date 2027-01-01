"""Attribution for the open data AutoCAN bundles (GET /api/attribution and the attribution screen).

OBDb is CC-BY-SA-4.0: credit, licence link, a statement of changes and the same licence for the data pack are required. The
data pack therefore lives apart (autocan/vehicles/data/obdb/ with its own LICENSE and NOTICE.md); AutoCAN's code stays under its own
licence. This is not legal advice (docs/research/datasources.md).
"""
from __future__ import annotations

from .obdb import ObdbBundle

CC_BY_SA = "https://creativecommons.org/licenses/by-sa/4.0/"

SOURCES = [
    {"id": "obdb", "name": "OBDb (Open OBD database)", "url": "https://github.com/OBDb", "license": "CC-BY-SA-4.0",
     "license_url": CC_BY_SA, "credit": "OBDb editors and contributors",
     "what_nl": "Per merk en model welke waarden een auto kan geven, met formules (bijvoorbeeld temperatuur van de versnellingsbakolie).",
     "changes_nl": "De bestanden zijn zonder inhoudelijke wijziging samengevoegd per merk en verkleind (minified JSON, gzip). "
                   "Bij het tonen worden eenheden omgerekend naar metrisch en sommige namen vertaald; de bron blijft onaangeroerd.",
     "share_alike_nl": "Deze gegevens blijven onder CC-BY-SA-4.0. Wat je ervan afleidt en deelt, moet onder dezelfde licentie."},
    {"id": "opendbc", "name": "comma.ai opendbc", "url": "https://github.com/commaai/opendbc", "license": "MIT",
     "license_url": "https://github.com/commaai/opendbc/blob/master/LICENSE", "credit": "Copyright (c) 2020, Comma.ai, Inc.",
     "what_nl": "DBC-bestanden: beschrijvingen van de berichten die auto's onderling op de bus sturen (herkennen van de auto aan zijn berichten).",
     "changes_nl": "Ongewijzigd, alleen gzip-gecomprimeerd."},
    {"id": "obdex", "name": "OBDex", "url": "https://github.com/foerbsnavi/OBDex", "license": "CC0-1.0",
     "license_url": "https://creativecommons.org/publicdomain/zero/1.0/", "credit": "OBDex-bijdragers (publiek domein)",
     "what_nl": "Uitleg bij de standaard-foutcodes: waarschijnlijke oorzaken, klachten, reparatiemoeilijkheid, kosten en verwante codes.",
     "changes_nl": "Samengevat (de lange beschrijvingen zijn weggelaten); Nederlandse titels zijn waar nodig automatisch vertaald."},
    {"id": "obdmetrics", "name": "ObdMetrics", "url": "https://github.com/tzebrowski/ObdMetrics", "license": "Apache-2.0",
     "license_url": "https://github.com/tzebrowski/ObdMetrics/blob/main/LICENSE", "credit": "Tomasz Żebrowski",
     "what_nl": "Formules van meetwaarden voor de Alfa Romeo Giulia en Stelvio met de 2.0 benzinemotor.",
     "changes_nl": "Overgezet naar de formuletaal van AutoCAN, met Nederlandse namen. Waarden waarover andere bronnen iets anders zeggen zijn weggelaten of als onzeker gemarkeerd."},
    {"id": "wal33d", "name": "Wal33D/dtc-database", "url": "https://github.com/Wal33D/dtc-database", "license": "MIT",
     "license_url": "https://github.com/Wal33D/dtc-database/blob/main/LICENSE", "credit": "Copyright (c) 2024 Wal33D (Waleed Judah)",
     "what_nl": "Fabrikant-specifieke foutcodes van Chrysler, Dodge en Jeep (Engelse titels).",
     "changes_nl": "Per merk gegroepeerd; Nederlandse titels automatisch vertaald en als zodanig gemarkeerd."},
    {"id": "threejs", "name": "three.js (programmatuur)", "url": "https://threejs.org", "license": "MIT",
     "license_url": "https://github.com/mrdoob/three.js/blob/dev/LICENSE", "credit": "Copyright (c) 2010-2023 three.js authors",
     "what_nl": "De bibliotheek die de 3D-auto tekent (versie 0.160.0). Ze zit in AutoCAN zelf, dus de 3D-auto werkt ook zonder internet.",
     "changes_nl": "Ongewijzigd, alleen de verwijzingen tussen de bestanden zijn aangepast zodat alles zonder internet laadt."},
]


def build(bundle: ObdbBundle, used: list[dict], full: bool = False) -> dict:
    out: dict = {"sources": SOURCES, "used_for_this_car": used,
                 "notice_nl": ("AutoCAN bevat open gegevens en programmatuur van derden. Hieronder staat van wie ze zijn, onder welke licentie en wat AutoCAN "
                               "ermee deed. De OBDb-gegevens (CC-BY-SA-4.0) staan in een apart gegevenspakket met eigen licentie."),
                 "obdb": bundle.stats()}
    if full:
        idx = bundle.index()
        repos = []
        for m in idx.get("makes", {}).values():
            for e in ([m["fallback"]] if m.get("fallback") else []) + list(m["models"].values()):
                repos.append({"repo": e["repo"], "url": f"https://github.com/OBDb/{e['repo']}", "files": e["files"],
                              "commands": e["commands"], "signals": e["signals"]})
        out["obdb_repos"] = sorted(repos, key=lambda r: r["repo"].lower())
    return out
