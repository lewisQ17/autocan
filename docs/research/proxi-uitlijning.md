# Andere modules afstemmen (proxi-uitlijning): wat we weten en hoe AutoCAN het doet

Stand 2026-12-22. **Niets hiervan is op een echte auto getest.** Alles is getest met nagebootste modules en de virtuele Giulia.

## Waarom

De bodycomputer (BCM) bewaart een blok met wat de auto heeft: het "proxi"-blok. Veel andere modules bewaren een kopie. Verander je het blok in
de BCM, dan moeten de kopieën volgen. Anders knippert de kilometerstand en werkt de rijhulp niet.

## Wat openbaar bekend is

| Feit | Bron | Zekerheid |
|---|---|---|
| Uitlijnen = hetzelfde blok naar elke module schrijven. Zichtbaar in een volledig logboek: BCM, ECM, IPC, TCM, DASM, RFHM, HVAC, ETM, AMP, CSWM, LBSS, RBSS, EMCM, ABS, PAM, ORC, AFLS, HALF, CDCM | multiecuscan.net/forum t=9450 (Giulia 952, 2019) | echt logboek, 1 auto |
| In dat logboek veranderde maar 1 byte tussen twee blokken: geen controlegetal zichtbaar | idem | echt logboek, 1 auto. Een verkoper (fcaproxitool.com) beweert dat er wel een controlegetal herrekend wordt |
| Bytes tellen vanaf 1: `OUTPUT-SIT` staat op byte 12 (plaats 11), byte 88 is dan `AC` (fabriek) | nagerekend op dat blok; test `test_real_giulia_block_counts_from_one…` | bewezen voor dat blok |
| Byte 166 op `B7` (rijstrookhulp stand 3): de stuurbekrachtiging weigert. Op `AF` (stand 2): alles werkt | giuliaforums.com 67657, Giulia 2024 | 1 eigenaar |
| Na afstemmen in het remsysteem: stuurhoek, versnellingssensoren, druksensor kalibreren | giuliatech, zelfde thread | meerdere eigenaars |
| Contact uit, auto op slot, wachten: knipperende kilometers weg | meerdere fora | ervaring |
| **Het nummer (DID) van het blok** | nergens gevonden | **onbekend**. AutoCAN zoekt het op jouw auto en jij bevestigt het |
| Of een module eerst toegang vraagt (dienst 27) | nergens gevonden | **onbekend**. Dan weigert ze, en zet AutoCAN alles terug |

## Hoe AutoCAN het doet (`autocan/functions/align.py`)

1. **Nakijken** (alleen lezen, `POST /api/functions/align/survey`): leest bij elke gevonden module hetzelfde nummer als het bevestigde blok.
   Alleen een module die *dit* blok teruggeeft (zelfde lengte, `OUTPUT-SIT` op dezelfde plaats) kan ooit beschreven worden.
   Doe dit **vóór** de eerste wijziging: dan weet je of stuur, camera, radar en remmen mee kunnen.
2. **Afstemmen** (`POST /api/functions/align/apply`, alleen een mens in de app, met het woord `afstemmen`): stuur eerst, daarna camera, radar,
   remmen, de rest, en de airbag als laatste (die bleef bij twee andere eigenaars van een 2024 hangen met een zwakke adapter).
   Per module: alle veiligheidsregels opnieuw, back-up, schrijven, teruglezen. Zolang dit loopt, kan niets anders schrijven en kan de
   verbinding niet verbroken worden. AutoCAN begint niet zonder back-up van de bodycomputer die past bij wat de modules nu hebben.
3. **Weigert een module**, dan gaat alles terug, ook de bodycomputer, en AutoCAN leest daarna alles na. Haar uitleg (nummer `102A`, zoals in het logboek uit 2024) wordt gelezen.
4. **Antwoordt een module niet**, dan stopt AutoCAN en schrijft het niets meer: niemand weet dan wat er in die module staat.
5. **Stop** breekt nooit een lopende module af.
6. **Valt AutoCAN of de laptop uit**, dan staat na het herstarten nog op het scherm welke modules klaar waren.
7. **Had een module het blok eerder wel en is ze nu stil**, dan begint AutoCAN niet: anders blijft ze ongemerkt achter.

Nooit: RF-hub (sleutels), startonderbreker, gateway. Die staan in het Multiecuscan-logboek wel in de rij (RFHM), dus het kan zijn dat de auto
daarover blijft klagen. Dan is Multiecuscan nodig.

Ook nooit: een module zonder bekende naam. De RF-hub heeft hetzelfde blok, dus de inhoud bewijst daar niets; ook haar adres (`C7`) wordt
geweigerd. AutoCAN noemt zulke modules wel in het resultaat.
