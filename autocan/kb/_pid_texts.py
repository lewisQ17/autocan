"""Dutch / English names and explanations for every mode 01 PID (SAE J1979, 0x00-0xC8).

TEXTS[pid] = (name_nl, name_en, explain_nl, normal_nl)
Sources for what each PID is: Wikipedia "OBD-II PIDs" (https://en.wikipedia.org/wiki/OBD-II_PIDs, tables for
service 01) and SAE J1979 / J1979-DA naming. The Dutch explanations are written for a non-mechanic;
"normal_nl" describes a healthy petrol car unless stated otherwise.
"""
from __future__ import annotations

TEXTS: dict[int, tuple[str, str, str, str]] = {}


def _t(pid: int, name_nl: str, name_en: str, explain: str, normal: str) -> None:
    TEXTS[pid] = (name_nl, name_en, explain, normal)


_SUPPORT = ("Lijst van de gegevens (PID's) die de motorcomputer kan leveren. Elke bit staat voor één PID; "
            "zo weet AutoCAN wat jouw auto kan uitlezen.")
_SUPPORT_N = "Geen meetwaarde: dit is een inhoudstafel. Een moderne auto ondersteunt tientallen PID's."
for _p, _a, _b in ((0x00, 0x01, 0x20), (0x20, 0x21, 0x40), (0x40, 0x41, 0x60), (0x60, 0x61, 0x80),
                   (0x80, 0x81, 0xA0), (0xA0, 0xA1, 0xC0), (0xC0, 0xC1, 0xE0)):
    _t(_p, f"Ondersteunde PID's {_a:02X}-{_b:02X}", f"PIDs supported [{_a:02X}-{_b:02X}]", _SUPPORT, _SUPPORT_N)

_t(0x01, "Monitorstatus sinds wissen", "Monitor status since DTCs cleared",
   "Toont of het motorlampje brandt, hoeveel storingen opgeslagen zijn en welke keuringstests "
   "de auto al afgerond heeft. Die tests bepalen of de auto klaar is voor de keuring.",
   "Lampje uit en 0 storingen is gezond. Na het wissen van fouten of een batterijonderbreking staan veel "
   "monitoren op 'nog niet klaar'; die voltooien na enkele ritten.")
_t(0x02, "Storingscode van de freeze frame", "DTC that caused freeze frame",
   "De foutcode die de auto deed vastleggen wat er op dat moment gebeurde (de 'freeze frame': een momentopname "
   "van motortoestand toen de fout optrad).",
   "Normaal 'geen': er is geen fout opgeslagen. Staat er een code, dan hoort de freeze frame bij die fout.")
_t(0x03, "Status brandstofsysteem", "Fuel system status",
   "Zegt of de motor op de zuurstofsensor regelt ('gesloten lus') of op vaste tabellen ('open lus'). "
   "Gesloten lus is nodig voor een zuivere verbranding.",
   "Koude start: open lus. Warme motor in rust of op kruissnelheid: gesloten lus. Bij vol gas of loslaten "
   "van het gas kan kort open lus verschijnen. Blijvend open lus bij warme motor wijst op een sensorprobleem.")
_t(0x04, "Motorbelasting", "Calculated engine load",
   "Hoe zwaar de motor werkt, als percentage van wat hij maximaal kan. Berekend uit de luchtstroom.",
   "Stationair meestal 15-35 %. Rustig rijden 20-50 %. Vol gas tot 80-100 %. Stationair boven 50 % wijst op "
   "een probleem (vacuümlek, sterk sleurende belasting).")
_t(0x05, "Koelvloeistoftemperatuur", "Engine coolant temperature",
   "Temperatuur van het koelwater van de motor.",
   "Warme motor 85-105 °C (afhankelijk van thermostaat, vaak ~90 °C). Blijft hij onder 70 °C: thermostaat blijft "
   "open of sensor defect. Boven 110 °C: oververhitting, stoppen en laten afkoelen.")
_t(0x06, "Korte brandstoftrim bank 1", "Short term fuel trim - bank 1",
   "Hoeveel de computer de brandstof op dit moment bijstuurt voor bank 1, op basis van de zuurstofsensor. "
   "Positief = meer brandstof (mengsel was te arm), negatief = minder (te rijk).",
   "Schommelt rond 0 %, meestal tussen -10 en +10 %. Blijvend boven +10 %: lucht- of vacuümlek, zwakke brandstofpomp. "
   "Blijvend onder -10 %: te veel brandstof (lekkende injector, vuile luchtfilter).")
_t(0x07, "Lange brandstoftrim bank 1", "Long term fuel trim - bank 1",
   "Het langetermijn-leerdeel van de brandstofcorrectie van bank 1: hoeveel de computer structureel bijstuurt.",
   "Gezond is -5 tot +5 %; tot ±10 % nog aanvaardbaar. Boven +15 % of onder -15 % wijst op een echt probleem "
   "(onbekend lek, vuile MAF-sensor, verkeerde brandstofdruk).")
_t(0x08, "Korte brandstoftrim bank 2", "Short term fuel trim - bank 2",
   "Zoals PID 06, maar voor bank 2 (de andere cilinderrij bij V- of boxermotoren).",
   "Schommelt rond 0 %, binnen ±10 %. Verschil met bank 1 wijst op een probleem aan één kant.")
_t(0x09, "Lange brandstoftrim bank 2", "Long term fuel trim - bank 2",
   "Zoals PID 07, maar voor bank 2.",
   "Gezond is -5 tot +5 %; tot ±10 % nog aanvaardbaar.")
_t(0x0A, "Brandstofdruk", "Fuel pressure (gauge)",
   "Druk van de brandstof in de leiding naar de injectoren (overdruk).",
   "Benzine met inlaatspruitstuk-injectie: ongeveer 270-400 kPa. Te laag: zwakke pomp, vuil brandstoffilter, "
   "lekkende regelaar. Wordt niet door elke auto geleverd; directe injectie gebruikt PID 23.")
_t(0x0B, "Inlaatdruk (MAP)", "Intake manifold absolute pressure",
   "Absolute druk in het inlaatspruitstuk. Zegt hoeveel lucht de motor aanzuigt.",
   "Stationair 25-45 kPa (veel onderdruk). Contact aan, motor uit: ongeveer luchtdruk (~100 kPa). Bij vol gas "
   "naar luchtdruk; met turbo erboven. Stationair boven 60 kPa wijst op een vacuümlek of vastzittende klep.")
_t(0x0C, "Motortoerental", "Engine speed",
   "Toeren per minuut van de krukas.",
   "Stationair meestal 650-900 tpm (koud iets hoger). Onrustig of schommelend stationair wijst op vuil gasklephuis, "
   "vacuümlek of ontstekingsprobleem.")
_t(0x0D, "Voertuigsnelheid", "Vehicle speed",
   "Snelheid van de auto volgens de motorcomputer.",
   "Vergelijk met de snelheidsmeter: de meter wijst bewust 2-5 % te veel aan, deze waarde is dichter bij de echte "
   "snelheid. Blijft het 0 terwijl je rijdt: defecte wielsensor.")
_t(0x0E, "Ontstekingsvervroeging", "Timing advance",
   "Hoeveel graden vóór het hoogste punt van de zuiger de bougie vonkt.",
   "Stationair ongeveer 5-20 °; bij hoger toerental 25-40 °. De computer neemt terug bij klopverbranding of hitte.")
_t(0x0F, "Inlaatluchttemperatuur", "Intake air temperature",
   "Temperatuur van de lucht die de motor aanzuigt.",
   "Tussen buitentemperatuur en ~15-30 °C erboven. Heel hoog (>60 °C) in rust: hete motorruimte of afgesloten "
   "luchtinlaat. Constant -40 °C: sensor of kabel defect.")
_t(0x10, "Luchtmassa (MAF)", "Mass air flow rate",
   "Hoeveel lucht per seconde de motor binnenkrijgt, gemeten door de luchtmassameter.",
   "Stationair ongeveer 2-6 g/s bij een 1,0-2,0 liter motor; bij vol gas tientallen tot ruim 100 g/s. Te laag voor het toerental: "
   "vuile of defecte MAF. Vuistregel voor benzine bij vol gas: ongeveer 0,6 g/s per pk.")
_t(0x11, "Gaskleppositie", "Throttle position",
   "Hoe ver de gasklep open staat, 0 % dicht, 100 % volledig open.",
   "Stationair 2-6 % (bij elektronische kleppen soms 10-15 %). Vol gas 90-100 %. Zonder gas zou het niet meer dan "
   "enkele procent mogen bewegen.")
_t(0x12, "Secundaire luchtstatus", "Commanded secondary air status",
   "Zegt waar het extra luchtsysteem (blaast verse lucht in de uitlaat voor snellere opwarming van de katalysator) "
   "de lucht naartoe stuurt.",
   "Na een koude start kort 'stroomopwaarts' (tot ~1 minuut), daarna buiten gebruik. Veel auto's hebben dit systeem niet.")
_t(0x13, "Aanwezige zuurstofsensoren (2 banken)", "Oxygen sensors present (2 banks)",
   "Welke zuurstofsensoren de auto heeft, per bank en positie (voor of na de katalysator).",
   "De meeste benzineauto's: bank 1 sensor 1 en 2 (voor en na de katalysator); V-motoren ook bank 2.")
_t(0x1C, "OBD-norm van het voertuig", "OBD standards the vehicle conforms to",
   "Welke diagnosenorm (bijv. EOBD in Europa) de auto volgt.",
   "Een Europese auto vanaf 2001 (benzine) of 2004 (diesel) meldt EOBD.")
_t(0x1D, "Aanwezige zuurstofsensoren (4 banken)", "Oxygen sensors present (4 banks)",
   "Zoals PID 13, maar voor de indeling met vier banken.",
   "Hangt af van de motor; sensoren voor en na de katalysator zijn standaard.")
_t(0x1E, "Hulpingang (PTO)", "Auxiliary input status",
   "Status van een hulpingang, meestal de aftakas (PTO) bij bedrijfswagens.",
   "Bij personenwagens meestal 'uit'.")
_t(0x1F, "Looptijd sinds motorstart", "Run time since engine start",
   "Hoelang de motor draait sinds de laatste start.",
   "Telt op vanaf de start; valt terug op nul bij een nieuwe start. Maximaal 65535 s (~18 uur).")
_t(0x21, "Afstand met motorlampje aan", "Distance traveled with MIL on",
   "Aantal kilometer gereden sinds het motorlampje aanging.",
   "Behoort 0 te zijn. Een hoge waarde betekent dat je al lang met een storing rijdt (let op: de keuring kijkt hiernaar).")
_t(0x22, "Brandstofrailspanning (t.o.v. onderdruk)", "Fuel rail pressure (relative to manifold vacuum)",
   "Druk in de brandstofrail, gemeten ten opzichte van het inlaatspruitstuk.",
   "Ongeveer 300-450 kPa bij benzine met inlaatinjectie. Te laag: zwakke pomp of verstopt filter.")
_t(0x23, "Brandstofrail-overdruk (diesel/GDI)", "Fuel rail gauge pressure (diesel or GDI)",
   "Hoge druk in de brandstofrail van diesel of directe benzine-injectie.",
   "Benzine direct: stationair ~5.000-10.000 kPa, bij volle belasting tot 15.000-20.000 kPa. Diesel common-rail: "
   "stationair 25.000-35.000 kPa, tot 160.000-250.000 kPa onder belasting.")
_t(0x2C, "EGR opdracht", "Commanded EGR",
   "Hoeveel de computer het EGR-ventiel (uitlaatgasrecirculatie) wil openen.",
   "Stationair en bij vol gas meestal 0 %. Tijdens rustig rijden en bij lichte belasting 5-40 %.")
_t(0x2D, "EGR-fout", "EGR error",
   "Verschil tussen gewenste en werkelijke EGR-opening. Positief = te weinig, negatief = te veel doorstroming.",
   "Dicht bij 0 %. Blijvend groot (±10 % of meer) wijst op een vastzittend of vervuild EGR-ventiel.")
_t(0x2E, "EVAP-purgeventiel opdracht", "Commanded evaporative purge",
   "Hoe ver het koolstoffilterventiel openstaat om benzinedampen uit het tankfilter in de motor te laten verbranden.",
   "Stationair en koud 0 %; warm en rijdend wisselend 5-60 %.")
_t(0x2F, "Brandstofpeil", "Fuel tank level input",
   "Hoeveel brandstof er in de tank zit, in procent.",
   "0-100 %. Springt de waarde rond of komt hij niet overeen met de meter: vlotter defect.")
_t(0x30, "Opwarmcycli sinds wissen", "Warm-ups since codes cleared",
   "Hoe vaak de motor volledig is opgewarmd sinds de fouten gewist werden.",
   "Loopt op met elke warme rit. Veel auto's eisen minstens 1-3 cycli voor de keuringstests klaar zijn.")
_t(0x31, "Afstand sinds wissen", "Distance traveled since codes cleared",
   "Gereden kilometers sinds de fouten voor het laatst gewist zijn.",
   "Telt op sinds het laatste wissen. Kort geleden gewist (<50 km) betekent dat monitoren nog niet klaar zijn.")
_t(0x32, "EVAP-systeemdruk", "EVAP system vapor pressure",
   "Druk in het brandstofdampsysteem (tank, leidingen). Dient om lekken op te sporen.",
   "Rond 0 Pa (±1000 Pa) in rust. Afwijkingen tijdens de lektest zijn normaal.")
_t(0x33, "Luchtdruk", "Absolute barometric pressure",
   "De luchtdruk buiten de auto.",
   "Op zeeniveau ongeveer 98-103 kPa; daalt ~1 kPa per 100 m hoogte. Dient om MAP-waarden te vergelijken.")
for _i, _n in enumerate((0x3C, 0x3D, 0x3E, 0x3F)):
    _bank, _sens = ((1, 1), (2, 1), (1, 2), (2, 2))[_i]
    _t(_n, f"Katalysatortemperatuur bank {_bank} sensor {_sens}", f"Catalyst temperature bank {_bank} sensor {_sens}",
       "Temperatuur van de katalysator (" + ("ingang, sensor 1" if _sens == 1 else "uitgang, sensor 2") + "), "
       "berekend of gemeten. Zegt of de katalysator werkt.",
       "Warm gereden 350-700 °C; sterk boven 900 °C is gevaarlijk oververhit (misfire). Koud blijft hij ver onder 200 °C.")
_t(0x41, "Monitorstatus huidige rit", "Monitor status this drive cycle",
   "Zoals PID 01, maar enkel voor de huidige rit: welke keuringstests zijn deze rit uitgevoerd.",
   "Begint bij de start grotendeels op 'niet klaar' en vult zich tijdens het rijden.")
_t(0x42, "Accu (voeding van de motorcomputer)", "Control module voltage",
   "Voedingsspanning van de motorcomputer, praktisch de spanning van de accu.",
   "Motor uit: 12,4-12,8 V. Motor aan: 13,5-14,7 V. Onder 12 V draaiend: dynamo laadt niet; boven 15 V: regelaar defect.")
_t(0x43, "Absolute belasting", "Absolute load value",
   "Luchthoeveelheid per zuigerslag, genormaliseerd naar 100 % = vol cilindervulling bij normale druk.",
   "Stationair 15-30 %; vol gas 80-100 % (turbo: tot 200 % of meer).")
_t(0x44, "Gevraagde lambda", "Commanded air-fuel equivalence ratio (lambda)",
   "De lambdawaarde die de computer wil bereiken: 1,00 = ideaal mengsel, <1 rijk, >1 arm.",
   "Normaal 1,00 (gesloten lus). Bij vol gas vraagt de computer 0,85-0,95 (rijker); bij gas loslaten kan hij tijdelijk hoger zijn.")
_t(0x45, "Relatieve gaskleppositie", "Relative throttle position",
   "Gasklepopening, genormaliseerd t.o.v. de stationaire stand (0 % = dichte stand).",
   "Stationair 0 %, vol gas ~100 %.")
_t(0x46, "Buitentemperatuur", "Ambient air temperature",
   "Temperatuur buiten de auto zoals de computer ze kent.",
   "Moet ongeveer overeenkomen met de buitentemperatuur; staat hij na een warme rit hoger, dan is de sensor bij de motor opgewarmd.")
_t(0x47, "Absolute gaskleppositie B", "Absolute throttle position B",
   "Tweede stand-sensor van de gasklep (redundantie bij elektronisch gas).",
   "Hoort ongeveer gelijk of gespiegeld te zijn met gaskleppositie A (PID 11). Groot verschil: sensorfout.")
_t(0x48, "Absolute gaskleppositie C", "Absolute throttle position C",
   "Derde stand-sensor van de gasklep.", "Volgt de andere gaskleppositie-sensoren.")
_t(0x49, "Gaspedaalpositie D", "Accelerator pedal position D",
   "Eerste sensor in het gaspedaal (er zijn er meestal twee of drie voor veiligheid).",
   "Stationair 12-20 % bij sommige auto's, 0 % bij andere; vol gas 70-100 %.")
_t(0x4A, "Gaspedaalpositie E", "Accelerator pedal position E",
   "Tweede sensor in het gaspedaal.", "Volgt pedaalsensor D (vaak de helft of gespiegeld).")
_t(0x4B, "Gaspedaalpositie F", "Accelerator pedal position F",
   "Derde sensor in het gaspedaal.", "Volgt de andere pedaalsensoren.")
_t(0x4C, "Gevraagde gasklepstand", "Commanded throttle actuator",
   "De stand die de computer van de gasklepmotor vraagt.",
   "Volgt de werkelijke gasklepstand; blijvend groot verschil wijst op een vastzittende of vuile gasklep.")
_t(0x4D, "Tijd met motorlampje aan", "Time run with MIL on",
   "Aantal minuten motor gedraaid sinds het motorlampje aanging.",
   "Behoort 0 te zijn. Hoog betekent: lang met een storing gereden.")
_t(0x4E, "Tijd sinds wissen", "Time since trouble codes cleared",
   "Minuten motor gedraaid sinds de fouten voor het laatst gewist zijn.",
   "Loopt op; kort geleden gewist betekent dat de keuringstests nog niet klaar kunnen zijn.")
_t(0x4F, "Maximumwaarden sensoren", "Maximum values (lambda, O2 voltage, O2 current, MAP)",
   "De maximumwaarden die de meetapparatuur in deze auto kan weergeven: lambda, zuurstofsensor-spanning, -stroom en inlaatdruk.",
   "Geen meetwaarde; alleen bereiken van de meetsystemen.")
_t(0x50, "Maximale luchtmassa", "Maximum value for MAF air flow rate",
   "Het hoogste luchtmassadebiet dat de MAF-sensor kan meten.",
   "Geen meetwaarde; ruim vijf maal het stationaire debiet is gewoon.")
_t(0x51, "Brandstoftype", "Fuel type",
   "Met welke brandstof de auto rijdt (benzine, diesel, LPG, hybride, ...).",
   "Moet overeenkomen met jouw auto.")
_t(0x52, "Ethanolpercentage", "Ethanol fuel %",
   "Aandeel ethanol in de brandstof (flexfuel, E85).",
   "Gewone benzine: 0-10 %. E85-auto: tot 85 %.")
_t(0x53, "Absolute EVAP-dampspanning", "Absolute evap system vapor pressure",
   "Absolute druk van het brandstofdampsysteem.", "Rond de luchtdruk (~100 kPa) in rust.")
_t(0x54, "EVAP-dampdruk (alternatief)", "Evap system vapor pressure (alt.)",
   "Druk in het brandstofdampsysteem als getal met teken (Pa).", "Rond 0 Pa in rust.")
_t(0x55, "Korte secundaire O2-trim (bank 1/3)", "Short term secondary O2 trim (bank 1 / bank 3)",
   "Fijnere brandstofcorrectie op basis van de zuurstofsensor ná de katalysator. A = bank 1, B = bank 3.",
   "Rond 0 %, binnen ±10 %.")
_t(0x56, "Lange secundaire O2-trim (bank 1/3)", "Long term secondary O2 trim (bank 1 / bank 3)",
   "Langetermijn-deel van de correctie via de sensor ná de katalysator (bank 1 en 3).",
   "Rond 0 %, binnen ±10 %.")
_t(0x57, "Korte secundaire O2-trim (bank 2/4)", "Short term secondary O2 trim (bank 2 / bank 4)",
   "Zoals PID 55 voor bank 2 en 4.", "Rond 0 %, binnen ±10 %.")
_t(0x58, "Lange secundaire O2-trim (bank 2/4)", "Long term secondary O2 trim (bank 2 / bank 4)",
   "Zoals PID 56 voor bank 2 en 4.", "Rond 0 %, binnen ±10 %.")
_t(0x59, "Brandstofrail absolute druk", "Fuel rail absolute pressure",
   "Absolute druk in de brandstofrail (benzine direct of diesel).",
   "Stationair meerdere duizenden kPa; stijgt met belasting. Zie ook PID 23.")
_t(0x5A, "Relatieve gaspedaalpositie", "Relative accelerator pedal position",
   "Pedaalstand ten opzichte van de stationaire stand.", "0 % zonder gas, ~100 % vol gas.")
_t(0x5B, "Resterende levensduur hybride accu", "Hybrid battery pack remaining life",
   "Hoeveel capaciteit de hoogspanningsaccu van een hybride nog heeft (ruwe schatting).",
   "Nieuwe accu dicht bij 100 %; onder ~50 % is veroudering merkbaar.")
_t(0x5C, "Motorolietemperatuur", "Engine oil temperature",
   "Temperatuur van de motorolie.",
   "Warme motor 85-120 °C. Boven 130 °C langdurig is te heet (olie breekt sneller af).")
_t(0x5D, "Inspuitmoment", "Fuel injection timing",
   "Wanneer in de verbrandingscyclus de brandstof wordt ingespoten (graden voor/na bovenste dode punt).",
   "Hangt sterk af van motor en belasting; tientallen graden vóór de top bij diesel.")
_t(0x5E, "Brandstofverbruik motor", "Engine fuel rate",
   "Hoeveel brandstof de motor op dit moment gebruikt, in liter per uur.",
   "Stationair 0,7-1,5 L/u; rustig rijden 3-8 L/u; vol gas tientallen L/u.")
_t(0x5F, "Emissie-eis", "Emission requirements to which vehicle is designed",
   "Code van de emissieklasse waarvoor de auto is ontworpen.",
   "Een vaste waarde voor jouw voertuig.")
_t(0x61, "Gevraagd motorkoppel (bestuurder)", "Driver's demand engine - percent torque",
   "Het koppel dat de bestuurder via het pedaal vraagt, in % van het referentiekoppel.",
   "Stationair 0 tot 10 %; bij vol gas 100 %.")
_t(0x62, "Werkelijk motorkoppel", "Actual engine - percent torque",
   "Het koppel dat de motor nu werkelijk levert, in % van het referentiekoppel.",
   "Hoort het gevraagde koppel (PID 61) te volgen; stationair 5-30 %.")
_t(0x63, "Referentiekoppel motor", "Engine reference torque",
   "Het maximum koppel van deze motor (de 100 %-waarde voor de koppel-PID's).",
   "Een vaste waarde, bv. 150-400 N·m bij personenwagens.")
_t(0x64, "Motorkoppelgegevens", "Engine percent torque data",
   "Koppel in vijf werkpunten: stationair en vier punten op de koppelcurve.",
   "Vaste referentiepunten; negatieve waarden komen voor bij motorremmen.")
_t(0x65, "Hulpingangen/uitgangen", "Auxiliary input/output",
   "Status van enkele hulpsignalen: aftakas (PTO), automaat in neutraal/drive, handbak in neutraal, gloeilampje (diesel).",
   "Per auto verschillend.")
_t(0x66, "Luchtmassa (MAF) A en B", "Mass air flow sensor A / B",
   "Luchtmassameter(s), bij motoren met twee MAF-sensors.",
   "Zie PID 10; sensor A is meestal de enige.")
_t(0x67, "Koelvloeistoftemperatuur 1 en 2", "Engine coolant temperature 1 / 2",
   "Twee koelwatersensoren (bijvoorbeeld motor en radiatoruitgang).",
   "Warm 85-105 °C, zie PID 05.")
_t(0x68, "Inlaatluchttemperatuur 1-6", "Intake air temperature sensors",
   "Temperatuur van de inlaatlucht op meerdere plaatsen (bijv. voor en na de turbo/intercooler).",
   "Na de intercooler dicht bij de buitentemperatuur; vóór de intercooler bij turbo's tot 100 °C+.")
_t(0x69, "Werkelijke en gevraagde EGR", "Commanded and actual EGR",
   "EGR-gegevens (gevraagd, werkelijk, fout) voor één of twee EGR-ventielen, voor diesel en moderne benzine.",
   "Werkelijk volgt gevraagd binnen enkele procenten.")
_t(0x6A, "Diesel-luchtstroomregeling", "Commanded diesel intake air flow control",
   "Gevraagde en werkelijke stand van de inlaat-luchtregeling bij dieselmotoren.",
   "Werkelijk volgt gevraagd.")
_t(0x6B, "EGR-temperatuur", "Exhaust gas recirculation temperature",
   "Temperatuur van het teruggevoerde uitlaatgas.",
   "Tijdens EGR-werking 100-400 °C; zonder EGR dicht bij de koelwatertemperatuur.")
_t(0x6C, "Gevraagde gasklep en stand", "Commanded throttle actuator control & relative throttle position",
   "Gevraagde en werkelijke gaskleppositie (voor motoren met elektronische klep).",
   "Werkelijk volgt gevraagd.")
_t(0x6D, "Brandstofdrukregeling", "Fuel pressure control system",
   "Gevraagde en werkelijke brandstofdruk, status van de regeling.",
   "Werkelijk volgt gevraagd binnen enkele procenten.")
_t(0x6E, "Inspuitdrukregeling", "Injection pressure control system",
   "Gevraagde en werkelijke druk in het inspuitsysteem (diesel common-rail).",
   "Werkelijk volgt gevraagd.")
_t(0x6F, "Turbo-inlaatdruk", "Turbocharger compressor inlet pressure",
   "Druk aan de inlaat van de turbocompressor.",
   "Rond de luchtdruk; ver eronder duidt op een verstopt luchtfilter.")
_t(0x70, "Turbodrukregeling", "Boost pressure control",
   "Gevraagde en werkelijke turbodruk.",
   "Werkelijke druk volgt de gevraagde; stationair ~100 kPa, onder belasting 150-250 kPa (absoluut).")
_t(0x71, "Variabele turbogeometrie (VGT)", "Variable geometry turbo (VGT) control",
   "Gevraagde en werkelijke stand van de schoepen van de verstelbare turbo.",
   "Werkelijk volgt gevraagd.")
_t(0x72, "Wastegate", "Wastegate control",
   "Gevraagde en werkelijke stand van het overdrukventiel van de turbo.",
   "Werkelijk volgt gevraagd.")
_t(0x73, "Uitlaatdruk", "Exhaust pressure",
   "Druk in de uitlaat, per bank.",
   "Stationair dicht bij de luchtdruk; stijgt met belasting. Zeer hoge waarden: verstopte katalysator/roetfilter.")
_t(0x74, "Turbotoerental", "Turbocharger RPM",
   "Toerental van de turbine(s).",
   "Stationair enkele tienduizenden tpm; onder belasting 100.000-200.000 tpm.")
_t(0x75, "Turbotemperatuur A", "Turbocharger temperature A",
   "Temperaturen rond turbo A (compressor in/uit, turbine in/uit).",
   "Turbine-inlaat bij benzine tot 900-1000 °C bij vol gas, diesel 500-800 °C.")
_t(0x76, "Turbotemperatuur B", "Turbocharger temperature B",
   "Zoals PID 75 voor turbo B.", "Zie PID 75.")
_t(0x77, "Intercoolertemperatuur", "Charge air cooler temperature",
   "Temperatuur van de lucht na de intercooler.",
   "Dicht bij de buitentemperatuur, hoogstens 20-50 °C erboven onder belasting.")
_t(0x78, "Uitlaattemperatuur bank 1", "Exhaust gas temperature bank 1",
   "Temperatuur van de uitlaatgassen per sensor (bank 1).",
   "Benzine 300-900 °C, diesel 200-700 °C; boven de limiet van de katalysator is slecht voor hem.")
_t(0x79, "Uitlaattemperatuur bank 2", "Exhaust gas temperature bank 2",
   "Zoals PID 78 voor bank 2.", "Zie PID 78.")
_t(0x7A, "Roetfilter drukverschil bank 1", "Diesel particulate filter differential pressure bank 1",
   "Drukverschil over het roetfilter (DPF). Hoe hoger, hoe voller het filter zit.",
   "Stationair enkele kPa; hoog bij vol roetfilter (regeneratie nodig).")
_t(0x7B, "Roetfilter (DPF) bank 2", "Diesel particulate filter bank 2",
   "Gegevens van het roetfilter (druk in/uit en verschil), bank 2.", "Zie PID 7A.")
_t(0x7C, "Roetfiltertemperatuur", "DPF temperature",
   "Temperatuur voor en na het roetfilter.",
   "Normaal 150-400 °C; tijdens regeneratie 550-650 °C.")
_t(0x7D, "NOx-controlegebied status", "NOx NTE control area status",
   "Zegt of de motor binnen het gebied werkt waar NOx-grenzen gelden.", "Voor technici.")
_t(0x7E, "Roet-controlegebied status", "PM NTE control area status",
   "Zegt of de motor binnen het gebied werkt waar fijnstofgrenzen gelden.", "Voor technici.")
_t(0x7F, "Motorlooptijd", "Engine run time",
   "Totale looptijd van de motor, de stationaire tijd en tijd met aftakas.",
   "Loopt altijd op; vergelijk de totale tijd met de teller (uren x 40 km/u ≈ km).")
_t(0x81, "Looptijd emissie-hulpsysteem (AECD 1-5)", "Engine run time for AECD #1-#5",
   "Hoelang emissie-hulpsystemen actief waren.", "Voor technici.")
_t(0x82, "Looptijd emissie-hulpsysteem (AECD 6-10)", "Engine run time for AECD #6-#10",
   "Zoals PID 81 voor AECD 6-10.", "Voor technici.")
_t(0x83, "NOx-sensor", "NOx sensor",
   "Concentratie stikstofoxiden in de uitlaat (voor/na de SCR-katalysator).",
   "Voor de SCR hoger; na de SCR bij werkend systeem laag (tientallen ppm).")
_t(0x84, "Spruitstuktemperatuur", "Manifold surface temperature",
   "Oppervlaktetemperatuur van het uitlaatspruitstuk.", "Warm 200-600 °C.")
_t(0x85, "NOx-reagentsysteem (AdBlue)", "NOx reagent system",
   "Status en voorraad van het AdBlue-systeem (reagens voor de SCR-katalysator).",
   "Tank niet leeg laten komen: de auto kan dan het starten weigeren.")
_t(0x86, "Fijnstofsensor", "Particulate matter sensor",
   "Hoeveel roet de uitlaat bevat volgens de PM-sensor.", "Laag na het roetfilter.")
_t(0x87, "Inlaatspruitstukdruk A/B", "Intake manifold absolute pressure A/B",
   "Absolute druk in het inlaatspruitstuk, met hogere resolutie.", "Zie PID 0B.")
_t(0x88, "SCR-inductiesysteem", "SCR induce system", "Status van het inductiesysteem van de SCR (AdBlue).", "Voor technici.")
_t(0x89, "Looptijd AECD 11-15", "Run time for AECD #11-#15", "Looptijd van emissie-hulpsystemen.", "Voor technici.")
_t(0x8A, "Looptijd AECD 16-20", "Run time for AECD #16-#20", "Looptijd van emissie-hulpsystemen.", "Voor technici.")
_t(0x8B, "Diesel-nabehandeling", "Diesel aftertreatment",
   "Status van roetfilter, regeneratie en SCR.", "Voor technici.")
_t(0x8C, "Zuurstofsensor (breedband)", "O2 sensor (wide range)",
   "Breedband-zuurstofsensorgegevens (lambda) in uitgebreid formaat.", "Rond lambda 1,00 voor benzine.")
_t(0x8D, "Gaskleppositie G", "Throttle position G", "Extra gaskleppositie-sensor.", "Zie PID 11.")
_t(0x8E, "Motorwrijvingskoppel", "Engine friction - percent torque",
   "Koppelverlies door wrijving in de motor.", "Positief 5-20 %.")
_t(0x8F, "Fijnstofsensor bank 1 en 2", "PM sensor bank 1 & 2", "Gegevens van de fijnstofsensoren.", "Voor technici.")
_t(0x90, "WWH-OBD systeemgegevens (1)", "WWH-OBD vehicle OBD system information", "Tellers van het wereldwijde OBD-systeem.", "Voor technici.")
_t(0x91, "WWH-OBD systeemgegevens (2)", "WWH-OBD vehicle OBD system information", "Tellers van het wereldwijde OBD-systeem.", "Voor technici.")
_t(0x92, "Brandstofsysteem-regeling", "Fuel system control", "Status van de brandstofregeling.", "Voor technici.")
_t(0x93, "WWH-OBD tellers", "WWH-OBD counters support", "Ondersteuning van WWH-tellers.", "Voor technici.")
_t(0x94, "NOx-waarschuwing en -inductie", "NOx warning and inducement system",
   "Waarschuwingen en begrenzing bij AdBlue-/NOx-problemen.", "Normaal geen waarschuwing.")
_t(0x98, "Uitlaattemperatuursensoren (A)", "Exhaust gas temperature sensor", "Uitlaattemperaturen, uitgebreid formaat.", "Zie PID 78.")
_t(0x99, "Uitlaattemperatuursensoren (B)", "Exhaust gas temperature sensor", "Uitlaattemperaturen, uitgebreid formaat.", "Zie PID 78.")
_t(0x9A, "Hybride/EV-systeem: accu en spanning", "Hybrid/EV vehicle system data, battery, voltage",
   "Gegevens van de hoogspanningsaccu bij hybride/elektrische auto's.", "Voor technici.")
_t(0x9B, "AdBlue-sensor", "Diesel exhaust fluid sensor data",
   "Gegevens van de AdBlue-tank (vloeistof voor de SCR-katalysator).", "Tank liefst niet onder 10-15 %.")
_t(0x9C, "Zuurstofsensor (uitgebreid)", "O2 sensor data", "Uitgebreide zuurstofsensorgegevens.", "Rond lambda 1,00.")
_t(0x9D, "Motorbrandstofverbruik", "Engine fuel rate",
   "Brandstofverbruik van motor en voertuig in gram per seconde.", "Stationair ongeveer 0,2-0,4 g/s.")
_t(0x9E, "Uitlaatdebiet", "Engine exhaust flow rate", "Hoeveelheid uitlaatgas per uur.", "Stationair tientallen kg/u.")
_t(0x9F, "Brandstofsysteem-gebruik", "Fuel system percentage use", "Aandeel van elk brandstofsysteem in het verbruik.", "Voor technici.")
_t(0xA1, "NOx-sensor gecorrigeerd", "NOx sensor corrected data", "Gecorrigeerde NOx-meting.", "Voor technici.")
_t(0xA2, "Brandstof per cilinderslag", "Cylinder fuel rate",
   "Hoeveel brandstof per cilinder per slag wordt ingespoten, in milligram.", "Stationair enkele mg per slag.")
_t(0xA3, "EVAP-dampdruk (uitgebreid)", "Evap system vapor pressure", "Dampdruk-gegevens van EVAP.", "Rond 0 Pa.")
_t(0xA4, "Werkelijke versnelling", "Transmission actual gear",
   "Welke versnelling/overbrengingsverhouding de transmissie nu heeft.", "Ratio: 1e > 3, hoogste < 1.")
_t(0xA5, "Gevraagde AdBlue-dosering", "Commanded diesel exhaust fluid dosing",
   "Hoeveel AdBlue de computer wil inspuiten.", "Afhankelijk van belasting.")
_t(0xB2, "Gezondheid van de aandrijfaccu", "Drive battery state of health",
   "Hoeveel capaciteit de grote accu van een elektrische of hybride auto nog heeft, volgens de accucomputer zelf.",
   "Nieuw rond 100 %. Veel fabrikanten geven garantie tot ongeveer 70 %.")
_t(0xA6, "Kilometerstand", "Odometer",
   "Kilometerstand van de auto zoals de computer ze kent.",
   "Moet overeenkomen met de teller (een verschil kan op teruggedraaide teller wijzen).")
_t(0xA7, "NOx-sensor 3 en 4 (concentratie)", "NOx sensor concentration sensors 3 and 4", "NOx-concentratie.", "Voor technici.")
_t(0xA8, "NOx-sensor 3 en 4 (gecorrigeerd)", "NOx sensor corrected concentration sensors 3 and 4", "Gecorrigeerde NOx-concentratie.", "Voor technici.")
_t(0xA9, "ABS-uitschakelaar", "ABS disable switch state", "Of de ABS uitgeschakeld is met een schakelaar.", "Normaal 'nee'.")
_t(0xC3, "Brandstofpeil A/B (uitgebreid)", "Fuel level input A/B", "Uitgebreide brandstofpeilgegevens.", "Voor technici.")
_t(0xC4, "Roetfilter-diagnosetijd/-teller", "Exhaust particulate control system diagnostic time/count", "Diagnosetijden van het roetfilter.", "Voor technici.")
_t(0xC5, "Brandstofdruk A en B", "Fuel pressure A and B", "Brandstofdruk (twee sensoren).", "Zie PID 22/23.")
_t(0xC6, "Roetfilter-inductie (tellers)", "Particulate control driver inducement", "Tellers over het roetfilter-beperkingssysteem.", "Voor technici.")
_t(0xC7, "Afstand sinds reflash/vervanging", "Distance since reflash or module replacement", "Km sinds de motorcomputer vervangen of geflasht werd.", "Hoog bij een ongewijzigde computer.")
_t(0xC8, "NCD/PCD-waarschuwingslamp", "NCD and PCD warning lamp status", "Status van het NOx/roetfilter-waarschuwingslampje.", "Normaal uit.")

_NAMES_O2 = ["1", "2", "3", "4", "5", "6", "7", "8"]
for _i in range(8):
    _n = _NAMES_O2[_i]
    _t(0x14 + _i, f"Zuurstofsensor {_n}: spanning en trim", f"Oxygen sensor {_n}: voltage and short term fuel trim",
       "Spanning van de smalband-zuurstofsensor en de bijbehorende korte brandstofcorrectie. De sensor meet of het "
       "mengsel rijk of arm is. Sensornummer volgt de volgorde uit PID 13/1D (bank 1 sensor 1 = vóór katalysator).",
       "Sensor vóór de katalysator: wisselt snel tussen ~0,1 en 0,9 V (gemiddeld 0,45 V). Sensor ná de katalysator: "
       "rustig rond 0,6-0,8 V. Vastgelopen waarde: sensor defect.")
    _t(0x24 + _i, f"Lambdasensor {_n}: lambda en spanning", f"Oxygen sensor {_n}: air-fuel equivalence ratio and voltage",
       "Breedband-zuurstofsensor: meet de lambda (1,00 = ideaal mengsel) en de bijbehorende spanning. "
       "Nauwkeuriger dan een gewone sensor.",
       "Warm in gesloten lus rond lambda 1,00 (0,99-1,01); vol gas 0,85-0,95; gas loslaten (fuel cut) >1,5.")
    _t(0x34 + _i, f"Lambdasensor {_n}: lambda en stroom", f"Oxygen sensor {_n}: air-fuel equivalence ratio and current",
       "Breedband-zuurstofsensor: lambda en de pompstroom van de sensor in mA (de stroom is wat de sensor werkelijk meet).",
       "Bij lambda 1,00 is de stroom ongeveer 0 mA; positief = arm, negatief = rijk.")
