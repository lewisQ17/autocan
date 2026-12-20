# AutoCAN v3 - Verborgen/uitgeschakelde functies per merk (research)

Datum: 2026-11-08. Methode: WebSearch, WebFetch en Exa; fora, tool-sites en GitHub geopend. Waar een pagina niet te openen was (403, 404, tollbit-redirect), staat dat erbij en is alleen het zoekfragment gebruikt. "Niet bevestigd" = geen bron gevonden of niet zelf kunnen verifiëren. Byte-waarden zijn alleen geciteerd uit de genoemde bron, niet zelf gecontroleerd op een auto.

## 0. Samenvatting (wat telt voor het ontwerp)

1. Er zijn twee soorten "features aanzetten": (a) benoemde opties in een app (BimmerCode, OBDeleven, Techstream "Customize", AlfaOBD-menu's, MES-menu's) en (b) ruwe byte/bit-edits (Alfa PROXI, VCDS long coding, Ford As-Built, BMW Expert/FDL). Soort (b) is waar de meeste fora-recepten zitten, en ook waar de meeste ongelukken gemeld worden.
2. Publieke byte-recepten bestaan voor: Alfa Giulia/Stelvio (PROXI-bytetabel), VW MK7 (VCDS/OBDeleven-lijst), BMW (BimmerCode-optielijst + Expert-mode-cheatcodes). Voor Ford alleen een methode (vergelijken van As-Built), geen complete tabel in de bronnen die ik kon openen. Voor Toyota/Hyundai/Renault/PSA/Volvo/Mercedes: geen exacte bytewaarden in publieke bronnen gevonden; wel benoemde parameters of tools.
3. Alfa Giulia: spiegel-kantelen-bij-achteruit is volgens alle oudere fora-threads geen functie. Eén thread uit aug 2025 meldt een AlfaOBD-optie met die naam, uitkomst niet bevestigd (zie 1.2).
4. PROXI-lezen: publiek gedocumenteerd is alleen de tool-route (Multiecuscan/AlfaOBD). Een UDS-DID voor PROXI heb ik nergens publiek gevonden: niet bevestigd.

---

## 1. Alfa Romeo Giulia / Stelvio (en FCA)

**Tools:** AlfaOBD (Android/Windows) en Multiecuscan (MES). AlfaOBD zegt: Giulia/Stelvio vereisen de "grey" adapter voor de tweede high-speed CAN-bus (behalve OBDKey multipin en Vgate vLinker MS), en vanaf 2018 een Security Gateway-bypass die die tweede bus ondersteunt. Bron: https://alfaobd.com/ . MES noemt vLinker MS als enige Bluetooth-interface die PROXI-alignment betrouwbaar doet (zoekfragment van multiecuscan.net; pagina zelf niet geopend). Fora: "to do proxi alignment you need wired adapter, wifi adapters won't work" (zoekfragment, MES-forum, niet individueel geverifieerd).

### 1.1 Top comfortfuncties en recepten (bron: fora, geen fabrikant)

| Functie | Recept volgens bron | Bron |
|---|---|---|
| Comfort windows (via sleutel) | PROXI byte 58, bit 1: `xxxxxx0x` uit, `xxxxxx1x` aan, daarna PROXI alignment. MES >= 4.7 heeft menu Body > CAN Setup > Adjustments. Werkt niet in alle markten; NAFTA-auto's: bit gezet maar functie werkt niet, wel na wijziging landcode naar EU met bijwerkingen (nav, comfort seat). | https://giuliatech.com/t/multiecuscan-mes-settings-for-alfa-romeo-giulia-stelvio-popular-tweaks-list/80 ; https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ ; https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 |
| Extra veeg na het sproeien (after-wipe) | byte 126, bit 5: `xx0xxxxx` = aan, `xx1xxxxx` = uit (zoals de bron het stelt), PROXI alignment nodig | giuliatech-link hierboven |
| Auto-on comfort (stoel/stuur verwarming bij remote start) | byte 78 bit 6: `x0xxxxxx` -> `x1xxxxxx`; menu-item: byte 148 bit 5: `xx0xxxxx` -> `xx1xxxxx`. Alleen NAFTA-lijst, "ETM menu item MY2021 and later" | alfaowner PROXICONFIG (rudol) |
| Spiegels automatisch inklappen (menu) | byte 146 bit 5: 0 = uit, 1 = aan. Op een MY16 werd 00 -> 20 gewijzigd. Werkt afhankelijk van BCM-software en radio-generatie. Gedrag verandert: spiegels klappen ook open bij ontgrendelen. | https://alfisti.net/forum/thread/129996-mes-4-8-menu-mirrors-auto-folding-jemand-probiert/ |
| Voorste parkeersensoren (hardware nodig: 8-kanaals module) | byte 118: 80 = alleen 4 achter, 90 = voor+achter; een andere poster: 00 -> 10 en alignment. Sommige auto's tonen dan toch niets (MY20-radio-swap) | https://www.multiecuscan.net/forum/viewtopic.php?t=7738 (via zoekresultaat; directe fetch gaf 404) |
| Gordelwaarschuwing uit | Dashboard > Instrument Panel > Adjustments, geen PROXI alignment nodig | giuliatech-link |
| TPMS-drempels | Body > RFHub > Adjustments (MES >= 4.7R3), geen alignment | giuliatech-link |
| Start-stop uit | AlfaOBD heeft "Absent/Present" onder Body / Car configuration change / Stop&Start, maar of dat werkt staat niet bevestigd in de thread; er worden alleen een adapter of tune als echte oplossingen genoemd | https://www.giuliaforums.com/threads/is-it-a-way-to-disable-stop-start-option.58065/ |
| ADAS (traffic jam/highway assist), achteruitrijcamera, auto-grootlicht, claxonbeep bij sluiten | Retrofit met hardware + byte-edits via MES; ClubAlfa-poster: er is buiten Stellantis geen volledige tabel, "tutto nelle mani dei programmatori" | https://forum.clubalfa.it/threads/installazione-traffic-jam-highway-assist-stelvio-my-2020-business.147089/page-14 |

Bytekaart (alleen wat elke byte "doet", geen waarden): TazzTham verzamelde o.a. 58 comfort windows, 59 koplampsproeiers/cornering/sleuteltype, 60 hazards bij harde rem + DRL-richtingaanwijzer, 62 verwarmde stoelen, 108 remote start/twilight/tip start, 118 parkeersensoren, 126 after-wipe/panic, 146 spiegelinklap, 148 auto-on menu, 166 ADAS-aanwezigheid, 190 DRL-menu. Bron: https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 (zoekfragment; pagina zelf niet geopend). Auteur zegt zelf dat hij "niet de details" geeft van het configureren. Needle sweep: geen Giulia-bron gevonden: niet bevestigd.

### 1.2 Spiegel kantelen bij achteruit op Giulia/Stelvio

- Oudere threads (2017 tot 2025) zeggen consequent "not a feature": https://www.giuliaforums.com/threads/passenger-mirror-tilt-in-reverse.10913/ ; https://www.giuliaforums.com/threads/noob-question-mirror-tilt-in-reverse.17521/ ; https://www.stelvioforum.com/threads/reverse-tilt-mirrors.18029/ ; https://www.giuliaforums.com/threads/change-mirrors-to-electric.67924/ ("Giulia/Stelvio never had so called tilt-in-reverse side mirrors option"). Een bijpost in dezelfde thread beweert het tegendeel ("certain trims ... have it") maar wordt direct tegengesproken ("No trims have it") en leest als generiek/AI-achtig; negeren.
- Workaround uit die threads: stoelgeheugen 2/3 met gekantelde spiegel opslaan; geheugenknoppen werken niet boven ~7 mph (stelvioforum-thread).
- Nieuw signaal: giuliaforums-tagpagina toont thread "Tilt in Reverse Mirror Option" (Rixon, 11 aug 2025, 11 reacties): "found on alfaobd this option ... same as bmw on alfaobd". Bron (alleen titel/teaser): https://www.giuliaforums.com/tags/alfaobd/ . De thread zelf zat achter een tollbit-redirect en is niet gelezen; of de optie werkt op de Giulia is **niet bevestigd**. Een thread-URL heb ik niet kunnen verifiëren.
- Ter vergelijking: op Ram wordt exact deze functie via AlfaOBD aangezet, mits "memory mirrors" (tweede connector/extra draad) aanwezig zijn; instellingen "Memory mirror passenger/driver" (deurmodule), "Tilt mirrors in reverse" (CSM-sectie), en "Mirror Tilt Distance". Bron: https://www.ramforum.com/threads/mirror-tilt-in-reverse.155679/ . Daaruit volgt voor AutoCAN: een optie in de tool-lijst bewijst niet dat de hardware het kan; de BCM-software moet het ondersteunen (de alfisti.net-thread zegt hetzelfde over spiegelinklappen).

### 1.3 PROXI lezen: wat is publiek gedocumenteerd

- Tool-route (MES), woordelijk samengevat uit https://forum.clubalfa.it/threads/installazione-traffic-jam-highway-assist-stelvio-my-2020-business.147089/page-14 : verbind, kies Elettronica centrale (Body), CAN > "Setup PROXI Alignment Procedure", verbind, op tabblad ADEGUAMENTO druk Ctrl+Alt+C, het PROXI-venster opent met hex-bytes; kopieer alles als back-up; bytes worden als hex getoond, bit-telling van rechts vanaf 0; na wijziging "PROCEDURA ALLINEAMENTO PROXY" met ELM + adapter 5 (blauw) en 6 (wit). Byte-indexbasis (0 of 1) in dit voorbeeld is niet expliciet: niet bevestigd; de bytenummers in de Giulia-lijst moeten dus op een eigen PROXI-dump geverifieerd worden.
- Een voorbeelddump (Lancia Delta, ASCII "...OUTPUT..." gevolgd door bytes) staat op https://www.multiecuscan.net/forum/viewtopic.php?t=7267 ; de Giulia-lijst zegt bytes 12-21 zijn statische ASCII `OUTPUT-SIT` (TazzTham, zie 1.1).
- PROXI-alignment voor het hele voertuig: Abrites beschrijft het als synchronisatie van BCM met andere modules (https://abrites.com/partial/fn021 via zoekfragment). NHTSA-TSB noemt "PROXI Alignment" als dealerroutine bij 2017-2019 Giulia/Stelvio: https://static.nhtsa.gov/odi/tsbs/2020/MC-10175111-9999.pdf (zoekfragment).
- UDS-DID/service voor PROXI: **niet bevestigd**, geen publieke bron gevonden. Wel algemeen FCA-UDS (Jeep Wrangler, één auteur): BCM request $620 / response $504, service 0x22 mag door de SGW, 0x2E/0x2F/0x31/0x27 worden geblokkeerd zonder AutoAuth; geen PROXI-DID. Bron: https://magikh0e.pl/pubCarHacking/uds-reads.html en https://magikh0e.pl/pubCarHacking/uds-writes.html . De generalisatie naar Giulia/Stelvio is niet bevestigd (Alfa gebruikt zijn "grey adapter"/tweede CAN-bus).

### 1.4 Risico (Alfa)
Hoog voor PROXI-writes. Gemelde incidenten: Tipo na PROXI-edit voor CarPlay: alignment faalde, auto startte niet meer (https://www.multiecuscan.net/forum/viewtopic.php?p=29016, zoekfragment; fetch 404). Giulia: AlfaOBD-misconfiguratie, BCM-fout "configuration mismatch" en knipperende odometer (https://www.giuliaforums.com/tags/alfaobd/ , teaser). Tijdens alignment "you won't be able to engage gear until ABS node has successfully passed proxi" (MES-forum, zoekfragment). Advies in bronnen: eerst volledige PROXI-dump bewaren, accu stabiel, wijzig één byte tegelijk.

---

## 2. Fiat / Jeep / Ram (AlfaOBD)
- Tool: AlfaOBD; OBDLink MX+/EX aanbevolen voor high-speed CAN op pin 6/14 plus middle-speed op 3/11 (Chrysler/Jeep/Ram vanaf ~2012, Tipo). Renegade/Compass (MP), 500X, Ducato S8 vereisen de "grey" adapter. Bron: https://alfaobd.com/ .
- Populair: Ram tilt-in-reverse (zie 1.2); DRL-instellingen (Ram "CBC Features DRL Lamp Location - DEDICATED", zoekfragment, niet overdraagbaar naar Renegade); cruise control op Renegade na PROXY alignment (anekdote, zoekfragment). Auto-fold mirrors / needle sweep voor Renegade, Compass, 500X: niet bevestigd.
- Publiek recept: alleen als optienamen in AlfaOBD, geen publieke bytetabel gevonden voor Jeep/Fiat.
- Risico: middel-hoog; SGW (vanaf MY2018) blokkeert zonder bypass (alfaobd.com).

---

## 3. VW / Audi / Skoda / Seat (VCDS, OBDeleven)
- Tools: VCDS (Ross-Tech, kabel; Long Coding Helper per byte/bit; geen Immo5 en geen online functies), OBDeleven (abonnement + Bluetooth-dongle; "one-click" apps), ODIS (dealer). Bron: https://mk7hq.co.uk/coding
- Beste publieke recepten: MK7HQ-pagina (module, byte/bit of adaptatiekanaal, MK7/7.5), garageforum-PDF en wolfeden.org. Voorbeelden, alleen zoals de bronnen stellen:
  - Passenger mirror dip: module 52 long coding byte 4 bit 2 en 3, plus module 09 (login 31347) adaptatie "Spiegelabsenkung bei Rueckwaertsfahrt" = active en menu-adaptatie active; werkt alleen met spiegelschakelaar op passagier. https://www.wolfeden.org/cars/golf-r/mods/vcds-tweaks.html ; https://garageforum.org/attachment.php?aid=9045 ; https://mk7hq.co.uk/coding
  - Spiegels inklappen bij sluiten: module 42 en 52 byte 4 bit 6; 09 "Funk Spiegelanklappen". mk7hq.co.uk/coding
  - Needle sweep: module 17 byte 1 bit 0 aan, "Staging" = Yes; opslaan met motor uit. mk7hq.co.uk/coding
  - Comfort windows (Kessy): 09 "Access control 2-Kessy Komfort oeffnen/schliessen" = active. mk7hq.co.uk/coding
  - Coming/leaving home, DRL aan/uit in menu (09, login 31347). mk7hq.co.uk/coding
  - Gordelwaarschuwing uit: module 17, login 20103, byte 0 bit 2-4 off, of adaptatie. mk7hq.co.uk/coding (met expliciete veiligheidswaarschuwing; zie onder)
- Risico: laag-middel voor comfort-bits; hoog bij ESC/ABS/ADAS/lichtwetgeving. De bron zelf waarschuwt: back-up eerst, "Turning off the seat belt warning removes a safety reminder", niet doen op verkoopauto's, Front Assist niet uitzetten, fog-lights met richtingaanwijzer en pace-car-knipperen kunnen wettelijk niet kloppen (UK), video tijdens rijden beperkt door wet. Bronnen verschillen onderling ("Sources differ"); de pagina markeert dat per rij. Veiligheidscode 31347 is een algemeen bekende login in deze lijsten.
- Kleine generieke lijsten (vag-extras.hu, gizliozellikacma.com) bevestigen enkel dat needle sweep/coming home bestaan; weinig detail, laag vertrouwen.

---

## 4. BMW / Mini (BimmerCode, E-Sys/NCS)
- Tool: BimmerCode (iOS/Android/Windows/macOS), ondersteunde adapterlijst en voertuigcheck op de site. Prijs en backup-functie staan niet op de homepage: https://bimmercode.app/ . Per chassis lijst van opties met vereisten (module), bv. F30: https://bimmercode.app/vehicles/f30/ (Video in motion op HU_CIC/NBT/NBT_EVO, "Use a backup to revert").
- Onafhankelijke optielijsten: https://bimmerbench.com/coding/g20/ (173 instellingen G20, per module/moeilijkheid, afkomstig uit BimmerCode en Carly; laat bewust veiligheidsrelevante opties weg). Populaire "Easy": lock/unlock beep, start-stop standaard uit, DRL/angel-eyes opties, folding mirrors, home lights, sport-displays.
- Expert-mode recept met exacte namen (G20): BimmerCode > BDC_Body3 > Expert > 3221 PfFesMaster > FesSportWorldMode1: SportDynamic -> SportExpert; Comfort Plus: ComfortWorldMode1 = ComfortPlus en HU_MGU FES_COMFORT_PLUS = Active e.a. Bron: https://g20.bimmerpost.com/forums/attachment.php?attachmentid=2360500&d=1594433704 (gebruiker meldt BDC laden ~5 min, tijdelijke parkeerlichtfout; sommige adapters werken niet met G20).
- Mini: BimmerCode noemt zichzelf "for BMW and MINI" (paginatitel van bimmercode.app); modelspecifieke Mini-recepten niet onderzocht: niet bevestigd.
- Lage-kwaliteitsbronnen (waarschuwing): https://forum.tempadrive.com/t/top-20-bimmercode-mods-f30-f31-complete-coding-guide en https://www.alpinamotorsports.com/bimmercode-f30-coding-guide/ bevatten generieke, mogelijk gegenereerde tekst en onbewezen claims ("do not affect warranty"). Niet als feitelijke basis gebruiken.
- Risico: laag-middel in BimmerCode (opties benoemd; ik vond geen officiële zin over backup op de homepage); hoger in Expert/FDL. Wettelijk: video-in-motion, bulb-monitoring, gordelalarm: bimmerbench laat die expres weg.

---

## 5. Mercedes
- Tools genoemd: DTS Monaco/Vediamo (dealer/engineer-niveau), OBDeleven Mercedes-coding, MBito, Carly. Voor MBito/Carly komen vergelijkingen van een concurrent: laag vertrouwen. https://mbito.app/blogs/news/mercedes-coding-the-ultimate-guide-to-unlocking-your-vehicles-hidden-features ; https://obdeleven.com/mercedes-coding (403 bij fetch, alleen zoeklijst gezien).
- Genoemde features (marketing): AMG-menu, folding mirrors. Publiek bytematig recept: niet gevonden; SCN-coding niet onderzocht: niet bevestigd. Risico: hoog, onverifieerbaar.

---

## 6. Ford (FORScan)
- Methode: As-Built data per module (.ABT), vergelijk tussen VINs, vind "perfect bits"; locatiecode zoals 720-01-02; checksum moet herberekend worden. Bron: https://forum.forscan.org/viewtopic.php?p=38168 . Voorbeelden zonder waarden: Fiesta ST bits voor auto-lights/wipers/folding mirrors in GEM (waarden niet vermeld).
- Publieke tabel: er wordt een gedeelde F-150 As-Built-spreadsheet genoemd (zoekfragment); ik heb geen gedeelde spreadsheet geopend: niet bevestigd.
- Risico: hoog bij fouten. Thread https://forum.forscan.org/viewtopic.php?p=33015 meldt: restore faalde ("backup does not work when I would restore"), PCM gelocked na dealer-reset ($800), BCM terugflashen met IDS/UCDS nodig. Back-up van As-Built bij Motorcraft bestaat (motorcraftservice.com/AsBuilt, in de thread genoemd).

---

## 7. Toyota / Lexus (Techstream)
- Tool: Techstream (dealer) met mini-VCI-kabel; menu "Customize Settings" met benoemde items (Door Lock, Security, Power Window, Lighting, ...) en een Default-knop. Bron: Scribd-fragment https://www.scribd.com/document/516526341/Techstream-Part-3 ; owner-voorbeelden op https://clublexus.com/forums/es-5th-gen-2007-2012/1024159-techstream-customizations.html (DRL uit op LS 2005, gordeltoon, ruiten omlaag met afstandsbediening) en https://clublexus.com/forums/es-6th-gen-2013-2018/735126-dealer-programmed-settings-5.html (dealer-lijst van aanpasbare opties bestaat).
- Byte-recept: geen; items zijn benoemd, waarden niet beschreven: niet bevestigd. Beschikbaarheid verschilt per model/versie (versie 13 verloor opties; Hilux heeft geen Customize).
- Risico: laag-middel (benoemde opties met reset). Sommige bronnen zijn verkopers van kabels.

---

## 8. Hyundai / Kia
- Meeste "hidden" functies zijn officiële menu-instellingen: auto-lock bij ~15 km/h, vergrendelen bij schakelen uit P, welkomstspiegel (https://ownersmanual.hyundai.com/full_webhelp/MEa/2026/en_US/ide0afeb4a3e8.html , https://ownersmanual.kia.com/docview/webhelp/Kia/eb4f9a9a-a9a9-47b7-9e8f-ab976a670538/topics/t00177.html; EV6-menu: https://www.kiaevforums.com/threads/auto-folding-mirrors-and-walking-past-there-car.755/).
- Coding: Carly en OBDeleven werkten volgens één Ceed-eigenaar niet op een 2015; de thread https://www.kiaownersclub.co.uk/threads/coding-hidden-features.83446/ beschrijft het systeem als afgesloten. Kia Stinger-thread zonder antwoorden: https://www.kiastinger.org/posts/43730/ . OBD Coding Pro-appstorebeschrijving beweert generiek dat het spiegels kan inklappen/gordelalarm uit kan, per model, niet gecontroleerd.
- Recepten (bytes): niet gevonden: niet bevestigd. Hyundai GDS: diagnose, geen bevestigde coding. Risico: onbekend, aanbevolen: lezen-only.

---

## 9. Renault / Dacia (DDT4all)
- Tool: DDT4all (open source, https://github.com/cedricp/ddt4all ; modelhandleidingen in https://github.com/dimoroz772/DDT4ALL via zoekfragment), met ELM327/OBDLink SX op Windows en een ECU-database. Support wisselt per versie (Clio 5 ontbrak in v3.0.1, https://www.github.com/cedricp/ddt4all/discussions/1087 zoekfragment).
- Parameters zijn benoemd in de ECU-definities (Korea-blog noemt o.a. GLASSHATCH_CF); concrete comfort-recepten: voorbeeldthread https://cliosport.net/threads/ddt4all-modifications.826511 (Clio Mk4), lijst niet gelezen: niet bevestigd.
- Risico: middel-hoog (volledige ECU-schrijfrechten, geen vangnet behalve eigen backup).

---

## 10. Peugeot / Citroën (Diagbox, PP2000/Lexia)
- Tool: Diagbox met Lexia/PP2000-VCI; opties onder BSI "Configuration > Manual configuration > Customer options" (forum, menu verschilt per Diagbox-versie; precieze thread-URL niet vastgepind: niet bevestigd). Lijst van "customer features" op verkoper-blog: https://lexia3-pp2000.blogspot.com/2016/05/lexia-3-pp2000-diagbox-customer-service.html (let op belang: verkoper; zegt zelf dat niet elke auto alles heeft).
- Waarschuwing van forum: sommige opties moeten op bepaalde waarden blijven; back-up BSI-configuratie en stabiele accuspanning. Bytes: niet gevonden: niet bevestigd. Risico: middel-hoog (BSI-fout = auto start niet).

---

## 11. Volvo (P3: VIDA/DiCE/VDASH)
- Voor het wijzigen van CEM-config is de CEM-PIN nodig (verwarmde stoelen, nav, stop-start verwijderen, video tijdens rijden, cruise). VDASH kan de PIN decoderen via DiCE/J2534. Bron: https://d5t5.com/article/volvo-cem-pin-code ; forum https://forum.d5t5.com/category/20/ .
- CEM-wijzigingen worden overschreven door elke VIDA-reload; de PIN-methode schendt volgens de bron de VIDA-licentie: juridisch risico. VIDA-databaseprojecten op GitHub (spnda/volvo_vida_db) genoemd, niet geopend: niet bevestigd. Concrete byte-recepten: niet gevonden. Risico: middel-hoog.

---

## 12. Tesla
- Geen OBD-coding gevonden. Service Mode is vrij vanuit het touchscreen, veiligheidsfuncties zijn uit, niet rijden (https://www.notateslaapp.com/news/2046/tesla-service-mode-how-to-access-it-and-what-it-does). Service Mode+ vereist Toolbox 3 en abonnement; prijsclaims verschillen per bron ($3.000/jaar of $500/30 dagen vs "goedkoper voor DIY"): niet bevestigd. Betaalde functies zijn volgens een zwakke bron aan VIN en server gebonden (consistent met werking, maar niet sterk bewezen). "Geheime commando's" van een webshop: niet bevestigd.
- Conclusie: voor AutoCAN alleen lezen (OBD/CAN), geen schrijf-features.

---

## 13. Implicaties voor AutoCAN v3 (veiligheid en UX)

- Elke schrijfactie: eerst volledige lezing + export van het configuratieblok (PROXI, long coding, As-Built), diff voor/na, rollbackbestand, accu-/voedingscheck, één wijziging per keer.
- Vergrendel op bron-kwaliteit: toon bij elk recept bron-URL, auto/jaar waarvoor gemeld, vertrouwensniveau ("fora, een poster", "meerdere bronnen", "fabrikant"), en of een alignment/calibratie nodig is.
- Blokkeer of ontmoedig veiligheidsfuncties (gordelalarm, ADAS, ESC, video in beweging, lichtwetgeving) of zet een expliciete extra bevestiging in plaats van een stille toggle (bronnen waarschuwen hier zelf voor).
- Alfa: PROXI-bytes zijn niet gedocumenteerd door de fabrikant; behandel de bytekaart als community-hint en vraag de gebruiker de eigen dump te vergelijken (byte-indexbasis niet zeker). Een PROXI-DID is niet publiek bevestigd; reverse-engineeren moet read-only starten (0x22) en nooit schrijven zonder volledige backup.
