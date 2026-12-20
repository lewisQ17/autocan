"""'Kan ik doorrijden?' per fault code, plus cause-versus-consequence and the first things to check.

Reuses kb/dtc.py (title, severity) and kb/dtc_packs.py (titles of manufacturer codes). This module only adds the driving advice.
Honest limits, also shown in the text: this is general repair knowledge, not tied to a make or a model, and not a diagnosis. The
cause-versus-consequence links ("P0171 kan P0420 veroorzaken") are what experienced mechanics say in general (an example thread:
docs/research/wishes.md 3.1 item 4, r/AskMechanics on P0171 + P0420); they say "kan", never "is". Costs are qualitative on purpose: no
euro amounts, because they differ per car and garage.

drive: "ja" (fine to drive, get it looked at at the next service), "voorzichtig" (drive carefully and have it checked soon),
"nee" (stop or only drive to a garage if there is no other way). `conditions` raise the advice when the driver sees a sign.
Rules when a code has no entry here: kb severity ernstig -> nee, let op -> voorzichtig, info -> ja; a code we cannot interpret ->
voorzichtig. Unknown stays unknown.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from ..kb import dtc as kb_dtc
from ..session.errors import BadRequest

log = logging.getLogger("autocan.extras.dtc_advice")

try:                                    # titles for manufacturer codes (optional pack)
    from ..kb import dtc_packs
except Exception:  # noqa: BLE001
    dtc_packs = None

DISCLAIMER_NL = ("Dit is een algemene richtlijn en geen diagnose. Brandt er een rood waarschuwingslampje (olie, temperatuur, remmen, "
                 "airbag), ruik je brandstof of rook, of voelt de auto onveilig aan? Stop dan veilig en bel pechhulp of een garage.")
COST = {"laag": "Meestal een goedkope oorzaak (een dop, slang of sensor).",
        "middel": "Vaak een reparatie van gemiddelde grootte (een sensor, klep of bobine plus werkuren).",
        "hoog": "Kan een dure reparatie zijn als het echt het onderdeel zelf is.",
        "wisselend": "Hangt sterk van de echte oorzaak af: van goedkoop (lek, sensor) tot duur (onderdeel vervangen)."}
COST_NOTE_NL = "Grove indicatie, geen offerte: prijzen verschillen per auto en garage."


def _e(drive: str, why: str, checks: list[str], cost: str | None = None, conditions: list[dict] | None = None,
       ask: str | None = None) -> dict:
    return {"drive": drive, "why": why, "first_checks": checks, "cost": cost, "conditions": conditions or [], "ask": ask}


NO_IF_FLASH = {"if_nl": "Het motorlampje knippert of de motor schudt hevig", "then": "nee",
               "why_nl": "Dan komt er veel onverbrande brandstof in de katalysator; die kan binnen minuten kapot gaan. Stop en laat de auto staan."}
NO_IF_STALL = {"if_nl": "De motor slaat af of er is veel vermogensverlies", "then": "nee",
               "why_nl": "Een auto die onderweg afslaat is gevaarlijk (geen stuur- en rembekrachtiging). Niet verder rijden."}

# exact codes ---------------------------------------------------------------------------------------------------------------
ADV: dict[str, dict] = {
    "P0171": _e("voorzichtig", "De motor krijgt te veel lucht of te weinig brandstof (te arm mengsel). Kort rijden kan, maar een lang aanhoudend te arm mengsel kan de motor en de katalysator belasten. Laat dit binnen enkele dagen nakijken.",
                ["Kijk naar slangen en klemmen van de luchtinlaat: een los of gescheurd stuk geeft 'valse lucht'. Soms hoor je een sissend geluid.",
                 "Is de luchtmassameter (MAF) vuil? Dat kan een garage schoonmaken.",
                 "Is de brandstofdruk/-filter in orde? Een zwakke pomp of verstopt filter geeft ook een te arm mengsel.",
                 "Staat de langetermijn-brandstofcorrectie (LTFT) ver boven +10 %? Dan bevestigt dat een te arm mengsel."], "wisselend",
                [{"if_nl": "De motor stottert, haperen bij gas geven of het lampje knippert", "then": "nee",
                  "why_nl": "Een te arm mengsel kan misfire geven; dan loopt de katalysator gevaar."}]),
    "P0174": None, "P0172": _e("voorzichtig", "De motor krijgt te veel brandstof of te weinig lucht (te rijk mengsel). Het verbruik stijgt en op de lange duur kan de katalysator ermee overbelast raken.",
                               ["Is het luchtfilter erg vuil of verstopt?", "Kan de luchtmassameter (MAF) vuil of defect zijn?",
                                "Ruik je brandstof, of is de uitlaat zwart? Dan kan een lekkende injector of drukregelaar de oorzaak zijn.",
                                "Staat de koelvloeistoftemperatuursensor goed? Een foute sensor laat de motor denken dat hij koud is."], "wisselend"),
    "P0175": None,
    "P0420": _e("ja", "De katalysator reinigt volgens de motorcomputer iets minder goed dan zou moeten. Dat is vaak geen acuut probleem: de auto mag meestal gewoon door. Vervang de katalysator niet meteen: dit is vaak een gevolg van iets anders (een te arm of te rijk mengsel, misfire, een lek in de uitlaat of een versleten zuurstofsensor). Het kan wel problemen geven bij de keuring.",
                ["Staan er ook P0171, P0172 of misfire-codes (P03xx)? Los die eerst op en kijk of P0420 wegblijft.",
                 "Is er een lek in de uitlaat vóór de katalysator? Dat verstoort de meting (een tikkend of blazend geluid bij koude start).",
                 "Is de zuurstofsensor achter de katalysator verouderd? Een garage kan dat aan de live-waarden zien (die moet rustig zijn, de sensor ervoor zwiepend).",
                 "Pas als dit allemaal klopt, is de katalysator zelf de verdachte."], "wisselend"),
    "P0430": None,
    "P0128": _e("ja", "De motor warmt trager op dan verwacht. Meestal een thermostaat die te lang open blijft. Rijden kan, maar de motor draait langer koud (meer slijtage en verbruik) en de verwarming werkt minder.",
                ["Wordt de temperatuurmeter nooit helemaal warm? Dan is de thermostaat de eerste verdachte.", "Is er genoeg koelvloeistof?"], "laag"),
    "P0335": _e("nee", "De motorcomputer ziet de krukas niet goed. Zonder dat signaal kan de motor onverwacht afslaan of niet starten.",
                ["Slaat de motor soms af of start hij moeilijk?", "Is de stekker van de krukassensor los of de bedrading beschadigd?"], "middel", [NO_IF_STALL]),
    "P0016": _e("nee", "De stand van krukas en nokkenas klopt niet met elkaar. Dat wijst op een uitgerekte of verspringende distributie en kan motorschade geven.",
                ["Rammelt de motor bij een koude start? Laat dit meteen nakijken; rijd niet verder dan nodig."], "hoog"),
    "P0087": _e("voorzichtig", "De druk in de brandstofrail is te laag. De motor kan vermogen verliezen of afslaan.",
                ["Is de tank voldoende gevuld?", "Is het brandstoffilter lang niet vervangen?"], "middel", [NO_IF_STALL]),
    "P0299": _e("voorzichtig", "De turbo geeft minder druk dan gevraagd. De auto komt vaak in een 'noodprogramma' met weinig vermogen.",
                ["Zit er een slang of klem los tussen turbo en inlaat (je hoort een fluitend geluid)?", "Is het luchtfilter schoon?"], "wisselend"),
    "P0234": _e("voorzichtig", "De turbo geeft meer druk dan toegestaan. Dat kan de motor belasten; rij rustig en laat het nakijken.",
                ["Kan de drukregeling van de turbo (wastegate of stuurventiel) blijven hangen?"], "middel"),
    "P0562": _e("voorzichtig", "De spanning van de accu is te laag. De accu raakt dan leeg en de auto kan onderweg uitvallen. Lage spanning geeft ook vaak allerlei andere (schijn)foutcodes.",
                ["Meet de spanning van de accu: motor draaiend hoort die ruim boven de rustspanning te liggen (richtwaarde: 13 tot 14,7 V).", "Is de dynamoriem heel, zijn de accuklemmen vast en schoon?"], "wisselend",
                [{"if_nl": "Het accu- of laadlampje brandt tijdens het rijden", "then": "nee", "why_nl": "De accu wordt niet meer geladen; je rijdt tot hij leeg is. Zoek een veilige plek."}]),
    "P0217": _e("nee", "De motor is te heet geworden. Doorrijden kan de motor ernstig beschadigen (koppakking).",
                ["Zet de motor uit zodra het veilig kan en laat hem afkoelen. Open de dop van het koelsysteem nooit als de motor heet is.", "Is er koelvloeistof verloren?"], "hoog"),
    "P0521": _e("voorzichtig", "De oliedruksensor geeft een vreemde waarde. Dat kan een defecte sensor zijn, maar ook echt te lage oliedruk.",
                ["Controleer het oliepeil met de peilstok."], "wisselend",
                [{"if_nl": "Het olielampje brandt of de motor maakt nieuwe tikgeluiden", "then": "nee", "why_nl": "Te lage oliedruk maakt een motor binnen minuten kapot. Stop meteen."}]),
    "P0700": _e("voorzichtig", "De versnellingsbak-computer heeft zelf een fout gemeld; de echte code staat in die computer. Een gewone OBD-lezer ziet dat vaak niet.",
                ["Schakelt de bak hard of blijft hij in één versnelling?"], "wisselend"),
    "P0606": _e("voorzichtig", "De motorcomputer meldt een interne fout. Soms een tijdelijke storing, soms een defecte computer.", ["Komt de fout na het wissen terug?"], "hoog"),
    "P2002": _e("voorzichtig", "Het roetfilter (DPF) is vol of werkt onvoldoende. Als het filter blijft dichtslibben kan de auto in een noodprogramma komen.",
                ["Rijd je vooral korte stukjes? Dan kan het filter zich niet vanzelf schoonbranden. Een langere rit op constante, hogere snelheid helpt soms. Kijk ook wat de handleiding van jouw auto over het roetfilter zegt.",
                 "Brandt het DPF-lampje? Dan is het hoog tijd voor een garage."], "wisselend"),
    "P0401": _e("ja", "De EGR-klep laat te weinig uitlaatgas door. Rijden kan; de uitstoot is hoger en de motor kan wat ruwer lopen.", ["Is de EGR-klep of -leiding verstopt met roet?"], "middel"),
    "P0455": _e("ja", "Er is een groot lek in het brandstofdampsysteem. Meestal een niet goed gesloten tankdop. Veilig om mee te rijden.",
                ["Sluit de tankdop goed (klik) en kijk of de dop nog heel is.", "Komt de code na een paar dagen rijden terug? Dan kan een slang of klep lekken."], "laag"),
    "P0442": _e("ja", "Er is een klein lek in het brandstofdampsysteem. Veilig om mee te rijden; vaak de tankdop.",
                ["Sluit de tankdop goed en kijk of de afdichting heel is."], "laag"),
    "P0456": None, "P0440": None,
    "P0113": _e("ja", "De inlaatluchttemperatuursensor geeft een te hoge waarde (vaak kabelbreuk of losse stekker). De motor draait meestal nog normaal.",
                ["Is de stekker van de sensor vast?"], "laag"),
}
for _alias, _src in (("P0174", "P0171"), ("P0175", "P0172"), ("P0430", "P0420"), ("P0456", "P0442"), ("P0440", "P0442")):
    ADV[_alias] = ADV[_src]

# ranges ---------------------------------------------------------------------------------------------------------------------
MISFIRE = _e("voorzichtig", "De motor verbrandt in één of meer cilinders niet goed (misfire). Je merkt het als schokken, stotteren of vermogensverlies. Rij rustig naar een garage en vermijd veel gas; onverbrande brandstof kan de katalysator beschadigen.",
             ["Zijn de bougies lang niet vervangen? Dat is een veelvoorkomende oorzaak.",
              "Staan er ook codes P0171 of P0172 (te veel of te weinig brandstof)? Los die eerst op: ze kunnen het overslaan veroorzaken.",
              "Is het één cilinder (P0301 = cilinder 1, enzovoort)? Dan verdacht: bougie of ontstekingsbobine van die cilinder, of de injector.",
              "Kijk of het probleem vooral koud, bij regen of bij veel gas optreedt."], "wisselend", [NO_IF_FLASH])
O2 = _e("ja", "Een zuurstofsensor in de uitlaat geeft een afwijkende waarde. De motor draait meestal normaal, maar het verbruik en de uitstoot kunnen stijgen.",
        ["Is de stekker of bedrading beschadigd?", "Staan er ook mengselcodes (P0171/P0172)?", "Een oude sensor is slijtage: vaak verouderd na lange tijd."], "middel")
EVAP = ADV["P0442"]
AIRBAG = _e("voorzichtig", "Er is een fout in het airbagsysteem. De auto rijdt gewoon, maar de airbag werkt bij een ongeluk mogelijk niet. Laat dit snel nakijken.",
            ["Brandt het airbaglampje? Dan is het systeem uitgeschakeld of gestoord.", "Is er recent aan de stoelen, stuurkolom of een stekker onder de stoel gewerkt?"], "wisselend")
ABS = _e("voorzichtig", "Er is een fout in het ABS- of ESP-systeem (bijvoorbeeld een wielsensor). De gewone remmen werken meestal nog, maar ABS en stabiliteitsregeling kunnen uitgevallen zijn: rij voorzichtiger, vooral op nat wegdek.",
         ["Is de wielsensor of zijn kabel vuil of beschadigd?", "Branden het ABS- en/of ESP-lampje?"], "middel",
         [{"if_nl": "Het rode remlampje brandt of het rempedaal voelt anders", "then": "nee", "why_nl": "Dan kan het remsysteem zelf een probleem hebben. Stop en laat de auto staan."}])
NETWORK = _e("voorzichtig", "Modules in de auto praten niet goed met elkaar. Dat is vaak een gevolg van een lage spanning van de accu of een slechte massa of stekker, geen defect aan elke module.",
             ["Laad of test eerst de accu: lage spanning geeft vaak meerdere U-codes.", "Is er recent iets met de accu, zekeringen of een alarm/radio gedaan?",
              "Los de U-codes eerst op; de andere codes zijn dan vaak gevolgen."], "wisselend")
NETWORK_ECM = _e("nee", "De motorcomputer ('ECM') is niet bereikbaar voor andere computers. De motor kan afslaan of niet starten.",
                 ["Meet de spanning van de accu en controleer de zekeringen en massapunten van de motorcomputer."], "wisselend", [NO_IF_STALL])
TIMING = _e("voorzichtig", "De nokkenas staat niet waar de motorcomputer hem wil hebben. Vaak vuile of te weinig olie, of een kleppen-regelventiel. Controleer eerst het oliepeil.",
            ["Is het oliepeil goed en is de olie niet te oud?", "Rammelt de motor bij koude start? Dan eerder een distributieprobleem (zie P0016)."], "wisselend")
RANGES: list[tuple[re.Pattern, dict]] = [
    (re.compile(r"^P03(0[0-9]|1[0-2])$"), MISFIRE), (re.compile(r"^P01[3-6][0-9]$"), O2), (re.compile(r"^P04[4-5][0-9]$"), EVAP),
    (re.compile(r"^P00(1[0-9]|2[0-9])$"), TIMING), (re.compile(r"^B0[01][0-9]{2}$"), AIRBAG), (re.compile(r"^C0[0-9]{3}$"), ABS),
    (re.compile(r"^U0100$"), NETWORK_ECM), (re.compile(r"^U0[0-9]{3}$"), NETWORK),
]

# cause -> consequence (code patterns). "kan" in the texts: these are tendencies, not rules.
LINKS: list[tuple[str, str, str]] = [
    (r"^P01(71|74)$", r"^P04(20|30)$", "Een langdurig te arm mengsel kan de katalysator laten achteruitgaan of de waarden ervoor en erna verstoren."),
    (r"^P01(72|75)$", r"^P04(20|30)$", "Een te rijk mengsel overbelast de katalysator en kan P0420 veroorzaken."),
    (r"^P03(0[0-9]|1[0-2])$", r"^P04(20|30)$", "Misfire stuurt onverbrande brandstof door de uitlaat; dat is slecht voor de katalysator."),
    (r"^P01(71|74)$", r"^P03(0[0-9]|1[0-2])$", "Een te arm mengsel kan misfire veroorzaken."),
    (r"^P010[0-3]$", r"^P01(71|72|74|75)$", "Een foute luchtmassameter (MAF) geeft de motorcomputer verkeerde cijfers en dus een verkeerd mengsel."),
    (r"^P0(0|1)[0-9]{2}$", r"^U0[0-9]{3}$", "(Wordt vooral andersom gezien: zie bij U-codes.)"),
    (r"^P056[23]$", r"^U0[0-9]{3}$", "Lage systeemspanning geeft vaak communicatiecodes (U-codes) als gevolg."),
    (r"^U0[0-9]{3}$", r"^[PCB][0-9A-F]{4}$", "Als computers elkaar niet horen, kunnen allerlei andere codes (schijn)gevolgen zijn."),
    (r"^P033[5-9]$", r"^P03(0[0-9]|1[0-2])$", "Zonder goed krukassignaal kan de motor missers vertonen."),
]
LINKS = [(a, b, w) for a, b, w in LINKS if "(Wordt vooral" not in w]


def _norm(code: Any) -> str:
    c = kb_dtc.normalize(code) if isinstance(code, str) else ""
    if not re.match(r"^[PCBU][0-3][0-9A-F]{3}$", c or ""):
        raise BadRequest("Een foutcode is een letter (P, C, B of U) en 4 tekens, bv. P0420.")
    return c


def _safe_norm(code: Any) -> str | None:
    try:
        return _norm(code)
    except BadRequest:
        return None


def related(code: str, present: list[str] | None = None) -> list[dict]:
    """Codes this one can cause ("kan_gevolg_geven") or can be caused by ("kan_gevolg_zijn_van"), flagged when also present."""
    present = present or []
    out: list[dict] = []
    for cause, cons, why in LINKS:
        if re.match(cause, code) and not re.match(cons, code):
            ex = [p for p in present if re.match(cons, p) and p != code]
            out.append({"relation": "kan_oorzaak_zijn", "pattern": cons, "codes_present": ex,
                        "why_nl": why, "text_nl": "Dit kan de oorzaak zijn van " + (", ".join(ex) if ex else "een of meer andere codes") + "."})
        if re.match(cons, code) and not re.match(cause, code):
            ex = [p for p in present if re.match(cause, p) and p != code]
            out.append({"relation": "kan_gevolg_zijn", "pattern": cause, "codes_present": ex,
                        "why_nl": why, "text_nl": "Dit kan een gevolg zijn van " + (", ".join(ex) if ex else "een andere fout (zoek de oorzaak eerst)") + "."})
    seen, uniq = set(), []
    for r in out:
        k = (r["relation"], r["pattern"])
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    return uniq


def _entry(code: str, info: Any) -> tuple[dict | None, str]:
    if code in ADV and ADV[code] is not None:
        return ADV[code], "uitgeschreven"
    for rx, e in RANGES:
        if rx.match(code):
            return e, "reeks"
    return None, "kb"


def advice(code: str, present: list[str] | None = None, make: str | None = None, mil_flashing: bool | None = None) -> dict:
    """Advice for one code. `present` = other codes currently stored (for cause/consequence); never raises on unknown codes."""
    code = _norm(code)
    present = [p for p in (_safe_norm(c) for c in (present or [])) if p and p != code]
    info = kb_dtc.describe(code, make=make)
    title = info.title_nl
    if info.title_en in ("Manufacturer specific code", "Unknown generic code") and dtc_packs is not None:
        try:
            j = dtc_packs.describe_with_packs(code, None, make)
            title = j.get("title_nl") or title
        except Exception:  # noqa: BLE001
            log.debug("dtc-pakketbeschrijving niet beschikbaar", exc_info=True)
    e, basis = _entry(code, info)
    rel = related(code, present)
    if e is not None:
        drive, why, checks, cost, conds, ask = e["drive"], e["why"], list(e["first_checks"]), e["cost"], [dict(c) for c in e["conditions"]], e["ask"]
        conf = "middel" if basis == "uitgeschreven" else "laag"
    else:
        known = info.title_en not in ("Manufacturer specific code", "Unknown generic code", "Invalid code")
        drive = {"ernstig": "nee", "let op": "voorzichtig", "info": "ja"}[info.severity] if known else "voorzichtig"
        why = (info.explain_nl if known else "Dit is een fabrikant-specifieke code of een code die wij niet kennen. We weten dus niet "
               "hoe ernstig hij is: rijd voorzichtig en laat hem uitlezen met een diagnoseapparaat van het merk.")
        checks = [f"Lees de code uit met een apparaat van het merk ({make}) voor de exacte betekenis." if make else
                  "Lees de code uit met een diagnoseapparaat van het merk voor de exacte betekenis.",
                  "Noteer wanneer de fout optreedt (koud, warm, bij gas geven) en of er iets te merken is."]
        cost, conds, ask, conf = None, [], None, "laag"
        for pat in info.causes_nl[:3] if known else []:
            checks.append(f"Mogelijke oorzaak: {pat}.")
    if mil_flashing and any(c["then"] == "nee" and "knippert" in c["if_nl"] for c in conds):
        drive = "nee"
        why = "Het motorlampje knippert: stop. " + next(c["why_nl"] for c in conds if "knippert" in c["if_nl"])
    present_causes = [r for r in rel if r["relation"] == "kan_gevolg_zijn" and r["codes_present"]]
    order_nl = None
    if present_causes:
        order_nl = (f"Er staan ook {', '.join(sorted({c for r in present_causes for c in r['codes_present']}))} opgeslagen. "
                    f"Los die eerst op: {code} verdwijnt dan vaak vanzelf.")
    out = {"code": code, "title_nl": title, "drive": drive, "why": why, "cost_hint": ({"level": cost, "text_nl": COST[cost], "note_nl": COST_NOTE_NL}
                                                                                       if cost else None),
           "first_checks": checks, "related": rel, "conditions": conds, "order_nl": order_nl,
           "severity": info.severity, "generic": info.generic, "basis": basis, "confidence": conf,
           "source": "algemene reparatiekennis (niet merkspecifiek); titel en ernst uit de AutoCAN-kennisbank", "disclaimer_nl": DISCLAIMER_NL}
    return out


def triage(codes: list[str], make: str | None = None) -> dict:
    """All stored codes in the order to tackle them: root causes first, consequences after, then by driving advice."""
    cl = []
    for c in codes:
        try:
            cl.append(_norm(c))
        except BadRequest:
            continue
    cl = list(dict.fromkeys(cl))
    rank = {"nee": 0, "voorzichtig": 1, "ja": 2}
    items = []
    for c in cl:
        a = advice(c, cl, make)
        consequence = any(r["relation"] == "kan_gevolg_zijn" and r["codes_present"] for r in a["related"])
        items.append({"code": c, "title_nl": a["title_nl"], "drive": a["drive"], "is_probably_consequence": consequence,
                      "order_nl": a["order_nl"]})
    items.sort(key=lambda i: (i["is_probably_consequence"], rank[i["drive"]], i["code"]))
    worst = min((i["drive"] for i in items), key=lambda d: rank[d], default=None)
    return {"items": items, "drive": worst, "disclaimer_nl": DISCLAIMER_NL,
            "text_nl": ("Begin bovenaan: bovenaan staan de waarschijnlijke oorzaken, onderaan wat er waarschijnlijk uit volgt." if len(items) > 1 else None)}
