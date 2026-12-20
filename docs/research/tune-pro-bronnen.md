
## Editor (autocan/tune/pro/editor*.py, web/js/screens/tune/pro/editor.js + surface3d.js)
Everything is re-implemented from textbook mathematics or public web specs. No third-party code was copied, no GPL/LGPL code was
read for it. Nothing was tested on a real car or ECU.

| Used for | Source (reference only) | Licence / status |
|---|---|---|
| Linear and bilinear interpolation (rows, columns, four corners) | https://en.wikipedia.org/wiki/Linear_interpolation , https://en.wikipedia.org/wiki/Bilinear_interpolation | maths, not code; no code copied |
| Smoothing kernels [1,2,1] (binomial), box, [1,4,6,4,1], separable passes, edge renormalisation | https://en.wikipedia.org/wiki/Kernel_(image_processing) , https://en.wikipedia.org/wiki/Gaussian_blur | maths, not code; no code copied |
| Copy/paste as tab-separated text (what Excel puts on the clipboard) | https://www.iana.org/assignments/media-types/text/tab-separated-values | public IANA registration |
| 3D surface drawing (far-to-near quad sorting) | https://en.wikipedia.org/wiki/Painter%27s_algorithm | maths, not code; no code copied |
| Canvas 2D drawing API | https://html.spec.whatwg.org/multipage/canvas.html | public WHATWG spec |

Decisions and honest limits
- The editor has no write path. A session lives in memory; its result is an `EditSet` that goes through the existing
  `POST /api/tune/check` (policy.check_editset) and `POST /api/tune/apply` (human-only). Forbidden (T2) tables are refused at
  session start. Unknown stays unknown: a percentage of a zero reference is shown as a dash.
- Axis editing is NOT available: `model.Axis` has no "editable" flag and `Edit`/`apply_editset` can only write table cells.
  `editor.axis_edit_allowed` answers no with a Dutch reason. Proposal to the lead: `Axis.editable: bool = False` plus an
  `AxisEdit` in `EditSet` and support in `apply_editset`, with its own policy check, before this can be switched on.
- 3D uses a plain canvas painter's algorithm; the vendored three.js (MIT) was deliberately not needed.

## Werkplaats (autocan/tune/pro/workshop.py, exchange.py)

| Onderdeel | Bron | Licentie / status |
|---|---|---|
| HMAC-SHA256 voor opslag en uitwisselpakket | RFC 2104 https://www.rfc-editor.org/rfc/rfc2104 en FIPS 198-1 https://csrc.nist.gov/pubs/fips/198-1/final ; Python-stdlib `hmac` | Openbare specificatie; stdlib (PSF-licentie) |
| PBKDF2-HMAC-SHA256 (sleutel uit wachtzin, 200.000 iteraties) | RFC 8018 section 5.2 https://www.rfc-editor.org/rfc/rfc8018 ; Python-stdlib `hashlib.pbkdf2_hmac` | Openbare specificatie; stdlib (PSF-licentie) |
| Zip-container | PKWARE APPNOTE https://pkware.cachefly.net/webdocs/casestudies/APPNOTE.TXT ; Python-stdlib `zipfile` | Openbare specificatie; stdlib |
| VIN-vorm (17 tekens, geen I, O, Q) | ISO 3779 (alleen de tekenregel; geen decodeertabellen overgenomen) | Feit over de vorm; geen code overgenomen |
| ed25519 (RFC 8032) | https://www.rfc-editor.org/rfc/rfc8032 | NIET gebruikt: geen goedgekeurde bibliotheek in de afhankelijkheden (`cryptography`/PyNaCl ontbreken). Daarom HMAC met gedeelde wachtzin. Later toevoegen kan als `signature.json` een nieuw `alg` krijgt. |

Eerlijke grenzen: de handtekening bewijst "afzender kende de wachtzin en niets is gewijzigd", niet wie de afzender is. Er is
geen asymmetrische ondertekening. Niets in de werkplaats-module is op een echte auto getest. De juridische tekst op het
klantrapport is een algemene waarschuwing, geen juridisch advies.

## Formaten (autocan/tune/pro/formats.py, formats_routes.py; defs/ uitbreidingen)
Alles zelf geschreven; geen code van derden gekopieerd. De URL's zijn beschrijvingen van het formaat (in deze ronde niet opnieuw opgehaald; de implementatie is getest met eigen rondgangen en met het bekende voorbeeldrecord uit de Intel HEX-beschrijving).

| Onderdeel | Bron | Licentie / status |
|---|---|---|
| Intel HEX (records 00/01/02/03/04/05, controlesom = tweede complement) | https://en.wikipedia.org/wiki/Intel_HEX (beschrijving van de Intel-specificatie "Hexadecimal Object File Format Specification", 1988) | openbare specificatie; alleen het formaat beschreven, geen code |
| Motorola S-record (S0-S9, controlesom = eerste complement, S5/S6 telling) | https://en.wikipedia.org/wiki/SREC_(file_format) | openbare specificatie; idem |
| A2L FIX_AXIS (FIX_AXIS_PAR, FIX_AXIS_PAR_DIST, FIX_AXIS_PAR_LIST); COLUMN_DIR reeds aanwezig | ASAM MCD-2 MC (ASAP2), https://www.asam.net/standards/detail/mcd-2-mc/ | ASAM-standaard; de volledige tekst is niet vrij, alleen de bekende kernregels zijn herimplementeerd. De waarden worden genomen zoals in de A2L staan en elke keer met een waarschuwing getoond |
| A2L niet-ondersteund: SRC_ADDR_X/Y, FLOAT64_IEEE, BIT_MASK, TAB_INTP | idem | worden gemeld in een samenvattende waarschuwing; die kaarten worden overgeslagen |
| XDF kolom-voor-kolom (stride) | TunerPro XDF-formaatbeschrijving, https://www.tunerpro.net/ ; afgeleid uit `mmedmajorstridebits == elementgrootte` | onbevestigd tegen een echt bestand; waarschuwing bij elke kaart |
| RomRaider/ECUFlash `swapxy` = kolom voor kolom (3D) en `<include>`/`base` over meerdere bestanden (op xmlid) | RomRaider-definitieformaat, https://github.com/RomRaider/RomRaider (GPL-2.0: alleen het bestandsformaat gelezen, geen code overgenomen) | onbevestigd tegen een echt bestand; waarschuwing. `flipx`/`flipy` blijven overgeslagen |
| Versleutelde tool-bestanden (.slave, .kess, .kess3, .ktag, .mmc) | geen: bewust niet ondersteund | herkend aan de extensie; Nederlandse melding om een onversleuteld .bin/.ori te exporteren. Geen ontsleuteling (T8) |

## Signalen ontdekken (autocan/tune/pro/discover.py, discover_routes.py, web/js/screens/tune/pro/discover.js)
Alles is zelf geschreven uit wiskunde en openbare specificaties; er is geen code van derden gekopieerd (geen GPL/LGPL gelezen of overgenomen).
Er wordt geen enkele DID-betekenis, schaal of protocolwaarde verzonnen: een betekenis komt alleen uit correlatie met signalen die AutoCAN zelf
meet, met bewijs erbij. Niets is op een echte auto getest.

| Onderdeel | Bron (alleen als referentie) | Licentie / status |
|---|---|---|
| UDS ReadDataByIdentifier (dienst 0x22, DID's, NRC's), alleen-lezen | ISO 14229-1 (dienst en NRC-namen zoals al in protocols/uds.py); overzicht https://en.wikipedia.org/wiki/Unified_Diagnostic_Services | openbare beschrijving; geen code overgenomen |
| Pearson-correlatie, kleinste-kwadratenlijn (a, b, R2, RMSE) | https://en.wikipedia.org/wiki/Pearson_correlation_coefficient , https://en.wikipedia.org/wiki/Simple_linear_regression | wiskunde, geen code |
| Spearman-rangcorrelatie (rangen met gemiddelde bij gelijke waarden) | https://en.wikipedia.org/wiki/Spearman%27s_rank_correlation_coefficient | wiskunde, geen code |
| Verschillen van opeenvolgende metingen (scheidt echte samenhang van een gedeelde trend) | https://en.wikipedia.org/wiki/Spurious_relationship , https://en.wikipedia.org/wiki/Stationary_process | wiskunde, geen code |
| Vertraging (lag) zoeken met kruiscorrelatie, lineaire interpolatie van de referentie | https://en.wikipedia.org/wiki/Cross-correlation , https://en.wikipedia.org/wiki/Linear_interpolation | wiskunde, geen code |
| Effectgrootte (Cohen's d) voor vol-gas- en klop-gebeurtenissen | https://en.wikipedia.org/wiki/Effect_size#Cohen's_d | wiskunde, geen code |
| Corrigeren voor toerental en belasting (meervoudige kleinste kwadraten, 3x3 Gauss-eliminatie) | https://en.wikipedia.org/wiki/Ordinary_least_squares , https://en.wikipedia.org/wiki/Gaussian_elimination | wiskunde, geen code |
| Byte-uitlezingen u8/s8/u16/s16 groot- en klein-endian | https://en.wikipedia.org/wiki/Endianness , https://en.wikipedia.org/wiki/Two%27s_complement | feit over getalweergave |
| HMAC van de opslag (voorstellen, verzoeken, bevestigd) | via `ImageStore.sign` (RFC 2104, stdlib `hmac`) | openbare specificatie; stdlib (PSF) |

Beslissingen en eerlijke grenzen
- `Guard.is_critical_module` weigert de volledige DID-scan (`didscan_start`) op de motorcomputer. We omzeilen dat niet: op de ECM leest `discover`
  hoogstens 64 expliciete DID's per keer (alleen 0x22, standaardsessie, fysiek adres, 0,12 s tussen verzoeken, alleen bij stilstand en
  gezonde accu via `_didscan_safety`). Het opnemen (hoogstens 8 DID's, 8 verzoeken/s totaal, 2 Hz per DID) is een traag, los lezen zoals de logger.
- Zekerheid is een vaste regel (`grade`): hoog vraagt |r| >= 0,97, >= 150 metingen, beide helften van de opname consistent, rang-samenhang >= 0,95,
  samenhang van de veranderingen >= 0,6, >= 15 verschillende waarden en een vol-gas-venster waar DID en bekend signaal dezelfde kant op bewegen.
  Een tweede bekend signaal dat (bijna) even goed past maakt het voorstel 'laag'. De drempels zijn AutoCAN-vuistregels, geen bronwaarden.
- Klop per cilinder is alleen een 'kandidaat' (nooit 'hoog', altijd met "welke cilinder is onbekend").
- Bevestigen (eigen PID + logger-regel) is alleen voor een mens; een agent kan het alleen vragen en de mens keurt goed.

## Sensoren + dyno (autocan/tune/pro/sensors.py, dyno.py) - onderzocht 2026-12-16

Regel: alleen openbare specificaties; geen GPL-code gekopieerd; wat niet geverifieerd kon worden blijft "onbekend".

| Onderwerp | Bron | Licentie / status | Gebruik |
|---|---|---|---|
| AEM X-Series CAN (AEMnet): id 0x00000180-0x0000018F, 29-bit, 500 kbit/s, 100 Hz, DLC 8, big endian; lambda u16 x 0,0001; zuurstof s16 x 0,001 %; systeemspanning u8 x 0,1 V | https://www.manualslib.com/manual/1273740/Aem-30-0300.html?page=11 (AEM 30-0300 instructiehandleiding) | Openbaar gepubliceerde fabrikant-specificatie (geen code overgenomen; alleen de feiten). De tabel was in de tekstextractie deels verhaspeld: bytes-indeling afgeleid, vlaggen van byte 5 NIET gebruikt | `decode_aem_xseries` |
| Innovate ISP2 (LC-1, LC-2, LM-1, meerkanaals), 19200 8N1, pakket per 81,92 ms, 16-bit woorden big endian: koptwoord (b0&0xA2)==0xA2 en (b1&0x80)==0x80, lengte = ((b0&1)<<7)\|(b1&0x7F) woorden erna, bit 12 (D/S) 0 = commando-antwoord (overgeslagen); LC-1-deel van 2 woorden (Func-bits 12..10, AF, 13-bit lambdawoord), LM-1-deel van 8 woorden (eerst; batterij mb*bv*5/1023 V, 5 hulpingangen van 10 bit), losse hulpwoorden (10 tot 13 bit); lambda = L/1000+0,5 alleen bij Func 000; AFR = (L+500)*AF/10000, vermenigvuldiger van de LM-1, anders van de eerste LC-1 | Primair (gelezen): "Innovate Serial Protocol 2 (ISP2) specification (preliminary)", Innovate Motorsports, 3-5-2004, Seriallog-2.pdf, https://web.archive.org/web/2015/http://www.innovatemotorsports.com/support/downloads/Seriallog-2.pdf, sha256 c0ebc3c8dff7f3a19d64b6ab2bf4ff9b4da88852c1e3f4e41d70d67a3bec475f | Eigen document van de fabrikant (geen open licentie): alleen feiten, eigen code, niets gekopieerd. libISP2 (GPL-2.0) is NIET bekeken of gebruikt. Foutcode-betekenissen staan niet in de spec (alleen het getal getoond); ISP1 (stroom zonder koptwoord) niet gedekt; AutoCAN luistert alleen en stuurt nooit een ISP2-commando (geen kalibratie, wissen, R/r, H, listen/namelist) | `Isp2Parser`, `isp2_state`, kanaaltype `innovate_isp2`, `sim_isp2_packet` |
| 14Point7 Spartan 3 CAN-uitgang: 11-bit id 0x400 (instelbaar via SETCANID), 500 kbit/s, 50 Hz, DLC 4; bytes 0-1 lambda x1000 (big endian), byte 2 sensortemperatuur /10 (dus x10 C), byte 3 status 'To be disclosed' (niet gebruikt) | https://cdn.shopify.com/s/files/1/0189/1312/files/Spartan_3_User_Manual_05f586d2-18ff-4d86-b72b-8c1d7818e26d.pdf (officiele gebruikershandleiding 24-11-2021, sectie 10 en 8) | Openbare fabrikanthandleiding, alleen feiten in eigen woorden; geen code overgenomen. Opwarmen (< 700 C sensortemperatuur) is onze afleiding, zo gelabeld. Spartan 3 Lite/andere firmware niet gelezen; Link/Adaptronic-formaten en %O2 niet geverifieerd | `decode_spartan3_can`, `sim_spartan3_frame` |
| 14Point7 Spartan serieel/USB (Spartan 3, Spartan 2 OEM) | Dezelfde handleiding: seriele poort alleen als ASCII-commandoconsole (GETHW, SETCANID...), geen meetstroom, geen baud-snelheid. Spartan 2 OEM-UART: geen bron gevonden | NIET geverifieerd | Geen decoder; blijft "onbekend" (CAN-uitgang gebruiken) |
| Generiek 0-5 V via CAN-analoogmodule | Eigen DBC van de gebruiker (bestaande DBC-ingang `dbc.<BERICHT>.<SIGNAAL>`) + twee ijkpunten uit het datablad van de sensor | Geen externe code | `dbc_analog` |
| Water-dampdruk (Magnus-formule) | Alduchov & Eskridge (1996), J. Appl. Meteor. 35; constanten 0,61094 kPa, 17,625, 243,04 | Gepubliceerde wetenschappelijke formule | `vapor_pressure_kpa` |
| SAE J1349 correctiefactor `1,18 x (99/Pd) x sqrt((T+273)/298) - 0,18` (Pd droog, kPa; T in graden C; referentie 99 kPa droog, 25 C) | Tweedehands: https://ajdesigner.com/dyno-correction-factor/ ; norm zelf: https://saemobilus.sae.org/content/j1349_198012 (betaald, niet gelezen) | Formule uit een rekenpagina; norm niet ingezien: daarom als "indicatief" gelabeld | `correction_factor("j1349")` |
| DIN 70020 correctiefactor `(1013/p) x sqrt((273+T)/293)` (p in mbar totaal; referentie 1013 mbar, 20 C) | Referentiecondities bevestigd in https://core.ac.uk/download/459155562.pdf (BS AU 141a/DIN: 101325 Pa, 293 K); formulevorm uit algemeen bekende vorm, norm niet ingezien | Indicatief | `correction_factor("din70020")` |
| ISO 1585 (machtsvormcorrectie) | Niet geverifieerd | Niet geimplementeerd | - |
| Voertuigdynamica (P = (m_eff a + 1/2 rho CdA v^2 + Crr m g + m g sin(helling)) v) | Standaard natuurkunde; zelfde basis als extras/dyno.py | Publiek domein | `analyze_samples`, `fit_road_load` |
| Eenheden: 1 pk (PS) = 735,49875 W; 1 hp = 745,699872 W; 1 lbf*ft = 1,3558179483314004 N*m | SI-/definitiewaarden | Publiek domein | `parse_sheet` |
| Dynojet / Mainline / MAHA exportformaten | Geen openbare formaatdocumentatie gevonden | Niet geverifieerd | Alleen algemene CSV-inlezer (kolomnamen NL/EN/DE, eenheid uit kop of opgave; zonder eenheid: weigeren) |

Niets hiervan is op een echte sensor, auto of rollenbank getest.

## Eerste test op je auto (autocan/tune/pro/firsttest.py, firsttest_routes.py)

Alles is alleen-lezen en uit openbare specificaties herschreven; er is geen code van derden overgenomen. Niets is op een echte auto getest.

| Onderdeel | Bron | Licentie / status |
|---|---|---|
| OBD-standen 01/02/03/07/09/0A als enige toegestane diensten (SAE J1979) | https://en.wikipedia.org/wiki/OBD-II_PIDs (overzicht van de standen); norm: SAE J1979 / ISO 15031-5 | Feiten over servicenummers; geen code overgenomen |
| UDS dienst 0x22 ReadDataByIdentifier en negatief antwoord 0x7F (NRC) | ISO 14229-1; samenvatting https://en.wikipedia.org/wiki/Unified_Diagnostic_Services | Feiten over de dienst; geen code overgenomen |
| CAN-bitrates die geprobeerd worden bij een stil kanaal (500k, 250k, 125k, 1M) | ISO 11898-1/-2 (gangbare klassieke CAN-snelheden), https://en.wikipedia.org/wiki/CAN_bus#Bit_timing | Feit over standaardwaarden; luister-modus, geen zenden |
| VIN-vorm (17 tekens, geen I, O, Q) voor het afschermen | ISO 3779 (alleen de tekenregel) | Feit over de vorm; geen decodeertabellen |
| Pearson/mediaan/standaarddeviatie voor de stationair-analyse | Python-stdlib `statistics` (https://docs.python.org/3/library/statistics.html) | PSF-licentie (stdlib) |

Eerlijke grenzen
- De bewaker `ReadOnlyAdapter` weigert elke dienst buiten de lijst hierboven voordat die de adapter bereikt; het rapport toont hoeveel er van elk soort verstuurd is. De standaardscan van AutoCAN (alleen-lezen, V2) loopt buiten die telling.
- Stationair-bereik (500-1200 tpm), spreiding (100 tpm), accuspanning (12,8 V draaiend, 11,8 V rust) en correcties (10%) zijn algemene richtlijnen en zetten alleen "let op" ("indicatief"); ze laten een stap nooit op zichzelf mislukken. Een stap wordt alleen "mislukt" bij ontbrekende data, een afgeslagen motor of een fout.
- Bitrate-detectie meet alleen of er verkeer is. Foutframes en het ontbreken van een ack worden niet gemeten; een stil kanaal blijft "onbekend" (contact uit, niets aangesloten en verkeerde bitrate zijn niet te onderscheiden).
- Merk-DID's: AutoCAN verzint er geen. Zonder door de gebruiker opgegeven lijst (of logconfig) blijft de stap "onbekend". De inhoud van een DID komt nooit in het rapport, alleen de lengte.
- Het rapport schermt af: chassisnummer (positie 1-3 en 10 blijven), ECU-serienummers, MAC/IP-adres van de adapter, het gegevensmap-pad. Locatie komt er alleen in als de mens dat aanzet en AutoCAN een locatiebron heeft (nu niet). Een agent kan locatie nooit aanzetten.
- Simulator-uitkomsten zijn in elk rapport gemarkeerd en bewijzen niets over een echte auto.

## Kaarten zoeken zonder definitie (autocan/tune/pro/mapfind.py, mapfind_routes.py)

Geen extern protocol of algoritme gebruikt: alle vuistregels zijn eigen ontwerp en staan uitgelegd in de docstring van `mapfind.py`.
Er is geen code, documentatie of bestandsindeling van een ander programma overgenomen (ook niet van WinOLS; dat programma heeft een vergelijkbaar idee, "mogelijke kaarten", maar AutoCAN kent de werking ervan niet en bootst ze niet na).

| Onderdeel | Herkomst | Licentie |
|---|---|---|
| Assen = strikt oplopende reeksen u8/u16/s16, beide bytevolgordes, 4-32 punten (u8 vanaf 6) | eigen vuistregel (keuze AutoCAN) | n.v.t. |
| "Lengtewoord" vóór een as (waarde = aantal punten) | eigen vuistregel; wordt als *mogelijk* getoond, niet als feit over een ECU-familie | n.v.t. |
| Gladheid = gemiddelde en grootste buurstap t.o.v. het waardebereik (rijen en kolommen) | eigen formule | n.v.t. |
| Snelle vlaggen via grote gehele getallen (één 32-bit baan per element) | eigen techniek op Python `int.from_bytes`/`to_bytes` (https://docs.python.org/3/library/stdtypes.html#int.from_bytes) | Python-standaardbibliotheek, PSF-licentie (alleen gebruik) |
| Waarden lezen | `struct` uit de standaardbibliotheek (https://docs.python.org/3/library/struct.html) | PSF-licentie (alleen gebruik) |
| Uitvoer | AutoCAN JSON-definitie (`autocan/tune/defs/json_def.py`, eigen formaat) | eigen |

Wat onbekend blijft en niet geraden wordt: betekenis, eenheid, schaal, categorie en rol van een gevonden kaart; welke van twee kopieën de computer gebruikt; assen met alleen negatieve s16-waarden worden als u16 getoond. Niet getest op een echt ECU-bestand of een echte auto.

## Checksums (autocan/tune/pro/checksum*.py, checksums_routes.py, web/js/screens/tune/pro/checksums.js) - onderzocht 2026-12-16
Alleen integriteitschecksums (CRC en sommen) zijn overgenomen, telkens opnieuw geschreven vanuit de beschrijving in de bron. Niet
overgenomen (T1/T2): encryptiesleutels, RSA-/handtekening-omzeiling of -vervalsing, seed-key-scripts, bootloader-patches,
CVN-manipulatie. Geen GPL/LGPL-code gelezen voor deze module. Niets is getest op een echte auto of ECU; de tests gebruiken
zelfgebouwde beelden (de testbestanden van de bronprojecten zijn eigen OEM-bestanden en zijn niet gebruikt).

| Onderdeel | Bron (gelezen 2026-12-16) | Licentie |
|---|---|---|
| Simos CAL: CRC32 (poly 0x04C11DB7, begin 0, geen eind-xor) over de gebieden in de kop op 0x300; ECM3 64-bitsom op 0x400 (of 0x438); adressen uit CAL, ASW1 (0x520/0x540) of `data/box_codes.csv`; indelingen Simos18.1/18.6, 18.10/18.41, 16, 12/12.2 | https://github.com/bri3d/VW_Flash `lib/checksum.py`, `lib/fastcrc.py`, `lib/modules/{simos18,simos1810,simos184,simos16,simos12,simos122,simosshared}.py` | BSD 2-Clause |
| ECM3-adressen per kalibratieversie (106 rijen, data) | https://github.com/bri3d/VW_Flash/blob/master/data/box_codes.csv -> `autocan/tune/pro/checksum_vwflash_ecm3.py` | BSD 2-Clause |
| DSG DQ250-MQB: JAMCRC over blok min 4 bytes, little-endian aan het einde (CAL, ASW) | VW_Flash `lib/dsg_checksum.py`, `lib/modules/dq250mqb.py` | BSD 2-Clause |
| DSG DQ381: CRC-32 (zlib) over [start, einde] uit de blokkop (0x38/0x3C, big-endian), opgeslagen op 0x44 | VW_Flash `lib/dq381_checksum.py`, `lib/modules/dq381.py` | BSD 2-Clause |
| Haldex Gen5: 0xFFFF min de 16-bitsom zonder het checksumrecord (CAL 0x10, ASW 0x200) | VW_Flash `lib/haldex_checksum.py`, `lib/modules/haldex4motion.py` | BSD 2-Clause |
| Bosch Motronic BMW DME (15 varianten): 16-bit bytesom, herkenningsbytes per variant | https://github.com/matiss/motronic-checksum `bmw_checksum.go`, `bmw_validate.go`, `util.go`, `cmd/motronic/main.go` | MIT |
| Bosch MED17/EDC17: blokzoeker (FADECAFE/CAFEAFFE), blokkop, CRC32/ADD32/ADD16 per structuur - ALLEEN controle | https://github.com/ConnorHowell/medc17-checksum-tool `main.py` (RSA-vervalsing, CVN en varianten-correctie bewust weggelaten) | MIT |
| Controlewaarden CRC-32/MPEG-2 (0x0376E6E7), BZIP2 (0xFC891918), JAMCRC (0x340BC6D9), IEEE (0xCBF43926) | https://reveng.sourceforge.io/crc-catalogue/17plus.htm | openbare catalogus |

Licentievermeldingen (vereist door BSD/MIT bij herverdeling):
- VW_Flash: "Copyright (c) 2022-2024, Brian Ledbetter and contributors. All rights reserved. Redistribution and use in source
  and binary forms, with or without modification, are permitted provided that the following conditions are met: 1.
  Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
  2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following
  disclaimer in the documentation and/or other materials provided with the distribution. THIS SOFTWARE IS PROVIDED BY THE
  COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES ... ARE DISCLAIMED." (volledige tekst:
  https://github.com/bri3d/VW_Flash/blob/master/LICENSE). De `lzss`-map van VW_Flash is GPL en is niet gebruikt.
- motronic-checksum: "MIT License, Copyright (c) 2020 Matiss Kiris" (https://github.com/matiss/motronic-checksum/blob/HEAD/LICENSE).
- medc17-checksum-tool: "MIT License, Copyright (c) 2025 Connor Howell" (https://github.com/ConnorHowell/medc17-checksum-tool/blob/HEAD/LICENSE).

Bewust afwijkend van de bron (allemaal "faal dicht"): onbekende beeldgrootte = onbekend; CRC-kop zonder gebieden of met
gebieden buiten het blok = niet gecontroleerd; ECM3 zonder adressen = niet gecontroleerd en niet corrigeerbaar; 64-bit ECM3-som
modulo 2^64; elke fix() controleert zijn eigen resultaat opnieuw.

Dekking (familie -> checksum):
| Familie | Checksum | Bron |
|---|---|---|
| Marelli MM10JA | nee: niets openbaars gevonden (zoekopdracht 2026-12-16; enkel een forumdraad over een andere Marelli IAW-ECU) | - |
| Simos18.1/18.6, 18.10/18.41, 16, 12/12.2 (alleen CAL) | ja | VW_Flash (BSD-2) |
| Simos8 / Simos10 | nee (in VW_Flash, niet overgenomen) | VW_Flash |
| DSG DQ250-MQB, DQ381; Haldex Gen5 | ja | VW_Flash (BSD-2) |
| Bosch Motronic BMW DME (15 varianten) | ja | motronic-checksum (MIT) |
| Bosch MED17 / EDC17 | alleen controle | medc17-checksum-tool (MIT) |
| Bosch ME7.x | nee: ME7Sum noemt "BSD" in de README maar heeft geen licentiebestand; niet overgenomen | https://github.com/nyetwurk/ME7Sum |
| Bosch MG1/MD1, ZF 8HP | nee: niets met vrije licentie gevonden | - |
| Niet gebruikt: RomRaider (GPL-2.0), GKFlasher (GPL-3.0) | - | licentie past niet |

## Integratie v5 (autocan/tune/pro/wiring.py, server/app.py, agent-tools, UI-plaatsing)

Geen nieuwe externe protocollen of algoritmes: alleen koppeling van de onderdelen hierboven. Nagekeken op 2026-12-16 via de
GitHub-API (`/repos/<repo>/license`) en het LICENSE-bestand zelf: matiss/motronic-checksum = MIT, ConnorHowell/medc17-checksum-tool
= MIT, bri3d/VW_Flash = "BSD 2-Clause License" (de API zegt NOASSERTION, het LICENSE-bestand is BSD-2-Clause tekst). De
naamsvermeldingen staan in de kop van de overgezette bestanden en in de licentietabel van README.md.

## Schrijven met een extern toestel (autocan/tune/pro/extwrite.py, extwrite_routes.py, web/js/screens/tune/pro/extwrite.js) - 2026-12-17

Geen code overgenomen, geen nieuwe bibliotheek. Alleen feiten uit documentatie, in eigen woorden herschreven; volledige tabel met zekerheid in
docs/research/tune-extwrite.md. Bronnen (geen licentie nodig: enkel gelezen feiten, niets gekopieerd):
- Autotuner MM10JA-pagina (https://www.autotuner.com/blogs/news/magneti-marelli-10ja): welke modi, "adaptation required".
- Alientech KESS3 1.86 (https://www.alientech-tools.com/?p=103044): MM10JA alleen bench.
- Magic Motorsport Flex-nieuws, Dimsport ProTune, foxflashsupport.blogspot.com (2023): lage zekerheid, anekdotisch.
- SAE J1979 mode 09 (docs.rs ecu_diagnostics service09: alleen de lijst met infotypes gelezen, geen code overgenomen; ARB msc0623).
