# Tunen-module: ECU-onderzoek (Giulia 2.0 GME 280 pk + generiek)

Onderzoeksdatum: 2026-12-16. Regels: geen verzonnen feiten; elke claim heeft een bron-URL of staat als **onbekend**. Geen seed-key/security-access-algoritme in dit document of in de module. Harde grenzen (ingebouwd, niet configureerbaar): geen emissie-defeat (DPF/GPF/EGR/kat/O2/readiness-spoofing), geen kilometerteller, geen immobilizer/sleutel, geen VIN-wijziging.

Betrouwbaarheid: **H** = primaire/officiële bron of meerdere onafhankelijke bronnen; **M** = één redelijke bron of leveranciersbron; **L** = marketing/forum/afgeleid; **onbekend** = niet gevonden.

---

## 0. Belangrijkste correctie op de aanname

De 2.0 turbo-benzine (GME, 206 kW / 280 pk) van Giulia/Stelvio is volgens alle gevonden tuning-leveranciers een **Magneti Marelli MM10JA**, geen Bosch MED17 of MG1CS. Bosch MG1/MED17 is dus **niet** de primaire doelfamilie voor de eigenaar. De module moet ECU-familie-agnostisch zijn (zie sectie 2 t/m 5).

---

## 1. ECU Giulia 2.0 GME 280 pk en gereedschapsondersteuning

### 1.1 Welke ECU

| Feit | Bron | Conf. |
|---|---|---|
| Autotuner: "Magneti Marelli 10JA" voor Alfa Romeo Giulia 2.0 TB en Stelvio 2.0 TB; artikeldatum 25 mei 2021 | https://www.autotuner.com/blogs/news/magneti-marelli-10ja | M |
| Alientech KESS3 (Upgrade 1.86): MM10JA bench-modus voor Giulia 2.0 Turbo 8AT 147 kW, Giulia Q4 2.0 Turbo 8AT 206 kW, Stelvio Q4 147/206 kW; read, write, clone. Pagina geeft geen publicatiedatum (copyright 2026 op de pagina) | https://www.alientech-tools.com/?p=103044 | M |
| EVC-reseller-record (Stelvio 2.0T 280 pk, 2017): Marelli, build MM10JA, hardware-ID `MM10JAHW232`, software `G54310` (zoekresultaat-snippet; de pagina zelf is login-gated) | https://www.evc.de/en/product/ols/reseller/projectdetails.asp?id=23709 | L |
| Celtic Tuning noemt "Marelli MM10J" voor Giulia 2.0 TB-varianten | https://www.celtictuning.co.uk/services/alfa-romeo/giulia-2016/petrol/2-0-tb-197-bhp-2016-ECU-remap-chiptuning/request | L |
| Stellantis-TSB's voor 2023 Giulia 2.0L 280 pk (verkoopcode EC2): PCM-herprogrammering via dealer-tool wiTECH 2.0 ("Flash PCM") | https://static.nhtsa.gov/odi/tsbs/2023/MC-10236925-9999.pdf | M |
| Onderdelen-gids: ECM van de 2.0 in Giulia/Stelvio is door Magneti Marelli gemaakt | https://www.go-parts.com/garage/engine-control-module-ecm-alfa-romeo-giulia-alfa-romeo-stelvio-2017-2025 | L |

- **Eén reseller** (chiptuningreseller.com) noemt "Bosch MED17 / Marelli M10JA" voor Q4 Veloce 2.0 TB. Waarschijnlijk een mislabel; geen andere bron noemt Bosch; MG1CS wordt voor deze auto door niemand genoemd.
- **Onbekend**: of MY2023 exact dezelfde hardware/software-generatie is als de 2017-2021-records hierboven. De gevonden bronnen zijn voor 2016-2021-hardware gedateerd of ongedateerd. De module moet de ECU daarom altijd **ter plekke identificeren** (UDS DID's, zie sectie 2.3) en niet uit het modeljaar afleiden.
- **Onbekend**: processorfamilie/vendor van MM10JA (geen datasheet of teardown gevonden; de enige TriCore-vermeldingen in de zoekresultaten betroffen Bosch-dieselECU's, niet MM10JA).
- **Onbekend**: publieke onderdeelnummers (Alfa/Mopar-partnummer) voor de MY2023-ECU.

### 1.2 Lezen/schrijven: OBD of bench/boot

| Tool | Wat voor MM10JA/Giulia 2.0 | Bron | Conf. |
|---|---|---|---|
| **Autotuner** | OBD read; OBD write ("ADAPTATION REQUIRED"); bench read/write (write "ADAPTATION REQUIRED"); boot read; boot write ("ADAPTATION MIGHT BE REQUIRED"). Het artikel beschrijft de adaptatie niet. Datum 2021 | https://www.autotuner.com/blogs/news/magneti-marelli-10ja | M |
| **Alientech KESS3** | Bench-modus (read/write/clone) voor 206 kW Giulia Q4. OBD-modus voor de MM10JA is in de gevonden bron **niet** genoemd | https://www.alientech-tools.com/?p=103044 | M |
| KTAG | Eén reseller noemt "Read Method ktag" voor de 280 pk Q4-tune | https://chiptuningreseller.com/chip-tuning/cars/alfa-romeo/giulia/2016-2019/q4-veloce-20-tb/20055 | L |
| Dimsport | Nieuwsbericht "race setting files protune marelli mm10ja" (alleen titel gezien) | https://dimsport.it/en/news/race-setting-files-protune-marelli-mm10ja | L |
| Foxflash | Forumgebruiker meldt leesprobleem op 206 kW Giulia; geen antwoord in het gevonden snippet | https://mhhauto.com/Thread-Alf-Romeo-Giulia-2-0T-HW-SW?action=newpost | L |
| Magicmotorsport Flex, PCMFlash, bFlash, HPTuners | **Onbekend**: geen ondersteuning voor MM10JA gevonden in de zoekopdrachten | n.v.t. | onbekend |

Conclusie: voor MM10JA bestaan commerciële OBD- en bench/boot-routes (Autotuner, KESS3), maar de leveranciersinformatie is deels van 2021 en deels ongedateerd, en vereist voor schrijven een leverancier-specifieke "adaptatie" die niet openbaar gedocumenteerd is. **Open-source/openbare OBD-flash voor MM10JA: onbekend (niets gevonden).** De AutoCAN-module kan dus in de eerste fase realistisch: identificeren, lezen van ECU-identificatie, datalog; flashen alleen waar een openbaar gedocumenteerd, leveranciersonafhankelijk pad bestaat.

Praktisch: de eigenaar heeft de Security Gateway (SGW) gebypassed; of SGW OBD-schrijven blokkeert is in de gevonden bronnen niet gedocumenteerd (onbekend). Eurocompulsion verkoopt een kit met "gateway bypass module" voor 2018+ (https://www.centerlinealfa.com/catalog/performance-engine-tune-giulia-stelvio-20t, zoekresultaat-snippet, L). De module moet **detecteren** of SGW actief is (negatief antwoord/geen respons op diagnostische verzoeken) en dat melden; bypass-methodes worden niet geïmplementeerd of beschreven.

### 1.3 TCU (ZF 8HP)

| Feit | Bron | Conf. |
|---|---|---|
| Alientech KESS3 Upgrade 2.98 (18 maart 2026): OBD voor Bosch **ZF8HP50** TCU, Alfa Romeo Giulia en Stelvio vanaf 2016 | zoekresultaat-samenvatting; pagina-URL's: https://www.alientech-tools.com/?p=352757, https://www.alientech-tools.com/?p=352940 (de laatste bevestigt alleen Upgrade 2.99) | M |
| Alientech KESS3 Upgrade 2.99 (20 maart 2026): OBD voor Bosch **ZF8HP75** TCU, Giulia/Stelvio Quadrifoglio Verde vanaf 2016 | https://www.alientech-tools.com/?p=352940 | M |
| Autotuner: ZF 8HP Gen1/2/3-pagina's bestaan; gevonden vermeldingen betreffen FCA 3.6 V6 (8HP45), 8HP70, BMW | https://autotuner.com/blogs/news/zf-8-gen-1-2-3, https://www.autotuner.com/blogs/news/zf-8hp-gen3 | M |
| Wikipedia-tabel: Giulia (952) staat onder 8HP50, Giulia Quadrifoglio onder 8HP75 | https://en.wikipedia.org/wiki/ZF_8HP_transmission | L |

- **Onbekend**: of de MY2023 280 pk-Q4 een 8HP50 gebruikt (bron noemt "Giulia (952)" onder 8HP50 zonder motorvariant; geen ZF-document gevonden dat dit voor de 280 pk bevestigt). De module leest daarom het TCU-type uit en gebruikt geen aanname.
- Open-source TCU-flash voor 8HP: **onbekend**.

---

## 2. Generieke UDS-herprogrammeerflow (ISO 14229)

### 2.1 Wat de bronnen zeggen

Service-ID's (request/response), bevestigd door Wikipedia (https://en.wikipedia.org/wiki/Unified_Diagnostic_Services, M):

| SID | Service | Rol in flash |
|---|---|---|
| 0x10 / 0x50 | DiagnosticSessionControl | Sessiewissel (programming-sessie = sub-functie 0x02 in de gangbare praktijk) |
| 0x11 / 0x51 | ECUReset | Herstart na flashen |
| 0x27 / 0x67 | SecurityAccess | Seed/key-ontgrendeling (algoritme is OEM-specifiek; **niet** in deze module) |
| 0x31 / 0x71 | RoutineControl | Wissen, checks, e.d.; routine-ID's zijn OEM-specifiek |
| 0x34 / 0x74 | RequestDownload | Start transfer naar ECU |
| 0x35 / 0x75 | RequestUpload | Start transfer van ECU (lezen) |
| 0x36 / 0x76 | TransferData | Datablokken met blockSequenceCounter |
| 0x37 / 0x77 | RequestTransferExit | Einde transfer |
| 0x3E / 0x7E | TesterPresent | Sessie levend houden |

Typische volgorde zoals secundaire bronnen beschrijven: 0x10 02, 0x27, 0x31 01 FF00 (wissen), 0x34, 0x36 (herhaald), 0x37, 0x31 01 FF01 (controle), 0x11 01. Bronnen: https://pyudskit.readthedocs.io/en/latest/flows/programming-flow/, https://dev.to/beefedai/implementing-robust-uds-diagnostics-and-secure-ecu-flashing-2g73 (L: blogs/docs, niet de norm). NRC's die in voorbeelden terugkomen: 0x70 (upload/download not accepted), 0x73 (wrong block sequence counter).

### 2.2 Generiek versus OEM-specifiek

- **Generiek** (norm): de service-ID's, de berichtstructuur, NRC-codes, sessie-concept, TesterPresent.
- **OEM-/leverancier-specifiek** (niet in de norm; de zoekresultaten bevestigen dit alleen indirect, bron: een blog die zegt dat de volgorde "in most OEM flows" normatief is, zonder bron; mijn algemene kennis: routine-ID's zoals FF00/FF01, seed-key, adres/lengte-formaat, blokgrootte, comprimeer/encrypt-formaat, extra checks): **L/onbekend voor exacte details per merk.** De bron "Standard ECU Reprogramming" (Scribd, https://www.scribd.com/document/654048484/StandardEcuReprogrammingPart2EcuToolProgrammingInterfacesDescription) is een derde-partij-kopie; niet gecontroleerd.
- De ISO 14229-1 zelf is betaalde norm: de 2013-inhoudsopgave toont 9.2 DiagnosticSessionControl, 9.3 ECUReset, 9.4 SecurityAccess (https://standards.iteh.ai/catalog/standards/iso/ac63536f-06e8-4626-aa73-827453da54e3/iso-14229-1-2013); ANSI-preview van editie 2026 bestaat (https://webstore.ansi.org/preview-pages/ISO/preview_ISO+14229-1-2026.pdf).

### 2.3 Wat AutoCAN generiek kan doen (zonder OEM-geheimen)

Alleen read-only-identificatie (generieke services: 0x22 ReadDataByIdentifier voor identificatie-DID's). De exacte DID-lijst (F186, F187, F18A, F190, F194, F195 enz.) komt uit ISO 14229-1 annex en is hier niet verifieerbaar uit gevonden bronnen: **onbekend in dit onderzoek, uit de norm halen of via bestaande `autocan/kb/` controleren**. OEM-specifiek flashen: pluggable "flash-driver per ECU-familie", met expliciete toestemming per gebruiker; geen seed-key ingebouwd.

### 2.4 CAN FD

- ISO 15765-2:2016 laat CAN FD-payloads van 0 tot 64 byte toe en grote berichten tot 2^32-1 byte (eerdere edities: max 4095 byte). Bronnen: https://en.wikipedia.org/wiki/ISO_15765-2 (M), https://www.iso.org/standard/66574.html (H voor de 0-64 byte-formulering; editie 2016 staat als "withdrawn" vermeld, actuele edities controleren).
- Bij CAN FD begint een single frame met byte 0x00 + lengte-byte; first frame met 0x1000 + 4 byte lengte (Wikipedia CAN FD-tabel, "partly garbled" door de bron zelf, dus **L**: verifiëren in de norm, https://en.wikipedia.org/wiki/CAN_FD).
- Of de Giulia ECU's CAN FD gebruiken voor diagnose: **onbekend**. Hardware-eis voor de PCB (STM32G474 heeft FDCAN, eigen fact-check nodig tegen datasheet; niet in dit onderzoek geverifieerd).
- Aanbeveling voor AutoCAN: ISO-TP-laag parametriseren op TX_DL/RX_DL (het DIN-ToC noemt TX_DL-configuratie en RX_DL-bepaling: https://www.din.de/de/mitwirken/normenausschuesse/naautomobil/veroeffentlichungen/wdc-beuth:din21:254165057/toc-2505657/download, M), en met classical CAN (8 byte) als baseline houden.

---

## 3. Importeerbare kaartdefinitie-formaten

### 3.1 Overzicht

| Formaat | Open? | Importeerbaar? | Bron | Conf. |
|---|---|---|---|---|
| **TunerPro XDF** | XML (v5), formaat niet formeel gedocumenteerd | Ja, via XML-parsing van voorbeeldbestanden | https://www.tunerpro.net/forum3/viewtopic.php?p=13345 (forumpost: "XDF is XML in v5 and undocumented"), TunerPro-WebHelp pagina "XDF Tables" https://www.tunerpro.net/WebHelp/source/Tables.htm | M |
| **ASAP2 / A2L** (ASAM MCD-2 MC) | Standaard van ASAM, tekstgebaseerd | Ja; bibliotheken bestaan (3.2) | https://www.csselectronics.com/pages/a2l-file-asap2-intro-xcp-on-can-bus, https://www.mathworks.com/help/vnt/ug/get-started-with-a2l-files.html | M |
| **RomRaider / ECUFlash XML** | XML, gedocumenteerd | Ja | https://mailserver.romraider.com/index.php/RomRaider/EditorXMLReferenceGuide | M |
| **Damos** | Bosch-intern kaartdefinitie-/documentformaat | **Onbekend** (geen publieke specificatie gevonden) | n.v.t. | onbekend |
| **WinOLS .ols / .kp** | Propriëtair (EVC) | Alleen reverse-engineered lezer; geen officiële specificatie | https://github.com/AntoniMQ/py-ols | L |

### 3.2 TunerPro XDF (structuur zoals bronnen die geven)

- Een tabel = `XDFTABLE`-blok met `XDFAXIS`-secties voor x, y, z; elke as heeft een `MATH`-element met een `equation`-attribuut en `VAR`-placeholders (de ruwe waarde, typisch `X`). Voorbeelden van vergelijkingen: `X*.001`, `(x-35)/2.56`. Geavanceerder: VAR-entries die naar andere adressen verwijzen, functies als `ROUND`, `POW`, en per-cel `INDEX()`/`CELL()`. Bron: TunerPro-forum, https://www.tunerpro.net/forum3/viewtopic.php?p=13345 en https://www.tunerpro.net/forum3/viewtopic.php?p=13488 (M).
- TunerPro-uitleg: een tabel is een groep cellen met opzoekfunctie, 3D = twee ingangsassen + uitvoer, 2D = één as (https://www.tunerpro.net/WebHelp/source/Tables.htm, M). De pagina beschrijft het XML-formaat zelf niet.
- Exacte attribuutnamen (bv. `mmedaddress`, `mmedelementsizebits`, `mmedmajorstridebits` voor embedded data): komen uit mijn algemene kennis, **niet in de bronnen bevestigd** (de forumpagina gaf HTTP 429): onbekend tot geverifieerd tegen echte XDF-bestanden.
- Licentie van het XDF-formaat en van TunerPro-software: **onbekend** (niet gevonden). XDF-bestanden van derden hebben eigen auteursrechten. Aanbeveling: parser schrijven op basis van publieke voorbeeldbestanden en alleen lokaal, op gebruikers-aangeleverde bestanden, laden.
- EVC verkoopt een betaalde WinOLS-plug-in (OLS526) voor XDF import/export (export als "new and beta"): https://www.evc.de/en/product/ols/xdf_importer.asp (M). Dit toont XDF als bruikbare uitwisselvorm tussen WinOLS en open tools.

### 3.3 ASAP2 / A2L

Kernelementen (bron: MathWorks/CSS Electronics/Intrepid; M):
- `MEASUREMENT`: opneembare ECU-variabele (adres, record layout, conversie, grenzen).
- `CHARACTERISTIC`: kalibreerbare parameter. Typen CURVE (1D), MAP (2D), VAL_BLK, enz.
- `COMPU_METHOD`: conversieregel ruw -> fysiek; typen o.a. `RAT_FUNC` (6 coëfficiënten) en `TAB_NOINTP` met `COMPU_TAB`; bevat ook eenheid en weergaveformaat.
- `AXIS_PTS` / `AXIS_DESCR`: gedeelde ashaakjes voor meerdere kaarten.
- `RECORD_LAYOUT`: beschrijft de bytevolgorde van assen en functiewaarden in ECU-geheugen (voorbeeld: AXIS_PTS als WORD, waarden als FLOAT32_IEEE). De definitie van RECORD_LAYOUT stond **niet** letterlijk in de bronnen; uitleg is algemene kennis (L).
- Een A2L bevat geen kaartdata; die staat in het binaire bestand op het adres uit de A2L. Voor Marelli MM10JA is een publieke A2L: **onbekend** (niet gevonden; ze worden normaal door de OEM/leverancier beheerd).

Python-bibliotheken en licenties (via GitHub API en LICENSE-bestanden, 2026-12-16):

| Bibliotheek | Licentie | Opmerking | Bron | Conf. |
|---|---|---|---|---|
| `christoph2/pyA2L` (PyPI-naam `pya2ldb`) | **GPL-2.0** (repo-metadata + LICENSE begint met "GNU General Public License Version 2"); README-badge zegt "LGPL v3+" en oudere PyPI-pagina's tonen GPL: **inconsistent, LICENSE-bestand is leidend** | C++/ANTLR4-parser, SQLite-database, export naar A2L/JSON | https://github.com/christoph2/pyA2L | H (inconsistentie zelf) |
| `Sauci/pya2l` (PyPI `pya2l`) | **BSD-3-Clause** | Andere, kleinere parser; laatste push 2026-09-04 | https://github.com/Sauci/pya2l | M |
| `mrom1/a2lparser` | **GPL-3.0** | Laatste push 2024-07 | https://github.com/mrom1/a2lparser | M |
| Rust-crate `a2lfile` | **MIT OR Apache-2.0** | Lees/wijzig/schrijf A2L | https://docs.rs/crate/a2lfile/3.4.0 | M |
| `py-a2lfile` (Python-binding op a2lfile) | **Onbekend** (zoekresultaat afgekapt: "either of two licenses") | Alleen parse; CPython 3.12 | https://pypi.org/project/py-a2lfile/ | onbekend |
| `sgnes/A2l-Parser` | MIT (snippet) | Minimaal, niet de volledige grammatica | https://github.com/sgnes/A2l-Parser | L |

Advies: als AutoCAN permissief gelicenseerd wil blijven, vermijd GPL-bibliotheken (pyA2L, a2lparser) als afhankelijkheid; kies `Sauci/pya2l` (BSD), `a2lfile` (MIT/Apache) of een eigen minimale parser.

### 3.4 RomRaider/ECUFlash XML

- Structuur: root `roms`, herbruikbare `scalingbase`-elementen, per-ROM `rom`-blokken met `table`-elementen; tabellen verwijzen naar scalings op naam. Scaling-attributen: eenheid, `expression` (ruw -> fysiek), `to_byte` (terug), `format`, increments. Tabelattributen: `storagetype`, `endian`, `sizey`, `storageaddress` (hex). Bron: https://mailserver.romraider.com/index.php/RomRaider/EditorXMLReferenceGuide (de gevonden tekst was afgekapt; M).
- Waarschuwing uit een bron: een RomRaider-versie had een bug bij `storagetype`/`endian` op statische X/Y-tabellen die de binary kon beschadigen (datum onduidelijk, L).
- Definitiebestanden (`SubaruDefs` e.a.) zijn aparte repo's met aparte licenties: **onbekend**.

### 3.5 WinOLS (.ols) en .kp

- Geen officiële specificatie gevonden. Reverse-engineered lezer `py-ols` (magic number op offset 0x00, "WinOLS File"-signatuur op 0x04, versie als u16 op 0x10; versie 250 gebruikt een ouder marker-gebaseerd layout; .kp zou big-endian zijn): https://github.com/AntoniMQ/py-ols (L, niet geverifieerd tegen echte bestanden; licentie niet gecontroleerd: onbekend).
- Haalbaarheid import: **niet aanbevolen als kernpad**. Pad via export uit WinOLS naar bin + XDF of A2L (EVC-plug-in is betaald). Gebruikers die WinOLS hebben kunnen daarheen exporteren.

---

## 4. Open-source referentieprojecten

| Project | Wat het doet | Licentie | Bron | Conf. |
|---|---|---|---|---|
| **bri3d/VW_Flash** | CLI + GUI voor herprogrammeren van VW AG-ECU's over ISO-TP/UDS (Simos18.1/6/10, DQ250/DQ381, Haldex Gen5); checksums corrigeren (applicatie- + kalibratieblokken), encryptie/compressie, ODX/FRF-extractors; interfaces Macchina A0, Tactrix OpenPort, SocketCAN. Bevat RSA-bypass-patches voor Simos18. Seed-key staat in aparte repo (`sa2-seed-key`) | **BSD 2-Clause** (LICENSE-header gecontroleerd; GitHub API zegt NOASSERTION) | https://github.com/bri3d/VW_Flash | H |
| **RomRaider** | Gratis open-source tuning-suite (Java) voor Subaru-ECU's: tabellen bekijken/editen, datalogging; XML-definities | **GPL-2.0** | https://github.com/RomRaider/RomRaider | H |
| **commaai/opendbc** | Python-API voor auto's; DBC-bestanden, CAN-parsing, car-interface en safety-firmware (panda). Panda start in SAFETY_SILENT; verzenden pas na gekozen safety-modus; releasefirmware blokkeert o.a. SAFETY_ALLOUTPUT | **MIT** | https://github.com/commaai/opendbc | H |
| **TunerPro** | Freeware-tuning-GUI met XDF/ADX-definities; broncode/licentie: **onbekend** | onbekend | https://www.tunerpro.net/ | onbekend |
| **ecuflash-defs** | EcuFlash-XML-definities (Subaru/Nissan/Mitsubishi) in diverse community-repo's | per repo; **onbekend** | https://github.com/RomRaider/SubaruDefs | onbekend |

Design-les die uit opendbc direct overneembaar is: safety-modi met "default stil/read-only" en expliciete opt-in voor schrijven; dat past bij AutoCAN's "read-only by default" (docs/ARCHITECTURE.md).

---

## 5. Checksums en handtekeningen (generiek)

- EVC (WinOLS-maker): RSA-gebruik in ECU's is de laatste jaren toegenomen; eenvoudige checksum-correctie werkt niet waar RSA gebruikt wordt; WinOLS heeft een "Change RSA key"-optie; sommige ECU's zijn helemaal niet tunebaar. Bron: https://www.evc.de:443/en/service/q1304.asp (M).
- Bosch MEDC17-tools beschrijven meerdere checksum-algoritmes (CRC32, ADD32, ADD16) en tools claimen "RSA check off" via gepatchte firmware: https://github.com/ConnorHowell/medc17-checksum-tool (spiegel gh.r-mj.com; L: niet onafhankelijk geverifieerd), https://chipsoft.com.ua/download/docs/EN_Module_%5B51%5D_Bosch_MEDC17_-_Bench.pdf (L, leverancierdoc).
- Abrites: Bosch MG1/MD1 gemaakt vanaf ~2020 hebben een vergrendelde bootloader (CSM + Secure Boot); eerdere units zijn doorgaans bench/OBD leesbaar en schrijfbaar; ontgrendeldiensten van FEMTO/Autotuner bestaan: https://abrites.com/blog/bosch-mg1-md1-ecus-mysteries-myths-and-legends (L/M, leverancierseigen claim).
- Details van Marelli MM10JA-checksums/handtekeningen: **onbekend** (niets publiek gevonden).
- Publiek en reproduceerbaar: de bestaande open-source implementaties (VW_Flash) tonen dat checksums/CRC's per blok in kalibratie- en applicatiegebied nodig zijn; AutoCAN's module hoort een **pluggable checksum-trait per ECU-familie** te hebben met CRC32/ADD16/ADD32-bouwstenen, en **weigert te schrijven als geen verifieerbare checksum-implementatie voor die ECU bestaat** (geen "blind" flashen). RSA-bypass of key-omzeiling wordt niet geïmplementeerd.

---

## 6. Veilig tunen: benzine-turbo, brandstofverbruik, levensduur

Waarschuwing over bronkwaliteit: voor numerieke grenswaarden (klopterugname in graden, lambda-doelen, IAT-limieten, overshoot) is **geen primaire/OEM-bron gevonden**. Onderstaand zijn de gevonden bronnen vooral forum, patent en conferentiepapers; getallen zijn dus indicatief (L) en moeten per motor met klop-/lambda-/EGT-logging worden gevalideerd. De module hoort geen "universele grenswaarden" te hardcoden, maar per profiel **relatieve delta-limieten ten opzichte van de ingelezen stock-kalibratie** te gebruiken.

### 6.1 Veiligheidsprincipes (gevonden)

| Onderwerp | Bevinding | Bron | Conf. |
|---|---|---|---|
| Lambda bij WOT | Forumconsensus: niet armer dan ~0,80 lambda bij vol gas; sommigen draaien 0,76; optimum motorafhankelijk (0,80-0,90 genoemd) | https://www.hpacademy.com/forum/ (zoekresultaat "knock limited engine..." en AFR-forum), https://hpacademy.com/forum/understanding-afr/show/effect-on-exhaust-gas-temperature | L |
| Klopbescherming | Hogere boost vereist agressievere ontsteking-terugname; ECU-klopregeling beperkt zich doorgaans tot ontstekingsterugname (niet boostverlaging), werkt weinig als timing al zacht staat | https://www.hpacademy.com/forum/general-tuning-discussion/show/knock-limited-engine-high-boost-low-timing-or-vice-versa/ | L |
| Terugname -> uitlaattemperatuur/boost | Ontsteking-terugname verhoogt uitlaatenergie en kan boost doen stijgen | idem | L |
| Inlaattemperatuur (IAT) | Timing mag per IAT zo ver als klopvrij mogelijk (patent); IAT-correctie loont bij lange pulls (forum) | https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/4389994 (patent), HPA-forum | L |
| Uitlaattemperatuur | Patent: boost verlagen bij gevaarlijk hoge uitlaatgastemperatuur | https://data.epo.org/publication-server/rest/v1.2/patents/EP0078054NWA2/document.pdf | L |
| Verificatie | Kort WOT, direct afzetten, bougies inspecteren (forum); betere route: klop-, wideband- en EGT-logging | HPA-forum | L |
| LSPI (low-speed pre-ignition) bij TGDI | Meerdere SAE-studies: oliedruppels uit de zuigerspleet en brandstof-wandfilm, oliechemie (calcium), polyaromaten in brandstof; mitigatie: API SP-olie (mei 2020), split-injectie, hardware | https://saemobilus.sae.org/content/2022-28-0023/, https://saemobilus.sae.org/content/2016-01-0698, https://saemobilus.sae.org/content/2012-01-1615 | M |

Gevolg voor profielen: het "meer koppel/pk"-profiel moet bij laag toerental/hoge last (LSPI-gebied) **niet** extra koppel toevoegen, en moet API SP-olie als aanbeveling tonen. (Eigen afleiding uit bovenstaande bronnen, geen bron zegt dit expliciet voor Giulia: L.)

### 6.2 Koppelgrens aandrijflijn (ZF 8HP)

Wikipedia-tabel "Max. torque" (let op: dit is geen ZF-document; kolom heet "Max. torque", niet "input torque"): https://en.wikipedia.org/wiki/ZF_8HP_transmission (L)

| Variant | Benzine (Nm) | Diesel (Nm) |
|---|---|---|
| 8HP45 | 450 | 500 |
| 8HP50 | 500 | 500 |
| 8HP55 / 65 | 650 | 650 |
| 8HP70 | 700 | 700 |
| 8HP75 | 700 | 740 |
| 8HP90 | 900 | 1000 |

- Giulia 2.0 280 pk: 400 Nm, 206 kW, 1995 cc (https://www.auto-data.net/en/alfa-romeo-giulia-952-facelift-2022-2.0-turbo-280hp-q4-automatic-47327, M; ADAC bevestigt 206 kW/280 PS: https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/alfa-romeo/giulia/952-facelift/338265/).
- Marge bij 8HP50 (500 Nm) t.o.v. 400 Nm stock: 100 Nm (25%) op papier. Dat is een **bovengrens op papier**, niet een veilige tuninggrens (koppeling en Q4-aandrijflijn zijn andere schakels; hun limieten zijn **onbekend**). Voorstel profielinstelling: standaard maximaal +10-15% koppel boven stock en een harde absolute plafondwaarde per TCU-variant die de gebruiker niet in de UI kan overschrijven zonder expliciete bevestiging. Dit zijn **voorstellen**, niet bronwaarden.
- ZF-officiële koppelcijfers: wel ZF-aftermarket-PDF's gevonden (https://aftermarket.zf.com/app/controller/ti/download/Binary/ef1782ec-846c-11ee-a2fd-00505690da53.pdf e.a.) maar niet uitgelezen; de Rennlist-datasheet voor 8HP45 geeft 450 Nm, max 500 Nm. Primaire ZF-cijfers voor 8HP50/75: **onbekend** tot die PDF's gelezen zijn.

### 6.3 Brandstofbesparing: hefbomen en realistische winst

- Peer-reviewed richting (turbo-GDI, deellast): Miller-cyclus verbetert deellast-verbruik via lagere pompverliezen, ~1,5% vermogensverlies op vollast (https://doaj.org/article/0f4dff20765a4825b3c348d33e9e3e80, M). Dit is **hardware/VVT-strategie**, geen simpele remap-hefboom.
- Ontstekingsstrategie deellast: zo ver mogelijk vroeg voor laagste BSFC met lichte klop toegestaan (Pan et al. 2020, Energies: https://www.mdpi.com/1996-1073/13/6/1500, M). Opmerking: "met lichte klop" is wetenschappelijk, maar voor een straatmotor is dat te riskant; profiel "zuinig" moet klopmarge houden (eigen afleiding).
- Vroege inlaatklepsluiting + hoge compressie: tot 11% minder verbruik bij downsized motor (promotieonderzoek Brunel, 2018: https://bura.brunel.ac.uk/handle/2438/16807, L). Weer: hardware.
- Reële remap-winst: **geen onafhankelijke test gevonden** (geen ADAC/TÜV-resultaten in de zoekopdracht). Tuner-claims: 9% eigen test, "tot 20%" marketing (https://viezu.com/blog/performance-remap-vs-economy-remap/, L); een werkplaats noemt 5-15% voor moderne diesels en minder voor benzine (https://bobsmechanicalrepairs.co.uk/ask-a-mechanic/how-much-mpg-can-i-gain-from-a-remap, L); een Amerikaanse werkplaats: verwacht "mid-single-digit" en gebruik A-B-A-tests over meerdere tankvullingen (https://tpautorepair.net/do-fuel-economy-remaps-work/, L); winsten van 1-2% verdwijnen in meetruis (https://www.truckinginfo.com/articles/fuel-economy-testing-are-the-gains-too-small-to-see, L).
- Conclusie voor de app: toon voor "zuinig" geen beloofd percentage; geef een **meetmethode** (A-B-A, zelfde route, brandstofverbruik uit gemeten injectie of tankgegevens, niet uit de OBD-"verbruik" die aanneemt dat lambda=stoich) en toon de gemeten delta. De OBD-meter-opmerking komt van een forumgebruiker (L) in de gevonden bron.

Algemene hefbomen (alleen als *categorie*, zonder gevonden bron voor de Giulia-ECU; waarden zijn per ECU onbekend): deellast-ontsteking, turbo-/boostdruk bij deellast, toerental-schakelpunten van de TCU, koppelbegrenzing in lage toerenzone, koelstrategie. Alles wat emissie-gerelateerde regelingen raakt (lambda 1 in deellast, EGR, kat-opwarmen, GPF) valt onder harde grens en wordt niet aangeboden.

### 6.4 Levensduur

- Gebaseerd op sectie 6.1: LSPI-risico beperken (API SP-olie, niet meer koppel laag in toeren), klopmarge en IAT-correctie behouden, boost-overshoot en uitlaattemperatuur met logging bewaken, verversintervallen niet verlengen. Bronnen zoals hierboven; een Giulia-specifieke betrouwbaarheidsbron (bijv. gedocumenteerde motorschades bij +30 pk) is **onbekend**.
- Datalog-gezondheid (module): klopbaan, lambda-afwijking WOT, IAT, boost-doel vs. werkelijk, uitlaattemperatuur indien beschikbaar; alleen **relatief tegen de eigen stock-log** vergelijken (geen bron voor absolute drempels).

---

## 7. Juridisch: België/EU

**Disclaimer**: geen juridisch advies; consumentenbronnen zijn niet de wettekst en spreken elkaar deels tegen.

| Onderwerp | Bevinding | Bron | Conf. |
|---|---|---|---|
| EU-regel defeat device | Verordening (EG) 715/2007 art. 3(10) definieert "defeat device" (ontwerpelement dat temperatuur, snelheid, toerental, versnelling, spruitstukvacuüm e.d. waarneemt om de werking van emissiebeheersing te activeren/moduleren/vertragen/deactiveren en de effectiviteit vermindert). Art. 5(2): gebruik van defeat devices die de effectiviteit van emissiebeheersing verminderen is verboden, met uitzonderingen (a) bescherming van de motor tegen schade/ongeval en veilig voertuiggebruik, (b) alleen bij motorstart, (c) voorwaarden zitten in de testprocedures | https://www.legislation.gov.uk/eur/2007/715/article/5/data.html en https://www.legislation.gov.uk/eur/2007/715/article/3/data.html (UK-versies van de EU-tekst; EUR-Lex niet geopend) | M |
| Verordening (EU) 2018/858 | Is de typegoedkeuringsverordening; art. 3 = definities. **Welk artikel precies het manipulatieverbod voor eindgebruikers/werkplaatsen bevat: niet geverifieerd** (artikel 5 heet "Technical requirements"; de premisse "art. 5 verbiedt defeat devices" kon niet bevestigd worden). Alleen 715/2007 art. 3(10)/5(2) zijn geverifieerd | https://legislation.gov.uk/eur/2018/858/article/3/adopted en https://eur-lex.europa.eu/eli/reg/2018/858/2021-09-26 (inhoud niet gelezen) | onbekend |
| Federatie FEBIAC (Belgische autosector) | Onder-de-motorkap-wijzigingen zijn strenger dan uiterlijke; de auto moet overeenstemmen met het Europese Certificaat van Overeenstemming; "no power gain is tolerated, unless it is validated by the manufacturer itself"; elke wijziging leidt tot een tuningverslag (EUR 8,40); informeer de verzekeraar, anders mogelijk geen dekking; garantie vervalt waarschijnlijk | https://febiac.be/en/article/tuning-what-is-allowed | M |
| Vlaamse overheid, tuning-onderdelen | Validatieattest voor niet-originele onderdelen bij Departement Mobiliteit en Openbare Werken (EUR 118, per voertuig); wettelijk kader: Ministeriële Omzendbrief betreffende sommige verbouwde voertuigen (cat. M1) van 12 maart 2010; elke nieuwe aanpassing moet aan het keuringscentrum gemeld worden. De pagina behandelt **geen ECU-software/vermogen** | https://www.vlaanderen.be/mobiliteit-en-openbare-werken/auto-en-motor/tuning-van-voertuigen-in-belgie/autotuning-van-onderdelen-wat-mag | M |
| Vlaamse overheid, verbouwen | "Elk voertuig dat op de openbare weg rijdt, moet in orde zijn met de Europese wetgeving"; bij verbouwing: goedkeuring aanvragen en technisch laten keuren; vermogenswijzigingen worden op deze pagina niet genoemd | https://www.vlaanderen.be/uw-voertuig-verbouwen-of-wijzigen | M |
| AutoScout24 (consumentenbron) | Chiptuning zelf niet strafbaar, maar op de openbare weg rijden na tuning "zonder nieuw gelijkvormigheidsattest of aangepast verzekeringsbewijs" is illegaal; een nieuw homologatie-attest via de importeur is "in de praktijk onmogelijk"; keuring kijkt naar emissies/technische staat, kan afkeuren; software die vóór de keuring terugzet naar stock is een "grijze zone" en kan "frauduleus" zijn; verzekeraar melden. De bron is zelf inconsistent (zegt "niet straatlegaal") | https://www.autoscout24.be/nl/informeren/advies/autotechnologie/chiptuning-in-belgie | L |
| GOCA/keuring | GOCA specifiek voor ECU-remap: **geen bron gevonden**. De gevonden Vlaamse pagina's over GOCA gaan over verlagingsonderdelen. Periodieke keuring is gewestelijke bevoegdheid; Brussel heeft sinds juli 2022 deeltjestellers in keuringscentra; Vlaams beleidsdocument noemt overleg met federale overheid over garages die manipulatie-instrumenten (roetfilter, chiptuning, AdBlue) adverteren | https://be.brussels/nl/transport-mobiliteit/rijbewijs-en-kentekenbewijs/technische-keuring, https://vmm.vlaanderen.be/beleid/luchtbeleid/maatregelen-transport/hoe-gaan-we-emissiefraude-in-het-verkeer-aanpakken/juridisch-en-beleidsstrategisch-onderzoek-nederlands/@@download/attachment | M |
| Aanbieders | "Racing Competition only, not legal for highway use" op het productlabel van een 280 pk-Giulia-flash | https://vividracing.com/vr-tuned-ecu-flash-tune-alfa-romeo-giulia-20l-turbo-280hp-p-152411867.html | L |

**Samenvatting juridisch voor het product**:
1. De harde grenzen (geen emissie-defeat) volgen direct uit de EU-regel (715/2007 art. 5(2)); dat is geverifieerd.
2. Voor vermogen/koppelverhoging op de openbare weg wijzen de Belgische bronnen (FEBIAC, AutoScout24) op een afwijking van de typegoedkeuring en verzekeringsmelding; de exacte wettelijke grondslag (KB/artikel) is **niet gevonden**: onbekend.
3. Productvoorstel: een eenmalige, niet-overslaanbare mededeling in de UI bij elk schrijf- of profielgebruik (verzekeraar informeren, gelijkvormigheid/keuring, aansprakelijkheid bij de gebruiker, "alleen circuit/privégrond tenzij gehomologeerd"), en een exportbare wijzigingslog (alle gewijzigde kaarten + checksums) voor het keuringscentrum.

---

## 8. Consequenties voor de AutoCAN-architectuur (afleiding uit bovenstaande)

- **ECU-familie-agnostisch**: plug-ins per familie voor identificatie, checksum, flash-driver; MM10JA (Marelli) is de eerste doelgroep voor de eigenaar; Bosch MED17/MG1 en VAG-voorbeelden dienen als referentie.
- **Kaartdefinities**: eerst XDF en RomRaider-XML (lichtgewicht, XML) + A2L via een permissieve bibliotheek; WinOLS alleen via export.
- **Ladders van gevaar**: read-only datalog/identificatie standaard -> kaartweergave lokaal -> profielen als diff op een geïmporteerde binary -> flashen alleen met geverifieerde checksum-plug-in, back-up van de originele inhoud (read vóór write), en terugschrijven-verifiëren.
- **Altijd stock-backup afdwingen** vóór elke write, zelfde als de commerciële tools ("back to stock"-functie bij Autotuner voor BMW ZF: https://www.autotuner.com/blogs/news/bmw-fg-series, L).
- **Niet bouwen**: seed-key, RSA-bypass, SGW-bypass, emissiebeïnvloeding, kilometerteller, sleutel/immobilizer, VIN.

---

## 9. Openstaande onbekenden (om te vullen met eigen metingen of de norm)

1. Exacte ECU-hardware en softwarelabels van MY2023 Giulia 280 pk (lees UDS-identificatie-DID's uit de eigen auto).
2. Of de ECU CAN of CAN FD gebruikt op de diagnosepoort, en of ISO-TP-parameters (blokgrootte, STmin) afwijken.
3. Marelli MM10JA: processorfamilie, checksum-/handtekeningschema, publiek flash-protocol.
4. ZF-officiële maximale koppels per variant en of de 280 pk-Q4 een 8HP50 heeft.
5. Limieten van de rest van de aandrijflijn (koppeling, differentieel, Q4-transfer).
6. Exacte Belgische wettelijke grondslag voor vermogenswijziging (KB, art.), en behandeling door GOCA/keuring van ECU-software.
7. Licenties van XDF, TunerPro, `py-a2lfile` en definitierepo's.
8. Exacte XDF-attribuutnamen (te verifiëren met echte bestanden).
