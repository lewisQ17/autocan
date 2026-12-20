# Schrijven met een extern toestel (MM10JA en andere computers die AutoCAN niet zelf schrijft)

Code: `autocan/tune/pro/extwrite.py`, `extwrite_routes.py`, UI `autocan/web/js/screens/tune/pro/extwrite.js`. Onderzocht 2026-12-17.
Regels: docs/V4.md T1-T8. Geen code overgenomen; alleen feiten uit documentatie, in eigen woorden.

## Wat het is
De eerlijkste versie van "schrijf mijn eigen ECU" voor een computer waar AutoCAN geen schrijfmethode voor heeft: AutoCAN controleert het
bewerkte beeld en maakt een pakket (bestand + overzicht), jij schrijft het met een commercieel toestel, AutoCAN leest daarna alleen
en vergelijkt. AutoCAN schrijft zelf niets naar de MM10JA.

## Feiten, bronnen, zekerheid
| Feit | Zekerheid | Bron |
|---|---|---|
| Autotuner noemt MM10JA (Giulia/Stelvio 2.0 TB): OBD lezen; OBD schrijven met "ADAPTATION REQUIRED"; bench lezen+schrijven (adaptatie nodig); boot lezen+schrijven (adaptatie mogelijk). Over checksum of handtekening staat niets. | hoog | https://www.autotuner.com/blogs/news/magneti-marelli-10ja |
| KESS3 (upgrade 1.86) noemt MM10JA alleen onder BENCH (lezen, schrijven, klonen); OBD niet genoemd. Een oudere K-TAG-vermelding (zoekresultaat, niet geopend) noemt checksum-correctie. | middel | https://www.alientech-tools.com/?p=103044 |
| Magic Motorsport Flex 4.7.1.0 en FGTech EOBD2 noemen MM10JA bench (flash+EEPROM, checksum); Dimsport adverteert ProTune-bestanden. Geen OBD-schrijven voor Flex/CMD gevonden. Corrigeert de regel "Flex: onbekend" in tune-ecu.md. | laag | tuning-shop.com (Flex-nieuws), dimsport.it (ProTune MM10JA), foxflashsupport.blogspot.com (2023) |
| Anekdote (2023): Foxflash OBD lukte niet op MM10JA, boot wel; klonen met Kess V2 mislukte. OBD-schrijven werkt dus niet bij elk toestel. | laag | foxflashsupport.blogspot.com |
| Geen openbare bron over handtekening/RSA, beveiligingssleutel of checksum van de MM10JA-kalibratie. Wat de "adaptatie" van de leverancier is, is niet beschreven; of het met toegangsbeveiliging of handtekeningen te maken heeft: onbekend (niet raden). De Security Gateway is een aparte poort op FCA 2018+. | middel | autotuner.com; docs/research/tune-ecu.md |
| SAE J1979 mode 09: 0x02 VIN, 0x04 CALID, 0x06 CVN, 0x0A computernaam. CVN is een controlegetal over de emissie-relevante kalibratie; een gewijzigde kalibratie verandert het meestal, maar ongewijzigd bewijst niet dat niets veranderde. | middel | docs.rs ecu_diagnostics (service09), ARB msc0623 |
| Welk formaat een extern toestel terug wil (heel beeld of alleen kalibratiegebied, eigen verpakking, wie de checksums herstelt) is voor de MM10JA nergens bevestigd. | laag | leverancierspagina's zwijgen erover |
| Master/slave- en KESS/Autotuner-bestanden zijn versleutelde bedrijfsformaten: AutoCAN opent ze nooit. | hoog | T-regels |

## Wat AutoCAN doet
1. Pakket (alleen mens): weigert zonder stock, bij een verboden tabel (emissies, kilometerteller, immobilizer, VIN), buiten de grenzen of bij
   een andere grootte. Gebruikt `TuneManager.export` (mens-poort, beleid, auditlog) en `_policy_problem`; geen eigen beleid. Het bestand is het
   opgeslagen beeld byte voor byte (zelfde grootte en indeling), plus `manifest.json` en `manifest.txt` (ECU, sha256 stock en nieuw,
   gewijzigde tabellen en bytes, gecontroleerde grenzen, beleidsnotities, "het toestel moet de checksums zelf corrigeren", wat onbekend is).
   Een agent kan alleen het bestaande verzoek van soort `export` indienen (tune/requests.py).
2. Controlelijst (alleen mens): stroom (lader of gemeten accu >= 12,6 V), serienummer overgetypt (moet gelijk zijn aan het serienummer in de
   ECU-sleutel van het beeld en aan de verbonden computer als die bekend is), originele uitlezing in AutoCAN geverifieerd + eigen kopie
   bevestigd, toestel en stand genoteerd. Bewaard bij de opdracht (`<home>/tune/extwrite/<id>/job.json`).
3. Controle vóór en na (alleen lezen, `ReadOnlyAdapter` van de eerste test: OBD 01/02/03/07/09/0A en UDS 0x22): standaard
   identificatie-DID's (F187-F18B, F190 VIN alleen lezen, F191-F195, F197, F19E), mode 09 CALID/CVN/naam, foutcodes 03/07/0A, MIL en
   gereedheidstesten. Vergelijking per waarde: gelijk / veranderd / niet uitgelezen; niets verzonnen. Geen foutcodes wissen, geen reset.
   Een agent mag deze leescontrole doen (zoals de eerste test) maar ziet alleen voortgang en een geredigeerde vergelijking.
4. Werkplaats: bij een gekoppeld voertuig komt de ronde als bestandsversie (label "aangepast") in de geschiedenis.

## Blijft onmogelijk (T1-T8)
Beveiligingssleutels voor echte ECU's, handtekening-omzeiling, Security Gateway-omzeiling, immobilizer, ontsleutelen van toestelbestanden,
emissie-, kilometer-, immobilizer- en VIN-tabellen. OBD-schrijven van de MM10JA door AutoCAN zelf: geen geverifieerde route (de leverancier
claimt het, met een niet-beschreven "adaptatie"). De schrijver in AutoCAN blijft alleen voor de simulator.

## Onbekend en bewust niet ingevuld
Formaat dat het toestel terug wil, checksum-correctie door het toestel, wat de adaptatie is, of OBD-schrijven werkt met jouw toestel.
Advies voor later (niet gedaan, buiten dit onderdeel): `families.py` mm10ja `obd_write=True` omschrijven als "leverancier claimt, AutoCAN
niet" en een tweede laag in `server/app.py::_UI_ONLY_PRO_WRITE` voor de mens-routes (de routes weigeren zelf al fail-closed).
Nooit getest op een echte auto of motorcomputer.
