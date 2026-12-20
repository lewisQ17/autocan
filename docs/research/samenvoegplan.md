# AutoCAN: samenvoegplan tegen dubbele schermen

De plan-inhoud komt uit de twee audits plus de code van de app: `app.js`, `home.js`, `overview.js`, `checkup.js`, `dtc.js`, `drive.js`, `live.js`, `settings.js`, `library.js`, `sw.js` en de tests. Wat ik niet heb nagekeken, staat onderaan.

## Voor de eigenaar

Je gevoel klopt. In de huidige app staan 26 schermen. Dezelfde dingen staan op meerdere plekken onder andere namen: de accu op 5 plekken, de scanknop onder 4 namen, "Thuis" en "Overzicht" bijna identiek, "Functies" als naam van twee schermen, en 3 systemen voor "waarschuw me".

Na het samenvoegen blijven er 14 schermen over. Alles blijft bereikbaar (als tab of kaart) en oude links blijven werken.

| | Nu | Straks |
|---|---|---|
| Onderaan | Thuis, Fouten, Rijden, Scherm, Meer | Thuis, Foutcodes, Rijden, Mijn scherm, Meer (gelijk gebleven, alleen één naam) |
| In "Meer", Eenvoudig | 16 knoppen | 9 knoppen in 3 groepen |
| In "Meer", Expert | 22 knoppen | 10 knoppen (de 9 plus Modules) |
| Scanknoppen | Volledige scan, Diepe scan, Volledige scan starten, Start scan | "Scan" en "Diepe scan" |

**Wat verdwijnt als scherm en waar het heen gaat**

| Oud scherm | Nieuwe plek |
|---|---|
| Overzicht | Thuis, onder "Details van de scan" |
| Live | Mijn scherm, tab "Alle waarden" |
| ritten | Rijden, tab "Ritten" |
| Prestaties | Rijden, tab "Meten" |
| Zelftests (Mode 06) | Foutcodes, Expert-sectie "Zelftests motor" |
| Meldingen, Scripts, Scriptbibliotheek | één scherm "Regels" met 4 tabs |
| Coderen | Functies, Expert-tab "Coderen" |
| CAN-monitor, Opnames | Ontdekken, Expert-tabs |
| Adapter testen | Verbinden, tab "Adapter testen" |
| Agents | Instellingen, tab "Agents" |

## Stap 0: eerst de basis (voor alle merges)

**A. Eén naam per ding.** Dit is een vaste lijst voor alle schermen, Help-teksten, tour, zoeken en tests.

| Ding | Enige naam | Verdwijnt |
|---|---|---|
| Het apparaatje in de OBD-poort | **adapter** | stekker, dongle, interface, OBD-stekker, namaakstekker. Dat is 66 plekken in de web-code, vooral `start.js` (20), `doctor.js` (18), `connect.js` (7) en `help.js` (4). |
| Foutcodes | **Foutcodes** (ook in de tabbalk) | Fouten, Uitleg bekijken |
| Eigen meters | **Mijn scherm** | Scherm, "Dashboard" in zichtbare tekst |
| Scan | **Scan** (`deep:false`) en **Diepe scan** (`deep:true`) | Volledige scan, Volledige scan starten, Start scan |
| Auto-onderdelen | **modules** | computers in je auto, regeleenheden, onderdeel, "Uit een onderdeel" |
| Motorlampje | **motorlampje** | MIL, motorstoringslampje, oranje motortje (alleen in de Woordenlijst) |
| Readiness (9 van 9) | **Keuringstests** | "Zelftests van de auto", Readiness-tests |
| Mode 06 | **Zelftests motor** | "Zelftests van de motorcomputer" |
| 12 V-batterij | **Accu** | Boordnet, Accuspanning, Spanning regeleenheid (in de zichtbare tekst) |
| Kan ik doorrijden | **Kan ik rijden?**, één plek (zie M1) | de herhalingen met andere woorden |
| Regelsysteem | **Regels** (script blijft alleen als bestandsnaam `.script`) | Scripts, Scriptbibliotheek, Bibliotheek |
| Regelpakketten | **Regelpakket** | |
| Auto-datapakketten | **Autopakket** | "Pakket laden" voor beide soorten |
| CAN-bestanden | **Opname** | |
| Ritgegevens vastleggen | **bijhouden** | "Ritten automatisch opnemen" en "Elke rit opnemen" |
| Logboeken | Instellingen-tab **Logboek**, Regels-tab **Uitgevoerd** | "Wat scripts deden" |
| Schakelaar voor schrijven | **Wijzigen in de auto toestaan** | Schrijfdiensten toestaan (15 plekken), "Instellingen in de auto laten wijzigen" |
| Het merk-uitlegscherm | **Functies** (de enige met die titel) | Coderen draagt die titel nu ook |

Maak voor de namen één bestand `autocan/web/js/names.js`. Daarin komen ook de eenheden voor de tellingen: één bron voor het aantal foutcodes (nu 9342 op Home en 9.533 in Instellingen), voor het aantal merkwaarden (3013 op Home en 500 op Live) en voor "29 beschrijvingen" tegenover "29 mogelijkheden".

**B. Redirect-mechanisme.**
- In `app.js` komt een `REDIRECTS`-tabel. `routeFromUrl()` (regel ~99) leest nu alleen `ROUTES.some(id===h)` en knipt alles na `?` af.
- Nieuw: bij een oude id wordt `location.replace('#nieuw?tab=x')` aangeroepen en de nieuwe route teruggegeven. De query blijft bewaard (de leerlink `#library?leer=…` in `learnguide.js:13` werkt nu al zo).
- Een tab wordt gekozen met een nieuwe helper `hashParam('tab')`. `?tab=` in de zoekbalk blijft werken.
- Een wrapper `screens/tabs.js` met `<Tabbed tabs=[{id,label,C,expert}]>` (op basis van `Seg` uit `ui.js:44`). De oude schermbestanden blijven bestaan als tab-inhoud, zodat de diff klein blijft.

| Oude hash | Wordt |
|---|---|
| `#overview` | `#home?tab=details` |
| `#live` | `#dash?tab=waarden` |
| `#trips` | `#drive?tab=ritten` |
| `#perf` | `#drive?tab=meten` |
| `#selftests` | `#dtc?tab=zelftests` |
| `#scripts` | `#rules?tab=eigen` |
| `#library` | `#rules?tab=bibliotheek` |
| `#alerts` | `#rules?tab=meldingen` |
| `#coding` | `#functions?tab=coderen` |
| `#can` | `#discover?tab=monitor` |
| `#rec` | `#discover?tab=opnames` |
| `#doctor` | `#connect?tab=test` |
| `#agents` | `#settings?tab=agents` |

- Expert-tabs mogen in Eenvoudig niet meer via een URL opengaan. Een redirect naar een Expert-tab valt in Eenvoudig terug op de bovenliggende tab. Dit sluit het gat dat beide audits vonden: de 6 Expert-schermen openen nu in Eenvoudig via de URL.

**C. Ook aanpassen.**
- `search.js` (regels 35, 41, 45, 79) en de `keywords` in `ROUTES` moeten naar de nieuwe routes wijzen. De zoektermen van de oude schermen worden bij het nieuwe scherm gezet, zodat "mode 06", "dyno" en "canbus" blijven werken.
- `TOUR` in `app.js` (stappen "Eerst verbinden" en "Mijn scherm") moet de nieuwe namen gebruiken.
- `sw.js:4`: zet `CACHE` van `'autocan-shell-v1'` op `'autocan-shell-v2'`. Anders serveert een telefoon met de oude cache oude schermbestanden naast de nieuwe `app.js`.
- Werk `docs/V3.md` bij (navigatiecontract).

## Merges, gesorteerd op effect

### M1. Thuis en Overzicht worden één Thuis (hoogste effect)
Dit raakt `#home`, `#overview` en de kaarten uit `checkup.js`.

**Resultaat:** één plek voor "hoe is mijn auto". Dit lost dubbelingen op voor accu, motorlampje, foutcodes, keuringstests en het "Kan ik rijden"-oordeel.

**Wat verhuist waar:**
- Thuis houdt het verdict, de Kan-ik-rijden-kaart, de 4 tegels, de scanknoppen en de startgids (`FirstRun`).
- Tegels: Accu, Motorlampje, Foutcodes en Modules. De vierde tegel "Onderdelen die antwoorden" komt uit `overview.js` (in Expert is dat "Protocol"). De tegel "Alle details" gaat weg.
- Onder een inklapbare sectie "Details van de scan" komen in volgorde: Voertuig (VIN), Accu (gauge plus Accutest), Keuringstests, Modules, Keuring, Geschiedenis en de knop "Rapport voor de garage".
- Deze details staan in Eenvoudig ingeklapt en in Expert open. De sectie is ook te bereiken via `#home?tab=details`.
- In `overview.js` staat de knop "Alle details ›" (regel 132) op de Modules-kaart en gaat naar Modules. Op Home heeft "Alle details" een andere bestemming. Beide labels worden "Naar Modules ›" en "Details van de scan".
- De kaart "Wat AutoCAN over jouw Volkswagen weet" (`CarKnowledge`, `carcard.js`) verhuist van Home naar de bovenkant van Functies.
- In `overview.js` valt de eigen `Summary` weg. Daarin staat dezelfde verdictzin plus regels als "Het motorlampje brandt", "Boordnet 14,2 V" en "Alle 9 zelftests klaar". Home krijgt één `Verdict` uit `verdictFrom()`.
- De regels voor motorlampje, foutcodes, accu en zelftests in dat verdict zijn de enige tekst. De tegels hieronder tonen alleen de waarde.
- Een gedeelde `ScanButtons`-component vervangt `startHomeScan` (`home.js`) en `startScan` (`overview.js`). Hij toont twee knoppen: "Scan" en, uitgeklapt of in Expert, "Diepe scan". Thuis heeft nu twee scanknoppen onder 2 namen ("Start scan" in het verdict en "Volledige scan" onderaan). Dat wordt één knop.

**Code:** `home.js` krijgt de details en `ScanButtons`. Er komt een `useBattery()`-selector (zie M4). `checkup.js` blijft bestaan en wordt in Home gemount. `overview.js` wordt een dunne tab-inhoud of verdwijnt na het verplaatsen van `VinCard`, `Readiness` en `EcuList`. Er komt een redirect voor `#overview`. `NAV_GROUPS` verliest `overview`.

**Tests die veranderen:**
- `ui_e2e.mjs`: de aanwezigheid van "Overzicht" in de Meer-lijst (die kijkt naar "Overzicht" en "Volledige scan"), plus de testbestanden die `#overview` of "Volledige scan" noemen. Dat is 1 testbestand voor beide teksten, met 6 testbestanden die `#home` gebruiken.
- Assertions op de scanknop-tekst worden "Scan".

### M2. Regels: Meldingen, Scripts en Scriptbibliotheek worden één scherm
Dit raakt `#alerts`, `#scripts` en `#library`.

**Resultaat:** één menu-item "Regels" met tabs **Meldingen** (standaard, voor een beginner), **Bibliotheek**, **Eigen regels** (de editor) en **Uitgevoerd** (het logboek van regels). Dit lost de drie systemen voor "waarschuw bij een grens" op.

**Wat verhuist waar:**
- `alerts.js`, `library.js` en `scripts.js` blijven de tab-inhoud.
- De 8 voorbeelden in Scripts (`scripts.js:11`, `EXAMPLES`) en de 5 in Meldingen overlappen met de bibliotheek. Eerst controleren, dan pas schrappen. Schrijf een scriptje of test dat elk voorbeeld vergelijkt met `scriptlib` (nog niet gelezen). Elk voorbeeld zonder gelijke wordt **eerst aan de bibliotheek toegevoegd** en pas daarna uit de editor gehaald. Zo verdwijnt er geen mogelijkheid. De editor krijgt dan een knop "Begin vanuit de bibliotheek ›".
- De Meldingen-voorbeelden (Koelvloeistof warm, Laadspanning laag enzovoort) zijn alarmen per apparaat. Die blijven op hun eigen tab, met een link "Meer voorbeelden in de Bibliotheek".
- In de bibliotheek hoort de naam van een pakket gelijk te zijn aan de naam van de categorie. Nu verschillen ze: "Circuit en sprint" tegenover "Circuit en plezier" tegenover "Track en fun", en "Opname bij problemen" tegenover "Opnames" tegenover "Opnames en logboek".
- `CATEGORY` staat in `library.js:16`. Maak daar één map van en laat de pakketten die map gebruiken. Ik heb de backend-categorieën nog niet gelezen.
- De dubbele regel "Past bij je auto" en "Past bij jouw auto" op één kaart wordt één regel.
- Namen die dubbel waren: "Elke rit opnemen" wordt "Elke rit bijhouden"; "Logboek elke 5 minuten" wordt dezelfde naam als de bibliotheek ("Verbruik elke 5 minuten noteren"); "Nieuwe foutcode melden" en "Elke nieuwe foutcode uitleggen" worden één script als de inhoud gelijk is.
- Het woord "Pakket" geldt alleen voor regelpakketten. Het datapakket in Live en Ontdekken heet "Autopakket".

**Code:** nieuwe route `rules` in `ROUTES`, en `NAV_GROUPS.Meer` krijgt `rules` in plaats van 3 ids. Redirects voor `scripts`, `library` en `alerts`. `learnguide.js:95` heeft hard-gecodeerde links `href="#library"` en `href="#scripts"`. Die werken via de redirect, maar zet ze liever direct goed.

**Tests:** 1 testbestand noemt "Scriptbibliotheek", 1 "Bibliotheek", 1 "Meldingen", 1 "Voorbeelden". Pas die aan. Scriptbibliotheek-tests in `tests/scriptlib` moeten gelijk blijven.

### M3. Live gaat in Mijn scherm; verversing en accu krijgen één bron
Dit raakt `#live`, `#dash` en `#drive`.

**Resultaat:** "Mijn scherm" heeft twee tabs, **Mijn scherm** en **Alle waarden**. Live heeft nu zijn eigen Start-knop; Rijden en Mijn scherm vullen zichzelf. Dat verschil verdwijnt, want de tab "Alle waarden" start de metingen zelf.

**Wat verhuist waar:**
- `live.js` wordt de tab "Alle waarden". De Start/Stop-knop blijft als pauzeknop.
- Live toont dezelfde 6 waarden drie keer: tegels, grafieklegenda en de lijst "Alle waarden". In Eenvoudig valt de lijst weg, omdat de tegel zelf de uitleg opent. Ik moet nog controleren dat dat werkt. In Expert blijft de lijst als compacte tabel.
- Waarden kiezen gebeurt op één plek. Nu kan dat in Live met "Waarden (6)" en op Mijn scherm met "Aanpassen". Laat "Aanpassen" de bron zijn en de Live-tab de selectie als een pagina "Live-selectie" opslaan, of zeg er eerlijk bij dat het twee keuzes zijn. Dit is de enige merge waar ik nog een ontwerpkeuze moet voorleggen.
- Verversingsfrequentie: Live heeft eigen keuzes (10/4/2/1/0,5 per seconde, `loadPref('liveInterval')`, `live.js:317`) en Instellingen heeft dezelfde lijst (`settings.js:57`). Eén constante `INTERVALS` in `names.js`. In Eenvoudig toont Live alleen "Ververst 4 keer per seconde" met een link naar Instellingen; in Expert blijft de keuze en die schrijft naar `settings.live_interval_ms`.
- De kaarten "Roetfilter en regeneratie" en "Waarden van de fabrikant" blijven op deze tab. De kaart "Wat antwoordt mijn auto echt?" gaat weg (zie M6).

**Accu (één bron).**
- De accuwaarde staat nu op 5 plekken met 4 namen en 3 waarden (14,3, 14,2, 14,1). Dat komt waarschijnlijk doordat de scanwaarde `v.battery_v` en de live-PID op verschillende momenten zijn gemeten. Dat heb ik niet bewezen.
- Maak één `useBattery()` die de live-waarde neemt als die jonger is dan ~5 s, anders de scanwaarde, met tijdstempel en één tekst per niveau. Gebruik hem in de statusbalk (`app.js`), Home, Rijden, Mijn scherm en Live.
- Eén `batteryLevel()` en één set teksten in `format.js` (nu `batteryInfo` in `home.js`, `batteryLevel` en `BATT_TEXT` in `overview.js`, en een eigen oordeel in `dashboards.js`: "Goed", "Laadt", "Ziet er normaal uit").
- De PID "Spanning regeleenheid" toont in de lijst de naam "Accu".

**Tests:** 3 testbestanden gebruiken `#live`, 6 gebruiken "Mijn scherm" (blijft). `ui_e2e.mjs` controleert dat Meer "Live" noemt. Dat moet weg uit die lijst.

### M4. Rijden krijgt Ritten en Meten (en één tijdmeting)
Dit raakt `#drive`, `#trips`, `#perf` en `drive.js` (`PerfCard`, regel 211).

**Resultaat:** Rijden heeft tabs **Cockpit**, **Ritten** en **Meten**.

**Wat verhuist waar:**
- De tijdmeting (0-100, 80-120, 100-0, kwart mijl) staat nu twee keer als kopie: `PerfCard` in `drive.js:211` en `PerfTab` in `performance.js:192`. Beide delen `loadPref('perfKind')`. Maak er één exportcomponent van in `performance.js` en gebruik die in tab Meten.
- De cockpit krijgt alleen een link "Tijdmeting klaarzetten ›". Het gaat om een meting die op een afgesloten terrein hoort, dus de veiligheidswaarschuwing blijft bij de tijdmeting zelf.
- Tab Meten heeft in Expert drie onderdelen: Optrekken, Vermogen en Rondetijden. In Eenvoudig alleen Optrekken.
- De banner "Rit loopt · Stop rit" staat nu in Rijden en in een eigen vorm in Ritten ("Er loopt een rit … Naar cockpit"). Er komt één banner boven de tabs.
- De lege tekst in Ritten ("start een rit op het tabblad Rijden") moet kloppen met het gedrag. Nakijken: wordt een rit vanzelf gestart via Instellingen "Ritten automatisch opnemen"? Pas de tekst aan op wat er echt gebeurt.

**Tests:** 2 testbestanden gebruiken `#drive`, 1 `#trips`. De route-lijst in `test_web.py` (de lijst met `trips`) wordt bijgewerkt.

### M5. Functies en Coderen: de naam-botsing weg
Dit raakt `#functions` en `#coding`.

**Resultaat:** één scherm "Functies" met de tab **Voor jouw merk** en, alleen in Expert, de tab **Coderen**.

**Wat verhuist waar:**
- `coding.js` heeft zelf de h1 "Functies" (regel 232), terwijl `functions.js:454` dezelfde titel heeft. De h1 van `coding.js` wordt "Coderen" en de tekst "Bij Functies staat…" wordt een link naar de tab.
- Beide schermen hangen aan dezelfde schakelaar. Die heet overal "Wijzigen in de auto toestaan" (15 plekken met "Schrijfdiensten").
- Functies heeft de uitleg dat AutoCAN niet kan uitlezen of iets aan staat 3 keer, en Home herhaalt het. Eén blok bovenaan blijft, de andere twee gaan weg.
- Tab Coderen blijft de waarschuwing houden ("nooit op een echte auto getest"). Dat is een echt risico bij schrijven en blijft dus staan.

**Tests:** 2 testbestanden gebruiken `#coding`, 1 `#functions`.

### M6. "Wat antwoordt mijn auto echt?" en Autopakket maar één keer
Dit raakt `#live` en `#discover` (`vehicle.js`: `ProbeCard`, `PacksCard`).

**Resultaat:** `ProbeCard` komt alleen nog in Ontdekken (`discover.js:429`), `PacksCard` alleen in Ontdekken Expert. Uit `live.js:410` en `live.js:412` worden ze weggehaald. De kaart "Waarden van de fabrikant" in Live krijgt een link "Onderzoek mijn auto ›" naar Ontdekken.

De kaart "Wat AutoCAN weet" (M1) verwijst nu ook naar Ontdekken. Dat klopt dan met de enige plek.

**Tests:** 2 testbestanden noemen "Onderzoek mijn auto". Controleer wat ze op Live verwachten.

### M7. Ontdekken, CAN-monitor en Opnames
Dit raakt `#discover`, `#can` en `#rec`.

**Resultaat:** Ontdekken heeft de tabs **Ontdekken**, en in Expert **Monitor** (de CAN-monitor) en **Opnames**. Ontdekken zet dezelfde monitor aan ("De CAN-monitor staat uit"), dus het is één onderliggend ding.

**Code:** `recordings.js:44` doet `go('can')` na het starten van een opname. Dat wordt `go('discover?tab=monitor')`. Als Ontdekken en de monitor allebei draaien, moeten tellers en "113 soorten" tegenover "116 unieke ID's" uit dezelfde bron komen (nu verschillen ze).

**Tests:** 1 testbestand noemt `#can`, 1 `#rec`, 2 `#discover`. `ui_e2e.mjs` controleert dat Expert "CAN-monitor" en "Opnames" toont. Die controle wordt "Ontdekken-tabs" in Expert.

### M8. Foutcodes: één oordeel, Zelftests erin
Dit raakt `#dtc` en `#selftests`.

**Wat verhuist waar:**
- Het oordeel "Kan ik rijden?" wordt één component `DriveVerdictCard` (uit `verdictFrom` in `home.js` plus `DriveSummary` in `dtc.js:66`). Op Home staat het kort (antwoord en een link "Waarom ›"). Op Foutcodes staat het volledig (de volledige DPF-zin, "Kijk eerst na"). Zo staat de zin één keer in zijn geheel.
- Per code in de uitklap staat nu ook "Kan ik doorrijden?" (`dtc.js:46`). Die kop wordt "Voor deze code" en toont alleen wat per code anders is.
- Zelftests (Mode 06) komen als Expert-sectie "Zelftests motor" onder Foutcodes. De Keuringstests (readiness) staan in Thuis, onder Details. Zo zijn er geen twee dingen meer met het woord "Zelftests".
- De link "Naar Modules ›" op Foutcodes (de kaart "Waarom ziet de garage meer dan ik?") wijst in Eenvoudig naar een scherm dat niet in het menu staat. De kaart blijft, en Modules krijgt een plek: zie "Menu".
- De Security Gateway-uitleg (pinnen 12 en 13) staat nu 6 keer. Maak één `SgwNote`-component (in `sgw.js` is er al een `SgwLine`). Op de andere plekken komt een korte zin met een link.
- Dezelfde aanpak voor de DPF-uitleg: Live (kaart "Roetfilter"), Woordenlijst en Home herhalen dezelfde zinnen. De Woordenlijst is de bron; kaarten linken ernaar met `Help term=`.

**Tests:** 1 testbestand noemt "Zelftests", 1 `#dtc`.

### M9. Verbinden en Adapter testen
Dit raakt `#connect` en `#doctor`.

**Resultaat:** Verbinden krijgt de tabs **Verbinden** en **Adapter testen**. De kop "Verbindingsdokter" verdwijnt. De knop "Test mijn stekker" wordt "Adapter testen" en wijst naar de tab.

**Wat verhuist waar:**
- Het stappenplan "Steek de adapter in de auto, zet contact aan, verbind" staat nu op 4 plekken: Doctor, de tour, de startgids op Home en Verbinden. Eén `ConnectSteps`-component, en de tour linkt ernaar.
- Verbinden toont drie identieke rijen "Onbekende adapter via USB / Seriële poort / Verbind". Geef elke rij het poortpad of "Poort 1/2/3". Dat is in het testscenario met simulatorpoorten gezien. Controleer of het op een echte machine ook zo is.
- Er zijn twee statusregels ("Verbinding: Verbonden" en "Verbonden met je auto") en Doctor heeft twee resultaatregels ("Is de stekker echt of een namaak?" en "Is de stekker echt?"). Laat per scherm één statusregel over.

**Tests:** `connect` komt in 5 testbestanden voor. 2 testbestanden noemen "Verbindingsdokter" en 3 "stekker". Pas die aan.

### M10. Exporteren: één plek, andere knoppen worden links
Dit raakt `#export` en `ExportButton` (`widgets.js:101`).

**Wat verhuist waar:**
- De bestaande exportknoppen bij Foutcodes, Home, Selftests, Live, Prestaties, Ontdekken en Mijn scherm blijven. Dat zijn "exporteer wat je nu ziet"-knoppen en horen bij hun tabel. De uitleg verschilt nu per plek niet, dus het label blijft overal "Exporteren".
- Op Home (bovenaan) weg te halen: de knop die niets anders doet dan Exporteer-scherm kopiëren.
- Het scherm Exporteren blijft de plek voor alles in één bestand. Het "Rapport voor de garage" staat op 3 plekken (Thuis-details, Aankoopcontrole en Exporteren). Het wordt één component `GarageReportButton`.
- Export-onderdelen met tellers (12 stuks) blijven.

### M11. Aankoopcontrole gebruikt de scan van Thuis
Dit raakt `#buying`.

**Wat verhuist waar:**
- Aankoopcontrole herhaalt de uitslag van Thuis (motorlampje, foutcodes, zelftests, VIN, kilometerstand) en heeft een eigen "Laatste scan". Het scherm blijft, want het is een eigen taak, maar het haalt de gegevens uit dezelfde gedeelde `vehicle`-store en gebruikt dezelfde `ScanButtons` met "Diepe scan" (nodig voor ABS en airbag, dus de knop heet "Diepe scan starten").
- "Vragen aan de verkoper" herhaalt de "Vraag:"-regels per controle. Houd de lijst onderaan en laat de regels per controle weg, of andersom.
- "Andere modules" en "Wat dit niet kan zien" zeggen hetzelfde. Voeg ze samen tot één blok.
- De slotdisclaimer en de openingszin over "nooit op een echte auto getest" worden één zin (zie M12).

### M12. Teksten en meldingen die overal terugkomen
Dit raakt alle schermen met `DemoNote` (18 schermen) en de disclaimers.

- "Demo: voorbeeldgegevens van de simulator" staat nu op 18 schermen, terwijl de statusbalk al een badge "Simulatie" heeft. Houd de badge, plus de `DemoNote` op Thuis. De andere 17 schermen krijgen hem niet meer.
- "Nog nooit op een echte auto getest" staat op Home (twee keer), Foutcodes, Functies, Ontdekken, Aankoopcontrole (twee keer) en Coderen. Eén keer op Thuis, plus op de schermen die schrijven of zenden (Coderen, Monitor-tab Zenden). Dat zijn risico's die per scherm kunnen verschillen. Op de rest valt de zin weg.
- Op Functies staat de waarschuwing zelf ook 2 keer.
- Agents: `settings.js:100` heeft een kaart met dezelfde zin als Agents ("Nu: Alleen kijken. Mag foutcodes … lezen"). De kaart blijft, met alleen het niveau en een link.
- Garage: de kaart "Nieuwe auto herkend" herhaalt wat Thuis-details (Voertuig) toont. Houd de kaart, maar neem de gegevens uit dezelfde `vehicle`-store. Het onderhoud via scripts ("Kleine/Grote beurt") en via Garage is dubbel: laat de scripts verwijzen naar Garage.

### M13. Menu en moduswissel
Dit raakt `NAV_GROUPS` en `ModeToggle`.

**Nieuwe `NAV_GROUPS`:**
```
PRIMARY (ongewijzigd): home, dtc, drive, dash
Meer / Aansluiten:   connect
Meer / Mijn auto:    garage, buying, export
Meer / Slim:         rules, functions, discover
Meer / Hulp:         settings, woorden
Expert:              ecus
```
- Dat zijn 9 knoppen in Eenvoudig en 10 in Expert. `PRIMARY` blijft gelijk, want `test_web.py:159` controleert exact `['home','dtc','drive','dash']`.
- "Verbinden" staat nu 13e en is voor een nieuwe gebruiker de eerste stap. Het wordt de eerste knop in Meer.
- Modules is het enige Expert-item dat overblijft. Het blijft bereikbaar via Foutcodes ("Naar Modules ›").
- De moduswissel staat in de Meer-sheet, in de zijbalk en in Instellingen. Laat Instellingen alleen een link naar de wissel zijn, of houd hem daar en haal hem uit de zijbalk. De tweede kopie is overbodig.
- Rondleiding staat in Meer en in de zijbalk. Eén plek: Meer.
- Tabbalk: de korte labels vallen weg (`short`). Controleer bij 360 en 390 px dat "Foutcodes" en "Mijn scherm" passen. Zo niet, laat de label over twee regels lopen.

## Volgorde van werken
1. Stap 0 (namen, redirects, `Tabbed`, `useBattery`, `sw.js`-cache). Zonder dit is de rest niet veilig.
2. M1, M2, M3 (grootste winst).
3. M4 tot en met M9 (kleiner en onafhankelijk).
4. M10 tot en met M13 (opruimen en tekst).
5. Elke merge als eigen commit met de redirect erbij. Een geparkeerde merge laat de oude route dan gewoon werken.

## Tests die breken en wat erbij moet
- `tests/web/test_web.py`: de lijst route-ids (regel ~162: `functions, scripts, discover, trips, live, garage, export, agents, connect, settings, can, ecus, rec`) en `FEATURE_SCREENS` (`library`, `doctor`). Die ids verdwijnen als eigen route.
- `tests/web/ui_e2e.mjs`: de Meer-sheet-tests rond regel 350-395 (de labels "Scripts", "Ritten", "Live" enzovoort, "CAN-monitor" en "Opnames" in Expert).
- Beide "Meer"-tests in `tests/web/ui_v3_shell.mjs` en `tests/web_v31/ui_b.mjs` (regels 56 en 114/121): kijk of ze op tellingen vertrouwen.
- Tekstassertions op stekker, Verbindingsdokter, Volledige scan, Scriptbibliotheek, Bibliotheek en Zelftests: ongeveer 10 bestanden. Gebruik `grep -rlF` met de tabel uit Stap 0.
- Nieuwe tests: (a) elke van de 26 oude hashes landt op een geldige route zonder consolefouten, in beide modi; (b) een lijst van elke bestaande knop en functie (bijvoorbeeld "Wissen…", "Download .script", "Zenden", "Maak sleutel") is nog vindbaar; (c) geen enkel scherm toont twee keer dezelfde accuwaarde met een verschillende naam.

## Wat ik niet heb nagekeken
- `scriptlib`-categorieën, de backend-scripts en de bibliotheekinhoud: de overlap van voorbeelden met de bibliotheek komt uit de audit en moet nog met een test worden bevestigd.
- Of een tik op een Live-tegel echt de uitleg opent (nodig om de lijst "Alle waarden" in Eenvoudig te mogen schrappen).
- Het exacte gedrag van "Ritten automatisch opnemen".
- Dat de tabbalk-labels op 360 px passen.
- De cijfers in de audits (aantal knoppen, tellers) heb ik niet opnieuw gemeten. Dat 66 plekken "stekker" bevatten en welke tests welke tekst noemen, heb ik wel met `grep` geteld.
- Of de beschreven afwijkende accuwaarden door het tijdstip komen.


## Uitgevoerd (2026-11-10)

Alles hieronder staat in de werkmap `worktrees/v33`, niets is gecommit. De eigenaar koos zelf drie dingen die het plan overschrijven: het samengevoegde scherm heet **Scripts** (route `scripts`, tabs Meldingen, Bibliotheek, Eigen scripts, Uitgevoerd; niet "Regels"), het apparaatje in de OBD-poort heet overal **adapter**, en op Mijn scherm kies je waarden bij Aanpassen terwijl de tab Alle waarden alleen zijn eigen grafiekkeuze heeft.

**Van oud naar nieuw (14 schermen blijven)**

| Oud adres | Nieuwe plek | Opmerking |
|---|---|---|
| `#overview` | `#home?tab=details` | sectie "Details van de scan", dicht in Eenvoudig, open in Expert |
| `#live` | `#dash?tab=waarden` | tab Alle waarden, meet zelf; geen waardenkiezer meer |
| `#trips` | `#drive?tab=ritten` | één banner "Rit loopt" boven de tabs |
| `#perf` | `#drive?tab=meten` | Eenvoudig: alleen Optrekken; Vermogen en Rondetijden zijn Expert |
| `#selftests` | `#dtc?tab=zelftests` | sectie Zelftests motor, alleen Expert, ook via URL |
| `#scripts` | `#scripts?tab=eigen` | het menu opent `?tab=meldingen` |
| `#library` | `#scripts?tab=bibliotheek` | pakketten heten zoals hun categorie |
| `#alerts` | `#scripts?tab=meldingen` | |
| `#coding` | `#functions?tab=coderen` | alleen Expert |
| `#can` | `#discover?tab=monitor` | tab heet CAN-monitor, alleen Expert |
| `#rec` | `#discover?tab=opnames` | alleen Expert |
| `#doctor` | `#connect?tab=test` | tab Adapter testen |
| `#agents` | `#settings?tab=agents` | |

Elk oud adres blijft werken (query blijft bewaard); een Expert-tab valt in Eenvoudig terug op het eerste tabblad. Tests: `tests/web/ui_routes.mjs` loopt alle 26 oude adressen door in beide modi.

**Stap 0 en merges**
- Stap 0: `names.js` (één naam per ding, één INTERVALS-lijst, tel-helpers), `nav.js` (TABS, SECTIONS, REDIRECTS), `screens/tabs.js` + `screens/hubs/*`, `useBattery()` (`battery.js`), service-worker cache `autocan-shell-v2`.
- M1 Thuis: één oordeel, vier tegels, `ScanButtons` ("Scan", "Diepe scan"), details onder de vouw; `CarKnowledge` staat nu bovenaan Functies. Geen kopie van de startgids meer op Thuis: de gids staat op Verbinden.
- M2 Scripts: voorbeelden uit de editor staan in de bibliotheek (twee ontbraken en zijn toegevoegd), logboek alleen op Uitgevoerd, uitleg wanneer je Meldingen en wanneer een script gebruikt.
- M3 Alle waarden en Accu: één waarde en één tekst voor de accu in statusbalk, tegels en lijst. De grafieklegenda toont alleen namen.
- M4 Rijden: één tijdmeting (tab Meten), één rit-banner. M5 Functies/Coderen: eigen kop, één schrijfschakelaar "Wijzigen in de auto toestaan". M6: Onderzoek en Autopakketten alleen op Ontdekken. M7: één teller "soorten berichten". M8 Foutcodes: `DriveVerdictCard` (kort op Thuis, volledig op Foutcodes), `SgwNote`. M9 Verbinden: `ConnectSteps`, poortnamen, één verdict "Is de adapter echt?" pas na een test. M10: `GarageReportButton`. M11 Aankoopcontrole: gedeelde scanknoppen, geen dubbele "Onbekend"-regel meer. M12: DemoNote alleen op Thuis. M13: 9 menuknoppen in Eenvoudig, 10 in Expert.

**Reviewronde (laatste stap)**
- Modules in Eenvoudig: UDS-console, 29-bit, hex-adressen en dienstcodes alleen in Expert, ook via URL.
- Foutcodes-tegel en Foutcodes-scherm: een nooit gelezen lijst is "nog onbekend", niet 0 (`setDtcs` in `api.js`).
- Thuis: "Waarom ›" weg, hero toont alleen de eerste controle; Keuring toont de checks en zet de uitleg achter "Waarom dit oordeel"; Modules-kaart zonder dubbele teller.
- Alle waarden: legenda zonder waarden, geen verwijzing naar zichzelf, één uitleg over ververssnelheid; DPF-kaart verwijst naar de Woordenlijst; getallen met punt als duizendtal (9.342, 2.963).
- Bibliotheek: oude namen uit scripttitels en omschrijvingen (Accu, Kan ik rijden?, modules); pakketkaart zonder tweede teller; Eigen scripts: één "Nieuw script".
- Aankoopcontrole: hoofdletters van afkortingen blijven (OBD, ABS, A6), chassisnummer één keer, geen losse regel "Onbekend (…)".
- Ontdekken: één melding dat meekijken uit staat; tab en kop heten CAN-monitor.
- Adapter testen: geen verdict-kaart vóór een test; Meer: één Hulp-kop; zoeken: Vermogen/Rondetijden alleen in Expert; tabbalk past op 360 px; "live" vervangen door Alle waarden in Instellingen, Adapter testen en Functies.
