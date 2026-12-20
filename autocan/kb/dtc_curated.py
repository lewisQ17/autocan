"""Hand-written Dutch explanations for the most common generic fault codes (SAE J2012 / ISO 15031-6).

CURATED[code] = (title_nl, explain_nl, causes_nl, severity)  severity: "info" | "let op" | "ernstig"

The code meanings are the standard generic definitions; the explanations and typical causes are general repair
knowledge (not tied to one make). They are written for a non-mechanic: what it is, what you notice, what to do.
Severity rules (also used for codes without a curated entry, see dtc._severity):
  ernstig : risk of engine/catalyst damage, loss of braking/steering/airbag function, or the car may stop
            (misfire, overheating, low oil pressure, crank/cam timing, lost communication with the engine computer)
  let op  : fault that must be repaired soon but the car is normally drivable (sensors, emission control, most circuits)
  info    : mild or sometimes self-clearing (small EVAP leak, readiness related, loose fuel cap)
"""
from __future__ import annotations

E = "ernstig"
L = "let op"
I = "info"

CURATED: dict[str, tuple[str, str, list[str], str]] = {}


def _c(code: str, title: str, explain: str, causes: list[str], sev: str) -> None:
    CURATED[code] = (title, explain, causes, sev)


# ---- cam / crank timing and variable valve timing --------------------------------------------------
_c("P0011", "Nokkenas te vroeg (bank 1)", "De nokkenas van bank 1 staat verder vervroegd dan de motorcomputer wil. De variabele "
   "kleptiming (VVT) volgt het gevraagde stelwerk niet.",
   ["Te weinig of vuile motorolie", "Defect oliecontrolventiel van de VVT", "Versleten of uitgerekte distributieketting", "Defecte nokkenas- of krukassensor"], L)
_c("P0012", "Nokkenas te laat (bank 1)", "De nokkenas van bank 1 is te laat vergeleken met wat de motorcomputer vraagt.",
   ["Te weinig of vuile motorolie", "Defect VVT-ventiel", "Uitgerekte distributieketting of -riem"], L)
_c("P0014", "Uitlaatnokkenas te vroeg (bank 1)", "De uitlaatnokkenas staat te ver vervroegd.",
   ["Vuile olie of laag oliepeil", "Defect VVT-ventiel", "Versleten distributie"], L)
_c("P0016", "Krukas en nokkenas lopen niet gelijk (bank 1 sensor A)",
   "De standen van de krukas en de nokkenas kloppen niet met elkaar. Dat wijst op een verspringde of uitgerekte "
   "distributie. Kan motorschade geven.",
   ["Uitgerekte of verspronge distributieketting/-riem", "Defecte nokkenas- of krukassensor", "Probleem met de VVT-regeling"], E)
_c("P0017", "Krukas en nokkenas lopen niet gelijk (bank 1 sensor B)", "Zoals P0016, voor de tweede nokkenassensor.",
   ["Uitgerekte of verspringende distributie", "Defecte sensor", "VVT-probleem"], E)
_c("P0087", "Brandstofrail-druk te laag", "De druk in de brandstofrail is lager dan nodig. De motor mist kracht of valt uit.",
   ["Zwakke of defecte hogedrukpomp", "Verstopt brandstoffilter", "Lekkende injector of drukregelaar", "Te weinig brandstof"], E)
_c("P0088", "Brandstofrail-druk te hoog", "De druk in de brandstofrail is hoger dan toegelaten.",
   ["Defecte drukregelaar of -sensor", "Probleem met de hogedrukpomp"], E)

# ---- air metering -----------------------------------------------------------------------------------
_c("P0100", "Luchtmassameter (MAF): storing in circuit", "De computer vindt het signaal van de luchtmassameter niet normaal.",
   ["Vuile of defecte luchtmassameter", "Losse stekker of draadbreuk", "Gat of lek in de luchtinlaat"], L)
_c("P0101", "Luchtmassameter (MAF): meting buiten bereik", "De gemeten luchthoeveelheid past niet bij wat de motor doet.",
   ["Vuile MAF-sensor", "Vacuümlek of lek na de MAF", "Verstopt luchtfilter of uitlaat", "Defecte MAF"], L)
_c("P0102", "Luchtmassameter (MAF): signaal te laag", "Het signaal van de luchtmassameter is erg laag.",
   ["Defecte of vuile MAF", "Losse stekker of kabelbreuk", "Gat in luchtinlaat vóór de sensor"], L)
_c("P0103", "Luchtmassameter (MAF): signaal te hoog", "Het signaal van de luchtmassameter is erg hoog.",
   ["Defecte MAF", "Kortsluiting in de bedrading", "Vuile sensor"], L)
_c("P0105", "Inlaatdruksensor (MAP): storing in circuit", "De computer vindt het signaal van de inlaatdruksensor niet normaal.",
   ["Defecte MAP-sensor", "Vacuümslang los of gebarsten", "Slechte stekker"], L)
_c("P0106", "Inlaatdruksensor (MAP): meting buiten bereik", "De druk in het inlaatspruitstuk past niet bij het toerental en de gaskleppositie.",
   ["Vacuümlek", "Defecte MAP-sensor", "Verstopte uitlaat of luchtfilter"], L)
_c("P0107", "Inlaatdruksensor (MAP): signaal te laag", "De MAP-sensor geeft een te lage spanning.",
   ["Defecte sensor of bedrading", "Open vacuümleiding", "Slechte massa"], L)
_c("P0108", "Inlaatdruksensor (MAP): signaal te hoog", "De MAP-sensor geeft een te hoge spanning.",
   ["Defecte sensor", "Kortsluiting naar plus", "Hoge restdruk"], L)
_c("P0112", "Inlaatluchttemperatuur: signaal te laag", "De sensor meldt een extreem lage temperatuur (circuit laag).",
   ["Kortsluiting naar massa in de kabel", "Defecte sensor"], L)
_c("P0113", "Inlaatluchttemperatuur: signaal te hoog", "De sensor meldt een extreem hoge temperatuur (circuit hoog / onderbreking).",
   ["Losse stekker of draadbreuk", "Defecte sensor"], L)
_c("P0117", "Koelvloeistoftemperatuur: signaal te laag", "De koelwatersensor meldt een onmogelijk hoge temperatuur (lage spanning).",
   ["Kortsluiting in de sensorkabel", "Defecte koelwatersensor"], L)
_c("P0118", "Koelvloeistoftemperatuur: signaal te hoog", "De koelwatersensor meldt een onmogelijk lage temperatuur (hoge spanning).",
   ["Losse stekker of onderbreking", "Defecte koelwatersensor"], L)
_c("P0116", "Koelvloeistoftemperatuur: meting niet plausibel", "Het signaal van de koelwatersensor wijkt af van wat de computer verwacht.",
   ["Defecte of traag reagerende sensor", "Defecte thermostaat", "Koelsysteem met lucht"], L)
_c("P0120", "Gasklepsensor: storing in circuit", "De computer vindt het signaal van de gaskleppositie-sensor niet normaal.",
   ["Defecte gaspedaal- of gasklepsensor", "Vuil gasklephuis", "Losse stekker"], L)
_c("P0121", "Gasklepsensor: meting buiten bereik", "De gaskleppositie past niet bij andere signalen (luchtmassa, toeren).",
   ["Vuil gasklephuis", "Versleten sensor", "Vacuümlek"], L)
_c("P0122", "Gasklepsensor: signaal te laag", "De gasklepsensor geeft te lage spanning.",
   ["Defecte sensor", "Kabelbreuk of slechte massa"], L)
_c("P0123", "Gasklepsensor: signaal te hoog", "De gasklepsensor geeft te hoge spanning.",
   ["Defecte sensor", "Kortsluiting naar plus"], L)
_c("P0125", "Motor bereikt de bedrijfstemperatuur niet snel genoeg",
   "Het koelwater wordt niet warm genoeg om op zuurstofsensoren te regelen (gesloten lus).",
   ["Thermostaat blijft open staan", "Defecte koelwatersensor", "Te laag koelvloeistofpeil"], L)
_c("P0128", "Koelvloeistof onder thermostaattemperatuur", "De motor blijft te koud: het koelwater haalt de temperatuur van de thermostaat niet.",
   ["Thermostaat blijft open staan (meest voorkomend)", "Defecte koelwatersensor", "Te weinig koelvloeistof"], I)

# ---- fuel trim ---------------------------------------------------------------------------------------
_c("P0171", "Mengsel te arm (bank 1)", "De motor krijgt te veel lucht in verhouding tot de brandstof. De computer kan het niet meer compenseren.",
   ["Vacuümlek of lek in de inlaat", "Vuile of defecte luchtmassameter", "Zwakke brandstofpomp of vuil filter", "Lekkende uitlaat vóór de zuurstofsensor", "Verstopte injectoren"], L)
_c("P0172", "Mengsel te rijk (bank 1)", "De motor krijgt te veel brandstof in verhouding tot de lucht.",
   ["Lekkende of blijvend open injector", "Vuil luchtfilter", "Defecte luchtmassameter of zuurstofsensor", "Te hoge brandstofdruk"], L)
_c("P0174", "Mengsel te arm (bank 2)", "Zoals P0171, maar voor bank 2 (de andere cilinderrij).",
   ["Vacuümlek", "Vuile MAF", "Zwakke brandstofpomp", "Lek in de uitlaat"], L)
_c("P0175", "Mengsel te rijk (bank 2)", "Zoals P0172, maar voor bank 2.",
   ["Lekkende injector", "Defecte sensor", "Te hoge brandstofdruk"], L)

# ---- rail pressure sensor, injectors, boost ----------------------------------------------------------
_c("P0190", "Brandstofrail-druksensor: storing in circuit", "Het signaal van de druksensor op de brandstofrail is niet normaal.",
   ["Defecte druksensor", "Bedrading of stekker"], L)
_c("P0217", "Motor oververhit", "De motor is veel te warm geworden. Stoppen en laten afkoelen om schade (koppakking) te vermijden.",
   ["Te weinig koelvloeistof", "Defecte thermostaat of waterpomp", "Koelventilator werkt niet", "Verstopte radiator"], E)
_c("P0219", "Motor te hoog toerental", "De motor heeft zijn maximaal toegelaten toerental overschreden.",
   ["Verkeerd geschakeld (versnelling te laag)", "Defecte toerentalsensor"], L)
_c("P0234", "Turbo: te hoge druk (overboost)", "De turbo bouwt meer druk op dan gewenst.",
   ["Wastegate of regelventiel blijft dicht", "Defecte turbodruksensor", "Stuurslang los of gebarsten"], L)
_c("P0299", "Turbo: te lage druk (underboost)", "De turbo bouwt minder druk op dan nodig; de auto voelt traag.",
   ["Lek in de persleiding of intercooler", "Wastegate of VGT blijft open", "Defecte turbo", "Verstopte katalysator of roetfilter"], L)

# ---- sensors: knock / crank / cam -------------------------------------------------------------------
_c("P0325", "Klopsensor: storing in circuit", "De sensor die klopverbranding hoort geeft een afwijkend signaal.",
   ["Defecte klopsensor", "Losse bevestiging (aanhaalmoment)", "Kabelbreuk"], L)
_c("P0335", "Krukaspositiesensor: storing in circuit", "De sensor die het toerental en de krukasstand meet geeft geen goed signaal. De motor kan afslaan of niet starten.",
   ["Defecte krukassensor", "Vuil of metaaldeeltjes op de sensor", "Beschadigde kabel of stekker"], E)
_c("P0336", "Krukaspositiesensor: signaal onregelmatig", "Het krukassignaal is niet plausibel.",
   ["Beschadigde tandwiel (reluctor)", "Defecte sensor", "Speling te groot"], E)
_c("P0340", "Nokkenaspositiesensor: storing in circuit", "De sensor die de nokkenasstand meet geeft geen goed signaal.",
   ["Defecte nokkenassensor", "Kabel of stekker beschadigd", "Verspringende distributie"], L)
_c("P0341", "Nokkenaspositiesensor: signaal onregelmatig", "Het nokkenassignaal is niet plausibel.",
   ["Defecte sensor", "Versleten distributie"], L)

# ---- ignition & misfire -------------------------------------------------------------------------------
_c("P0300", "Misfire: willekeurig of meerdere cilinders", "Eén of meer cilinders verbranden de brandstof niet goed. De motor loopt onrustig, trilt en verbruikt meer. "
   "Een knipperend motorlampje betekent: nu niet verder rijden, de katalysator kan stuk gaan.",
   ["Versleten bougies of bobines", "Brandstofprobleem (vuil filter, zwakke pomp, verstopte injectoren)", "Vacuümlek", "Te lage compressie (klep of zuigerring)", "Slechte brandstof"], E)
for _n in range(1, 13):
    _code = f"P03{_n:02d}"
    _c(_code, f"Misfire cilinder {_n}", f"Cilinder {_n} ontsteekt of verbrandt niet goed. De motor loopt onrustig en verbruikt meer. "
       "Een knipperend motorlampje betekent: stoppen om de katalysator te sparen.",
       [f"Bougie of bobine van cilinder {_n}", f"Injector van cilinder {_n}", "Compressieverlies in die cilinder", "Vacuümlek bij die cilinder"], E)
_c("P0325", "Klopsensor: storing in circuit", "De sensor die klopverbranding hoort geeft een afwijkend signaal.",
   ["Defecte klopsensor", "Losse bevestiging", "Kabelbreuk"], L)
for _n in range(1, 13):
    _letter = "ABCDEFGHIJKL"[_n - 1]
    _c(f"P0{350 + _n}", f"Ontstekingsbobine {_letter}: storing in circuit",
       f"De bobine van cilinder {_n} (bobine {_letter}) krijgt geen goed stuursignaal of geeft geen goed antwoord.",
       [f"Defecte bobine {_letter}", "Stekker of kabel", "Defecte ontstekingsmodule"], L)
_c("P0380", "Gloeibougie-circuit A: storing", "De bediening van de gloeibougies (diesel) werkt niet goed. Koud starten wordt moeilijk.",
   ["Defecte gloeibougie(s)", "Defect gloeirelais", "Zekering of bedrading"], L)

# ---- emission control -----------------------------------------------------------------------------
_c("P0401", "EGR: onvoldoende doorstroming", "Te weinig uitlaatgas wordt teruggevoerd naar de inlaat.",
   ["Verstopt/versuikerd EGR-ventiel of -leiding", "Defect EGR-ventiel", "Defecte differentieeldruksensor"], L)
_c("P0402", "EGR: te veel doorstroming", "Te veel uitlaatgas wordt teruggevoerd.",
   ["EGR-ventiel blijft open hangen", "Defecte sensor"], L)
_c("P0403", "EGR-ventiel: storing in circuit", "De bediening van het EGR-ventiel heeft een elektrisch probleem.",
   ["Defect ventiel", "Kabel of stekker"], L)
_c("P0404", "EGR-ventiel: stand niet juist", "Het EGR-ventiel haalt de gevraagde stand niet.",
   ["Vervuild ventiel", "Defecte motor of positiesensor"], L)
_c("P0405", "EGR-sensor A: signaal te laag", "De EGR-positie-/druksensor geeft een te lage waarde.", ["Defecte sensor", "Bedrading"], L)
_c("P0420", "Katalysator werkt onvoldoende (bank 1)", "De katalysator reinigt de uitlaatgassen minder goed dan vereist. De auto rijdt meestal gewoon, maar zal de keuring niet halen.",
   ["Versleten katalysator", "Defecte zuurstofsensor na de katalysator", "Lek in de uitlaat", "Eerdere misfire of te rijk mengsel die de kat beschadigd heeft"], L)
_c("P0430", "Katalysator werkt onvoldoende (bank 2)", "Zoals P0420, maar voor bank 2.",
   ["Versleten katalysator", "Defecte zuurstofsensor", "Uitlaatlek"], L)
_c("P0440", "EVAP-systeem: storing", "Het brandstofdampsysteem (koolstoffilter, tankdop, leidingen) werkt niet goed.",
   ["Tankdop niet goed dicht", "Lekkende leiding of koolstoffilter", "Defect spoelventiel"], I)
_c("P0441", "EVAP-spoelstroom niet juist", "De hoeveelheid benzinedamp die naar de motor gaat klopt niet.",
   ["Defect spoelventiel (purge)", "Verstopte of lekkende leiding"], I)
_c("P0442", "EVAP-systeem: klein lek", "De computer vindt een klein lek in het brandstofdampsysteem.",
   ["Tankdop sluit niet goed (eerst proberen)", "Gescheurde slang of koolstoffilter", "Defect ventiel"], I)
_c("P0443", "EVAP-spoelventiel: storing in circuit", "De bediening van het EVAP-spoelventiel heeft een elektrisch probleem.",
   ["Defect ventiel", "Bedrading of stekker"], I)
_c("P0446", "EVAP-ventilatieklep: storing in circuit", "De ventilatieklep van het dampsysteem werkt niet goed.", ["Defecte klep", "Verstopte filter"], I)
_c("P0455", "EVAP-systeem: groot lek", "Er is een groot lek in het brandstofdampsysteem.",
   ["Tankdop ontbreekt of is los", "Afgebroken slang", "Defecte tankdop of -pakking"], I)
_c("P0456", "EVAP-systeem: heel klein lek", "Een zeer klein lek in het brandstofdampsysteem.",
   ["Tankdop of rubber verouderd", "Kleine scheur in leiding"], I)
_c("P0457", "EVAP-systeem: lek (tankdop los of eraf)", "De computer denkt dat de tankdop los zit.",
   ["Tankdop niet goed vastgedraaid", "Beschadigde tankdop of -pakking"], I)

# ---- speed, idle, power supply ------------------------------------------------------------------------
_c("P0500", "Voertuigsnelheidssensor: storing", "De computer ontvangt geen of een slecht snelheidssignaal.",
   ["Defecte snelheidssensor of wielsensor", "Bedrading of stekker"], L)
_c("P0505", "Stationair-regeling: storing", "De motor kan zijn stationair toerental niet correct regelen.",
   ["Vuil gasklephuis of stationairventiel", "Vacuümlek", "Defecte gasklepmotor"], L)
_c("P0506", "Stationair te laag", "Het stationair toerental is lager dan gevraagd.",
   ["Vuil gasklephuis", "Vacuümlek", "Defecte stationairregeling"], L)
_c("P0507", "Stationair te hoog", "Het stationair toerental is hoger dan gevraagd.",
   ["Vacuümlek (meest voorkomend)", "Vuil of hangend gasklephuis", "Defecte sensor"], L)
_c("P0562", "Systeemspanning laag", "De boordspanning is te laag (onder ongeveer 11 V bij draaiende motor).",
   ["Zwakke accu", "Dynamo laadt onvoldoende", "Slechte massa of accuklem"], L)
_c("P0563", "Systeemspanning hoog", "De boordspanning is te hoog.", ["Defecte spanningsregelaar van de dynamo", "Foute accu-lader"], L)
_c("P0520", "Oliedruksensor: storing in circuit", "De oliedruksensor of -schakelaar geeft een afwijkend signaal.",
   ["Defecte sensor", "Slechte stekker"], L)
_c("P0524", "Oliedruk te laag", "De motoroliedruk is te laag. Direct stoppen en oliepeil controleren: motorschade dreigt.",
   ["Te weinig olie", "Versleten oliepomp of lagers", "Verstopte oliefilter"], E)

# ---- computer & outputs ------------------------------------------------------------------------------
_c("P0600", "Communicatie tussen computers verstoord", "De motorcomputer heeft een storing in de interne communicatie met een andere computer.",
   ["Probleem op de CAN-bus", "Defecte computer", "Spanningsprobleem"], L)
_c("P0601", "Motorcomputer: geheugenfout", "De computer meldt een fout in zijn geheugen (checksum).", ["Defecte motorcomputer", "Software-update nodig"], E)
_c("P0602", "Motorcomputer: programmeerfout", "De computer is niet (juist) geprogrammeerd.", ["Software ontbreekt na vervanging", "Defecte computer"], L)
_c("P0605", "Motorcomputer: interne fout", "De computer heeft een interne controle niet doorstaan.", ["Defecte motorcomputer", "Voedingsprobleem"], E)
_c("P0606", "Motorcomputer: processorfout", "Een interne processorcontrole mislukte.", ["Defecte motorcomputer"], E)
_c("P0620", "Dynamo: regelcircuit storing", "De sturing van de dynamo (generator) werkt niet goed.", ["Defecte dynamo of regelaar", "Bedrading"], L)
_c("P0630", "VIN niet geprogrammeerd", "De computer bevat geen (geldig) chassisnummer.", ["Computer vervangen zonder VIN"], I)
_c("P0640", "Inlaatverwarming: storing in circuit", "De bediening van de inlaatluchtverwarming werkt niet goed.", ["Defect verwarmingselement of relais", "Bedrading"], L)
_c("P0685", "Hoofdrelais motorcomputer: storing", "Het hoofdrelais dat de motorcomputer voedt werkt niet goed.", ["Defect relais", "Zekering", "Bedrading"], E)

# ---- transmission ------------------------------------------------------------------------------------
_c("P0700", "Transmissiecomputer meldt een fout", "De transmissiecomputer heeft zelf een fout opgeslagen; zoek die code erbij.", ["Zie de aanvullende transmissiecodes"], L)
_c("P0705", "Keuzehendel-sensor (P/R/N/D): storing", "De computer weet niet goed in welke stand de keuzehendel staat.",
   ["Versleten keuzehendel-schakelaar", "Bedrading", "Verkeerd afgestelde schakelaar"], L)
_c("P0715", "Ingaand toerentalsensor: storing", "Het signaal van de toerentalsensor van de transmissie is afwijkend.",
   ["Defecte sensor", "Bedrading of stekker"], L)
_c("P0720", "Uitgaand toerentalsensor: storing", "Het signaal van de uitgaande toerentalsensor van de transmissie is afwijkend.",
   ["Defecte sensor", "Bedrading"], L)
_c("P0730", "Transmissie: verkeerde overbrengingsverhouding", "De transmissie draait niet de verwachte verhouding voor de gekozen versnelling.",
   ["Laag of versleten transmissieolie", "Versleten koppelingen", "Defecte solenoïdes"], E)
for _code, _n in (("P0731", "1"), ("P0732", "2"), ("P0733", "3"), ("P0734", "4"), ("P0735", "5"), ("P0729", "6"),
                  ("P0736", "achteruit")):
    _c(_code, f"Transmissie: verkeerde verhouding versnelling {_n}",
       f"In versnelling {_n} komen toerentallen niet overeen met de verwachte overbrengingsverhouding (slip).",
       ["Laag of versleten transmissieolie", "Versleten koppelingen", "Defecte solenoïde"], E)
_c("P0740", "Koppelomvormer-overbrugging: storing in circuit", "De bediening van de lock-up van de koppelomvormer werkt niet goed.", ["Defecte solenoïde", "Bedrading"], L)
_c("P0741", "Koppelomvormer-overbrugging werkt niet goed", "De lock-up van de koppelomvormer blijft los of slipt.", ["Versleten koppeling", "Defecte solenoïde", "Vuile olie"], L)
_c("P0750", "Schakelsolenoïde A: storing", "Een schakelsolenoïde in de automaat werkt niet goed.", ["Defecte solenoïde", "Bedrading", "Vuile transmissieolie"], L)
_c("P0755", "Schakelsolenoïde B: storing", "Een schakelsolenoïde in de automaat werkt niet goed.", ["Defecte solenoïde", "Bedrading", "Vuile olie"], L)

# ---- diesel / DPF / NOx / throttle (P2xxx) --------------------------------------------------------
_c("P2002", "Roetfilter (DPF): rendement te laag (bank 1)", "Het roetfilter (DPF) houdt te weinig roet tegen of is te vol.",
   ["Vol roetfilter dat niet regenereert", "Defect filter", "Probleem met drukverschilsensor"], L)
_c("P2096", "Brandstofcorrectie na katalysator: te arm (bank 1)", "Na de katalysator meet de computer te veel zuurstof, de correctie kan niet bijsturen.",
   ["Uitlaatlek", "Defecte zuurstofsensor", "Lek in inlaat"], L)
_c("P2097", "Brandstofcorrectie na katalysator: te rijk (bank 1)", "Na de katalysator meet de computer te weinig zuurstof.",
   ["Lekkende injector", "Defecte zuurstofsensor"], L)
_c("P2101", "Gasklepmotor: signaal buiten bereik", "De gasklepmotor (elektronisch gas) reageert niet zoals gevraagd.",
   ["Vuil of defect gasklephuis", "Bedrading of stekker"], E)
_c("P2106", "Gasklepmotor: begrensd", "De gasklep wordt uit veiligheid begrensd (noodloop).", ["Defect gasklephuis", "Vuil"], E)
_c("P2135", "Gasklepsensor A/B komen niet overeen", "De twee gaskleppositiesensoren geven onderling afwijkende waarden.",
   ["Defecte gasklep", "Vuil", "Bedrading"], E)
_c("P2138", "Gaspedaalsensor D/E komen niet overeen", "De twee sensoren in het gaspedaal wijken van elkaar af.", ["Defect gaspedaal", "Bedrading"], E)
_c("P2187", "Mengsel te arm bij stationair (bank 1)", "Bij stationair toerental is het mengsel te arm.",
   ["Vacuümlek", "Vuile MAF", "Lekkende inlaatpakking"], L)
_c("P2188", "Mengsel te rijk bij stationair (bank 1)", "Bij stationair is het mengsel te rijk.", ["Lekkende injector", "Defecte sensor"], L)
_c("P2413", "EGR-systeem: prestatieprobleem", "Het EGR-systeem presteert niet goed.", ["Vervuild EGR-ventiel", "Defecte sensor"], L)
_c("P2452", "Roetfilter: drukverschilsensor storing", "De sensor die het drukverschil over het roetfilter meet werkt niet goed.", ["Defecte sensor", "Verstopte slangetjes"], L)
_c("P2458", "Roetfilter: regeneratie te lang", "De regeneratie van het roetfilter duurt te lang.", ["Korte ritten", "Defecte sensor", "Verstopt filter"], L)
_c("P2463", "Roetfilter: roetophoping te hoog", "Het roetfilter zit te vol.", ["Veel korte ritten", "Regeneratie mislukt", "Defecte sensor"], L)

# ---- network / U codes ----------------------------------------------------------------------------
_c("U0001", "CAN-bus (hoge snelheid): communicatiefout", "De communicatie tussen de computers op de hoofd-CAN-bus is verstoord.",
   ["Draadbreuk of kortsluiting in de CAN-draden", "Defecte computer die de bus blokkeert", "Slechte voeding of massa"], E)
_c("U0073", "CAN-bus uit (bus-off)", "Een computer heeft zich van de CAN-bus afgesloten door te veel fouten.", ["Kortsluiting op de bus", "Defecte module", "Lage boordspanning"], E)
_c("U0100", "Communicatie met motorcomputer (ECM) verloren", "Andere computers horen de motorcomputer niet meer. Dat kan een afslaande motor of niet starten betekenen.",
   ["Voeding, zekering of massa van de motorcomputer", "Bedrading van de CAN-bus", "Defecte motorcomputer"], E)
_c("U0101", "Communicatie met transmissiecomputer (TCM) verloren", "De transmissiecomputer reageert niet meer op de bus.", ["Voeding of zekering van de TCM", "CAN-bedrading", "Defecte TCM"], E)
_c("U0121", "Communicatie met ABS-computer verloren", "De ABS/ESP-computer reageert niet meer op de bus. ABS kan uitgevallen zijn.", ["Voeding of zekering van de ABS", "CAN-bedrading", "Defecte ABS-eenheid"], E)
_c("U0140", "Communicatie met carrosseriecomputer (BCM) verloren", "De carrosseriecomputer reageert niet op de bus.", ["Voeding of zekering van de BCM", "CAN-bedrading", "Defecte BCM"], L)
_c("U0155", "Communicatie met instrumentenpaneel verloren", "Het instrumentenpaneel (kluster) ontvangt of zendt niets op de bus.", ["Voeding of zekering", "CAN-bedrading", "Defect paneel"], L)
_c("U0401", "Ongeldige gegevens van motorcomputer", "Andere computers ontvangen ongeldige gegevens van de motorcomputer.", ["Softwareprobleem", "Defecte motorcomputer", "Spanningsprobleem"], L)

# ---- body / chassis (generic examples) --------------------------------------------------------------
_c("B0001", "Airbag bestuurder: ontplooiingscircuit", "Het ontstekingscircuit van de bestuurdersairbag heeft een probleem. De airbag werkt mogelijk niet.",
   ["Defecte klokveer in het stuur", "Losse stekker onder de stoel/stuur", "Defect airbagmodule"], E)
_c("B0010", "Airbag passagier: ontplooiingscircuit", "Het ontstekingscircuit van de passagiersairbag (voor) heeft een probleem. De airbag werkt mogelijk niet.", ["Losse stekker onder de stoel/dashboard", "Defect airbagmodule"], E)
_c("B0020", "Zij-airbag links: ontplooiingscircuit", "Het ontstekingscircuit van de airbag aan de linkerzijde heeft een probleem.", ["Losse stekker onder de stoel", "Defect airbagmodule"], E)
_c("C0031", "Wielsnelheidssensor linksvoor: storing", "Het signaal van de wielsensor linksvoor is niet in orde. ABS/ESP kan uitvallen.", ["Vuile of defecte sensor", "Beschadigde kabel", "Beschadigde ring op de aandrijfas"], L)
_c("C0034", "Wielsnelheidssensor rechtsvoor: storing", "Het signaal van de wielsensor rechtsvoor is niet in orde.", ["Vuile of defecte sensor", "Kabel", "Ring"], L)
_c("C0037", "Wielsnelheidssensor linksachter: storing", "Het signaal van de wielsensor linksachter is niet in orde.", ["Vuile of defecte sensor", "Kabel", "Ring"], L)
_c("C003A", "Wielsnelheidssensor rechtsachter: storing", "Het signaal van de wielsensor rechtsachter is niet in orde.", ["Vuile of defecte sensor", "Kabel", "Ring"], L)

# ---- oxygen sensor families -----------------------------------------------------------------------------
_O2 = [(130, 1, 1), (136, 1, 2), (142, 1, 3), (150, 2, 1), (156, 2, 2), (162, 2, 3)]
for _base, _bank, _sens in _O2:
    _pre = "voor" if _sens == 1 else "na"
    _loc = f"bank {_bank}, sensor {_sens}"
    _who = f"zuurstofsensor {_pre} de katalysator ({_loc})"
    _c(f"P{_base:04d}", f"Zuurstofsensor: storing in circuit ({_loc})", f"De {_who} geeft een onbruikbaar signaal.",
       ["Defecte sensor", "Beschadigde kabel of stekker", "Uitlaatlek vóór de sensor"], L)
    _c(f"P{_base + 1:04d}", f"Zuurstofsensor: spanning te laag ({_loc})", f"De {_who} geeft een te lage spanning (arm mengsel of defect).",
       ["Mengsel te arm door vacuümlek", "Uitlaatlek", "Defecte sensor"], L)
    _c(f"P{_base + 2:04d}", f"Zuurstofsensor: spanning te hoog ({_loc})", f"De {_who} geeft een te hoge spanning (rijk mengsel of defect).",
       ["Mengsel te rijk", "Kortsluiting in kabel", "Defecte sensor"], L)
    _c(f"P{_base + 3:04d}", f"Zuurstofsensor reageert traag ({_loc})", f"De {_who} schakelt te traag tussen rijk en arm; hij is verouderd.",
       ["Verouderde sensor", "Uitlaatlek", "Vervuiling door olie of lood"], L)
    _c(f"P{_base + 4:04d}", f"Zuurstofsensor: geen activiteit ({_loc})", f"De {_who} geeft geen schakelende spanning.",
       ["Defecte sensor", "Kabelbreuk"], L)
    _c(f"P{_base + 5:04d}", f"Zuurstofsensor-verwarming: storing ({_loc})", f"De verwarming van de {_who} werkt niet goed; de sensor wordt niet snel warm.",
       ["Defect verwarmingselement (sensor vervangen)", "Zekering of bedrading"], L)

# ---- injectors ---------------------------------------------------------------------------------------
for _n in range(1, 13):
    _c(f"P02{_n:02d}", f"Injector cilinder {_n}: storing in circuit", f"De elektrische aansturing van de injector van cilinder {_n} is niet in orde; die cilinder krijgt te weinig of geen brandstof.",
       [f"Defecte injector {_n}", "Stekker of kabel", "Motorcomputer (zelden)"], L)
