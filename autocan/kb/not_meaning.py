"""'Wat dit NIET betekent': for the most common fault codes, what people wrongly read into them (docs/research/wishes.md section 9,
beginner wish 2: "code + context in gewone taal: wat betekent dit, wat is het niet").

A code says WHERE the car sees a problem, not WHAT is broken. The texts here correct the most frequent misreadings without
pretending to know the cause: they never diagnose, never say "safe", and never name a part as the culprit. They are general
workshop knowledge written for this app (no manufacturer source); every entry says so. ``not_nl`` are the misreadings,
``often_nl`` is one sentence on what usually lies behind the code, as a pointer for the conversation with a garage.

Pure data; ``lookup`` never raises. Surfaced additively as ``not_meaning`` on every DTC dict (kb/dtc.py ``DtcInfo.to_json``).
"""
from __future__ import annotations

import re

SOURCE_NL = "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."


def _e(not_nl: list[str], often_nl: str) -> dict:
    return {"not_nl": not_nl, "often_nl": often_nl}


_CAT = _e(
    ["Dit betekent niet automatisch dat de katalysator stuk is. De code zegt alleen dat de uitlaatgassen na de katalysator er anders uitzien dan ervoor.",
     "Je hoeft dus niet meteen een nieuwe katalysator te kopen: die is duur en lost het probleem vaak niet op als de oorzaak elders zit.",
     "Het betekent ook niet dat je auto nu stuk gaat. Wel laat je het nakijken, want een blijvende oorzaak kan de katalysator alsnog beschadigen."],
    "Vaak ligt het aan een lek in de uitlaat, een trage of versleten zuurstofsensor, of een motor die niet zuiver verbrandt.")

_TRIM_LEAN = _e(
    ["Dit betekent niet dat de brandstofpomp, de zuurstofsensor of de luchtmassameter kapot is. Dat zijn gokken, geen diagnose.",
     "Het zegt alleen dat de motor meer lucht of minder brandstof krijgt dan de computer verwacht."],
    "Vaak is er extra lucht binnengekomen (een slang, pakking of inlaat die lekt) of is de luchtmeting vervuild.")
_TRIM_RICH = _e(
    ["Dit betekent niet dat de injectoren stuk zijn. Dat is een gok, geen diagnose.",
     "Het zegt alleen dat de motor meer brandstof krijgt of minder lucht dan de computer verwacht."],
    "Vaak speelt een vervuild luchtfilter of luchtmeting, of een sensor die iets anders meldt dan er echt gebeurt.")
_EVAP = _e(
    ["Dit betekent niet dat er brandstof uit de tank lekt. Het gaat om brandstofdampen, niet om vloeibare brandstof.",
     "Het is meestal geen reden om niet meer te rijden, wel om het binnenkort na te laten kijken."],
    "Heel vaak zit de tankdop niet goed vast of is de rubberen ring versleten. Dat is het eerste dat je zelf kunt controleren.")
_MISFIRE_ONE = _e(
    ["Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
     "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."],
    "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.")
_WHEEL = _e(
    ["Dit betekent niet dat de gewone remmen niet meer werken. De ABS-computer krijgt alleen geen goed signaal van één wiel.",
     "Het betekent wel dat ABS en stabiliteitsregeling mogelijk niet helpen als het glad is. Rij dus rustiger en laat het nakijken."],
    "Vaak is de sensor of de kabel vervuild of beschadigd, of de sensorring bij het wiel vuil.")

_CODES: dict[str, dict] = {
    "P0420": _CAT,
    "P0430": _CAT,
    "P0300": _e(
        ["Dit betekent niet dat de motor stuk is, en ook niet dat álle bougies vervangen moeten worden.",
         "Het zegt alleen dat de motor onregelmatig draait: één of meer cilinders ontbranden af en toe niet."],
        "Vaak spelen bougies, bobines, brandstof of een luchtlek. Knippert het motorlampje, stop dan: rijden beschadigt de katalysator snel."),
    "P0171": _TRIM_LEAN,
    "P0174": _TRIM_LEAN,
    "P0172": _TRIM_RICH,
    "P0175": _TRIM_RICH,
    "P0128": _e(
        ["Dit betekent niet dat de motor oververhit raakt: het is het omgekeerde, de motor wordt te traag warm.",
         "Het betekent niet zeker dat de thermostaat stuk is: heel koud weer of veel korte ritten kunnen ook meespelen."],
        "Vaak blijft de thermostaat een beetje open staan of meldt de temperatuursensor te laag."),
    "P0442": _EVAP, "P0455": _EVAP, "P0456": _EVAP, "P0457": _EVAP,
    "P0401": _e(
        ["Dit betekent niet dat de motor stuk is of dat je niet meer kunt rijden.",
         "Het zegt alleen dat er minder uitlaatgas wordt teruggevoerd naar de inlaat dan de computer wil."],
        "Vaak zit het EGR-ventiel of het kanaal vol roet."),
    "P0299": _e(
        ["Dit betekent niet zeker dat de turbo stuk is. De turbo bouwt minder druk op dan gevraagd, en daar zijn meer redenen voor.",
         "Je auto voelt vaak slomer aan; dat is vervelend, maar niet meteen gevaarlijk."],
        "Vaak is het een lekkende slang, een klep of een regeling die vastzit."),
    "P0234": _e(
        ["Dit betekent niet zeker dat de turbo stuk is: de druk was hoger dan gevraagd, en de regeling kan de oorzaak zijn.",
         "Let wel op: de motor kan in een veilige noodstand gaan."],
        "Vaak speelt een klep of vacuümslang van de drukregeling."),
    "P0101": _e(
        ["Dit betekent niet automatisch dat de luchtmassameter vervangen moet worden: vervuiling of een luchtlek geeft hetzelfde.",
         "Het zegt alleen dat de gemeten luchthoeveelheid niet past bij wat de motor doet."],
        "Vaak is de meter vuil of lekt er een slang of de luchtfilterbak."),
    "P2002": _e(
        ["Dit betekent niet dat het roetfilter stuk is of vervangen moet worden. Het filter zit vaak gewoon te vol.",
         "Het betekent ook niet dat je meteen moet stoppen met rijden."],
        "Vaak komt het door veel korte ritten, waardoor het filter zich niet kan schoonbranden (regeneratie). Een langere rit kan helpen; blijft de melding, laat het dan nakijken."),
    "P2463": _e(
        ["Dit betekent niet dat het roetfilter stuk is: het zit te vol met roet.",
         "Het filter kan vaak schoongebrand of gereinigd worden; vervangen is zelden de eerste stap."],
        "Vaak is de regeneratie niet kunnen lopen door korte ritten."),
    "P0562": _e(
        ["Dit betekent niet automatisch dat de accu stuk is: ook de dynamo, een losse kabel of een zware stroomverbruiker kan de spanning laten zakken.",
         "Het betekent niet dat de auto niet meer start; wel is een lage boordspanning een reden om snel te laten meten."],
        "Vaak is de accu oud of laadt de dynamo te weinig."),
    "P0335": _e(
        ["Dit betekent niet dat de motor nooit meer start of dat hij kapot is: een sensor of de bedrading kan de oorzaak zijn.",
         "Het kan wel zijn dat de motor onverwacht afslaat; rij dus voorzichtig tot het is nagekeken."],
        "Vaak is de krukassensor of de stekker ervan de oorzaak."),
    "P0016": _e(
        ["Dit betekent niet zeker dat de distributie versprongen of kapot is. Dat is wel één van de mogelijke oorzaken, niet de enige.",
         "Ook een sensor, de olie of de regeling van de nokkenas kan de melding geven."],
        "Laat dit door een garage uitlezen voordat er onderdelen vervangen worden."),
    "P0505": _e(
        ["Dit betekent niet dat de motor gaat afslaan of stuk is: het stationair toerental klopt niet met wat de computer wil.",
         "Het zegt niets over hoe ernstig het is: laat het nakijken als het blijft."],
        "Vaak is het gasklephuis vervuild of lekt er lucht."),
    "P0700": _e(
        ["Dit betekent niet dat de versnellingsbak zelf stuk is. Dit is een algemene melding van de bak-computer die zegt: kijk bij mij.",
         "De echte reden staat in een eigen foutcode van de versnellingsbak."],
        "Lees daarom ook de modules uit (Modules), niet alleen de motor."),
    "U0100": _e(
        ["Dit betekent niet dat de motorcomputer stuk is. Het zegt dat een andere computer hem niet kon bereiken.",
         "Netwerkcodes (U) ontstaan vaak door een lage spanning, een losse stekker of een tijdelijke storing."],
        "Vaak is het een tijdelijke melding, bijvoorbeeld na een startprobleem of lege accu."),
    "U0101": _e(
        ["Dit betekent niet dat de versnellingsbakcomputer stuk is. Het zegt dat een andere computer hem niet kon bereiken.",
         "Netwerkcodes (U) ontstaan vaak door een lage spanning, een losse stekker of een tijdelijke storing."],
        "Vaak is het een tijdelijke melding, bijvoorbeeld na een startprobleem of lege accu."),
    "C0035": _WHEEL, "C0040": _WHEEL, "C0045": _WHEEL, "C0050": _WHEEL,
}
for _n in range(1, 13):                       # P0301 .. P0312: the cylinder number in the text
    _CODES[f"P03{_n:02d}"] = {"not_nl": [t for t in _MISFIRE_ONE["not_nl"]], "often_nl": _MISFIRE_ONE["often_nl"]}

CODES = tuple(sorted(_CODES))


def lookup(code: str | None) -> dict | None:
    """``{code, not_nl:[str], often_nl, source_nl}`` for a known common code, else None."""
    c = re.sub(r"\s+", "", str(code or "")).upper()
    e = _CODES.get(c)
    if e is None:
        return None
    return {"code": c, "not_nl": list(e["not_nl"]), "often_nl": e["often_nl"], "source_nl": SOURCE_NL}


def all_items() -> dict[str, dict]:
    """Every entry by code (also served by ``GET /api/kb/understanding``)."""
    return {c: lookup(c) for c in CODES}
