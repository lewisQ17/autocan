# Scripts voor iedereen (v3.2)

AutoCAN is er voor elke auto, niet voor één merk. De scriptbibliotheek heeft daarom **123 scripts** (56 uit v3, 67 nieuw) waarvan het
overgrote deel op elke auto met standaard-OBD-waarden werkt, plus een paar merkpakketten die alleen lezen en melden.

> **Eerlijk.** Niets hiervan is op een echte auto geprobeerd. Alles is getest op de ingebouwde simulator, die zeven verschillende auto's
> nabootst (`giulia`, `golf`, `corolla`, `focus`, `ev`, `oude`, `x29`). De simulator is een testinstrument voor ontwikkelaars: een
> gewone gebruiker ziet hem niet. Waarden en grenzen in de scripts zijn voorbeelden met een reden in de kop, geen waarden van een fabrikant.

## Wat is er

| Soort | Aantal | Voorbeelden |
|---|---|---|
| Op elke auto met standaardwaarden | 78 | motor te warm, tank, accu, actieradius, kosten per 100 km, datalogger, 0 naar 100, 60 naar 120, schakellicht met geluid |
| Foutcode-uitleg (12) | 12 | tankdop, lambdasonde, thermostaat, turbo, roetfilter, EGR, gaspedaal-sensor, communicatie |
| Diesel (7, waarvan 2 foutcode-scripts hierboven) | 7 | roetfilter brandt schoon, veel korte ritten, AdBlue, uitlaat- en filtertemperatuur |
| Elektrisch en hybride (7) | 7 | lading van de rijaccu, verbruik in kWh per 100 km, actieradius, 12 volt-accu, elektrisch aandeel |
| Per merk, alleen lezen (14) | 14 | Volkswagen-groep, Toyota, BMW, BYD, Volvo, Hyundai/Kia, Ford (wielsnelheden, lampjes, olie, helling) |
| Bedienen (hoort bij een geleerde knop) | 7 | spiegels, stoelverwarming, achterruitverwarming ... (uit v3) |

Elk script heeft in de kop: een omschrijving, categorie, moeilijkheid, wat het nodig heeft, een eerlijke `let-op` en één of meer `bron`-regels.
**Elke grens en elk getal heeft daar een reden** (SAE J1979, de AutoCAN-kennisbank, natuurkunde, een gangbaar advies, of "eigen keuze").
Getallen die van jouw auto afhangen (tankinhoud 50 liter, literprijs 1,85 euro, accu-inhoud 60 kWh, onderhoudsinterval 15.000 km,
schakeltoerental) zijn **voorbeelden** en staan als zodanig vermeld: pas ze aan in het script.

Geen van de nieuwe scripts stuurt iets naar de auto. Ze lezen en melden, of ze nemen op. Alleen een script dat een knop bedient werkt met een
knop die je zelf hebt aangeleerd (zie hieronder), en alleen via de veiligheidscontrole.

## Pakketten in één tik

Bibliotheek > **Pakketten in één tik**: Dagelijks gebruik, Accu, Brandstof, Circuit en sprint, Diesel, Elektrisch en hybride,
Opnames, Foutcodes begrijpen, Onderhoud (een pakket heet net als zijn categorie). Elk pakket toont **vóór het laden** hoeveel scripts bij jouw auto passen
("Van de 10: 7 passen zeker, 2 misschien, 1 past niet bij deze auto") en per script waarom. *Laad* zet de passende scripts in je lijst, uit. *Laden en aanzetten* doet hetzelfde en zet ze daarna aan (jouw keuze, via de tweede knop); de bibliotheek meldt dan welke scripts nog op een waarde van jouw auto wachten.
*Laden en aanzetten* zet ze ook aan. Wat niet past (een dieselregel op een benzineauto) blijft weg en krijgt een reden.

## Een knop aanleren

Een script als "Spiegels omlaag bij achteruit" bedient iets en heeft een knop nodig die jij AutoCAN hebt laten zien. In de bibliotheek en bij
Scripts staat per script wat nog mist ("Nog niet klaar: leer eerst spiegels omlaag, spiegels terug") met een knop **Leer deze knop**.
Die opent Ontdekken met een gids in vier stappen (meekijken, knop indrukken en *Dit was ik* tikken met de naam al ingevuld, één keer testen met de
auto stil, klaar). Terug in de bibliotheek meldt het script **Klaar** en past het bij je auto. Dit werkt voor elk merk; AutoCAN neemt alleen op wat
jouw auto doet. Berichten met een teller of controlegetal kan AutoCAN niet veilig terugsturen; dat zegt de gids dan in gewone woorden.

## Geluid

`melding alarm` piept en `zeg "..."` spreekt op elk scherm waar AutoCAN open staat, nadat je daar een keer op het scherm hebt getikt (regel van de browser). Met het scherm uit of de app dicht hoor je niets.

## Zelf schrijven: wat de taal kan

    script "Naam"
    cooldown 5s                 (optioneel, standaard voor 'als')
    max per minuut 30           (optioneel)
    verouderd na 3s             (optioneel: wanneer een signaal als onbekend telt)

    als <voorwaarde> [gedurende 5s] [cooldown 30s]     reageert op verandering naar waar; 'anders' op verandering naar onwaar
      <opdrachten>
    anders
      <opdrachten>
    zolang <voorwaarde> elke 2s [gedurende 5s] [cooldown 10s]
    elke 5m
    bij foutcode nieuw | P0420, P0171
    bij start rit | bij einde rit

    bij bericht 0x123 [bus 1] | bij verandering <signaal> | bij verbonden | bij verbroken | bij motor start|stop
    bij tijd 07:30 | bij toets "m" | bij timer naam | bij knop|schakelaar "Naam" | bij schuif "Naam" van 0 tot 10 stap 1
    onthoud naam = waarde       (blijft bewaard na een herstart)
    functie naam(a, b)          (met `geef waarde`; aanroepen in een berekening of met `roep`)
    test "naam"                 (alleen met de knop; `verwacht <voorwaarde>|bericht 0x123 binnen 5s ["tekst"]`)

`gebruik "Rekenhulp"` bovenaan haalt de functies uit een ander bewaard script. Dat hoeft niet aan te staan, en mag zelf geen `gebruik` hebben.
`bij signaal van buiten "starten"` reageert op een MQTT-bericht, zie *Van en naar je eigen systemen*.

Opdrachten: doe <geleerde actie>, melding [info|ok|waarschuwing|alarm] "tekst {signaal}", zeg "...", log "...",
markeer "...", lees/vraag <PID>, lees uds 0x7E0 "22 F1 90" [van 0x7E8] als x, lees obd <signaal> als x,
lees foutcodes als x, start/stop opname, start timer naam 10s, stop timer naam, wacht, zet, als/anders,
herhaal N keer [met i] (hoogstens 100), schrijf "bestand" a, b (CSV), publiceer naam = waarde ["eenheid"] (script.naam),
stuur bericht 0x123 [1, 2] [bus 1] [uitgebreid] en antwoord 0x123 [..] (alleen simulator).

`stuur` en `antwoord` werken pas nadat een mens precies die tekst goedkeurde, en gaan door dezelfde beveiliging als
zelf zenden; nooit naar een diagnose-adres. Lezen kan alleen met leesdiensten.

Vanaf de opdrachtregel: `autocan opnames`, `omzetten`, `controleer`, `droogtest`, `dump`, `lees 7E0 F190`; `autocan --script NAAM` zet een script aan na het verbinden.

In de app staat dezelfde uitleg met voorbeelden die je invoegt: Scripts > Eigen scripts > *Hulp bij de scripttaal*.

## Van en naar je eigen systemen

- **Naar buiten**: `melding alarm "Motor te warm: {koelvloeistof}" naar "telefoon"`. De ontvanger maak je zelf bij Instellingen > Koppelingen > *Meldingen
  van scripts*: een pushdienst met platte tekst, een eigen webadres (JSON) of je MQTT-server. Een script kan geen adres bevatten, verstuurt hoogstens 12
  berichten per minuut en krijgt het token nooit te zien. Lukt het niet, dan staat de reden in het scriptlogboek en loopt het script door.
- **Naar binnen**: zet bij Koppelingen *Signalen van buiten toelaten* aan. Een bericht op `<basis>/<auto>/in/starten` (het juiste onderwerp staat daar op het
  scherm) start `bij signaal van buiten "starten"`; `{waarde}` is de inhoud. Hoogstens 120 per minuut.
- **Nooit naar de auto.** Een script dat naar buiten luistert mag niets sturen, bedienen of opvragen. Ook een ander script dat met zo'n waarde rekent
  (`script.naam`) wordt geweigerd op het moment dat het iets wil sturen.
- **Gedeelde functies en goedkeuring**: stuurt een functie uit een ander script een bericht, dan hoort die tekst bij wat jij goedkeurt. Verandert ze, dan
  vervalt de goedkeuring.

## Bestanden en agents

- **Downloaden**: elk script heeft *Download .script* (bibliotheek en Scripts); *Alles bewaren* geeft een zip. **Laden**: *Eigen script laden*
  (`.script` of `.zip`); per bestand staat wat gelukt is of waarom niet. Geladen scripts staan uit.
- **Agents** (MCP/HTTP, onder de bestaande niveaus): lezen (1) `list_scripts`, `get_script`, `list_script_library`, `list_script_packs`,
  `validate_script`, `dry_run_script`; bewaren (2) `save_script`, `update_script`, `check_script`, `install_library_script`, `install_script_pack`;
  aanzetten (3) `enable_script`. Een pakket dat een agent laadt staat uit. Getest in `tests/scriptlib/test_agent_scripts.py`.

## Wat de audit vond en wat er is verbeterd

1. **`markeer` zonder lopende opname** gaf een foutmelding met traceback in het logboek en het moment ging verloren. Nu komt de markering in het
   scriptlogboek ("niet in een opname: er liep geen opname") en gaat het script door.
2. **Waarden die een PID onder een andere naam publiceert** (`mil`, `dtc_count`, `def_level` voor AdBlue, `runtime_0`) werden nooit opgevraagd:
   een script dat ze las deed stil niets. Ze zijn nu bekende namen en worden opgevraagd (`names.subkey_pids`).
3. **Oordelen die te optimistisch of onjuist waren**: een signaal dat in `# vereist:` staat telt nu mee voor het oordeel (een script dat alleen
   logt maar zijn waarde niet kan krijgen zei "deels"); een elektrische auto krijgt bij een diesel- of benzinescript "past niet: jouw auto is
   elektrisch" in plaats van "onbekend"; merknamen worden zonder accenten vergeleken (Škoda) en met alternatieven (`volkswagen|audi|seat|cupra|skoda`).
4. **Piek-logboeken met een venster van 10 minuten** gaven "onbekend" bij een rit korter dan 5 minuten (een venster heeft de helft aan data nodig).
   Ze houden nu per rit zelf het maximum bij.
5. **UI**: het uploadbericht las een veld dat de server niet geeft (`count`) en toonde dus nooit hoeveel scripts er bij kwamen; de moeilijkheid
   "gevorderd" werd niet vertaald.

6. **De meegeleverde opendbc-bestanden (Volkswagen, Toyota, Ford, BYD ...) konden niet op naam geladen worden** (`POST /api/dbc/load` kende alleen de
   Alfa-bestanden), dus de merkscripts kregen nooit een `dbc.*`-waarde. `session/dbcman.py` laadt ze nu ook (kleine ingreep buiten de scriptmap).
7. **"Dit was ik" gebruikte een venster van 5 seconden.** Op een telefoon verschijnt de verandering pas na enkele seconden in de lijst en tik je er
   daarna op: de knop werd dan geweigerd ("veranderde niet in de laatste 5 seconden"). Het venster is 30 seconden (`web/js/screens/discover.js`).

## Wat niet kon of niet gelukt is

- **Waarden die in de meting nooit binnenkwamen** (M bij elke nagebootste auto): `mogelijke-klop`, `ethanol-in-de-tank`, `onderhoud-motoruren`, `adblue-laag` en de BMW-, Volvo- en Hyundai-scripts. Reken er niet op tot je op jouw auto een waarde ziet.
- **Echte auto**: nergens geprobeerd. Elke uitspraak over een merk komt uit een databestand van een *verwante* auto (opendbc, MIT) of uit een standaard.
- **Honda**: de meegeleverde Honda/Acura-DBC bevat alleen radar- en snelheidsberichten; daar valt niets zinnigs uit te lezen. Daarom geen Honda-script.
- **Merkscripts laden hun database niet vanzelf**: een mens laadt hem eerst (CAN-monitor, tab DBC). Elk merkscript zegt welke in zijn `let-op`.
- **Merkscripts live**: de simulator stuurt de berichten van Volkswagen, Toyota, Ford en BYD (hun DBC). BMW, Volvo en Hyundai/Kia hebben geen
  gesimuleerde auto: hun scripts zijn alleen met een nagemaakte tijdlijn (droogtest) en een controle op de signaalnamen getest.
- **Knop aanleren**: de simulator kan alleen bij de Alfa Romeo een knop indrukken (de comfortbus met spiegelknop). De andere gesimuleerde auto's
  hebben geen schakelberichten; het pad is daar dus niet in een browser bewezen, wel is het niet merkgebonden (zelfde backend en gids).
- **Foutcode-scripts** worden live niet uitgelokt (een scan duurt te lang per testronde); ze zijn met de gebeurtenissenroute van de motor in
  de droogtest bewezen.
- **Veel scripts tegelijk** op een trage auto: de motor vraagt dan sommige waarden zo weinig op dat ze verouderd zijn (`verouderd na ...`) en een
  script wacht. Dat is het ophaalschema van de app (`session/core.py`), niet iets in de scripts. Zet liever een pakket aan dan alle 123.
- **Afgeleide waarden** (`g_kracht`) hebben een snelle snelheidswaarde nodig; op de trage oude auto en bij veel scripts tegelijk komen ze soms niet binnen.

## De matrix: wat doet welk script op welke auto

Gemeten met `tests/scriptlib/audit_live.py`: de echte app per gesimuleerde auto (eigen poort en gegevensmap), de scripts in groepen van acht
geïnstalleerd en aangezet, 35 seconden per groep gereden met ritgebeurtenissen (rit stopt, rit start, rit stopt), daarna wat er echt gebeurde uitgelezen. Bij de merkscripts is eerst de bijpassende database geladen (`vw_mqb`, `toyota_prius_2010_pt`, `ford_cgea1_2_ptcan_2011`, `byd_atto3`), zoals een mens dat in de CAN-monitor doet. Dat geeft de volgende uitkomst: de Volkswagen-, Toyota-, Ford- en BYD-scripts krijgen hun waarden binnen op de bijpassende gesimuleerde auto. Dat het oliepeil-, roetfilter- en wielspin-script daar reageert komt doordat de simulator voor signalen die hij niet echt nabootst een vaste standaardwaarde zendt; dat zegt niets over een echte auto.

<!-- matrix:start -->
## De matrix

Elke cel: **wat het script werkelijk deed** op die gesimuleerde auto, dan het oordeel van de bibliotheek op dat moment (ja, deels, nee).

W = reageerde tijdens de testrit, K = alles komt binnen maar de situatie waar het op wacht kwam niet voor, M = een waarde die het script nodig heeft kwam nooit binnen (de bibliotheek zegt dat in gewone woorden), F = fout.

Totalen per auto (W, K, M, F = wat het script deed; ja, deels, nee = het oordeel van de bibliotheek):

| Auto | Gemeten | W | K | M | F | ja | deels | nee |
|---|---|---|---|---|---|---|---|---|
| giulia (Alfa Romeo Giulia 2.0 turbo, benzine) | 123 | 13 | 85 | 25 | 0 | 86 | 4 | 33 |
| golf (Volkswagen Golf 2.0 TDI, diesel) | 123 | 15 | 85 | 23 | 0 | 90 | 5 | 28 |
| corolla (Toyota Corolla Hybrid, benzine + elektrisch) | 123 | 13 | 83 | 27 | 0 | 85 | 6 | 32 |
| focus (Ford Focus 1.0 EcoBoost, benzine) | 123 | 15 | 82 | 26 | 0 | 86 | 4 | 33 |
| ev (Elektrische auto, BYD Atto 3) | 123 | 10 | 36 | 77 | 0 | 46 | 13 | 64 |
| oude (Oude auto uit 2006, Opel Astra benzine) | 123 | 6 | 51 | 66 | 0 | 52 | 25 | 46 |
| x29 (Chrysler Pacifica 3.6, benzine) | 123 | 14 | 83 | 26 | 0 | 86 | 4 | 33 |

### Motor beschermen

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `foutcode-egr` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `foutcode-gaspedaal-sensor` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `koelvloeistof-piek-logboek` | W ja | W ja | M deels | W ja | M deels | M deels | W ja |
| `turbodruk-piek-logboek` | W deels | W deels | W deels | W deels | M deels | M deels | W deels |
| `inlaatlucht-te-warm` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `katalysator-te-heet` | K ja | M nee | M nee | K ja | M nee | M nee | K ja |
| `foutcode-koelvloeistofsensor` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `koude-motor-rustig` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `lang-op-volle-kracht` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `mogelijke-klop` | M ja | M nee | M ja | M ja | M deels | M deels | M ja |
| `opwarmen-klaar` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `motor-te-warm` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `olietemperatuur-bewaken` | K ja | K ja | M nee | K ja | M nee | M nee | K ja |
| `oververhitting-vroeg` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `lage-toeren-zware-last` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `foutcode-thermostaat` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `toeren-te-hoog` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `turbo-te-weinig-druk` | K deels | K deels | K deels | K deels | M nee | M deels | K deels |
| `turbo-nalopen` | K deels | K deels | K deels | K deels | M nee | M deels | K deels |
| `foutcode-turbo-druk` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `vol-gas-koude-motor` | K ja | K ja | K ja | K ja | M nee | M deels | K ja |
| `oververhitting-in-stilstand` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |

### Accu

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `accu-zwak-bij-stilstand` | K ja | K ja | K ja | K ja | M deels | M deels | K ja |
| `accu-gezondheid-logboek` | W ja | W ja | W ja | W ja | W ja | M deels | W ja |
| `accu-logboek` | W ja | W ja | W ja | W ja | W ja | M deels | W ja |
| `accu-trend-daling` | K ja | K ja | K ja | K ja | M nee | M deels | K ja |
| `dynamo-bij-stationair` | K ja | K ja | K ja | K ja | M nee | M deels | K ja |
| `laadspanning-te-hoog` | K ja | K ja | K ja | K ja | M nee | M deels | K ja |
| `laadspanning-te-laag` | K ja | K ja | K ja | K ja | M nee | M deels | K ja |
| `foutcode-laadsysteem` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `startspanning-meten` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |

### Brandstof

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `actieradius-schatting` | K ja | K ja | K ja | K ja | M nee | M nee | K ja |
| `kosten-per-100-km` | K ja | K ja | K ja | K ja | M deels | M deels | K ja |
| `ethanol-in-de-tank` | M nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `lang-stationair` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `lange-rit-startcheck` | W ja | W ja | W ja | W ja | M nee | M nee | W ja |
| `actieradius-laag` | K ja | K ja | K ja | K ja | M nee | M nee | K ja |
| `niet-warmdraaien` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `snelheid-en-verbruik` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `tank-bijna-leeg` | K ja | K ja | K ja | K ja | M nee | M nee | K ja |
| `verbruik-logboek` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `verbruik-te-hoog` | K ja | K ja | K ja | K ja | M deels | M deels | K ja |
| `stationair-kosten` | K ja | K ja | K ja | K ja | M deels | K ja | K ja |
| `zacht-gas-geven` | K ja | K ja | K ja | K ja | M deels | M deels | K ja |

### Onderhoud

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `banden-kou-herinnering` | K ja | K ja | K ja | K ja | K ja | M nee | K ja |
| `brandstofcorrectie-ver-weg` | K ja | M nee | K ja | K ja | M nee | K ja | K ja |
| `foutcode-communicatie` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `foutcode-nieuw-uitleg` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `recent-gewist` | K ja | K ja | K ja | K ja | M nee | M nee | K ja |
| `onderhoud-grote-beurt-km` | K ja | K ja | M nee | M nee | K ja | M nee | K ja |
| `katalysator-code` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `motorlampje-kilometers` | W ja | W ja | W ja | W ja | M nee | M nee | W ja |
| `onderhoud-kleine-beurt-km` | K ja | K ja | M nee | M nee | K ja | M nee | K ja |
| `foutcode-lambdasonde-verwarming` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `te-arm-te-rijk-code` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `motor-wordt-niet-warm` | K ja | K ja | K ja | K ja | M nee | M nee | K ja |
| `nieuwe-foutcode` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `onderhoud-motoruren` | M nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `foutcode-tankdop` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `misfire-code` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |

### Rijstijl

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `eigen-snelheidsgrens` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `hard-optrekken` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `hard-remmen` | K ja | K ja | K ja | K ja | K ja | K ja | W ja |
| `lange-rit-pauze-eenmalig` | K ja | K ja | K ja | K ja | M nee | M nee | K ja |
| `pauze-herinnering` | K ja | K ja | K ja | K ja | M nee | M nee | K ja |

### Circuit en sprint

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `nul-naar-honderd` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `zestig-naar-honderdtwintig` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `track-logboek` | W ja | W ja | W ja | W ja | W ja | W ja | W ja |
| `g-kracht-piek-logboek` | W ja | W ja | W ja | W ja | W ja | W ja | W ja |
| `hard-optrekken-markeren` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `pit-in-temperaturen` | K ja | K ja | M deels | K ja | M nee | M deels | K ja |
| `honderd-naar-nul` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `circuit-afkoelronde` | K ja | K ja | M nee | K ja | M nee | M nee | K ja |
| `schakellicht-benzine` | K ja | K nee | K ja | K ja | M nee | K deels | K ja |
| `topsnelheid-van-de-rit` | W ja | W ja | W ja | W ja | W ja | W ja | W ja |
| `turbo-piek-markeren` | K deels | K deels | K deels | K deels | M deels | M deels | K deels |

### Opnames

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `datalogger-basis-10s` | W ja | W ja | W ja | W ja | W ja | W ja | W ja |
| `elke-rit-opnemen` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `markeren-bij-hard-remmen` | K ja | K ja | K ja | K ja | M ja | K ja | K ja |
| `opname-bij-lage-accuspanning` | K ja | K ja | K ja | K ja | M nee | M deels | K ja |
| `opname-bij-foutcode` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `opname-bij-onrustig-stationair` | W ja | W ja | K ja | W ja | M nee | K ja | W ja |
| `opname-bij-sportief-rijden` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `opname-bij-hoge-temperatuur` | K ja | K ja | K ja | K ja | M nee | K ja | K ja |
| `opname-bij-vol-gas` | K ja | K ja | K ja | K ja | M deels | M deels | K ja |
| `rit-samenvatting-logboek` | W ja | W ja | W ja | W ja | W ja | W ja | W ja |

### Comfort

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `achterruitverwarming-bij-kou` | K nee | K nee | K nee | K nee | M nee | M nee | K nee |
| `airco-bij-warm-weer` | K nee | K nee | K nee | K nee | M nee | M nee | K nee |
| `ijsgevaar` | K ja | K ja | K ja | K ja | K ja | M nee | K ja |
| `spiegels-inklappen-na-stoppen` | K nee | K nee | K nee | K nee | M nee | K nee | K nee |
| `spiegels-omlaag-bij-achteruit` | K nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `spiegels-uitklappen-bij-starten` | K nee | K nee | K nee | K nee | M nee | K nee | K nee |
| `stoelverwarming-bij-kou` | K nee | K nee | K nee | K nee | M nee | M nee | K nee |
| `stuurverwarming-bij-kou` | K nee | K nee | K nee | K nee | M nee | M nee | K nee |
| `rit-start-welkom` | W ja | W ja | W ja | W ja | W ja | W ja | W ja |

### Diesel

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `adblue-laag` | M nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `foutcode-rail-druk` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `dpf-regeneratie-bezig` | M nee | M ja | M nee | M nee | M nee | M nee | M nee |
| `diesel-temperaturen-logboek` | M nee | M deels | M nee | M nee | M deels | M deels | M nee |
| `foutcode-roetfilter` | K ja | K ja | K ja | K ja | K ja | K ja | K ja |
| `schakellicht-diesel` | K nee | K ja | K nee | K nee | M nee | K deels | K nee |
| `korte-ritten-roetfilter` | K nee | K ja | K nee | K nee | K deels | K deels | K nee |

### Elektrisch en hybride

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `ev-12v-accu-controle` | K ja | K ja | K ja | K ja | K ja | M deels | K ja |
| `ev-actieradius-schatting` | M nee | M nee | K ja | M nee | K ja | M nee | M nee |
| `ev-batterij-rit-logboek` | M nee | M nee | W ja | M nee | W ja | M nee | M nee |
| `hybride-elektrisch-aandeel` | K ja | K ja | K ja | K ja | M deels | K ja | K ja |
| `hybride-accu-logboek` | M nee | M nee | W ja | M nee | W ja | M nee | M nee |
| `ev-batterij-laag` | M nee | M nee | K ja | M nee | K ja | M nee | M nee |
| `ev-verbruik-schatting` | M nee | M nee | K ja | M nee | K ja | M nee | M nee |

### Per merk (alleen lezen)

| Script | giulia | golf | corolla | focus | ev | oude | x29 |
|---|---|---|---|---|---|---|---|
| `bmw-banden-vergelijken` | M nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `byd-banden-vergelijken` | M nee | M nee | M nee | M nee | K ja | M nee | M nee |
| `toyota-banden-vergelijken` | M nee | M nee | K ja | M nee | M nee | M nee | M nee |
| `vw-banden-vergelijken` | M nee | K ja | M nee | M nee | M nee | M nee | M nee |
| `volvo-banden-vergelijken` | M nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `hyundai-bandenlampje` | M nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `hyundai-klok-afwijking` | M nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `vw-klok-afwijking` | M nee | K ja | M nee | M nee | M nee | M nee | M nee |
| `vw-oliepeil-melding` | M nee | W ja | M nee | M nee | M nee | M nee | M nee |
| `hyundai-olietemperatuur` | M nee | M nee | M nee | M nee | M nee | M nee | M nee |
| `vw-roetfilterlampje` | M nee | W ja | M nee | M nee | M nee | M nee | M nee |
| `ford-helling-melding` | M nee | M nee | M nee | W ja | M nee | M nee | M nee |
| `vw-tankdoplampje` | M nee | K ja | M nee | M nee | M nee | M nee | M nee |
| `ford-wielspin-aanwijzing` | M nee | M nee | M nee | W ja | M nee | M nee | M nee |

## Oordeel en werkelijkheid liepen niet gelijk

- `dpf-regeneratie-bezig` op golf: oordeel ja, maar dpf_temp kwam nooit binnen
- `markeren-bij-hard-remmen` op ev: oordeel ja, maar afgeleid.versnelling_g kwam nooit binnen
- `mogelijke-klop` op corolla: oordeel ja, maar afgeleid.klop_indicatie kwam nooit binnen
- `mogelijke-klop` op focus: oordeel ja, maar afgeleid.klop_indicatie kwam nooit binnen
- `mogelijke-klop` op giulia: oordeel ja, maar afgeleid.klop_indicatie kwam nooit binnen
- `mogelijke-klop` op x29: oordeel ja, maar afgeleid.klop_indicatie kwam nooit binnen


<!-- matrix:end -->
