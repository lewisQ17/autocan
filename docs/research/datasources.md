# AutoCAN v3 — open databronnen per auto (onderzoek 2026-11-08)

Doel: meer uitlezen per auto, automatisch gekozen op merk/model/VIN. Alles hieronder is zelf gecontroleerd (GitHub API, repo-bestanden, pagina's) tenzij gemarkeerd **niet bevestigd**. Licentie-opmerkingen zijn geen juridisch advies.

## 0. Kern in 8 regels

1. **OBDb** is de enige bron die per merk/model/jaar een machineleesbare signaalset heeft, met een schema + Python-loader. Licentie **CC-BY-SA-4.0** (share-alike). Voor Alfa Romeo is hij nauwelijks gevuld: `Alfa-Romeo-Giulia` bestaat maar is **leeg** (`{ "commands": [ ] }`); een `Stelvio`-repo bestaat **niet**. Wel heeft de merk-fallback `OBDb/Alfa-Romeo` 28 echte commando's.
2. **opendbc** (MIT) heeft `fca_giorgio.dbc`: Alfa Giulia + Stelvio, 37 berichten, maar dit zijn *broadcast-frames* (passief), grotendeels onbenoemd en niet bewezen bereikbaar via de OBD-poort.
3. De rijkste Giulia/Stelvio-parameterlijst is community-werk (danardi78, 177 rijen, Car Scanner-export) maar **zonder licentie** → niet bundelen zonder toestemming; wel als hint/validatiebron.
4. Multiecuscan/AlfaOBD: propriëtair, betaald; alleen ECU-lijsten per model zijn publiek leesbaar. Niet kopiëren.
5. Open DTC-lijsten bestaan (OBDex CC0, Wal33D MIT) voor generiek + Chrysler/Dodge/Jeep; **geen open Fiat/Alfa-specifieke DTC-lijst gevonden**.
6. Auto-keuze: VIN (OBD 09 02 / UDS F190) → WMI `ZAR`/`ZAS` → modelcode pos. 5–7 → model-jaar pos. 10 → repo `Make-Model` + jaarbestand.
7. Onbekende CAN passief decoderen: bit-flip-rate segmentatie (READ/TANG) is praktisch in pure Python; eenheid/schaal krijg je pas door correlatie met actief gelezen OBD-PIDs (LibreCAN/CAN-D-stijl).
8. Pas op voor **CAN-D-octrooi** (US 11780389) en voor de BACCAble-licentie (niet-commercieel).

---

## 1. OBDb — github.com/OBDb

- **Repo's**: https://github.com/OBDb (org). Mijn telling via GitHub API op 2026-11-08: 892 repo's zonder punt-prefix; daarvan 647 met een niet-lege `signalsets/v3/default.json` (>25 bytes), 245 leeg (21 bytes). Jaar-specifieke override-bestanden niet meegeteld. Site https://obdb.community is een SPA; inhoud/bulk-download **niet bevestigd** (WebFetch gaf alleen de titel).
- **Structuur** (README https://github.com/OBDb/.github/blob/main/profile/README.md): `signalsets/v3/default.json` + optioneel `2012-2020.json` als jaar-override; per repo `generations.yaml` (naam, start_year, end_year) en `tests/test_cases/<jaar>/command_support.yaml`.
- **Schema/tools**: https://github.com/OBDb/.schemas (CC-BY-SA-4.0 volgens GitHub): `signals.json` (JSON-schema), `python/signalsets/loader.py`, `year_range.py`, `python/vin.py` (VIN-detectie incl. checkdigit, herkent antwoorden `49 02`, `62 F190`, `5A 90`), `examples/ecu.json`.
- **Licentie**: org-README: tekst is "licensed ... Creative Commons Attribution-ShareAlike 4.0" ; GitHub-metadata van Giulia-repo en .schemas: CC-BY-SA-4.0. Gevolg: afgeleide *data* moet onder dezelfde licentie blijven + naamsvermelding. Aanpak: bundel OBDb als aparte data-map/downloadpakket met eigen LICENSE; AutoCAN-code blijft los (juridisch niet getoetst).
- **Echt formaat** (uit `OBDb/Alfa-Romeo`, `signalsets/v3/default.json`):
```json
{"hdr": "7E1", "rax": "7E9", "dbg": true, "cmd": {"22": "04FE"}, "freq": 1,
 "signals": [{"id": "ALFAROMEO_ATF_T", "path": "Transmission",
   "fmt": {"len": 8, "max": 300, "min": -30, "mul": 1.8, "add": -40, "unit": "fahrenheit"},
   "name": "Transmission temperature"}]}
```
  Velden die ik zag: `hdr`/`rax` (request/response-adres), `cmd` ({service: DID}), `freq` (Hz-achtig, `86400` voor statische ID's), `fmt.bix` (bitindex), `len`, `mul/div/add/min/max`, `unit`, `map` (waarde→tekst), `suggestedMetric`. `dbg` en `fcm1` zijn aanwezig; betekenis **niet bevestigd**. 29-bit adressen staan verkort: `"hdr":"DA18","rax":"18"` ⇒ afgeleid uit test-cases (`18DAF110…` bij `DB33.010C`): `18DA18F1` / antwoord `18DAF118`.
- **Testgevallen** tonen echte ruwe antwoorden: `tests/test_cases/2018/commands/DB33.010C.yaml` → `response: 18DAF11004410C0EEE` ⇒ `RPM: 968`. `command_support.yaml` per modeljaar somt per ECU op welke PIDs antwoordden, bv. Giulia 2018: `"7E1": - 7E1.7E9.2204FE`, `"DB33": - 010C:RPM ...`.
- **Alfa Romeo / FCA-dekking** (zelf gecontroleerd):

| Repo | default.json | Opmerking |
|---|---|---|
| `Alfa-Romeo-Giulia` | leeg (21 B) | alleen `command_support.yaml` 2017–2024 + 28 commando-testcases 2018; laatste commit 2026-11-02 ("Update command data", automatisch) |
| `Alfa-Romeo-Stelvio` | **bestaat niet** | niet in orglijst |
| `Alfa-Romeo-Tonale/-Giulietta/-MiTo`, `Maserati-Levante`, `Abarth-595` | leeg | |
| `Alfa-Romeo` (merk-fallback) | 16,9 kB, **28 commando's** | TPMS, versnelling, stuurhoek `DA30`, g-krachten + 4 wielsnelheden `2962`, deuren `DAC7`, GPS, modeljaar `DA18 F158`, ATF-temp |
| `Fiat`, `Jeep`, `Chrysler` (merk-fallback) | ~408 / 408 / 415 kB | Fiat: 866 commando's, 1721 signalen; hoofdzakelijk headers `6A8`, `7E0`, `6A9`, `DA10` |
| `FIAT-500e` 54,8 kB, `Jeep-Grand-Cherokee` 66,5 kB, `Jeep-Wrangler` 40,7 kB | gevuld | |

  Kwaliteit: breed maar ongelijk; `dbg:true` bij Alfa-signalen suggereert onbevestigd. Kruiscontrole die klopt: ATF-temp `22 04FE` = `A-40` °C (OBDb: mul 1.8, add -40 °F) = forum-PID `2204fe`/`A-40`/DA18F1 (https://www.giuliaforums.com/threads/updated-23-03-23-custom-pids-through-obd-get-realtime-data-like-imt-iat-current-gear-etc.59271/). Ook: `6B4/694 22D410` SOC `/512` (OBDb Alfa-Romeo) = WiCAN `fiat/600e.json` (zie §5): twee bronnen, zelfde formule.
- **Importeren**: `git clone --depth 1` per gewenste repo (of GitHub API `contents`), laad met eigen eenvoudige parser (JSON). Selectie: `Make-Model` → anders merk-fallback → anders SAEJ1979 (`OBDb/SAEJ1979`, CC-BY-SA-4.0, standaard-PIDs). Jaar: bestandsnaam `YYYY-YYYY.json` > `default.json`.

## 2. commaai/opendbc — https://github.com/commaai/opendbc

- **Licentie**: MIT (GitHub-metadata + README-badge). Actief (laatste push 2026-11-08), 3548 sterren.
- **Lijst** `opendbc/dbc/` (61 items, ~58 DBC's): o.a. toyota ×6, gm ×6, ford ×5, vw ×4 (`vw_mqb`, `vw_pq`, `vw_mlb`, `vw_mqbevo`), tesla ×4, mazda ×4, hyundai ×4, chrysler ×2, `psa_aee2010_r3`, `opel_omega_2001`, `bmw_e9x_e8x`, `mercedes_benz_e350_2010`, `mg`, `byd_atto3`, `gwm_haval_h6_phev_2024`, `rivian_*`, `volvo_*`, **`fca_giorgio.dbc`**. Geen Fiat-500/Punto-DBC.
- **FCA Giorgio** (https://github.com/commaai/opendbc, commit "FCA Giorgio: CAN database (#1250)", 2024-09-18, PR-tekst: "working and driving on Alfa Romeo Stelvio and Giulia"): 37 `BO_`, 167 `SG_`, waarvan 39 `NEW_SIGNAL_*` (onbenoemd). Echt voorbeeld:
```
BO_ 222 EPS_1: 6 EPS
 SG_ STEERING_ANGLE : 5|14@0+ (0.1,-716.8) [0|16383] "deg" XXX
 SG_ COUNTER : 35|4@0+ (1,0) [0|15] "" XXX
CM_ SG_ 284 VEHICLE_SPEED "scale estimated";
```
  Benoemd: stuurhoek/-snelheid (0xDE), 4 wielsnelheden ×0.017 m/s (0xEE), RPM (0xFC), gaspedaal ×0.4 %, remdruk, lat/long-accel ("scale TBD"), yaw. Veel berichten hebben COUNTER (4 bit) + CHECKSUM (laatste byte) op vaste posities. Leesbare mirror: https://cargeek.org/can/fca-giorgio.
- **Kwaliteit/beperking**: deels schaal "estimated/TBD"; één platformbestand voor Giulia én Stelvio. Op welke bus/OBD-pinnen deze ID's zichtbaar zijn is **niet bevestigd**: forumgebruikers melden dat broadcast-data niet via een gewone ELM327 te lezen is en dat de **SGW** (secure gateway) de weg blokkeert (https://forum.clubalfa.it/threads/pids-obd2-raccolta-parametri-per-giulia-stelvio.153795/page-2; https://www.stage1.hr/can2ip_v2_en.html "does not work if SGW is installed"). BACCAble gebruikt 3 CAN-bussen (https://github.com/gaucho1978/BACCAble).
- **Bundelen**: `cantools`/eigen DBC-parser (DBC is tekst); MIT → kopieer bestand + LICENSE. Alleen `fca_giorgio.dbc` (+ `chrysler_*` voor Jeep/Ram) is voor jouw doelgroep relevant (~tientallen kB).
- opendbc bevat ook `opendbc/car/{fingerprints,fw_versions,vin,uds,ecu_addrs}.py` (bestandsnamen gezien; inhoud **niet gelezen**) = hoe openpilot een auto herkent.

## 3. Cabana / comma-data

- **Cabana** zit in openpilot (MIT): https://github.com/commaai/openpilot ; opendbc-README: "integrated with cabana", DBC-comments (`CM_ SG_ ...`) worden daar bewerkt (https://github.com/commaai/opendbc/blob/master/opendbc/dbc/README.md).
- **commaCarSegments**: https://huggingface.co/datasets/commaai/commaCarSegments — ruwe CAN-logs (`rlog.zst`, openpilot cereal), 230 platforms, 188.883 segmenten, 3148 uur, 299 GB; kaartlicentie "mit" (https://datalicense.uk/d/commaai/commaCarSegments/). Bevat o.a. `CHRYSLER_PACIFICA_*`, `JEEP_GRAND_CHEROKEE*`, `RAM_1500_5TH_GEN`. **Alfa Giulia/Stelvio-segmenten: niet bevestigd** (zichtbare tabel afgekapt). Alleen nuttig voor offline testen van de decoder, niet voor bundelen (299 GB).

## 4. Torque, Car Scanner, community-lijsten voor Giulia/Stelvio

- **Torque-CSV** (formaat uit Torque-forum https://torque-bhp.com/community/main-forum/custom-pid-codes/paged/7/): `"Name","ShortName","ModeAndPID","Equation","Min Value","Max Value","Units","Header"`, voorbeeld `"Transmission Temperature(Method 3)","Trans","0105","A-40",0,200,"C","TCM"`. Bytes heten A,B,C…; virtuele PIDs verwijzen `[220011]`. Torque-eigen functies (`LOOKUP`, `max`) zijn niet portable (zie forumpost skyeyring).
- **Car Scanner**: formulesyntax + header-veld gedocumenteerd op https://www.carscanner.info/custompids/ ("Most custom PIDs require correct header"). Export `.csp` is **JSON** met o.a. `CMD`, `HDR`, `FR` (formule), `NM`, `SNM`, `MIN/MAX`, `UN` (gezien in danardi-bestand, BOM-prefix).
- **danardi78/Alfaromeo-Giulia-Stelvio-PIDs** — https://github.com/danardi78/Alfaromeo-Giulia-Stelvio-PIDs : `custompids.csv` (`;`-gescheiden, UTF-8-BOM, kolommen: Long description; Short description; Header; Command ID; Formula; Measure unit; Max; Min), `custompids.csp`, dashboard, backup. 177 rijen; headers: DA10F1 ×129 (motor-ECU), DABAF1 ×15 (BACCAble-only), DB33F1 ×11, DAC7F1 ×8, DA40F1 ×7, DA18F1 ×5, DA2AF1 ×1, DA60F1 ×1. Echt voorbeeld: `DPF clogging (DA10F1);DPF;DA10F1;2218E4;((A*256)+B)*1000/65535;%;100.0;0.0`. **Geen licentie** (GitHub: none). Getest op 2.2 diesel MY2016; auteur waarschuwt dat benzine afwijkt. Bewijs: IAT `221935` is bij diesel `((A*256+B)*0.02)-40` maar bij benzine-GME `A-40` (skyeyring-thread); boost `22195A` verschilt eveneens. Dus **PID-set moet per motor-variant**, niet per model.
- **Forumlijsten**: skyeyring (benzine 2.0 GME, MY21 Veloce, 14 PIDs, olie-druk `22130A`, DA10F1/DA18F1/DAC7F1; https://www.giuliaforums.com/threads/updated-23-03-23-custom-pids-through-obd-get-realtime-data-like-imt-iat-current-gear-etc.59271/); DPF-PIDs `2218E4`, `2218DE`, `22380B` (https://www.giuliaforums.com/threads/giulia-oil-temperature-pid.54260/page-3); OzAlfa-thread https://www.giuliaforums.com/threads/pids-obd2-parameter-collection-for-giulia-stelvio.67056/ (WebFetch kreeg een tollbit-redirect; niet gevolgd). Voorwaarden/licentie van forumposts onbekend → alleen als bron voor *eigen* verificatie.
- **Valkuilen uit bronnen**: DA10F1-antwoorden zijn traag; pagina's niet mengen met andere headers (danardi README); ELM-instellingen `ATSHDA10F1`, `ATCRA18DAF110`, `ATCP18`, `ATSPB` (B4X-forum https://www.b4x.com/android/forum/threads/elm327.148260/page-6) — bruikbaar als sjabloon voor de ELM-init per ECU.
- **BACCAble** (https://github.com/gaucho1978/BACCAble): firmware voor CAN-sniffer; licentie "Baccable License": gebruik/wijzigen toegestaan mits vermelding, **commercieel gebruik of verkoop verboden** → niet integreren. Zonder SGW-bypass werkt het niet. `DABAF1` = zelf gekozen ongebruikt adres.

## 5. WiCAN, OVMS, ScanMyTesla, canboat

- **WiCAN** — https://github.com/meatpiHQ/wican-fw ; repo GPL-3.0 (GitHub). `vehicle_profiles/<merk>/<model>.json` (89 JSON's) + samengevoegd `vehicle_profiles.json`. Merken o.a. audi, bmw, chrysler, fiat, ram, opel, peugeot, renault, toyota… **Geen Alfa**; Fiat enkel `600e.json`, `eUlysse.json`; Chrysler `pacifica.json`; Ram `Promaster-3500-2019.json`. Formaat:
```json
{"car_model":"Fiat: 600e","init":"ATSP6;ATST96;ATSH79B;ATFCSH79B;ATFCSD300000;ATFCSM1;",
 "pids":[{"pid":"22D4101","pid_init":"ATSH6B4;ATFCSH6B4;ATCRA694;","parameters":{"SOC":"[B4:B5]/512"}}]}
```
  `filters` (alleen WiCAN PRO) = passieve frames: `{"frame_id":"0x284","parameters":{"SPEED":"[B4:B5]/98"}}`. Goed model voor AutoCAN's eigen profielformaat (init + pid_init + expressie). Licentie van de profielbestanden apart: **niet bevestigd** (repo GPL-3.0).
- **OVMS3** — https://github.com/openvehicles/Open-Vehicle-Monitoring-System-3 ; "published under the MIT license", derde-partij-componenten eigen licentie (README). `vehicle/OVMS.V3/components/` heeft o.a. `vehicle_fiat500`, `vehicle_fiatedoblo`, `vehicle_dbc`, `retools_pidscan`; geen Alfa/Giulia. Vooral EV-gericht; per-auto C++ code, niet als data importeerbaar.
- **ScanMyTesla**: app-signaallijst gesloten (https://www.scanmytesla.com/faq : nieuwe signalen via CAN-dump + validatie in SavvyCAN); C#-broncode https://github.com/bassmaster187/ScanMyTesla met eigen voorwaarden ("free to use for anything but: a competing app in the same OS (Android)..."). Open alternatief: Tesla Model 3 DBC (MIT) https://github.com/joshwardell/model3dbc. Niet relevant voor Alfa; wel nuttig patroon: signaal-gedreven filter (apparaat-hardware-filters verkleinen op gebruikte signalen).
- **canboat**: https://github.com/canboat/canboat — NMEA 2000 (scheepvaart); bestandskop zegt Apache-2.0 (GitHub toont NOASSERTION); PGN-database `docs/canboat.json` 2,75 MB. Alleen relevant als je boten wilt ondersteunen; **niet** voor auto's.

## 6. DTC-lijsten

| Bron | Licentie | Inhoud | Formaat |
|---|---|---|---|
| OBDex https://github.com/foerbsnavi/OBDex | data CC0-1.0, code MIT (README; GitHub zegt NOASSERTION) | 9.533 generieke DTC's + 132 PIDs, Engels + Duits, oorzaken/symptomen | JSON: `https://foerbsnavi.github.io/OBDex/generic.json`, `/pids/mode01.json` |
| Wal33D/dtc-database https://github.com/Wal33D/dtc-database | MIT | README: 28.220+ codes; tabel zegt 18.805 rijen/9.415 generiek/33 merken (inconsistent in README) | SQLite `data/dtc_codes.db`; bronteksten `data/source-data/chrysler_codes.txt` (283 regels, `P1031 - HO2S Heater Current Monitor...`), `dodge_`, `jeep_`; **geen Fiat/Alfa-bestand** |
| mytrile/obd-trouble-codes | MIT | oud (2014) | JSON/CSV/SQLite |
| autodiag2/database | licentie onduidelijk ("Copyright AutoDiag2 contributors") | OBD+UDS-DTC's en ECU-info per merk in YAML met `evidence` | YAML → SQLite |
| obdcodeslist.com/code-data.html | gratis, vermelding verplicht | 9.414 generiek (CSV 1 MB/JSON 1,6 MB) | CSV/JSON |

  Fabrikant-specifieke Alfa/Fiat-DTC's (P1xxx/U1xxx, UDS 3-byte): **geen open bron gevonden**. Multiecuscan's tekst is propriëtair.

## 7. UDS-DID's voor FCA/Alfa, Multiecuscan, AlfaOBD

- **Open DID-collecties** voor FCA: alleen wat in §1 (28 commando's), §4 (~177 community-PIDs) staat. Standaard-DID `F190` (VIN) wordt door OBDb `vin.py` herkend. `F158` komt voor als `ALFAROMEO_MODEL_YEAR` op `DA18` (OBDb Alfa-Romeo). Overige ISO 14229 F1xx-DID's: **niet bevestigd voor Giulia** (geen scan van mij).
- **Multiecuscan** (https://www.multiecuscan.net/): betaalde licentie (REGISTERED 50 EUR volgens site), gratis versie max. 4 parameters/20 min; ondersteunt ELM327/Vgate/OBDLink. Publiek leesbaar: https://www.multiecuscan.net/SupportedVehiclesList.aspx — per Giulia-motor de ECU-lijst, bv. 2.0 Turbo: "Magneti Marelli IAW 10JA", "ZF 8HP50/75", "Chassis domain control module (CDCM)", "Continental ABS MK C1", "Radio frequency hub (RFHUB) Continental", "Instrument Panel Bosch TFT"; 2.2 MultiJet: "Bosch EDC17C69". Parameter*namen* zelf zitten in de app (propriëtair) → alleen gebruiken om een **ECU-rooster per motor** te verifiëren. Een GitHub-repo `multi-ecu-scan/multiecuscan-software` bestaat (inhoud/licentie **niet bevestigd**).
- **AlfaOBD** (https://alfaobd.com/): "1994–2025 Fiat/Alfa Romeo/Lancia, 2005–2025 Chrysler/Dodge/Ram/Jeep"; gesloten. Niet kopiëren.

## 8. Auto automatisch kiezen (VIN → profiel)

- VIN lezen: OBD `09 02` en UDS `22 F190` (OBDb `python/vin.py`).
- **WMI**: `ZAR` = Alfa Romeo personenwagen, `ZAS` = MPV/SUV (Stelvio, Tonale) — NHTSA-VIN-gidsen: https://vpic.nhtsa.dot.gov/mid/home/displayfile/2147a395-cf52-4b1c-90f4-f3007edf5306 (Giulia MY2026) en https://vpic.nhtsa.dot.gov/mid/home/displayfile/f8a65342-eab2-4672-a96a-8985e5922f98 (Stelvio MY2024: "early production ZAR, most of 24 MY ZAS"). Motor pos. 8: `N` = 2.0 4-cil 206 kW, `V` = 2.9 V6 375 kW. Jaar pos. 10 (`T`=2026, `R`=2024, `S`=2025); plant `7` = Cassino. Let op: dit is de **VS-indeling**; EU-VIN's wijken af (een commerciële decoder claimt "legacy layout", https://decodeanyvin.com/alfa-romeo-vin-check/ — zwakke bron, **niet bevestigd**). Voor NL/BE: val terug op motor-/ECU-detectie.
- **ECU-fingerprint**: scan `18DAxxF1` + `7E0–7EF`; vergelijk met het ECU-rooster uit Multiecuscan-lijst (diesel: EDC17C69 + AdBlue-module; benzine: IAW 10JA / MeD17.3.5) om de motorvariant af te leiden.
- **Profielvolgorde**: eigen verified → OBDb `Make-Model[jaar]` → OBDb merk-fallback → community-PID's (gemarkeerd "ongeverifieerd") → SAEJ1979. Elke PID eerst probe-lezen (antwoord 62 xx vs 7F 22 31) vóór tonen.

## 9. Onbekende CAN automatisch decoderen

Literatuur (overzicht in CAN-D, https://arxiv.org/abs/2006.05993):
- **TANG** (Nolan 2018): XOR van opeenvolgende payloads = bit-flip-tellers; bit met max flips = LSB; loop naar MSB tot de teller weer stijgt. Alleen continue, big-endian, unsigned.
- **READ** (Marchetti & Stabili 2018, https://doi.org/10.1109/tifs.2018.2870826): bit-flip-rate per bit, magnitude `M_i = log10(BFR_i)`; grens tussen bit i en i+1 als `M_i > M_{i+1}`; fase 2: **counters** (BFR verdubbelt van MSB naar LSB, LSB = 1,0) en **CRC's** (BFR ~0,5 overal) + overige = "physical".
- **ACTT** (Verma 2018) en **LibreCAN** (Pesé e.a., CCS 2019, https://dl.acm.org/doi/10.1145/3319535.3363190): koppelen CAN-signalen aan OBD-PIDs en smartphone-sensoren via genormaliseerde cross-correlatie, OBD-data herbemonsterd op 1 Hz; LibreCAN rapporteert OBD-PIDs dekken <2 % van de signalen, ~40 min rijdata nodig. Code: https://github.com/mdp93/LibreCAN_CCS (geen licentie).
- **CAN-D** (Verma e.a., https://arxiv.org/abs/2006.05993): vier stappen (grenzen, endianness, signedness, fysieke interpretatie); gemiddelde L1-fout 81 % lager dan eerdere methoden op 10 voertuigen; signedness F-score >97 %. **Octrooien**: US 11780389 / US20210178996A1 (https://patents.google.com/patent/US20210178996A1/en) → implementeer READ/TANG zelf, kopieer CAN-D-pijplijn niet blind. Referentie-implementatie CAN-D-code: **niet gevonden**. Open implementatie van TANG & co: https://github.com/brent-stone/CAN_Reverse_Engineering (GPL-3.0).

**Praktisch, passief, pure Python (voorstel):**
1. Per CAN-ID ≥ 500–2000 frames bufferen; payload als int; `x = p_t ^ p_{t-1}`; per bit flips tellen (`int.bit_count()` op gemaskeerde bits, of numpy optioneel). Snelheid in pure Python: **niet gemeten**.
2. Constanten markeren; BFR + `log10` → READ-grenzen; counter-patroon (4-bit COUNTER) en CRC-byte herkennen. Dit sluit aan op wat opendbc voor Giorgio toont (COUNTER `51|4`, CHECKSUM `63|8` in veel 8-byte-berichten).
3. Per kandidaat-signaal waarde = int(bits) in **beide** byte-volgorden en signed/unsigned; selecteer per ID de beste partitie (CAN-D-gedachte, zelf lichter).
4. **Betekenis**: pas bij correlatie met *actief* gelezen standaard-PIDs (`010D` snelheid, `010C` RPM, `0105`): Pearson/cross-correlatie op 1 Hz, daarna lineaire fit `schaal·raw+offset` → eenheid/schaal. Wielsnelheden komen bij snelheid vanzelf bovenaan (LibreCAN: vier wielsnelheden matchen één OBD-snelheid).
5. **Fingerprint vooraf**: vergelijk waargenomen ID-set met opendbc-DBC's (Giorgio: 0xDE, 0xEE, 0xFC, 0xFE, 0x101, 0x116…) en importeer naam/schaal bij ≥N overeenkomsten; markeer "schaal estimated" zoals in de DBC-comments.
6. Beperkingen: alleen bussen die de gateway doorlaat; bij SGW vaak niets bruikbaars passief; geen eenheid zonder referentiesignaal; 29-bit/ISO-TP-diagnoseverkeer eerst uitfilteren (7E0–7EF, 18DAxxF1) anders vervuilt het BFR.

## 10. Wat wel/niet bundelen

| Bron | Bundelen? | Reden |
|---|---|---|
| OBDb (CC-BY-SA) | ja, als apart datapakket + attributie | enige gestructureerde bron; share-alike |
| opendbc `fca_giorgio.dbc` (MIT) | ja | passieve fingerprint + namen |
| OBDex (CC0), Wal33D (MIT) | ja | DTC-teksten |
| WiCAN-profielen (GPL-3.0 repo) | formaat kopiëren, data niet | licentie profielbestanden onduidelijk |
| danardi78, forumposts | nee, vraag toestemming | geen licentie |
| BACCAble | nee | niet-commercieel |
| Multiecuscan/AlfaOBD | nee | propriëtair |
