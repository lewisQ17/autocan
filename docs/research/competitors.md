# AutoCAN v3 - concurrentie-onderzoek (feature per feature)

Datum: 2026-11-08. Methode: officiele sites, App Store/Play-listings, GitHub-READMEs, reviews en fora, via WebSearch/WebFetch/Exa. Alles wat ik niet kon bevestigen staat als **niet bevestigd**. Prijzen zijn momentopnames en verschillen per land. Reddit zelf was niet bereikbaar via de zoektools; sentiment komt van fora (Audizine, skodaforum.nl), Trustpilot-samenvattingen en reviewsites.

## 1. Samenvatting in 6 punten

1. **De markt splitst in drie kampen**: (a) generieke ELM327-apps (Torque, Car Scanner, OBD Fusion, OBD Auto Doctor, DashCommand), (b) merkspecifieke diagnose/coding (VCDS, FORScan, AlfaOBD, Multiecuscan, BimmerCode/Link, OBDeleven, Carista, Carly), (c) CAN-reverse-engineering en loggers (SavvyCAN, Cabana, CANalyzer, WiCAN, OVMS, ScanMyTesla). AutoCAN raakt alle drie, geen enkele concurrent doet dat op een lokale, adapter-onafhankelijke manier.
2. **Verdienmodel is de grootste klantklacht**: abonnementen en credits (OBDeleven, Carly) wekken wrevel. Eenmalige aankoop (VCDS in hardware, AlfaOBD $49, BimmerCode $49.99, Multiecuscan EUR 50) wordt geprezen. AutoCAN is lokaal en kan hier winnen.
3. **Niemand legt alles in gewoon Nederlands uit.** Carly (Smart Mechanic, betaald) en BlueDriver (Repair Reports) komen het dichtst bij, maar beide zijn cloud/betaald. Dit is AutoCANs duidelijkste onderscheid.
4. **Coding-veiligheid is een verkoopargument**: Carista bewaart de oorspronkelijke waarde en laat "met een tik" terugdraaien; BimmerCode maakt een backup voor het coderen; OBDeleven bewaart historie. AutoCANs "guarded coding" moet minstens dit evenaren (backup, undo, geen coderen bij lage spanning, verificatie).
5. **Dashboards/logging zijn tafelstukken**: Torque, Car Scanner, OBD Fusion en DashCommand hebben ze allemaal. Differentiatie zit in custom PIDs, CAN-monitor + DBC (Torque), sessie-analyse met video (RaceChrono, Harry's) en integraties (Home Assistant, MQTT).
6. **Open hardware/software voor CAN is sterk**: SavvyCAN (MIT), WiCAN (GPL-3.0 firmware), OVMS (licentie "Other" op GitHub, details niet bevestigd) en Cabana tonen wat power-users willen: DBC, bit-heatmaps, MQTT, formaten-import.

## 2. Featurematrix

Legenda: J = bevestigd ja, N = bevestigd nee/niet aanwezig, ~ = deels/afhankelijk van merk of plan, ? = niet bevestigd.

### 2a. Generieke OBD-apps

| Tool | Diagnose | Live data | Custom PIDs | Dashboards | Logging/export | Coding | Service | Rapporten | Profielen/garage | Cloud | Integraties | Prijsmodel |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Torque Pro (Android) | DTC lezen/wissen, DTC-database | J | J (CSV met equation + header; scripting sinds 1.12.32) | J, volledig vrij | CSV/KML, live web-upload | N | N | N | J (profielen) | web-upload eigen server/viewer | AIDL-API, telnet, Home Assistant-integratie, plugins | Eenmalig $4.95 (Play) |
| Car Scanner ELM OBD2 | DTC, freeze frame, Mode 06, readiness | J | J (extended PIDs + profielen) | J + HUD-modus | Export: niet bevestigd | ~ VAG MQB/PQ26 | ~ Hyundai/Kia | ? | J (verbindingsprofielen) | ? | CarPlay genoemd door reviews | Gratis met ads; Pro 6 mnd $3.99, 1 jaar $4.99, "Forever" $7.99 (iOS) |
| OBD Fusion | DTC, freeze frame, Mode 05/06/09, readiness per staat | J, 250+ PIDs | N (alleen via add-ons; custom PIDs niet vermeld) | J, vrije layouts | CSV, grafieken, playback | N | N | J (opslaanbaar diagnoserapport) | J (voertuigen) | iCloud/Dropbox | CarPlay, Android Auto | $9.99 + add-ons $14.99 per merk/jaar |
| OBD Auto Doctor | DTC, freeze frame, Mode 03/07/0A, O2-tests | J (gratis beperkt) | Console voor eigen commando's; custom PIDs niet vermeld | Sensor graph, grid, histogram | CSV (Premium), graph-beeld, DTC als tekst | N | ~ bi-directioneel (DPF-regeneratie) | J (DTC/freeze frame naar tekst) | ? | ? | ? | Gratis + Premium jaar/kwartaal (bedragen niet bevestigd) |
| DashCommand | DTC lezen/wissen | J, 220+ params | ? | J, DashXL-editor (Windows) | Logs + playback; export ? | N | N | N | J (vehicle manager) | N | ? | iOS-prijs/IAP niet bevestigd |
| Infocar | DTC, live | J | ? | ~ | Excel-export van ritten | N | ~ | Ritanalyse | ~ | ? | Zwaar op eigen hardware | Gratis, PRO 3/6/12 mnd ($3.99-$5.99) |
| MotorData OBD | DTC lezen/wissen, alle modules | J | N | J (18 templates) | Logs naar support | ? | ~ MIL-reset | N | N | Aparte cloud-product | ? | Gratis + IAP; bedragen niet bevestigd |

### 2b. Merkspecifiek (diagnose + coding)

| Tool | Diagnose | Live data | Custom PIDs | Dashboards | Logging/export | Coding | Service | Rapporten | Profielen | Cloud | Prijsmodel |
|---|---|---|---|---|---|---|---|---|---|---|---|
| VCDS (VAG) | Auto-Scan alle modules | J (meetwaarden + grafiek) | N | N | Logging J | J (long coding + helper) | J (basic settings, output tests, resets) | J (Auto-Scan opslaan) | ~ | N | Licentie in hardware; $199-299 (volgens obd4-profiel, niet door Ross-Tech bevestigd) |
| FORScan (Ford/Mazda) | J (alle modules) | J | ? | N | Log-scherm + opslaan txt | J (Windows, Extended License) | J (service procedures) | N | N | N | Windows gratis; Extended 2 mnd gratis, daarna 1/3 jaar betaald; Lite (mobiel) betaald |
| AlfaOBD (Stellantis) | J | J (plots) | N | ~ | ? | J (BCM, proxy alignment, sleutels) | J (DPF, service reset, ABS bleed) | N | N | N | Eenmalig $49 Android / $56.70 Windows |
| Multiecuscan (Fiat/Alfa/Lancia/...) | J | J (grafieken) | N | ~ | CSV-export, auto-opgeslagen sessielogs (Registered) | ~ | J | N | N | N | Free (demo), Registered EUR 50, Multiplexed EUR 342 bundel |
| BimmerCode | N | N | N | N | N | J (standard + Expert Mode, backup) | N | N | ~ | N | Eenmalig $49.99 (iOS) |
| BimmerLink | J (alle ECU's) | J + eigen dashboard | N | J | J (CSV-logs) | N | J (batterij, DPF, service reset, parkeerrem) | N | N | N | Eenmalig $39.99; CarPlay +$9.99 |
| OBDeleven | J | J | N | N | ? | J (coding, adaptations, One-Click Apps) | ~ | ? | ~ | Cloud-historie/account | PRO EUR 59.99/jr, ULTIMATE EUR 189.99/jr; credits 10 = EUR 1.99; eigen hardware verplicht |
| Carista | J (ABS, SRS, motor...) | J (gratis tier) | N | N | ? | J (customizations, backup + undo) | J (DPF, EPB, olie, batterij) | ? | ~ | Account vereist | Bundel EVO + 12 mnd PRO $109.99; abonnement |
| Carly | J (tot ~80 ECU's) | J (max. 6 waarden, geen grafiek in app) | N | N | N | J (BMW/MINI/VAG) | J | J (PDF per scherm) | ~ | Cloud (Smart Mechanic) | Basic $89.80 eenmalig; Premium vanaf $68.89/jr per merk; eigen adapter |
| BlueDriver | J (merkspecifiek bij sommige merken) | J | N | ~ | ? | N | ~ | J (Repair Reports) | J (garage) | J (Repair Reports) | $139.95 adapter + app, geen abonnement vermeld |

### 2c. Race, CAN-analyse, voertuigspecifiek en open source

| Tool | Diagnose | Live data | Dashboards | Logging/export | Coding | Cloud | Integraties | Licentie/prijs |
|---|---|---|---|---|---|---|---|---|
| RaceChrono Pro | N | J (via OBD-II BT/Wi-Fi) | Grafiek + kaart + video | .ODS, .NMEA, .VBO, .CSV | N | N | DIY-sensors, GoPro | Eenmalig/appstore (bedrag niet bevestigd) |
| Harry's LapTimer | N | J (OBD, GPS, sensoren) | Analyse + video | ? | N | J (delen, >11M laps online) | Externe GPS/OBD/actiecams | Drie edities (prijs niet bevestigd) |
| SavvyCAN | N (ISO-TP/UDS-scan wel) | Frames | Grafieken (meerdere vensters) | 12 bestandsformaten (o.a. CSV, CRTD, Vector, BusMaster) | N | N | GVRET, socketcan, Vector, PeakCAN | MIT, gratis |
| Cabana (comma.ai) | N | Live via panda/stream | Charts + bit-heatmap + video-sync | DBC-edit, routes | N | comma connect | opendbc, panda | Open source (licentie niet bevestigd) |
| CANalyzer/CANoe | ~ | J | J | J | N | N | CAPL, DBC/ARXML/FIBEX | Zakelijk, bedrag niet bevestigd |
| WiCAN / WiCAN Pro | via apps | AutoPID | Web-UI | SD-logging (Pro) | N | MQTT/HTTP | Home Assistant, MQTT, slcan/socketCAN, RealDash | Firmware GPL-3.0; hardware $42 / $89 |
| ScanMyTesla | Tesla | Honderden waarden | J | J (log, tripopname) | N | N | Teslalogger, CanServer genoemd | $9.99 iOS (VS), cross-platform niet mogelijk; adapter extra |
| OVMS v3 | Fouten/diagnose | J | Web-app | SD + server | N | J (eigen server/telefoon-app) | MQTT, DBC-decoder, CAN-RE-toolkit | Open source, hobbyproject, licentie "Other" |

## 3. Per tool: waar is hij uniek goed in?

**Torque Pro** - De standaard voor power-users op Android: custom PIDs via CSV (inclusief `OBD Header` per module zoals 7E0/TCM), sandbox-scripting (sinds 1.12.32), CAN-monitor met DBC-import, hybride OBD+CAN, live web-upload naar eigen server en een Home Assistant-integratie met bearer token. Eenmalig $4.95. Minus: Android-only, ontwikkeling traag (laatste Play-release 1.12.108 feb 2025), geen coding/service. Bronnen: https://play.google.com/store/apps/details?id=org.prowl.torque ; https://obd4.com/software/torque-pro ; https://www.home-assistant.io/integrations/torque ; https://torque-bhp.com/community/main-forum/torque-changelog-2/

**Car Scanner ELM OBD2** - Beste gratis instap met brede merkprofielen, custom dashboards, HUD, Mode 06, 0-100 timing, trip computer en VAG-coding (MQB/PQ26). 4.8 uit 33K ratings op iOS. Prijsmodel is onduidelijk voor gebruikers; reviewers weten niet wat gratis/Pro is (obd4: "reviewers disagree"). Bronnen: https://apps.apple.com/us/app/car-scanner-elm-obd2/id1259933623 ; https://obd4.com/software/car-scanner-elm-obd2

**OBD Fusion** - Meest "complete" generieke app met nette export: CSV, diagnoserapport, Mode 05/06/09, emissiecheck per staat, iCloud/Dropbox, CarPlay en Android Auto, desktopversie. Enhanced diagnostics als $14.99-add-ons per merkjaar. Bron: https://apps.apple.com/us/app/obd-fusion/id650684932 ; https://www.obdsoftware.net/software/obdfusion

**OBD Auto Doctor** - Cross-platform (iOS, Android, macOS, Windows), sensorgrafiek/grid/histogram en "console" voor eigen commando's, 18.000+ codes offline. Duidelijke gratis/Premium-scheiding: CSV-logging, freeze frame en wissen zitten achter Premium. Bronnen: http://www.obdautodoctor.com/pricing/ ; https://www.obdautodoctor.com/features/

**DashCommand** - Dashboard-first met prestatiemetingen (0-60, kwartmijl, vermogen) en GPS/G-meter; Palmer zegt zelf expliciet read-only, geen tuning/flashen. Bron: https://www.palmerperformance.com/products/dashcommand/iphone/index.php

**BlueDriver** - Sterkste "plain language" voor consumenten: Repair Reports "gebouwd uit miljoenen verifieerde reparaties", Mode 6, Smog Check; hardware + app $139.95. Bron: https://www.bluedriver.com/

**Carly** - Gebruikersvriendelijk coding + **Used Car Check** (leeftijd, rijgedrag, kilometerstand-manipulatie), nette PDF-export per scherm, ernst-classificatie van fouten ("Very Bad"), batterijgezondheid via 24 uur dongle. Klachten: jaarlijkse verlenging, weinig diepte buiten BMW/VAG, verbinding duurt minuten. Bronnen: https://www.tomsguide.com/vehicle-tech/carly-obd-scanner-review ; https://techteamgb.co.uk/2023/08/11/carly-review-car-scanning-coding-and-customisation-for-a-price/ ; https://www.pulscar.io/blog/carly-review

**Carista** - Coding + service in een app op 34+ merken, "revert in one tap", SFD2-ondersteuning voor 2024+ VAG. Abonnement. Bronnen: https://carista.com/ ; https://carista.com/en-us/blogs/news/bimmercode-vs-bimmerlink-vs-carista

**OBDeleven** - Snelste voor kleine coding-jobs: One-Click Apps (credits of ULTIMATE), geen laptop, wijzigingen terug te zetten via historie, eigen hardware verplicht. Prijswijziging 29 juli 2025 veroorzaakte wrevel (credits, geen gratis dagelijkse credits meer volgens forumposts). Bronnen: https://obd4.com/software/obdeleven ; https://obdadvisor.com/obdeleven-pro-vs-ultimate/ ; https://www.audizine.com/threads/obdeleven-alternatives.958665/

**VCDS** - Dieptestandaard voor VAG: Auto-Scan, meetblokken + logging, coding-helper per bit, basic settings, output tests; wiki met procedures; eenmalige aankoop met gratis updates. Alleen Windows, geen flashen (ODIS). Bron: https://obd4.com/software/vcds (community-profiel, onbevestigd door Ross-Tech; de Ross-Tech-pagina zelf gaf alleen een korte opsomming).

**FORScan** - Wat een generieke scanner niet ziet: verborgen modules, merkspecifieke DTC's, niet-OBD PIDs, tests, service, As-Built-configuratie en programmering. Het enige met een **licentiemodel dat veiligheid afdwingt**: Extended License voor gevaarlijke functies (PATS-sleutelprogrammering, module-configuratie) - de ontwikkelaar noemt expliciet dat zonder controle "een dief met laptop en ELM327 in seconden een sleutel zou programmeren". Mobiele Lite-versie bewust zonder gevaarlijke functies, want draadloos is onbetrouwbaarder en OS kan de app midden in de operatie killen. Bronnen: https://forscan.org/home.html ; https://forscan.org/faq.html ; https://forscan.org/comparsion.html ; https://www.forscan.org/forum/viewtopic.php?t=836

**AlfaOBD** - Goedkoopste diepe toegang tot Stellantis ($49 Android, $56.70 Windows, geen VIN-lock), inclusief sleutelprogrammering, proxy alignment en SGW-uitleg (2018+ vereist hardware-bypass). Gratis demo met 15 min en 4 parameters. Google Play-rating 4.3 (1.69K reviews); kritiek op onoverzichtelijke, niet-alfabetische lijsten. Bronnen: https://www.alfaobd.com/ ; https://www.alfaobd.com/download.html ; https://cartipsdaily.com/is-alfaobd-worth-it

**Multiecuscan** - Italiaanse merken; per-sessie auto-opslag, CSV-export/-import, tags in opgenomen data, meerdere grafiek-bestanden (Registered). Waarschuwt dat BT-ELM327's vaak falen bij speciale functies (PROXI, afstandsbediening) en beveelt multiplexed vLinker MS aan. Bron: https://www.multiecuscan.net/

**BimmerCode / BimmerLink** - Splitsing coderen vs diagnose in twee apps; Expert Mode, automatische backup voor het coderen, CSV-logs in BimmerLink, service (batterijregistratie, DPF, uitlaatklep, ASD-mute). Eenmalige aankoop, geen abonnement. Bronnen: https://bimmercode.app/ ; https://apps.apple.com/us/app/bimmerlink/id1065360416 ; https://bimmertalk.com/articles/bimmerlink-vs-bimmercode

**Harry's LapTimer / RaceChrono** - Sessie-analyse: laptimes, sectoren, voorspellende delta, video-overlay met data, exports (.ODS/.NMEA/.VBO/.CSV bij RaceChrono Pro), >2000 circuits. Harry's heeft een community-laag (delen, vergelijken). Bronnen: https://racechrono.com/ ; https://www.gps-laptimer.de/

**Infocar** - Rit- en rijstijlcoaching: veiligheids- en ecoscore, waarschuwingen (te snel, hard optrekken, remmen, bochten) op kaart, rijreplay, onderhoudscyclus/uitgaven, Excel-export. Optimaal met eigen dongle. Bron: https://apps.apple.com/us/app/-/id1447599519 (via WebSearch-samenvatting)

**MotorData** - 18 dashboardtemplates, uitgaven/onderhoudsstatistiek; uitgebreide merkdiagnose via betaalde plugin. Bron: https://motordata.net/en/about/features-elm

**SavvyCAN** - Referentie voor CAN-reverse-engineering: 12 logformaten (waaronder CRTD van OVMS), multi-DBC, sniffer met byte/bit-changes, meerdere grafiekvensters, DBC-editor met undo, fuzzing, UDS-scan, scripting. MIT, Qt, ~1900 sterren. Bronnen: https://github.com/collin80/SavvyCAN ; https://www.csselectronics.com/screen/page/can-bus-interface-savvycan

**Cabana (comma.ai)** - Visuele DBC-bewerking met 8x8-bitmatrix, bit-flip tracking en heatmaps, "find signal"/"find similar bits", sparklines, video-sync met rit, integratie met opendbc, live via panda. Bronnen: https://github.com/commaai/openpilot/wiki/cabana ; https://deepwiki.com/commaai/openpilot/6.1-cabana-can-analysis-tool (secundair)

**CANalyzer-stijl** - Trace/Graphics/Measurement-setup, CAPL-scripts, DBC/ARXML/FIBEX, simulatie en test. Ver buiten consumentenbereik; prijs niet bevestigd. Bron: https://edaboard.com/threads/canoe-and-cananalyzer.288500/ (forum)

**WiCAN** - Open firmware op ESP32: WiFi/BLE/USB, ELM327- en STN-emulatie, **AutoPID** met custom expressies (`B0 - 40`, bit- en bereikreferenties), periodiek naar MQTT of HTTP (`/autopid_data`), voertuigprofielen, Home Assistant, slcan/socketCAN. Pro heeft SD-logging en WireGuard. Voorwaardelijke logica ontbreekt (alleen cycli). Bronnen: https://github.com/meatpiHQ/wican-fw ; https://meatpihq.github.io/wican-fw/config/automate/usage

**ScanMyTesla** - Voertuigspecifieke decodering (Tesla S/3/X/Y): accu, aandrijving, 12V, laadstatistiek, tripopname, 0-100; gebouwd op community-gedecodeerde DBC's. Bron: https://www.scanmytesla.com/

**OVMS v3** - Voertuigmonitoring + remote control: metrics, alerts, MQTT, SD/server-logging, DBC-decoder, configureerbare OBD2-vertaler, CAN-RE-toolkit, CANopen-client, SSH en WebSocket-streaming. Hobbyproject, "USE AT OWN RISK". Bron: https://github.com/openvehicles/Open-Vehicle-Monitoring-System-3

## 4. Pijnpunten bij gebruikers (kansen voor AutoCAN)

- **Abonnement/credits**: OBDeleven (credits, Pro naar abonnement per 29 juli 2025), Carly (verlenging, "kleinste lettertjes" volgens TechteamGB), Car Scanner (onduidelijk wat Pro is). Bronnen: audizine-thread, Trustpilot-samenvatting, TechteamGB-review hierboven.
- **Hardware-lock-in**: OBDeleven en Carly werken alleen met eigen dongle; BimmerCode heeft een adapterlijst; FORScan en Multiecuscan raden ELM327-klonen af. AutoCAN's adapter-onafhankelijkheid is een troef, maar kwaliteitswaarschuwingen per adapter zijn nodig.
- **Onoverzichtelijke lijsten**: AlfaOBD (niet alfabetisch), BimmerLink zonder PID-sheet. Betere zoek- en uitleg-UI is een kans.
- **Veel Windows-only**: VCDS, FORScan, AlfaOBD, Multiecuscan; een browser-UI werkt op elk platform.
- **Onzekerheid bij schrijfacties**: bijna elke coding-tool waarschuwt voor stabiele voeding en backup; FORScan zet "gevaarlijk" bewust achter licentie en niet in mobiel.

## 5. Gaten in de markt die AutoCAN kan vullen

1. **Alles uitgelegd in begrijpelijk Nederlands** (fout, waarde, waarom, wat nu). Niemand bevestigd in NL; Carly Smart Mechanic en BlueDriver Repair Reports zijn cloud/betaald en niet NL-specifiek (niet bevestigd).
2. **Eén tool voor OBD + UDS + raw CAN + coding**, lokaal. Concurrenten dekken telkens maar een van de drie kampen.
3. **Lokale privacy**: geen account, geen cloud; Car Scanner meldt trackingidentifiers in zijn App Store-privacylabel (developer-reported).
4. **Beschermd coderen als product**: preflight (spanning, motor uit, backup), diff voor/na, one-tap revert (Carista/BimmerCode-niveau) plus FORScan-achtige risicolagen.
5. **Open exports**: CSV, CRTD, DBC, JSON, MQTT/HTTP-push in een app, vergelijkbaar met SavvyCAN-formaten en WiCAN AutoPID.
6. **Ritanalyse + rapport**: Infocar-score, OBD Fusion-/Carly-PDF, OBD Auto Doctor-tekstrapport; combineer met uitleg in gewoon Nederlands.

## 6. Must-build voor v3 (op basis van deze matrix)

| Feature | Waarom |
|---|---|
| Custom-PID-editor met expressies, init/header per ECU, en profielimport/-export (Torque CSV, WiCAN-expressies) | Torque en WiCAN tonen de vraag; formaat-compat verlaagt migratiedrempel |
| Gratis-op-de-vrije-lijn: alles lokaal, eenmalig, geen credits | Grootste klacht bij OBDeleven/Carly |
| Backup/diff/undo voor elke codingwijziging | Carista, BimmerCode, OBDeleven-historie |
| Veiligheidslagen per functie (lezen / service / coderen / programmeren) | FORScan Extended License-model |
| Rapporten (PDF/HTML) in gewoon Nederlands met ernst-label | Carly, BlueDriver, OBD Fusion |
| CAN-RE-set: bit-heatmap, find-signal, DBC-import/-export, import van SavvyCAN/CRTD/CSV | SavvyCAN, Cabana |
| MQTT/HTTP-push + Home Assistant | Torque HA, WiCAN AutoPID |
| Ritanalyse met score en GPS-kaart gekoppeld aan logs | Infocar, Torque, RaceChrono |
| Garage/profielen met adapter-gezondheidscheck | Multiecuscan/FORScan adapter-waarschuwingen |

## 7. Niet bevestigd (expliciet)

- Exacte prijzen van OBD Auto Doctor Premium, DashCommand, Harry's LapTimer, RaceChrono, MotorData, FORScan Lite en CANalyzer.
- Of Car Scanner CSV-export en rapporten heeft, en welke features precies in Pro zitten.
- Of OBDeleven CSV-/loggingexport heeft, en of Carista live-data kan loggen.
- Of OVMS en Cabana een standaard open-sourcelicentie gebruiken (GitHub meldt voor OVMS alleen "Other").
- Of DashCommand custom PIDs ondersteunt.
- Of BlueDriver gratis app-functies buiten de adapter biedt (adapter + app $139.95).
- VCDS-prijzen komen uit een community-profiel (obd4.com), niet van Ross-Tech.
- WiCAN ABRP-integratie en MQTT HA-Discovery: docs zijn tegenstrijdig, niet bevestigd.
- Reddit-discussies: zoektools gaven geen Reddit-treffers; alleen fora en reviewsites zijn gebruikt.

## 8. Bronnen (selectie)

- https://play.google.com/store/apps/details?id=org.prowl.torque
- https://apps.apple.com/us/app/car-scanner-elm-obd2/id1259933623
- https://apps.apple.com/us/app/obd-fusion/id650684932
- http://www.obdautodoctor.com/pricing/
- https://www.obdautodoctor.com/features/
- https://www.palmerperformance.com/products/dashcommand/iphone/index.php
- https://www.bluedriver.com/
- https://mycarly.com/ ; https://www.tomsguide.com/vehicle-tech/carly-obd-scanner-review
- https://carista.com/ ; https://obd4.com/software/obdeleven ; https://obd4.com/software/vcds
- https://forscan.org/comparsion.html ; https://www.forscan.org/forum/viewtopic.php?t=836
- https://www.alfaobd.com/download.html ; https://www.multiecuscan.net/
- https://bimmercode.app/ ; https://apps.apple.com/us/app/bimmerlink/id1065360416
- https://racechrono.com/ ; https://www.gps-laptimer.de/
- https://github.com/collin80/SavvyCAN ; https://github.com/commaai/openpilot/wiki/cabana
- https://github.com/meatpiHQ/wican-fw ; https://meatpihq.github.io/wican-fw/config/automate/usage
- https://www.scanmytesla.com/ ; https://github.com/openvehicles/Open-Vehicle-Monitoring-System-3
