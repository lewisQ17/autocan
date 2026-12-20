// Demo backend for ROLE C (understanding everywhere): the documented ranges ("ziet er normaal uit") and "wat dit niet betekent" per code.
// The block below is GENERATED from autocan/kb (python tests/web_v31c/gen_mock_data.py) so the demo serves exactly what the real
// GET /api/kb/understanding serves; a test fails when it drifts. Everything else in the demo (values, codes, modules) comes from the other mocks.
// Nothing here runs in the real app. Wire-up (role B, in the demo entry file): const m = await import('./mock_v31_c.js'); route = m.install(ctx);
/* BEGIN GENERATED from autocan/kb (tests/web_v31c/gen_mock_data.py) */
export const UNDERSTANDING = {
 "ranges": [
  {
   "key": "coolant_temp",
   "pid": 5,
   "label_nl": "Koelvloeistoftemperatuur",
   "unit": "°C",
   "rules": [
    {
     "when": [
      "draait",
      "opgewarmd"
     ],
     "lo": 70,
     "hi": 108,
     "inside": "normaal",
     "low_nl": "Een warme motor blijft hier onder de normale temperatuur: vaak een thermostaat die open blijft, of een sensor die iets anders meldt.",
     "high_nl": "Dit is warmer dan normaal. Wordt het nog warmer, stop dan en laat de motor afkoelen.",
     "note_nl": "Een warme motor zit meestal rond 90 °C."
    },
    {
     "when": [
      "draait"
     ],
     "lo": null,
     "hi": 108,
     "inside": "onbekend",
     "low_nl": "",
     "high_nl": "Dit is warmer dan normaal, ook voor een motor die net gestart is. Wordt het nog warmer, stop dan en laat de motor afkoelen.",
     "note_nl": "De motor is nog aan het opwarmen: er is nu geen ondergrens, alleen een bovengrens."
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): warme motor 85-105 °C, onder 70 °C blijft de thermostaat open, boven 110 °C oververhitting; bovengrens 108 °C uit kb.advice (OVERHEAT_WARN_C).",
   "petrol_only": false,
   "why_none_nl": ""
  },
  {
   "key": "oil_temp",
   "pid": 92,
   "label_nl": "Motorolietemperatuur",
   "unit": "°C",
   "rules": [
    {
     "when": [
      "draait"
     ],
     "lo": null,
     "hi": 130,
     "inside": "normaal",
     "low_nl": "",
     "high_nl": "De olie is langdurig te heet als dit zo blijft. Rij rustiger tot de temperatuur zakt.",
     "note_nl": "Koude olie bij het starten is normaal: rij rustig tot de olie warm is."
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): warme motor 85-120 °C, boven 130 °C langdurig te heet.",
   "petrol_only": false,
   "why_none_nl": ""
  },
  {
   "key": "rpm",
   "pid": 12,
   "label_nl": "Toerental",
   "unit": "tpm",
   "rules": [
    {
     "when": [
      "stationair",
      "opgewarmd"
     ],
     "lo": 650,
     "hi": 900,
     "inside": "normaal",
     "low_nl": "Het stationair toerental ligt lager dan gebruikelijk. Onrustig of laag stationair kan door een vuil gasklephuis, een luchtlek of ontsteking komen.",
     "high_nl": "Het stationair toerental ligt hoger dan gebruikelijk. Airco, lichten of een koude start kunnen dit tijdelijk verhogen.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): stationair meestal 650-900 tpm.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "engine_load",
   "pid": 4,
   "label_nl": "Motorbelasting",
   "unit": "%",
   "rules": [
    {
     "when": [
      "stationair",
      "opgewarmd"
     ],
     "lo": null,
     "hi": 50,
     "inside": "normaal",
     "low_nl": "",
     "high_nl": "Stationair is dit hoger dan gebruikelijk; een luchtlek of een sterk belaste motor (airco, koplampen, dynamo) kan dit geven.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): stationair meestal 15-35 %, boven 50 % wijst op een probleem.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "map",
   "pid": 11,
   "label_nl": "Inlaatdruk (MAP)",
   "unit": "kPa",
   "rules": [
    {
     "when": [
      "stationair",
      "opgewarmd"
     ],
     "lo": null,
     "hi": 60,
     "inside": "normaal",
     "low_nl": "",
     "high_nl": "Stationair is er dan minder onderdruk dan gebruikelijk: een luchtlek of een vastzittende klep kan dit geven.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): stationair 25-45 kPa, boven 60 kPa wijst op een lek of vastzittende klep.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "throttle",
   "pid": 17,
   "label_nl": "Gaskleppositie",
   "unit": "%",
   "rules": [
    {
     "when": [
      "stationair",
      "opgewarmd"
     ],
     "lo": null,
     "hi": 15,
     "inside": "normaal",
     "low_nl": "",
     "high_nl": "Stationair staat de gasklep verder open dan gebruikelijk.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): stationair 2-6 % (elektronische kleppen soms 10-15 %).",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "stft_b1",
   "pid": 6,
   "label_nl": "Korte brandstofcorrectie bank 1",
   "unit": "%",
   "rules": [
    {
     "when": [
      "draait",
      "opgewarmd"
     ],
     "lo": -10,
     "hi": 10,
     "inside": "normaal",
     "low_nl": "De computer haalt brandstof weg: het mengsel was te rijk. Blijft dit zo, laat het nakijken; één meting zegt weinig.",
     "high_nl": "De computer voegt brandstof toe: het mengsel was te arm, vaak door extra lucht (lek) of te weinig brandstof. Blijft dit zo, laat het nakijken; één meting zegt weinig.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): schommelt rond 0 %, meestal tussen -10 en +10 %.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "ltft_b1",
   "pid": 7,
   "label_nl": "Lange brandstofcorrectie bank 1",
   "unit": "%",
   "rules": [
    {
     "when": [
      "draait",
      "opgewarmd"
     ],
     "lo": -10,
     "hi": 10,
     "inside": "normaal",
     "low_nl": "De computer haalt brandstof weg: het mengsel was te rijk. Blijft dit zo, laat het nakijken; één meting zegt weinig.",
     "high_nl": "De computer voegt brandstof toe: het mengsel was te arm, vaak door extra lucht (lek) of te weinig brandstof. Blijft dit zo, laat het nakijken; één meting zegt weinig.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): schommelt rond 0 %, meestal tussen -10 en +10 %.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "stft_b2",
   "pid": 8,
   "label_nl": "Korte brandstofcorrectie bank 2",
   "unit": "%",
   "rules": [
    {
     "when": [
      "draait",
      "opgewarmd"
     ],
     "lo": -10,
     "hi": 10,
     "inside": "normaal",
     "low_nl": "De computer haalt brandstof weg: het mengsel was te rijk. Blijft dit zo, laat het nakijken; één meting zegt weinig.",
     "high_nl": "De computer voegt brandstof toe: het mengsel was te arm, vaak door extra lucht (lek) of te weinig brandstof. Blijft dit zo, laat het nakijken; één meting zegt weinig.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): schommelt rond 0 %, meestal tussen -10 en +10 %.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "ltft_b2",
   "pid": 9,
   "label_nl": "Lange brandstofcorrectie bank 2",
   "unit": "%",
   "rules": [
    {
     "when": [
      "draait",
      "opgewarmd"
     ],
     "lo": -10,
     "hi": 10,
     "inside": "normaal",
     "low_nl": "De computer haalt brandstof weg: het mengsel was te rijk. Blijft dit zo, laat het nakijken; één meting zegt weinig.",
     "high_nl": "De computer voegt brandstof toe: het mengsel was te arm, vaak door extra lucht (lek) of te weinig brandstof. Blijft dit zo, laat het nakijken; één meting zegt weinig.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): schommelt rond 0 %, meestal tussen -10 en +10 %.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "timing_advance",
   "pid": 14,
   "label_nl": "Ontstekingsvervroeging",
   "unit": "°",
   "rules": [
    {
     "when": [
      "stationair",
      "opgewarmd"
     ],
     "lo": 5,
     "hi": 20,
     "inside": "normaal",
     "low_nl": "Stationair staat de ontsteking minder vroeg dan gebruikelijk. De computer neemt terug bij hitte of klopverbranding.",
     "high_nl": "Stationair staat de ontsteking vroeger dan gebruikelijk.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): stationair ongeveer 5-20 graden.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "abs_load",
   "pid": 67,
   "label_nl": "Absolute belasting",
   "unit": "%",
   "rules": [
    {
     "when": [
      "stationair",
      "opgewarmd"
     ],
     "lo": 15,
     "hi": 30,
     "inside": "normaal",
     "low_nl": "Stationair is er minder lucht per slag dan gebruikelijk.",
     "high_nl": "Stationair is er meer lucht per slag dan gebruikelijk; een sterk belaste motor (airco, lichten) kan dit geven.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): stationair 15-30 %.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "fuel_rate",
   "pid": 94,
   "label_nl": "Brandstofverbruik motor",
   "unit": "L/u",
   "rules": [
    {
     "when": [
      "stationair",
      "opgewarmd"
     ],
     "lo": 0.7,
     "hi": 1.5,
     "inside": "normaal",
     "low_nl": "Stationair gebruikt de motor minder dan gebruikelijk.",
     "high_nl": "Stationair gebruikt de motor meer dan gebruikelijk; airco, lichten of een koude start kunnen dit tijdelijk verhogen.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): stationair 0,7-1,5 L/u.",
   "petrol_only": true,
   "why_none_nl": ""
  },
  {
   "key": "ecu_voltage",
   "pid": 66,
   "label_nl": "Accu",
   "unit": "V",
   "rules": [
    {
     "when": [
      "draait"
     ],
     "lo": 13.5,
     "hi": 14.7,
     "inside": "normaal",
     "low_nl": "De dynamo laadt minder dan gebruikelijk. Sommige auto's laden bewust minder als de accu vol is, dus één lage meting zegt weinig; blijft het onder 13 V, laat de accu en dynamo nakijken.",
     "high_nl": "Dit is hoger dan gebruikelijk; blijft het boven 15 V, laat de laadregelaar nakijken.",
     "note_nl": ""
    },
    {
     "when": [
      "motor_uit"
     ],
     "lo": 12.4,
     "hi": 12.8,
     "inside": "normaal",
     "low_nl": "Een rustende accu hoort rond 12,4 tot 12,8 V te staan. Lager kan een zwakke of net gebruikte accu zijn.",
     "high_nl": "Direct na een rit of lading kan de spanning even hoger staan; dit zakt vanzelf.",
     "note_nl": ""
    }
   ],
   "source_nl": "kb.pids (SAE J1979-uitleg, Wikipedia 'OBD-II PIDs'): motor uit 12,4-12,8 V, motor aan 13,5-14,7 V (zelfde cijfers als het woordenlijst-item 'Accu'; kb.advice: laadspanning hangt af van de laadstrategie).",
   "petrol_only": false,
   "why_none_nl": ""
  },
  {
   "key": "dpf_temp",
   "pid": 124,
   "label_nl": "Roetfiltertemperatuur",
   "unit": "°C",
   "rules": [],
   "source_nl": "kb.pids (PID 7C): normaal 150-400 °C, tijdens regeneratie 550-650 °C.",
   "petrol_only": false,
   "why_none_nl": "Tijdens een regeneratie wordt het roetfilter bewust 550 tot 650 °C heet. Een hoge waarde is dan normaal en we weten niet of er nu een regeneratie bezig is."
  },
  {
   "key": "dpf_diff_pressure_b1",
   "pid": 122,
   "label_nl": "Roetfilter drukverschil",
   "unit": "kPa",
   "rules": [],
   "source_nl": "kb.pids (PID 7A): enkele kPa stationair, hoog bij een vol filter.",
   "petrol_only": false,
   "why_none_nl": "Er is geen vaste grens: de waarde stijgt als het filter vol roet zit en daalt na een regeneratie. Kijk naar het verloop, niet naar één getal."
  },
  {
   "key": "intake_temp",
   "pid": 15,
   "label_nl": "Inlaatluchttemperatuur",
   "unit": "°C",
   "rules": [],
   "source_nl": "kb.pids (PID 0F): tussen buitentemperatuur en ongeveer 15-30 °C erboven.",
   "petrol_only": false,
   "why_none_nl": "Dit hangt af van de buitentemperatuur, en die weten we niet altijd. Vergelijk met de buitentemperatuur: het hoort iets hoger te zijn."
  }
 ],
 "aliases": {
  "afgeleid.accu": "ecu_voltage",
  "module_voltage": "ecu_voltage"
 },
 "not_meaning": {
  "C0035": {
   "code": "C0035",
   "not_nl": [
    "Dit betekent niet dat de gewone remmen niet meer werken. De ABS-computer krijgt alleen geen goed signaal van één wiel.",
    "Het betekent wel dat ABS en stabiliteitsregeling mogelijk niet helpen als het glad is. Rij dus rustiger en laat het nakijken."
   ],
   "often_nl": "Vaak is de sensor of de kabel vervuild of beschadigd, of de sensorring bij het wiel vuil.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "C0040": {
   "code": "C0040",
   "not_nl": [
    "Dit betekent niet dat de gewone remmen niet meer werken. De ABS-computer krijgt alleen geen goed signaal van één wiel.",
    "Het betekent wel dat ABS en stabiliteitsregeling mogelijk niet helpen als het glad is. Rij dus rustiger en laat het nakijken."
   ],
   "often_nl": "Vaak is de sensor of de kabel vervuild of beschadigd, of de sensorring bij het wiel vuil.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "C0045": {
   "code": "C0045",
   "not_nl": [
    "Dit betekent niet dat de gewone remmen niet meer werken. De ABS-computer krijgt alleen geen goed signaal van één wiel.",
    "Het betekent wel dat ABS en stabiliteitsregeling mogelijk niet helpen als het glad is. Rij dus rustiger en laat het nakijken."
   ],
   "often_nl": "Vaak is de sensor of de kabel vervuild of beschadigd, of de sensorring bij het wiel vuil.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "C0050": {
   "code": "C0050",
   "not_nl": [
    "Dit betekent niet dat de gewone remmen niet meer werken. De ABS-computer krijgt alleen geen goed signaal van één wiel.",
    "Het betekent wel dat ABS en stabiliteitsregeling mogelijk niet helpen als het glad is. Rij dus rustiger en laat het nakijken."
   ],
   "often_nl": "Vaak is de sensor of de kabel vervuild of beschadigd, of de sensorring bij het wiel vuil.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0016": {
   "code": "P0016",
   "not_nl": [
    "Dit betekent niet zeker dat de distributie versprongen of kapot is. Dat is wel één van de mogelijke oorzaken, niet de enige.",
    "Ook een sensor, de olie of de regeling van de nokkenas kan de melding geven."
   ],
   "often_nl": "Laat dit door een garage uitlezen voordat er onderdelen vervangen worden.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0101": {
   "code": "P0101",
   "not_nl": [
    "Dit betekent niet automatisch dat de luchtmassameter vervangen moet worden: vervuiling of een luchtlek geeft hetzelfde.",
    "Het zegt alleen dat de gemeten luchthoeveelheid niet past bij wat de motor doet."
   ],
   "often_nl": "Vaak is de meter vuil of lekt er een slang of de luchtfilterbak.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0128": {
   "code": "P0128",
   "not_nl": [
    "Dit betekent niet dat de motor oververhit raakt: het is het omgekeerde, de motor wordt te traag warm.",
    "Het betekent niet zeker dat de thermostaat stuk is: heel koud weer of veel korte ritten kunnen ook meespelen."
   ],
   "often_nl": "Vaak blijft de thermostaat een beetje open staan of meldt de temperatuursensor te laag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0171": {
   "code": "P0171",
   "not_nl": [
    "Dit betekent niet dat de brandstofpomp, de zuurstofsensor of de luchtmassameter kapot is. Dat zijn gokken, geen diagnose.",
    "Het zegt alleen dat de motor meer lucht of minder brandstof krijgt dan de computer verwacht."
   ],
   "often_nl": "Vaak is er extra lucht binnengekomen (een slang, pakking of inlaat die lekt) of is de luchtmeting vervuild.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0172": {
   "code": "P0172",
   "not_nl": [
    "Dit betekent niet dat de injectoren stuk zijn. Dat is een gok, geen diagnose.",
    "Het zegt alleen dat de motor meer brandstof krijgt of minder lucht dan de computer verwacht."
   ],
   "often_nl": "Vaak speelt een vervuild luchtfilter of luchtmeting, of een sensor die iets anders meldt dan er echt gebeurt.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0174": {
   "code": "P0174",
   "not_nl": [
    "Dit betekent niet dat de brandstofpomp, de zuurstofsensor of de luchtmassameter kapot is. Dat zijn gokken, geen diagnose.",
    "Het zegt alleen dat de motor meer lucht of minder brandstof krijgt dan de computer verwacht."
   ],
   "often_nl": "Vaak is er extra lucht binnengekomen (een slang, pakking of inlaat die lekt) of is de luchtmeting vervuild.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0175": {
   "code": "P0175",
   "not_nl": [
    "Dit betekent niet dat de injectoren stuk zijn. Dat is een gok, geen diagnose.",
    "Het zegt alleen dat de motor meer brandstof krijgt of minder lucht dan de computer verwacht."
   ],
   "often_nl": "Vaak speelt een vervuild luchtfilter of luchtmeting, of een sensor die iets anders meldt dan er echt gebeurt.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0234": {
   "code": "P0234",
   "not_nl": [
    "Dit betekent niet zeker dat de turbo stuk is: de druk was hoger dan gevraagd, en de regeling kan de oorzaak zijn.",
    "Let wel op: de motor kan in een veilige noodstand gaan."
   ],
   "often_nl": "Vaak speelt een klep of vacuümslang van de drukregeling.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0299": {
   "code": "P0299",
   "not_nl": [
    "Dit betekent niet zeker dat de turbo stuk is. De turbo bouwt minder druk op dan gevraagd, en daar zijn meer redenen voor.",
    "Je auto voelt vaak slomer aan; dat is vervelend, maar niet meteen gevaarlijk."
   ],
   "often_nl": "Vaak is het een lekkende slang, een klep of een regeling die vastzit.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0300": {
   "code": "P0300",
   "not_nl": [
    "Dit betekent niet dat de motor stuk is, en ook niet dat álle bougies vervangen moeten worden.",
    "Het zegt alleen dat de motor onregelmatig draait: één of meer cilinders ontbranden af en toe niet."
   ],
   "often_nl": "Vaak spelen bougies, bobines, brandstof of een luchtlek. Knippert het motorlampje, stop dan: rijden beschadigt de katalysator snel.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0301": {
   "code": "P0301",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0302": {
   "code": "P0302",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0303": {
   "code": "P0303",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0304": {
   "code": "P0304",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0305": {
   "code": "P0305",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0306": {
   "code": "P0306",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0307": {
   "code": "P0307",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0308": {
   "code": "P0308",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0309": {
   "code": "P0309",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0310": {
   "code": "P0310",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0311": {
   "code": "P0311",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0312": {
   "code": "P0312",
   "not_nl": [
    "Dit betekent niet zeker dat de bougie van deze cilinder stuk is: ook de bobine, de injector of een lek kan de oorzaak zijn.",
    "Het betekent ook niet dat de motor stuk is. Wel is rijden met overslaande cilinders slecht voor de katalysator."
   ],
   "often_nl": "Vaak helpt het om bougie en bobine van de genoemde cilinder om te wisselen met een andere cilinder; dat doet een garage graag.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0335": {
   "code": "P0335",
   "not_nl": [
    "Dit betekent niet dat de motor nooit meer start of dat hij kapot is: een sensor of de bedrading kan de oorzaak zijn.",
    "Het kan wel zijn dat de motor onverwacht afslaat; rij dus voorzichtig tot het is nagekeken."
   ],
   "often_nl": "Vaak is de krukassensor of de stekker ervan de oorzaak.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0401": {
   "code": "P0401",
   "not_nl": [
    "Dit betekent niet dat de motor stuk is of dat je niet meer kunt rijden.",
    "Het zegt alleen dat er minder uitlaatgas wordt teruggevoerd naar de inlaat dan de computer wil."
   ],
   "often_nl": "Vaak zit het EGR-ventiel of het kanaal vol roet.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0420": {
   "code": "P0420",
   "not_nl": [
    "Dit betekent niet automatisch dat de katalysator stuk is. De code zegt alleen dat de uitlaatgassen na de katalysator er anders uitzien dan ervoor.",
    "Je hoeft dus niet meteen een nieuwe katalysator te kopen: die is duur en lost het probleem vaak niet op als de oorzaak elders zit.",
    "Het betekent ook niet dat je auto nu stuk gaat. Wel laat je het nakijken, want een blijvende oorzaak kan de katalysator alsnog beschadigen."
   ],
   "often_nl": "Vaak ligt het aan een lek in de uitlaat, een trage of versleten zuurstofsensor, of een motor die niet zuiver verbrandt.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0430": {
   "code": "P0430",
   "not_nl": [
    "Dit betekent niet automatisch dat de katalysator stuk is. De code zegt alleen dat de uitlaatgassen na de katalysator er anders uitzien dan ervoor.",
    "Je hoeft dus niet meteen een nieuwe katalysator te kopen: die is duur en lost het probleem vaak niet op als de oorzaak elders zit.",
    "Het betekent ook niet dat je auto nu stuk gaat. Wel laat je het nakijken, want een blijvende oorzaak kan de katalysator alsnog beschadigen."
   ],
   "often_nl": "Vaak ligt het aan een lek in de uitlaat, een trage of versleten zuurstofsensor, of een motor die niet zuiver verbrandt.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0442": {
   "code": "P0442",
   "not_nl": [
    "Dit betekent niet dat er brandstof uit de tank lekt. Het gaat om brandstofdampen, niet om vloeibare brandstof.",
    "Het is meestal geen reden om niet meer te rijden, wel om het binnenkort na te laten kijken."
   ],
   "often_nl": "Heel vaak zit de tankdop niet goed vast of is de rubberen ring versleten. Dat is het eerste dat je zelf kunt controleren.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0455": {
   "code": "P0455",
   "not_nl": [
    "Dit betekent niet dat er brandstof uit de tank lekt. Het gaat om brandstofdampen, niet om vloeibare brandstof.",
    "Het is meestal geen reden om niet meer te rijden, wel om het binnenkort na te laten kijken."
   ],
   "often_nl": "Heel vaak zit de tankdop niet goed vast of is de rubberen ring versleten. Dat is het eerste dat je zelf kunt controleren.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0456": {
   "code": "P0456",
   "not_nl": [
    "Dit betekent niet dat er brandstof uit de tank lekt. Het gaat om brandstofdampen, niet om vloeibare brandstof.",
    "Het is meestal geen reden om niet meer te rijden, wel om het binnenkort na te laten kijken."
   ],
   "often_nl": "Heel vaak zit de tankdop niet goed vast of is de rubberen ring versleten. Dat is het eerste dat je zelf kunt controleren.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0457": {
   "code": "P0457",
   "not_nl": [
    "Dit betekent niet dat er brandstof uit de tank lekt. Het gaat om brandstofdampen, niet om vloeibare brandstof.",
    "Het is meestal geen reden om niet meer te rijden, wel om het binnenkort na te laten kijken."
   ],
   "often_nl": "Heel vaak zit de tankdop niet goed vast of is de rubberen ring versleten. Dat is het eerste dat je zelf kunt controleren.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0505": {
   "code": "P0505",
   "not_nl": [
    "Dit betekent niet dat de motor gaat afslaan of stuk is: het stationair toerental klopt niet met wat de computer wil.",
    "Het zegt niets over hoe ernstig het is: laat het nakijken als het blijft."
   ],
   "often_nl": "Vaak is het gasklephuis vervuild of lekt er lucht.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0562": {
   "code": "P0562",
   "not_nl": [
    "Dit betekent niet automatisch dat de accu stuk is: ook de dynamo, een losse kabel of een zware stroomverbruiker kan de spanning laten zakken.",
    "Het betekent niet dat de auto niet meer start; wel is een lage boordspanning een reden om snel te laten meten."
   ],
   "often_nl": "Vaak is de accu oud of laadt de dynamo te weinig.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P0700": {
   "code": "P0700",
   "not_nl": [
    "Dit betekent niet dat de versnellingsbak zelf stuk is. Dit is een algemene melding van de bak-computer die zegt: kijk bij mij.",
    "De echte reden staat in een eigen foutcode van de versnellingsbak."
   ],
   "often_nl": "Lees daarom ook de modules uit (Modules), niet alleen de motor.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P2002": {
   "code": "P2002",
   "not_nl": [
    "Dit betekent niet dat het roetfilter stuk is of vervangen moet worden. Het filter zit vaak gewoon te vol.",
    "Het betekent ook niet dat je meteen moet stoppen met rijden."
   ],
   "often_nl": "Vaak komt het door veel korte ritten, waardoor het filter zich niet kan schoonbranden (regeneratie). Een langere rit kan helpen; blijft de melding, laat het dan nakijken.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "P2463": {
   "code": "P2463",
   "not_nl": [
    "Dit betekent niet dat het roetfilter stuk is: het zit te vol met roet.",
    "Het filter kan vaak schoongebrand of gereinigd worden; vervangen is zelden de eerste stap."
   ],
   "often_nl": "Vaak is de regeneratie niet kunnen lopen door korte ritten.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "U0100": {
   "code": "U0100",
   "not_nl": [
    "Dit betekent niet dat de motorcomputer stuk is. Het zegt dat een andere computer hem niet kon bereiken.",
    "Netwerkcodes (U) ontstaan vaak door een lage spanning, een losse stekker of een tijdelijke storing."
   ],
   "often_nl": "Vaak is het een tijdelijke melding, bijvoorbeeld na een startprobleem of lege accu.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  },
  "U0101": {
   "code": "U0101",
   "not_nl": [
    "Dit betekent niet dat de versnellingsbakcomputer stuk is. Het zegt dat een andere computer hem niet kon bereiken.",
    "Netwerkcodes (U) ontstaan vaak door een lage spanning, een losse stekker of een tijdelijke storing."
   ],
   "often_nl": "Vaak is het een tijdelijke melding, bijvoorbeeld na een startprobleem of lege accu.",
   "source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
  }
 },
 "verdicts": {
  "normaal": "Ziet er normaal uit",
  "afwijkend": "Afwijkend",
  "onbekend": "Onbekend"
 },
 "constants": {
  "engine_running_rpm": 400.0,
  "engine_off_rpm": 50.0,
  "idle_max_rpm": 1300.0,
  "idle_max_kmh": 1.0,
  "driving_min_kmh": 5.0,
  "warm_coolant_c": 75.0,
  "warm_runtime_s": 900.0
 },
 "not_meaning_source_nl": "Algemene werkplaatskennis, door AutoCAN geschreven. Geen uitspraak van de fabrikant; bij twijfel laat je het nakijken."
};
/* END GENERATED */

/**
 * install(ctx) -> async route(method, p, seg, body, query) -> value | undefined (undefined = not mine, ask the next mock).
 * ctx: {S, HttpErr, Q, ...} from the demo entry file.
 */
export function install(ctx) {
  const { S, HttpErr, Q } = ctx;
  // ?fuel=diesel | onbekend lets the demo show the diesel (DPF) and the "we do not know the fuel" paths; default is petrol.
  const fuel = Q && Q.get('fuel');
  return async function routeUnderstanding(method, p) {
    if (method === 'GET' && p === '/kb/understanding') return UNDERSTANDING;
    if (method === 'POST' && p === '/vehicle/profile') return { make: 'Alfa Romeo', model: 'Giulia', year: 2019 };
    if (method === 'GET' && p === '/vehicle/profile') {
      if (S.conn.state !== 'connected') throw new HttpErr(409, 'no_car', 'Nog geen auto verbonden.');
      const f = fuel === 'diesel' ? 'diesel' : fuel === 'onbekend' ? null : 'benzine';
      return { make: 'Alfa Romeo', model: 'Giulia', year: 2019, engine: f ? `${f} (demo)` : '2.0 (demo)', fuel: f, source_chain: [{ name: 'Demo-profiel', kind: 'sae', commands: 18 }], dbc: null, notes: ['Demo: voorbeeldprofiel, geen echte auto.'] };
    }
    return undefined;
  };
}
