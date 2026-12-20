"""One-tap script packs: a named set of library scripts a beginner can load in one go ("Dagelijks gebruik", "Accu", "Diesel" ...).

A pack is only a list of library ids plus plain-Dutch text. Which scripts of a pack work on THIS car is not decided here: the
manager asks the same compatibility check as for a single script (evidence from the car, never a guess) and shows it BEFORE
anything is loaded. Loading a pack copies scripts into the user's list, switched OFF, exactly like installing one script; a script
never starts on its own. No pack contains a script that sends anything to the car: those need a button the owner taught
AutoCAN themselves (Ontdekken), which a pack cannot do for them.

Every id must exist in the library; tests/scriptlib/test_library_bundles.py pins that and the "no learned action" rule.
A pack that belongs to a library category has exactly that category's name ("Accu", "Diesel" ...): one name for one thing.
tests/scriptlib/test_library_names_one.py pins that.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Bundle:
    id: str
    name: str
    what: str                  # one or two plain sentences: what you get
    icon: str                  # name in web/js/icons.js
    scripts: tuple[str, ...]
    note: str = ""             # an honest limit, shown with the pack
    category: str = ""         # library category this pack belongs to; the pack then carries that category's name (see header.CATEGORIES)


BUNDLES: tuple[Bundle, ...] = (
    Bundle("dagelijks", "Dagelijks gebruik",
           "Een rustige basis voor elke auto: je hoort het als de motor te warm wordt, de tank leeg raakt of er een nieuwe foutcode is.",
           "car",
           ("motor-te-warm", "foutcode-nieuw-uitleg", "tank-bijna-leeg", "opwarmen-klaar", "ijsgevaar", "laadspanning-te-laag",
            "actieradius-laag", "lange-rit-startcheck", "banden-kou-herinnering", "pauze-herinnering"),
           note="De grenzen zijn voorbeelden van AutoCAN, geen waarden van de fabrikant. De tankinhoud (50 liter) in de actieradius pas je zelf aan."),
    Bundle("accu", "Accu",
           "Houdt de spanning van de accu en de dynamo in de gaten en schrijft een logboek, zodat je een zwakke accu ziet aankomen voor je ergens strandt.",
           "battery",
           ("accu-logboek", "accu-zwak-bij-stilstand", "laadspanning-te-laag", "laadspanning-te-hoog", "startspanning-meten",
            "accu-trend-daling", "accu-gezondheid-logboek", "dynamo-bij-stationair", "foutcode-laadsysteem", "accu-onder-12-volt"),
           note="Een slimme dynamo laadt soms bewust minder; één lage meting is geen diagnose.", category="accu"),
    Bundle("zuinig", "Brandstof",
           "Laat zien wat rijden kost, hoe ver je nog komt en waar je brandstof laat liggen.",
           "fuel",
           ("verbruik-logboek", "kosten-per-100-km", "actieradius-schatting", "snelheid-en-verbruik", "lang-stationair",
            "niet-warmdraaien", "verbruik-te-hoog"),
           note="Het verbruik is een schatting van AutoCAN. De literprijs (1,85 euro) en de tankinhoud (50 liter) zijn voorbeelden; pas ze aan in het script.", category="brandstof"),
    Bundle("circuit", "Circuit en sprint",
           "Tijden voor 0 naar 100, 60 naar 120 en remmen, een schakellicht met geluid en een bescherming voor olie en koelwater als je hard rijdt.",
           "flag",
           ("nul-naar-honderd", "zestig-naar-honderdtwintig", "honderd-naar-nul", "schakellicht-benzine", "g-kracht-piek-logboek",
            "topsnelheid-van-de-rit", "opname-bij-vol-gas", "circuit-afkoelronde", "olietemperatuur-bewaken", "oververhitting-vroeg", "zware-belasting-markeren"),
           note="Meten doe je alleen op een afgesloten terrein of circuit, nooit op de openbare weg. Het schakeltoerental (6000) pas je aan naar jouw motor.", category="track"),
    Bundle("diesel", "Diesel",
           "Voor een dieselauto: het roetfilter in de gaten houden, AdBlue, een schakellicht op dieseltoerental en uitleg bij filter- en drukcodes.",
           "thermo",
           ("foutcode-roetfilter", "foutcode-rail-druk", "dpf-regeneratie-bezig", "korte-ritten-roetfilter", "diesel-temperaturen-logboek",
            "adblue-laag", "schakellicht-diesel", "motor-te-warm"),
           note="Alleen de waarden die jouw auto echt doorgeeft werken. Een benzineauto krijgt van AutoCAN te horen dat deze scripts niet passen.", category="diesel"),
    Bundle("elektrisch", "Elektrisch en hybride",
           "Voor elektrische en hybride auto's: de lading van de rijaccu, het verbruik per rit en de 12 volt-accu.",
           "power",
           ("ev-batterij-laag", "ev-batterij-rit-logboek", "ev-verbruik-schatting", "ev-actieradius-schatting", "ev-12v-accu-controle",
            "hybride-accu-logboek", "hybride-elektrisch-aandeel", "foutcode-nieuw-uitleg"),
           note="Niet elke elektrische auto geeft zijn lading via standaard OBD door. Geeft de jouwe die niet door, dan zegt AutoCAN dat eerlijk.", category="elektrisch"),
    Bundle("opnames", "Opnames",
           "Neemt vanzelf op als er iets misgaat (nieuwe foutcode, te warm, lage spanning van de accu, onrustig stationair), zodat je later kunt terugkijken wat de auto deed.",
           "record",
           ("opname-bij-foutcode", "opname-bij-hoge-temperatuur", "opname-bij-lage-accuspanning", "opname-bij-onrustig-stationair",
            "opname-bij-sportief-rijden", "opname-bij-vol-gas", "datalogger-basis-10s"),
           note="Een opname kan groot worden. Elke opname stopt vanzelf; je neemt ze mee via Exporteren.", category="opnames"),
    Bundle("foutcodes", "Foutcodes begrijpen",
           "Legt in gewone taal uit wat een groep foutcodes betekent zodra ze verschijnen: dampsysteem, lambdasonde, thermostaat, turbo, EGR en meer.",
           "alert",
           ("foutcode-nieuw-uitleg", "foutcode-tankdop", "foutcode-lambdasonde-verwarming", "foutcode-thermostaat", "foutcode-turbo-druk",
            "foutcode-egr", "foutcode-koelvloeistofsensor", "foutcode-gaspedaal-sensor", "foutcode-communicatie", "katalysator-code",
            "misfire-code", "te-arm-te-rijk-code"),
           note="Dit zijn algemene uitleggen, geen diagnose. Voor de zekerheid hoort een garage mee te kijken."),
    Bundle("onderhoud", "Onderhoud",
           "Herinneringen op kilometers en bij kou, en een logboek van het motorlampje.",
           "wrench",
           ("onderhoud-kleine-beurt-km", "onderhoud-grote-beurt-km", "onderhoud-motoruren", "banden-kou-herinnering", "motorlampje-kilometers",
            "recent-gewist"),
           note="Veel auto's geven hun kilometerstand niet door; dan past een deel niet. Voor echte herinneringen vanaf je laatste beurt gebruik je Garage > Onderhoud.", category="onderhoud"),
)

BY_ID: dict[str, Bundle] = {b.id: b for b in BUNDLES}


def get(bundle_id: str) -> Bundle | None:
    return BY_ID.get(bundle_id) if isinstance(bundle_id, str) else None
