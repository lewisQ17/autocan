# Wat gebruikers willen van OBD/CAN-apps — onderzoek voor AutoCAN v3

Datum onderzoek: 2026-11-08. Taal: NL, citaten blijven in originele taal.

## 0. Methode en betrouwbaarheid

- Bronnen die echt geopend zijn: ~25 Reddit-threads (via Exa-snippets met volledige reacties; reddit.com zelf is voor WebFetch geblokkeerd), GiuliaForums, AlfaOwner, Alfisti, FORScan-forum, Torque-forum, RaceChrono-forum, App Store-reviews van Car Scanner (50 meest recente via de iTunes-RSS), AppBrain-reviews van Torque Pro, fabrikantpagina's (AlfaOBD, Veepeak, Car Scanner).
- "Rangschikking naar frequentie" is **kwalitatief**: gebaseerd op hoe vaak een thema terugkomt in de ~25 threads, 50 App Store-reviews en ~12 forumthreads die ik las. Dit is geen statistisch representatieve steekproef. Waar ik tel, zeg ik erbij waarover.
- **Niet bevestigd / niet gevonden**: r/GiuliaQuadrifoglio (geen thread gevonden die ik kon openen), r/projectcar, FCA-forum zelf, Google Play-reviews van Car Scanner (alleen een samenvattende site, Unstar, die ik als zwak beschouw), de datum waarop Car Scanner zijn Pro-gating wijzigde.
- Aggregator-sites (Kimola, Marlvel, Unstar, "top 7 apps"-SEO-pagina's) zijn AI-gegenereerd of verkooppraat en worden hieronder alleen genoemd als zwakke ondersteuning.

## 1. Samenvatting: top 10 over alle groepen

| # | Thema | Wie | Sterkte van bewijs |
|---|---|---|---|
| 1 | **Verbinding/pairing mislukt** (BT Classic vs BLE op iOS, WiFi-adapter, app die "geen data" toont) | iedereen | zeer vaak |
| 2 | **Abonnementen en paywalls** (en updates die gratis functies dichtzetten) | iedereen | zeer vaak |
| 3 | **Nep-/kloon-ELM327** (v2.1, mist commando's, bevriest, valt weg) | iedereen, vooral Alfa/MES-gebruikers | vaak |
| 4 | **Codes/data worden niet uitgelegd** (P0420, fuel trims, "bank 1 sensor 2") | beginners | zeer vaak |
| 5 | **Generieke OBD ziet te weinig** (merkspecifieke modules, ABS, airbag, DPF, body) | allen, Giulia-eigenaars | zeer vaak |
| 6 | **Dashboards/loggen: trage updatesnelheid, rommelige UI, geen "alles op één scherm"** | enthousiasten | vaak |
| 7 | **Angst om modules te "bricken" bij coderen; vraag om backup/restore** | coders | vaak |
| 8 | **Onderhoud/abandonment** (Torque Pro "dood", updates breken dingen) | enthousiasten | vaak |
| 9 | **Reverse-engineering: DBC vinden, signalen decoderen, geen goede gratis tools** | CAN-hackers | matig |
| 10 | **Privacy/accounts, offline gebruik** | breed maar dun bewijs | zwak |

## 2. Top-frustraties (gedetailleerd)

### 2.1 Verbinding en pairing (nr. 1)

- **iOS accepteert alleen BLE (of MFi).** Car Scanner's eigen troubleshooting-pagina: "Adapters that only support classic Bluetooth will not work on iOS. With one exception: OBDLink MX+" ([carscanner.info](https://www.carscanner.info/bluetooth-troubleshooting/)). OBDTrip legt uit dat zo'n adapter "pairs, then no app can talk to it — the single most common reason an adapter 'doesn't work with iPhone'" ([obdtrip.com](https://obdtrip.com/guides/obd2-adapter-for-iphone/)). Veepeak schrijft in zijn handleiding dat je een BLE-adapter op iOS juist **niet** in Instellingen moet koppelen, maar in de app ([veepeak.com](https://veepeak.com/pages/obdcheck-ble)). Dit is een bron van eindeloze verwarring.
- **Concreet voorbeeld**: Reddit r/prius, iPhone 16 Pro Max, Veepeak: koppelt "een seconde, dan weg", Dr. Prius ziet hem niet, een WiFi-adapter weigert plots ook op iPhone terwijl Android werkt ([thread](https://www.reddit.com/r/prius/comments/1j8intx/veepeak_obdcheck_ble_not_working_with_dr_prius/)).
- **Een andere app houdt de adapter bezet**; adapter slaapt/hangt; Android-rechten (Nearby devices / locatie); verkeerde adapter gekozen omdat de koppeling op adres loopt, niet naam ([carscanner.info](https://www.carscanner.info/bluetooth-troubleshooting/)). Op Android 13+ moet "Bluetooth" in batterij-instellingen op Unrestricted ([Veepeak FAQ PDF](https://veepeak.com/cdn/shop/files/OBDCheck_BLE_FAQs_and_Troubleshooting_guide_V3.pdf?v=11518359528413762546)).
- **App Store Car Scanner, 50 laatste reviews**: 4 van 50 melden connectieproblemen ("Can't connect IOS 27.2", "Broke connection", "Connects but nothing is showing", "Can't connect to anything"); 5 van 50 zeggen dat het eerder werkte en na een update stuk is (bron: [iTunes RSS](https://itunes.apple.com/us/rss/customerreviews/page=1/id=1259933623/sortby=mostrecent/json), eigen telling).
- **Wat gebruikers dus willen**: een verbindingswizard die *zegt wat er mis is* (radio ok? adapter antwoordt? ELM geïnitialiseerd? auto antwoordt?). Axlyne beschrijft dit precies als drie aparte controles ([axlyne.com](https://axlyne.com/blog/obd2-bluetooth-vs-ble-vs-wifi)); geen enkele gevonden app doet dit als gestructureerde diagnose (niet bevestigd dat zo'n app niet bestaat).

### 2.2 Abonnementen en paywalls (nr. 2)

- **Carly**: kleine lettertjes met $150/jaar, geen annuleerknop ("forces you to open a ticket"), onverwachte verlenging (£200 voor een tool die twee keer gebruikt is), terugbetaling geweigerd ([iamcarhacker Carly-review](https://iamcarhacker.com/carly-obd-review/); commentaren zijn anekdotisch en ongeverifieerd).
- **OBDeleven / Carista**: jaarabonnement plus credits per actie; Carista-gebruikers die "$20 lifetime" kochten voelen zich bestolen door het nieuwe model; "will not buy an alternative with pay walls and credits every time" (Trustpilot + [Audizine](https://audizine.com/threads/carista-versus-obd11.1011057/), via zoekresultaat; geen volledige pagina's gelezen). Reddit r/CarTalkUK: "What's the equivalent of an OBDEleven without the subscription?" ([thread](https://www.reddit.com/r/CarTalkUK/comments/1iz201i/whats_the_equivalent_of_an_obdeleven_without_the/)); populairste antwoord daar: Torque + goedkope dongle "for one time payment".
- **OBD Auto Doctor**: twee onafhankelijke Redditors noemen het als "crippled unless I unlock Premium" ([r/CarHacking](https://www.reddit.com/r/CarHacking/comments/15kpg6g/obd2_software_that_can_readreset_codes_that_isnt/)) en "I dont want to pay a monthly subscription (like OBD Auto Doctor)" ([r/Cartalk](https://www.reddit.com/r/Cartalk/comments/b7tytq/micromechanic/)).
- **Car Scanner**: wordt juist veel geprezen voor *geen abonnement* (8 van 50 reviews noemen dat positief), maar 1-ster-review: "paywall limits new pages to 2 parameters while old pages show 12" (reviewer "jshoop", [iTunes RSS](https://itunes.apple.com/us/rss/customerreviews/page=1/id=1259933623/sortby=mostrecent/json)); "bought lifetime Pro and saw no improvement". Een aggregator zegt "sudden transition to a subscription model", maar de datum/het precieze moment is **niet bevestigd** (Kimola is AI-gegenereerd). App Store-lijst toont zowel eenmalig ($7,99 "forever") als abonnement ([listing](https://apps.apple.com/us/app/car-scanner-elm-obd2/id1259933623?l=vi)).
- **FIXD**: ~$13/maand; klachten over geweigerde annulering ([marlvel.ai](https://marlvel.ai/intel-report/utilities/com-fixdapp-fixd), zwakke bron).
- **Wat gebruikers willen**: eenmalige aankoop, geen account, niets dat bestaande functies achteraf afsluit, duidelijke vermelding vooraf. Een Redditor over de OBDLink-app: "app is free for life, unlike Carly and others" ([r/CarHacking](https://www.reddit.com/r/CarHacking/comments/1ozje2f/why_are_there_no_good_odb2_reader_programms/)). **Voor AutoCAN (lokaal, geen account) is dit een directe positionering.**

### 2.3 Nep-/kloon-ELM327 (nr. 3)

- FORScan-forum: veel "v2.1"-adapters ondersteunen "about half" van de echte ELM327-commandoset; test via `ATI` en andere AT-commando's, onbekende geven `?`; sommige klonen bevriezen bij grote antwoorden, **alleen Bluetooth**; vermogensverbruik/wegvallen bij v1.5/v2.1-BT ([forum.forscan.org](https://forum.forscan.org/viewtopic.php?p=5601), via zoeksamenvatting; de pagina zelf gaf een socket-fout bij fetch, dus **niet volledig geverifieerd**).
- CNX Software opende een nep-exemplaar: meldt zich als ELM v2.1 met firmware "TDA99 V0.34.0628C", intern bijna leeg met één onbekende 16-pins chip, vermoedelijk software-CAN, "extremely buggy" ([cnx-software.com](https://www.cnx-software.com/2022/08/27/beware-of-fake-elm327-obd-ii-bluetooth-adapters/)). Het artikel beweert **geen** veiligheidsrisico, alleen slechte werking.
- Car Scanner zelf waarschuwt: slechte adapters "can even make your car engine work unstable, often lost connection, increase time lag" en "make sure it's not marked as v.2.1" ([App Store-listing](https://apps.apple.com/us/app/car-scanner-elm-obd2/id1259933623?l=vi)); dat de motor instabiel wordt is een claim van de app-ontwikkelaar, niet onafhankelijk geverifieerd.
- **Alfa/FCA-specifiek**: AlfaOBD zegt dat klonen "may work fine with OBDII software but have issues with AlfaOBD because it uses a different diagnostic protocol"; "Interface reports NO DATA / CAN ERROR" wijst meestal op zo'n adapter ([alfaobd.com](https://alfaobd.com/)). Alfisti-gebruiker: derde ELM327-kabel besteld, "die Jule will einfach keins davon mehr akzeptieren" ([alfisti.net](https://alfisti.net/forum/thread/131535-fehlerspeicher-auslesen/)). AlfaOwner: test met de app "ELM327 Identifier" ([thread](https://www.alfaowner.com/threads/obd-reader-type.1219188/)).
- **Wat gebruikers willen**: een ingebouwde adaptercheck ("is dit een echte ELM, welke commando's ontbreken, wat betekent dat voor jouw auto") en een eerlijke adviesrij. AutoCAN ondersteunt STN/vLinker/OBDLink, dus kan dit als *feature* tonen. Een dergelijke ingebouwde check heb ik in geen enkele geteste app gevonden (**niet bevestigd dat hij niet bestaat**; Torque heeft wel workarounds in de changelog, bron [obd4.com](https://obd4.com/software/torque-pro)).

### 2.4 Onduidelijke codes (nr. 4, vooral beginners)

Zie sectie 3.

## 3. Beginners

### 3.1 Wat hen in de war brengt

Alle voorbeelden zijn echte threads, bijna allemaal met P0420, het meest voorkomende "wat betekent dit?"-geval:

1. **Live data zonder context.** "no clue what it means... they never explain it" ([r/askcarguys](https://www.reddit.com/r/askcarguys/comments/17u1cv0/can_someone_help_me_understand_this_live_data_obd/)); "I have no clue how to read diagnostics" ([r/FordFocus](https://www.reddit.com/r/FordFocus/comments/1bvc9v9/o2_sensor/)); "I got no idea what I'm looking at" over fuel trims ([r/ft86](https://www.reddit.com/r/ft86/comments/1m0bcv7/what_do_these_fuel_trims_mean/)).
2. **Jargon**: "bank 1/2", "sensor 1/2", "catalyst monitor", "STFT/LTFT", O2 vs A/F-sensor. Een reageerder antwoordt op de vraag naar "O2 sensors": "They are not O2 sensors. They are one O2 sensor and one A/F sensor" ([r/AskMechanics](https://www.reddit.com/r/AskMechanics/comments/1nguudm/help_reading_data_from_obdii/)). Een andere gebruiker kon niet vinden welke PID bij welke sensor hoort ([r/prius](https://www.reddit.com/r/prius/comments/1o58ha7/how_do_you_understand_live_engine_data_from/)).
3. **"Waarom ziet de garage meer codes dan mijn scanner?"** Torque Lite + BAFX zag alleen P0420, de garage ook P0300/P0302 ([r/MechanicAdvice](https://www.reddit.com/r/MechanicAdvice/comments/v3iqrz/why_does_the_mechanic_see_more_codes_than_my/)). Antwoord: generieke vs merkspecifieke/pending codes; geen app legde dit uit.
4. **Code = vervang onderdeel?** Een 88silverado-achtige houding ("It needs a new catalytic converter") staat tegenover genuanceerde antwoorden dat P0420 vaak een symptoom is (bv. P0171 veroorzaakt P0420, [r/AskMechanics](https://www.reddit.com/r/AskMechanics/comments/1p1cfxx/engine_code_p0171_and_p0420/)). Beginners weten niet wanneer een code *oorzaak* en wanneer *gevolg* is.
5. **Kan ik nog rijden?** Zoekresultaten tonen dat FIXD, OBDAssistant en nu OBDeleven (AI-uitleg met risiconiveau) dit als verkoopargument gebruiken ([OBDeleven](https://obdeleven.com/introducing-ai-fault-explanations); alleen via zoeksamenvatting, de pagina gaf HTTP 403). Adviezen in artikelen spreken elkaar tegen (de ene "mag door", de andere "nee"), dus een eerlijke, voorzichtige tekst is waardevol.
6. **Gebruik voor aankoopkeuring.** Een poster wil "check vehicles before purchase for any shady stuff", en dealercodes à la VCDS ([r/OBD2](https://www.reddit.com/r/OBD2/comments/19euzhy/torque_pro_or_whats_best_feedback_needed/)); readiness-monitors (I/M) en "gewist kort geleden" zijn daarvoor de truc.
7. **Welke adapter/app past?** Veel threads beginnen met "Which app/adapter?" en de antwoorden spreken elkaar tegen; de Torque-review noemt 15-20 min YouTube nodig voor een eerste dashboard ([obdadvisor.com](https://obdadvisor.com/torque-pro-review/)).

### 3.2 Wat beginners nodig hebben uitgelegd (afgeleid uit bovenstaande)

- Wat deze code *niet* zegt (P0420: "katalysator werkt onder drempel", niet "katalysator stuk").
- Wat live-waarden normaal zijn (O2 achter de kat ~0,7 V vlak, voor de kat zwiepend; fuel trims binnen ±10 %). Bron voor de normaalwaarden is een forumreactie ([r/ft86](https://www.reddit.com/r/ft86/comments/1m0bcv7/what_do_these_fuel_trims_mean/)), niet een norm; in de app als "richtwaarde" labelen.
- Of het dringend is, en wat nog te controleren valt voor je geld uitgeeft.
- Waarom de scanner andere codes ziet dan de garage.
- Waarom de adapter niet verbindt, in gewone taal.
- Positie voor AutoCAN: de bestaande "alles in gewoon Nederlands" is precies dit gat. In mijn zoekresultaten vond ik geen Nederlandstalige OBD-app met foutuitleg die expliciet als zodanig wordt genoemd (Nederlandse support: alleen "OBD2 ScanzFST" noemt NL in talenlijst; verder **niet bevestigd**; [App Store](https://apps.apple.com/nl/app/obd2-scanzfst/id1564899294)).

### 3.3 Wat beginners prijzen

Car Scanner-reviews: "Easy setup and extremely user friendly GUI display builder", "easy to understand and navigate despite my lack of in-depth knowledge", "saved a diagnostic fee", "Free and works great with a $3 ELM327 adapter". Werkt dus niet de complexiteit weg, maar *gratis start + eenvoudig*.

## 4. Enthousiasten

### 4.1 Loggen en dashboards

- **Updatesnelheid is dé klacht.** RaceChrono-forum: normaal ~50 updates/s totaal, dus ~5-6 Hz per kanaal; via ST-commando's (dynamisch gedefinieerde PID's) 17 kanalen op ~45 Hz, maar enkel op OBDLink-hardware ([racechrono.com](https://racechrono.com/forum/discussion/comment/12203/), via zoeksamenvatting). Een HP Tuners-gebruiker met OBDLink LX kreeg ~1 Hz; een ander ~5,5 Hz met 3 PID's. Een SparkFun-gebruiker haalde via `ATAT0`/`ATST` van ~400 ms naar ~10 ms per PID (alle via [zoekresultaten](https://community.sparkfun.com/t/obd-ii-uart-speed/34663)). Dit zijn anekdotes; geen benchmark gevonden. AutoCAN kan hier winnen door meetbare, getoonde samplefrequentie per kanaal ("PIDs/second", zoals Torque ook toont).
- **Alles op één scherm.** Jeep-gebruiker: JScan met "more real time/dashboard type features", batterij-SOC en lucht/brandstof samen ([jlwranglerforums](https://www.jlwranglerforums.com/forum/threads/good-obd2-app.139512/latest)). Op r/racing: RaceChrono toont alles "but not at once", gebruiker draait Torque op een tweede apparaat ([r/racing](https://www.reddit.com/r/racing/comments/4l1prm/in_search_of_the_ultimate_digital_dashboard_lap/)). Car Scanner-reviewer wil "multiple parameters of similar values on a single gauge" en standaard-plots na opname.
- **Opname/export**: CSV-export is gewaardeerd (Car Scanner-review noemt export voor AI-analyse). OBDLink-app: bij "stop" slaat het log niet op tenzij je de adapter eruit trekt ([r/CarTrackDays](https://www.reddit.com/r/CarTrackDays/comments/1sdi4j6/best_app_for_data_logging_with_odb2_scanner/)).
- **Markeer-knop tijdens het rijden**: Torque-featureverzoek "dial/button/etc... which will insert an entry in the log file ... as a marker/bookmark" voor sporadische fouten ([Torque-forum](https://torque-bhp.com/community/main-forum/feature-requests/paged/3/)). Zelfde thread: "IF, THEN, OTHERWISE", cumulatieve waarden, en het opslaan van een heel ECU-antwoord (21A08001) en dat hergebruiken in meerdere custom PID's, wat de ververssnelheid zou verhogen.
- **Custom PID's zijn pijnlijk**: handmatig CSV met Name/ModeAndPID/Equation/Header ([obd4.com](https://obd4.com/software/torque-pro)); "remember last position in extended pids file ... allow copy and paste of pids or groups".

### 4.2 Track

- De meest gegeven stack: ELM327/OBDLink + RaceChrono of TrackAddict ([r/CarTrackDays](https://www.reddit.com/r/CarTrackDays/comments/1pt5hh2/any_good_reasonably_priced_data_logger/): "Racechrono or track addict app with any Bluetooth obd reader").
- Beperking: remdruk en stuurhoek zijn geen standaard-PID's: "stuff like brake pressure and steering angle are not standardized OBD PIDs ... has to be reverse engineered" ([r/CarTrackDays](https://www.reddit.com/r/CarTrackDays/comments/1byezv0/recommendations_for_bluetooth_obd_device_and_app/)). Dus: AutoCAN's raw-CAN-pad + gedeelde DBC/signaaldefinities is relevant.
- RaceChrono-wishlist (lang, uit 2012 maar nog veelzeggend): meerdere sessies vergelijken, wrijvingscirkel, kaart die toont waar je sneller/trager bent, math-kanalen, export naar MoTeC, video met overlay ([racechrono.com](https://racechrono.com/forum/d/598-598)).
- Een dev ("WestonP", ook zelf op Reddit actief) bouwt DauntlessOBD voor hogere rate en motorsport-extended channels ([r/CarTrackDays](https://www.reddit.com/r/CarTrackDays/comments/1vdses3/obd2_reader_android_app_for_track_focused_live/)): signaal dat de markt dit mist.

### 4.3 Reverse-engineering / CAN

- **Open gereedschap ontbreekt**: "Why are there no good OBD2 reader programs?" Antwoord: OEM-specifiek, licenties, niemand schrijft het gratis ([r/CarHacking](https://www.reddit.com/r/CarHacking/comments/1ozje2f/why_are_there_no_good_odb2_reader_programms/)). Andere thread vraagt "open source ... PIDs and functions can be contributed and reversed" en krijgt "PyOBD... very rudimentary" ([thread](https://www.reddit.com/r/CarHacking/comments/1ewr1f6/freeopen_source_software_for_obdcanbus_that_is/)).
- **Gewenste kenmerken uit threads**: ELM327-ondersteuning in CAN-loggers ("If it had elm327 support it would be really nice", [r/CarHacking](https://www.reddit.com/r/CarHacking/comments/1syglq3/i_built_a_can_bus_tool_that_streams_analyzes_and/)); DBC-import + plot in browser; log bekijken op telefoon (maar "UI is very small", [thread](https://www.reddit.com/r/CarHacking/comments/1tujc7l/analysis_can_log_on_a_mobile/)); community-signaaldatabase; "man in the middle filter".
- **Realiteitscheck van ervaren leden**: "CAN is just a transport layer. The real fuckery is what is being sent"; seed/key-handshakes maken replay onvoldoende ([r/CarHacking](https://www.reddit.com/r/CarHacking/comments/1w5rs6q/reverse_engineering_obd_tools/)). Een ander: reverse-engineeren is mogelijk door unencrypted data in dongle-apps te lezen. (Dat laatste: juridisch/licentie-aspect, **niet beoordeeld**.)
- **Werkwijze die experts aanraden**: OBD2 parallel loggen als referentie; Graph/Range-views om veranderende bytes te vinden; nooit zenden tenzij zeker ([CSS Electronics](https://www.csselectronics.com/pages/can-bus-sniffer-reverse-engineering), leverancierspagina, niet neutraal).

## 5. Alfa Giulia/Stelvio-specifiek (relevant voor de eigenaar)

- **Generiek OBD ziet weinig**: een Giulia 2.2-eigenaar met Car Scanner vond geen DPF-regeneratieparameter, terwijl dezelfde adapter op een Fiat Tipo "una marea di parametri" toonde ([r/ItalyMotori](https://www.reddit.com/r/ItalyMotori/comments/1adu9wv/problema_parametri_lettore_obd/)); AlfaDPF-app wilde niet verbinden. Een GitHub-project (GiuliaTFT) toont DPF-regeneraties via ESP32 + BT-OBD2 ([github.com/anegrin/GiuliaTFT](https://github.com/anegrin/GiuliaTFT)); de specifieke PID's heb ik **niet** geverifieerd.
- **Tooling-landschap volgens eigenaars**: MultiECUScan (MES) op Windows is de favoriet ("MES - supports more modules, UI much nicer and more intuitive"; AlfaOBD "UI isn't as good, more complicated"), AlfaOBD als "excellent code reader" en op Android ([giuliaforums](https://www.giuliaforums.com/threads/alfaobd-vs-multiecuscan.54441/?tl=fr), Frans uit het origineel vertaald). Beperking: "neither AlfaOBD nor MultiECUScan are guaranteed to show relevant data for a specific model (esp. quadrifoglio)" ([giuliaforums](https://www.giuliaforums.com/threads/alfaobd-codes-proxy.71268/)).
- **Gekleurde adapterkabels** (grijs voor Giulia/Stelvio, geel voor Giulietta/MiTo, blauw/zwart) zijn verwarrend: "Adapters are usually poor quality (hair thin chinese cables)"; vLinker MS heeft ingebouwde multiplexer ([alfaobd.com](https://alfaobd.com/): "the only ELM327-compatible interface able to connect to any CAN bus used on Stellantis vehicles without colored adapters"; [giuliaforums](https://www.giuliaforums.com/threads/obdii-scanner.51916/page-2)).
- **SGW (Security Gateway) vanaf modeljaar 2018** blokkeert schrijven/wissen via de OBD-poort; lezen kan wel. "you can scan with a SGW just not clear DTCs" ([AlfaOwner](https://www.alfaowner.com/threads/swg-module.1205097/)); "Certainly one cannot reset error codes in a Giulia built with the SGW unless one has WiTech or equivalent or uses an SGW [bypass]" ([AlfaOwner 2025](https://www.alfaowner.com/threads/sgw-and-mes-on-my2023-onwards.1226044/)). MES geeft "Failed to execute" bij wissen op 500X met SGW (zelfde thread). AlfaOBD zegt "no software solution yet"; bypass moet de **tweede high-speed CAN-bus (pinnen 12/13)** ondersteunen; voor Tonale is geen bypass beschikbaar ([alfaobd.com](https://alfaobd.com/)). Bypass-installatie: "too much of a PITA"; sommige gebruikers kopen daarom een Launch met FCA-AutoAuth ([r/AlfaRomeo](https://www.reddit.com/r/AlfaRomeo/comments/1imgetm/obd_scanner_car_scan/)). Autel/Xtool: AutoAuth-abonnement, soms 12+8 adapter nodig ([giuliaforums](https://www.giuliaforums.com/threads/minimum-required-scan-tool-for-maintenance.47782/)).
- **Pijnpunten rond proxy-alignment**: na het vervangen van een module knippert de kilometerteller; "remember to save a backup beforehand"; AlfaOBD heeft proxy-backup/restore, "just have to find them in the list" ([giuliaforums](https://www.giuliaforums.com/threads/alfaobd-codes-proxy.71268/)). Een Jeep Renegade-gebruiker kon na BCM-wijziging "not drive past first gear" tot restore + proxy alignment ([Jeep Renegade forum](https://www.jeeprenegadeforum.com/threads/how-to-do-a-proxy-backup-before-you-make-any-changes-to-the-bcm-for-oem-addons.106945/)).
- **Twee ECU's op de Quadrifoglio**: een gewone adapter praat met één per keer ([AlfaOwner](https://www.alfaowner.com/threads/obd-2-scanner-for-2017-qf.1104617/), 2017, **mogelijk achterhaald**).
- **Waarom dit relevant is**: eigenaars bevestigen dat de markt versnipperd is (3-4 tools nodig) en dat ze "just reading codes and clearing faults with a minimum of faff" willen ([AlfaOwner](https://www.alfaowner.com/threads/code-reader-recommendations.1212596/)). Een eerlijke "dit kan jouw auto/adapter/SGW-situatie wél/niet"-uitleg ontbreekt overal.

## 6. Veiligheid van coderen (guarded coding)

- Zorgen: OBDeleven-gebruiker: tijdens backup voor accuregistratie crashte de app, daarna "Windows didn't work, sunroof stuck, rearview camera dead" ([r/OBDeleven](https://www.reddit.com/r/OBDeleven/comments/1nw94ci/obdeleven_ruined_my_car/); de oorzaak is niet vastgesteld, zelfverklaarde verhaal). Reageerder: "clear the codes see what starts to work".
- Wens: **backup vóór elke wijziging, restore die versie-onafhankelijk werkt** ("make sure backups can be applied irrespective of the app's version", [BimmerFest](https://www.bimmerfest.com/threads/can-coding-harm-my-car-in-any-way-carly.1409414/)); BimmerCode maakt automatisch een backup per codering, dat wordt als kwaliteitskenmerk genoemd (zelfde thread).
- Meest genoemde oorzaak van echte schade: stroomuitval tijdens schrijven, dus acculader/stabiele voeding ("this usually happens due to power", [xbimmers](https://www.xbimmers.com/forums/showthread.php?t=1550312), één ervaring); en nooit iets doen met airbag-uitvoertests of immobilizer-sleutels ([OBDeleven-forum](https://forum.obdeleven.com/thread/16295/obdeleven-bcm-coding-question)).
- Dit past op AutoCAN's "guarded coding"; de vraag is vooral: pre-flight (spanning, motor uit, back-up ok), één wijziging per keer, en terugdraaien.

## 7. Wat gebruikers waarderen (om niet te verliezen)

Uit App Store (50 reviews), Reddit en AppBrain:
- Gratis start + eenmalige Pro; geen advertenties; werkt met goedkope adapters.
- Eigen dashboardbouwer (ook offline in demo-modus), HUD, 0-100-meting, CSV-export, meerdere profielen per auto.
- Torque Pro blijft geliefd voor "good sample rate and customization" ondanks verouderde UI ([124spider.org](https://www.124spider.org/threads/is-torque-a-dead-app.32266/)), maar de reviews van 2026 zijn ronduit negatief over onderhoud ("forgotten app... no updates. Do not pay for pro", [AppBrain](https://www.appbrain.com/app/torque-pro-obd-2-car/org.prowl.torque)). Torque's eigen versie 106 liet dashboard-dials verdwijnen, hersteld in 108 ([Torque-forum](https://torque-bhp.com/community/main-forum/loast-a-lot-of-dashboard-dials-after-update-to-106/)).

## 8. Privacy en offline (zwak bewijs)

Alleen indirect: een 2026-analyse van app-reviews noemt verplichte accounts en standaard cloud-sync als privacy-trigger ([unstar.app](https://unstar.app/blog/app-privacy-complaints-what-users-say-about-data-collection-2026), zwakke bron); OBDeleven vereist een account in de app. Ik vond **geen** Reddit-thread over OBD-privacy, dus de ranking staat laag. Het lokale, accountloze karakter van AutoCAN is wel een bruikbaar verkoopargument, maar niet door gebruikers actief geëist.

## 9. Concrete wensen, gerangschikt

### Beginners
1. Verbinding die uitlegt wat er faalt, met oplossing per stap (BLE/Classic, iOS, andere app bezet, rechten).
2. Code + context in gewone taal: wat betekent dit, wat is het niet, ernst, kan ik rijden, wat controleer ik eerst (geen onderdelen-gokken).
3. Live-data met normaalbereik of "ziet er normaal uit / afwijkend".
4. Gratis/eenmalig, geen account, geen verrassende betaalmuur.
5. Waarom zie ik minder dan de garage / waarom ontbreekt mijn module? (generiek vs merkspecifiek).
6. Aankoopcontrole: readiness, recent gewist, pending codes.
7. Adapteradvies en kloon-detectie.

### Enthousiasten
1. Hoge, *getoonde* samplefrequentie; slimme batching van PID's.
2. Eén scherm met veel kanalen, meerdere waarden per meter, en bewaarde opmaak per auto.
3. Log: markeer-knop, stabiel opslaan, CSV/ander formaat, vergelijken tussen sessies.
4. Custom PID's met importeren/kopiëren/hergebruik van ECU-antwoord, en voorwaarden/formules.
5. Trackweergave: rondetijden, kaart, vergelijking, export (MoTeC e.d.).
6. Raw CAN met DBC-import, signaal-zoeker (Graph/Range-view), OBD2 als referentie, community-definities.
7. Veilige scripts (alleen-lezen standaard, schrijven met pre-flight).

### Giulia/Stelvio
1. Per module/ECU-lijst met wat wel/niet leesbaar is en waarom (SGW, tweede CAN, adapter).
2. SGW-herkenning: melden "lezen kan, wissen blokkeert door SGW" i.p.v. cryptische fouten.
3. Duidelijke DPF/regeneratie-uitleg voor de 2.2 diesel.
4. Proxy-backup/restore met uitleg, bewaren op plek buiten de telefoon.

## 10. Niet bevestigd / open vragen
- Of Car Scanner op een datum zijn gratis functies verminderde (alleen één 1-sterreview en AI-samenvatting).
- Alle Google Play-reviews (alleen derden-samenvatting en AppBrain voor Torque).
- r/GiuliaQuadrifoglio, r/projectcar, FCA-forum: niet gevonden/geopend.
- Of een bestaande app een ingebouwde kloon-test of verbindingswizard heeft.
- Welke PID's voor Giulia 2.2 DPF-regeneratie correct zijn.
- Sample-rate-cijfers zijn anekdotes zonder gecontroleerde benchmark.
- OBDeleven AI-uitleg en FORScan-clonepagina: via zoeksamenvatting, pagina's zelf niet (volledig) gelezen.
