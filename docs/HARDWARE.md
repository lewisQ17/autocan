# Werkt dit echt met een adapter en een auto? (HARDWARE)

**Eerlijk vooraf: AutoCAN is nog nooit met een echte adapter aan een echte auto gebruikt.** Alles wat hieronder staat is nagelezen
in de officiële documenten en uitgeprobeerd tegen nagebootste adapters (tekstbestanden met wat een adapter volgens het document
terugstuurt). Dat vangt veel fouten, maar bewijst niet dat jouw adapter en jouw auto het doen. Het testplan onderaan is bedoeld om
dat stap voor stap, zonder risico, te ontdekken.

De nagebootste gesprekken staan in `tests/adapters/`. De inhoud ervan (chassisnummer, waarden) is verzonnen; het chassisnummer heeft
overal de duidelijk verzonnen serie `TE5T`. Er is geen enkel antwoord van een echte auto of adapter overgetypt.

## Wat is nagelezen, en waartegen

| Onderwerp | Document | Wat er gecontroleerd is | Bestand |
|---|---|---|---|
| ELM327-opdrachten, prompt `>`, echo, regeleinden, `SEARCHING...`, `BUS INIT`, foutmeldingen (`NO DATA`, `CAN ERROR`, `BUS BUSY`, `BUS ERROR`, `FB ERROR`, `DATA ERROR`, `<RX ERROR`, `BUFFER FULL`, `STOPPED`, `LV RESET`, `ERR94`, `UNABLE TO CONNECT`, `?`) | ELM327 datasheet (Elm Electronics, ELM327DS) | elke melding geeft een Nederlandse fout; een foute regel (`<RX ERROR`) wordt weggegooid, niet gelezen; meldingen over stroomverbruik (`ACT ALERT`, `LP ALERT`) zijn geen fout | `adapters/elm327.py`, `tests/adapters/test_hw_elm_errors.py` |
| Koppen aan/uit, spaties aan/uit, meerdere ECU's, meerdere frames (`10 14 ...`, `21 ...`, of `014` + `0:` `1:`) | ELM327DS, ISO 15765-2, ISO 15765-4 | alle vier de afdrukvormen (11/29 bit, met/zonder spaties) en de vorm zonder koppen | `tests/adapters/test_hw_elm_transcripts.py` |
| Eigen verzoeken aan één module: `ATSH`, `ATCP`, `ATCRA`, `ATFCSH/SD/SM`, `ATST`, 11 en 29 bit | ELM327DS ("Altering Flow Control Messages") | de opdrachten gaan in de goede volgorde en vorm vóór het verzoek; na een 29-bit-vraag gaat de adapter terug naar de breedte van de auto zelf | `tests/adapters/test_hw_elm_uds.py` |
| Oudere auto's zonder CAN: J1850 PWM/VPW, ISO 9141-2, KWP2000 (langzaam en snel) | SAE J1979, ISO 9141-2, ISO 14230-4, J1850, ELM327DS | koppen (3 bytes + controlesom), standaardkoppen per protocol, 3 foutcodes per bericht, chassisnummer in 5 berichten, meerdere ECU's, `BUS INIT: ...ERROR` | `tests/adapters/test_hw_elm_legacy.py` |
| Meeluisteren (`ATMA`, `STMA`) en stoppen met één spatie | ELM327DS ("Monitoring"), STN-uitbreidingen (OBDLink) | regels in stukjes binnen, beschadigde regels geteld, stoppen en weer hervatten | `tests/adapters/test_hw_elm_monitor.py` |
| GVRET (SavvyCAN, ESP32RET, Macchina, Flipper CAN3) | SavvyCAN `gvretserial.cpp`, ESP32RET `gvret_comm.cpp` | bootmeldingen van een ESP32 voor het eerste antwoord, eerste handshake gemist, kabel eruit midden in een bericht, 1 byte per keer, klok die terugspringt na herstart | `adapters/gvret.py`, `tests/adapters/test_hw_gvret.py` |
| ISO-TP: STmin, blokgrootte, wachten, overflow, N_Bs/N_Cr | ISO 15765-2 | de wachttijd tussen frames telt ook tussen twee blokken | `protocols/isotp.py`, `tests/protocols/test_hw_isotp_uds.py` |
| UDS: sessies, tester present, `0x78` (even geduld) met P2*, 29-bit "normal fixed addressing" (`18DA<doel><F1>`) | ISO 14229-1/-2, ISO 15765-4 | `0x78` houdt het verzoek in leven, ook meerdere keren; een lees-verzoek wordt herhaald, een schrijf-verzoek nooit | `tests/protocols/`, `tests/adapters/test_hw_elm_uds.py` |
| Bluetooth LE: diensten FFF0, FFE0, 18F0, vLinker, Nordic UART, ISSC | uitgelegd in `core/transport.py` per bron | elk profiel wordt herkend, stukjes van 20 bytes, schrijven zonder bevestiging in stukjes van de toegestane grootte, verbinding valt weg | `tests/adapters/test_hw_ble.py` |
| Poorten op macOS, Windows, Linux | pyserial 3.5-foutteksten per systeem | poort bezet, geen rechten, poort weg, Bluetooth-COM-poort reageert niet | `tests/adapters/test_hw_ports.py` |
| DoIP (diagnose via een netwerkkabel): berichten 0001, 0004 tot 0008 en 8001 tot 8003, routing activation, alive check, adresgebieden | ISO 13400-2 (openbare beschrijvingen ervan), vergeleken met de bibliotheek doipclient | onvolledige en kapotte berichten, een weigering per adres, weer verbinden; alleen leesdiensten gaan naar buiten | `adapters/doip.py`, `tests/v8_obdx/` |

## Fouten die hierbij gevonden en opgelost zijn

1. **Dubbele opstartmelding.** Sommige klonen en Bluetooth-bruggen sturen de opstartmelding met prompt twee keer. Daardoor hoorde
   elk volgend antwoord bij de vorige vraag. Nu wacht AutoCAN na de reset tot het stil is.
2. **Verkeerd antwoord op een vraag.** Een ELM327 herhaalt de vraag niet in het antwoord. Komt er een te laat antwoord binnen, dan werd
   het als antwoord op de volgende vraag getoond (bv. toerental op de plek van snelheid). Nu wordt een antwoord dat niet bij de vraag
   past weggegooid en wordt een leesvraag opnieuw gesteld; een schrijfvraag nooit.
3. **"Poort bezet" werd niet herkend.** Op Linux en macOS meldt de seriële bibliotheek `Could not exclusively lock port ...
   Resource temporarily unavailable`. Dat werd getoond als algemene fout. Nu staat er dat een ander programma de poort gebruikt.
4. **Bluetooth-poort op Windows.** Een Windows-COM-poort kan een Bluetooth-adapter zijn, en openen duurt dan tot ongeveer 10 seconden.
   De wachttijd was 8 seconden. Nu 15. Een uitgeschakelde adapter geeft nu een begrijpelijke melding in plaats van "poort bestaat niet".
5. **Protocol J1939** (`ATDPN` antwoordt `A`) werd niet herkend doordat de letter A weggehaald werd. Nu wel.
6. **Wachttijd tussen frames bij lange verzoeken.** De minimale tijd tussen twee frames (STmin) werd niet gerekend over de grens van twee
   blokken heen. Een snelle adapter kon die tijd onderschrijden. Nu wel.
7. **Bluetooth LE: ISSC/Microchip-diensten** (BM70, IS1678) hebben meerdere tekens; de algemene zoekroutine kon het verkeerde pakken. Nu
   staat dit profiel er expliciet bij.
8. **WiFi-adapter weigert verbinding.** Veel WiFi-adapters nemen maar één verbinding. De melding zegt nu dat je de telefoon-app moet sluiten.

## Oudere auto's (zonder CAN)

Ze werken in de code, via een ELM327 of STN-adapter, voor: motorwaarden (standaard-OBD), foutcodes van de motor lezen en wissen,
chassisnummer als de auto dat kent. Ze werken **niet** voor: andere modules (ABS, airbag, ...), meeluisteren, coderen, scripts die dat
nodig hebben. De app zegt dat in gewone taal bij de verbinding (`limits_nl` in de adapterinfo). De eerste verbinding via K-lijn kan
10 seconden duren. Dit is, net als de rest, niet op een echte auto uitgeprobeerd.

## Nieuwere auto's met een netwerkkabel (DoIP)

Sommige nieuwere auto's praten ook via Ethernet: pinnen 3, 11, 12 en 13 van de OBD-poort dragen dan een netwerkverbinding en pin 8 zet ze aan
(ISO 13400-4). Je hebt een kabel nodig die dat verbindt met de netwerkpoort van je computer. Kies bij Verbinden *DoIP (netwerkkabel)* en laat het adres leeg:
AutoCAN zoekt de auto zelf. Het leest modules en hun foutcodes. Er is geen CAN-verkeer om mee te lezen, en alles wat geen leesvraag is weigert AutoCAN hier,
omdat de adressen per merk verschillen en niet te zien is welke module gevaarlijk is. Nooit met een echte auto geprobeerd.

## Wat niet kan, of niet bewezen is

- **Niet getest op echte hardware**: geen enkele combinatie adapter + auto. Ook niet de Bluetooth-UUID's: FFF0, FFE0, 18F0 staan in
  openbare bronnen (zie de opmerking bij `BLE_PROFILES` in `core/transport.py`); voor vLinker en ISSC is geen openbare bron
  gecontroleerd. Een onbekende adapter valt terug op "zoek een dienst met meldingen en schrijven".
- **Extended/mixed addressing** (een extra adresbyte vooraan in het ISO-TP-frame, zoals BMW en sommige Mercedes-modules) wordt niet
  ondersteund. **VW TP 2.0** (oude VAG-auto's tot ongeveer 2008) ook niet. Een ELM327 kan dat ook niet.
- **ECU's met eigen adresparen** (veel VW/Audi, Ford: bv. `0x710` -> `0x77A`) vindt de automatische zoektocht niet: die zoekt `verzoek + 8`.
  Je kunt zo'n module wel aanspreken als je beide adressen invult.
- **Een gewone ELM327 kan geen verzoek langer dan 7 bytes sturen** (geen meerdere frames zenden). AutoCAN weigert dat met een melding. Een
  STN-chip (OBDLink) kan het wel.
- **ELM327 kan niet zenden op de FD-bus en slechts één bus.** Alleen STN-modellen met MS-CAN (OBDLink MX/EX) hebben pennen 3/11.
- **De adapter zelf bewaakt niets.** `request()` stuurt wat je vraagt. De beveiliging (kritieke berichten, noodstop, snelheid) zit in
  `autocan/session/guard.py` en geldt voor de app, de scripts en de agents.
- **Wachttijden** zijn volgens de documenten gekozen (P2 50 ms, P2* 5 s, N_Bs/N_Cr 1 s), niet gemeten op een auto. Auto's wijken af.
- **Kloon-adapters**: de herkenning (versie 1.5 bestaat niet echt, ontbrekende opdrachten) is een indicatie, geen bewijs.

## Per computer

- **macOS**: kies `/dev/cu.*`, nooit `/dev/tty.*` (die blijft hangen). Een Bluetooth-adapter eerst koppelen in Systeeminstellingen.
  Bluetooth LE: toestemming geven aan Terminal of de app onder Privacy en beveiliging. Het adres van een LE-adapter is hier een lange
  code (UUID), geen MAC-adres.
- **Windows**: een gekoppelde Bluetooth-adapter krijgt **twee** COM-poorten, "inkomend" en "uitgaand". Gebruik de uitgaande. Een
  CH340-adapter heeft een stuurprogramma nodig. Poorten boven COM9 werken. Bluetooth LE vraagt Windows 10 of nieuwer.
- **Linux**: je account moet in de groep `dialout` zitten (of `uucp`) voor `/dev/ttyUSB0`. Op sommige systemen grijpt `ModemManager` een
  nieuwe USB-seriële poort een paar seconden: wacht even of schakel het uit voor die poort. Bluetooth classic loopt via `rfcomm`.

## Eerste test op een auto: alleen kijken, niets veranderen

Doe dit op een stilstaande auto, op een rustige plek, met de handrem aan. Je gebruikt alleen **lees**-functies. Je schrijft of codeert
nergens. Stop als iets niet klopt.

Let op, eerlijk gezegd: ook "alleen lezen" is niet "niets sturen". Bij de volledige scan (stap 8) stuurt AutoCAN naar elk mogelijk
moduleadres een kort "ben je er?"-bericht (TesterPresent, `3E 00`) en daarna leesvragen aan de modules die antwoorden. Dat gaat ook
naar modules van motor, remmen en stuur. Dit bericht verandert niets in zo'n module, maar het wordt wel verstuurd, en het loopt
bewust via de adapter zelf en niet via de beveiligingslaag (`session/guard.py`): die beschermt schrijven en coderen, niet deze
zoektocht. Daar is niets van op een echte auto geprobeerd.

1. **Zonder auto**: sluit de adapter aan op de computer (USB) of koppel hem. Kies hem in *Verbinden*. De app moet melden welke adapter
   het is en of hij een kloon lijkt. Lukt dit niet: lees de melding, dat is de moeite waard om te melden.
2. **Adapter in de OBD-poort, contact uit.** Verbinden. De app moet zeggen dat de auto niet antwoordt ("Staat het contact aan?"),
   niet vastlopen. Controleer ook of de accuspanning ongeveer klopt (12 V of iets meer).
3. **Contact aan, motor uit.** Verbinden. Het protocol en de snelheid van de bus verschijnen. Noteer ze.
4. **Foutcodes lezen** (alleen lezen, niet wissen). Vergelijk met wat je dashboard of een andere app laat zien.
5. **Chassisnummer** laten lezen en vergelijken met het kenteken-/registratiebewijs.
6. **Een paar live-waarden** (toerental, snelheid, koelwater). Zet de motor aan: het toerental moet meegaan.
7. **Adapterdokter** laten lopen (Meer, Adapter). Noteer de snelheid in waarden per seconde.
8. **Pas daarna**: de volledige scan. Die stuurt het "ben je er?"-bericht naar alle moduleadressen en leesvragen naar wie antwoordt (zie boven). Op auto's vanaf ongeveer 2018 met een Security Gateway kan het zijn dat sommige modules niet
   antwoorden. Dat is normaal en geen fout van de adapter.
9. **Bluetooth-test**: loop met de telefoon of computer weg tot de verbinding wegvalt en kom terug. De app moet opnieuw verbinden
   zonder dat je iets herstart.
10. **Contact uit tijdens het lezen.** De app moet netjes melden dat de auto niet meer antwoordt en weer verder gaan als je het contact aanzet.

Wat je opschrijft (en graag terugstuurt): merk en type van de adapter, wat de melding "adapter" zegt, het gevonden protocol, of de
modules wél of niet antwoorden, en de exacte tekst van elke foutmelding. Zo wordt dit document van "nagelezen" naar "gemeten".

## Opnieuw uitvoeren

```
PLAYWRIGHT_ROOT=$HOME .venv/bin/python -m pytest tests/adapters tests/protocols tests/elm tests/raw -q -p no:cacheprovider
```
