# Giulia en Stelvio: wat openbaar bekend is (ronde van 2026-12-31 en 2027-01-01)

Negen zoekrondes over openbare bronnen, daarna een tweede controle van ongeveer 290 gegevens tegen de bron. Wat fout of niet na te gaan bleek, staat
onder "Niet overgenomen". Niets hiervan is door AutoCAN op een echte auto geprobeerd; waar met opnames van een echte auto vergeleken is, staat dat
erbij.

## Instellingen van de auto (proxi)
Bytes tellen vanaf 1: in drie volledige uitlezingen van echte auto's (2019 en twee nieuwere, waaronder een uit 2024) staat de vaste tekst OUTPUT-SIT
op byte 12 tot 21. Byte 1 tot 11 is een nummer, 22 tot 25 een datum. De lijst staat in `autocan/functions/recipes/alfa_romeo.json` onder
`byte_readings`: alleen om een uitlezing uit te leggen, er kan niets mee geschreven worden.

| Byte | Bits | Wat | Zekerheid | Bron |
|---|---|---|---|---|
| 31 | 6 | Losse versterker van de fabriek | een bron | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 39 | 6 | Versterkt motorgeluid in de auto | een bron | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 58 | 0 | Start-stop | onbevestigd | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 |
| 59 | 2 | Koplampsproeiers | meerdere bronnen | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 59 | 7 | Mistlamp als bochtverlichting | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 |
| 63 | 0,1,2,3 | Type accu | een bron | https://giuliatech.com/t/multiecuscan-mes-settings-for-alfa-romeo-giulia-stelvio-popular-tweaks-list/80 |
| 63 | 7 | Openen zonder sleutel in de hand | meerdere bronnen | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 74 | 3 | Stoel schuift naar achter bij het uitstappen | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-11 |
| 78 | 0,1 | Standen van de luchtverdeling | een bron | https://forum.alfaholicy.org/en/threads/those-late-night-fun-with-proxi.174132/ |
| 87 | 6,7 | Remmen, eerste deel | onbevestigd | https://giuliatech.com/t/giulia-2-0-to-quadrifoglio-brake-upgrade-steel-rotors-parts-rear-calipers-proxi-alignment/225 |
| 90 | alle | Uitvoering van de auto | meerdere bronnen | https://www.giuliaforums.com/threads/vehicle-family-configuration-proxi-settings-lsd-etc.64086/ |
| 107 | alle | Land | meerdere bronnen | https://forum.alfaholicy.org/en/threads/automatic-headlights-in-the-rain.166807/page-3 |
| 115 | 3 | Wifi in het multimediascherm | meerdere bronnen | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 118 | 4 | Parkeersensoren | meerdere bronnen | https://forum.alfaholicy.org/en/threads/connecting-the-front-parking-sensors.179196/ |
| 126 | 7 | Paniekknop op de sleutel | meerdere bronnen | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 129 | 0,1,2,3 | Remmen, tweede deel | onbevestigd | https://giuliatech.com/t/giulia-2-0-to-quadrifoglio-brake-upgrade-steel-rotors-parts-rear-calipers-proxi-alignment/225 |
| 132 | 0 | Menu voor openen zonder sleutel | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 132 | 1 | Menu voor ontgrendelen op afstand | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 156 | 4 | Schakelpaddles | meerdere bronnen | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 157 | 0 | CarPlay en Android Auto, eerste deel | meerdere bronnen | https://giuliatech.com/t/help-on-android-auto-enabling/147 |
| 161 | 0,1 | CarPlay en Android Auto, tweede deel | meerdere bronnen | https://giuliatech.com/t/help-on-android-auto-enabling/147 |
| 163 | 3,4 | Pagina met turbodruk en koppel | onbevestigd | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-4 |
| 166 | 0,1 | Waarschuwing bij vermoeidheid | een bron | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 166 | 4,5 | Rijstrookhulp | meerdere bronnen | https://www.alfaowner.com/attachments/proxiconfig-pdf.1040419/ |
| 167 | 2 | Koplampen aan met de ruitenwissers | een bron | https://forum.alfaholicy.org/en/threads/automatic-headlights-in-the-rain.166807/page-3 |
| 173 | 0 | Dodehoekbewaking | meerdere bronnen | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-13 |
| 217 | 3 | Piep bij verkeersborden | een bron | https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 |

Byte 156 (schakelpaddles) kan AutoCAN nu ook zelf zetten, met back-up en afstemmen: vier bronnen noemen dezelfde bit.

Zoeken: een bestand over andere auto's van dezelfde groep (https://github.com/prototux/PSA-RE, Apache-2.0) noemt plaats 2023 in de
carrosseriecomputer voor een blok met dezelfde kop. Voor de Giulia is dat niet bewezen. AutoCAN kijkt daar eerst en beoordeelt wat er staat zoals
elke andere plaats.

## Meetwaarden van de 2.0 benzine
`autocan/vehicles/data/packs/ingebouwd/alfa-benzine-20.json`: 79 waarden van motor, versnellingsbak, carrosseriecomputer, instrumentenpaneel en banden,
elk met eigen bron. De formules komen uit ObdMetrics (Apache-2.0) en zijn naast drie andere openbare lijsten gelegd.

- De open lijst van OBDb voor de Giulia gebruikt voor een deel van dezelfde plaatsen formules van de 2.2 diesel (turbodruk, luchtdruk). Daarom gaan
  de eigen formules voor bij benzine, en staat wat OBDb over de motorcomputer zegt bij een benzineauto altijd op onzeker. Bij een diesel blijft OBDb gelden.
- Het pakket wordt alleen gebruikt als de auto een Giulia of Stelvio op benzine is. Is niet bekend welke benzinemotor, dan staat alles op onzeker. Bij
  de 2.9 V6 wordt het niet gebruikt.
- Drie waarden zijn vergeleken met een openbare opname van een Giulia 2.0 uit 2017: turbodruk (hoogste 2792 mbar absoluut), olietemperatuur en versnelling.
- Achterbanden: de bronnen zijn het oneens of 40B3 links of rechts is. AutoCAN zegt dat erbij.

## Berichten op de bus
`autocan/dbc/fca_giorgio.dbc`, met de vergelijking met 2,2 miljoen berichten van een echte auto in `autocan/dbc/SOURCES.md`.

## Problemen, terugroepacties, vloeistoffen en klusjes
`autocan/kb/data/model_giorgio.json`, getoond op de kaart van de auto in Garage en bij foutcodes: 19 gekende problemen, 21 terugroepacties (Verenigde
Staten, Canada, Europa, Duitsland), 26 technische gegevens, 7 klusjes zonder gereedschap en 33 foutcodes die in geen enkele open lijst een Alfa-betekenis
hadden. Bronnen: 459 berichten van de fabrikant bij de Amerikaanse overheid (van 99 is de volledige tekst gelezen), handleidingen van 2017 tot 2025 en de
registers van terugroepacties.

- Of een terugroepactie voor een bepaalde auto geldt weet alleen de dealer. AutoCAN zegt dat er altijd bij.
- C1417 en C1418 betekenen bij een Jeep iets anders. De betekenissen gelden daarom alleen voor Alfa Romeo.
- De Amerikaanse en de Europese handleiding noemen voor sommige vloeistoffen andere normen. AutoCAN toont de Europese.

## Computers in de auto
| Plaats | Computer | Zekerheid |
|---|---|---|
| 18DA10F1 | Motor: Marelli MM10JA (2.0), Bosch MED17.3.5 (2.9, twee stuks), Bosch EDC17C69 (2.2) | hoog |
| 18DA18F1 | Automaat ZF 8HP50 (2.0) of 8HP75 (2.9) | hoog |
| 18DA28F1 | Remmen, Continental MK C1 | hoog |
| 18DA40F1 | Carrosseriecomputer | hoog |
| 18DA60F1 | Instrumentenpaneel | hoog |
| 18DAC7F1 | Sleutels en banden | hoog |
| 18DA2AF1 | Stuur | middel |
| 18DA58F1 | Airbags | middel |
| 18DA98F1 | Klimaat | middel |
| 18DA1AF1 | Verdeelbak (Q4) | middel |

De namen met zekerheid middel of laag worden niet gebruikt om een computer te herkennen: AutoCAN laat de computer zelf zeggen wat hij is. Een verkeerde naam
zou anders bepalen of er naar geschreven mag worden.

Vanaf begin 2018 zit er een beveiligingspoort in: lezen gaat, wissen en instellen niet zonder aanmelding. AutoCAN omzeilt die niet.

## Niet overgenomen
| Wat | Waarom |
|---|---|
| BACCAble | De licentie verbiedt gebruik in een programma als dit. |
| 1891 tot 1894 als klopsensor per cilinder | Twee bronnen spreken elkaar tegen; metingen op een auto wijzen op oliedruk. |
| 3813 als kwaliteit van de olie | Niet duidelijk of het slijtage is of wat er overblijft. |
| Zekering van pen 16 van de diagnosestekker | Eén zwakke bron. |
| Volgorde om de remmen te ontluchten | Zonder de luchtcontrole van de dealer onvolledig, en het gaat om remmen. |
| Waarden om onderdelen te laten bewegen uit ObdMetrics | AutoCAN stuurt alleen onderdelen aan met een eigen, nagekeken recept. |
| Aanhaalmomenten, accucapaciteit, normale oliedruk | Geen enkele goede bron gevonden. |
| Tabellen van de motorcomputer van de 2.0 | Nergens openbaar en vrij. Alleen verkochte pakketten. |
| Manieren om de beveiligingspoort of handtekeningen te omzeilen | Doet AutoCAN niet. |

## Nog onbekend
De betekenis van P1B13, P1B14, P1D90, P1DB2 en P1DB7 (wel bekend: ze horen bij de automaat), de plaats van de radio, de stoelen en de dodehoeksensoren, de
checksum van de MM10JA, en of de gegevens voor 2017 tot 2022 ook voor het nieuwe instrumentenpaneel van 2023 gelden.
