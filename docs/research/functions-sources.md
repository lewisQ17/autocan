# AutoCAN v3.2 - Functiebibliotheek per merk: wat is nagekeken (2026-11-09)

Doel: "dingen aanzetten die uit staan, per auto waarvan we weten dat het kan". Dit bestand zegt per merk welke pagina's echt geopend zijn, welke alleen als zoekresultaat zijn gezien, en wat NIET bevestigd is. Niets is op een echte auto getest, ook niet door de bronnen die we citeren (het zijn eigenaarsberichten, toolmakers en handleidingen).

Regels die voor alle nieuwe recepten gelden (getest in `tests/functions/test_recipes_v32.py`):
- Alleen `apply_mode` `tool` of `none`. AutoCAN schrijft er niets van zelf (geen bytes, geen `fields`). `autocan_bits` en `autocan_catalog` blijven beperkt tot de bestaande Alfa-groep.
- Bronnen zijn https-adressen; bytewaarden, hexreeksen en tabellen staan niet in de recepten. Alleen optienamen, modulenamen en omschrijvingen in eigen woorden.
- `safety_relevant` staat aan bij gordels, verlichting die de wet voorschrijft (dagrijlicht, richtingaanwijzers, achterlichten, grootlicht), rijhulp (verkeersbord, parkeerhulp), remsignalering en video tijdens het rijden. Een agent krijgt voor zulke recepten nooit stappen (bestaande regel in `manager.py`).
- Bewust weggelaten (staat wel in de bronnen): ESC uit, remaanpassingen, XDS-sterkte, snelheidsmeter-correctie, snelheidsbegrenzer, ACC-instellingen, rijstrookassistent-ingreep, hill-start-uit, motor starten zonder rem of koppeling, kinderslot, extra remlichten, LED-foutonderdrukking, pace-car-knipperen, plaatsvervangende sleutel/startblokkering (immobiliser), kilometerteller, uitlaat/emissie en alles wat naar een sleutel of programmeren van sleutels gaat.
- Het nieuwe veld `check_nl` ("hoe zie je dat het aan staat") staat bij 130 van de 140 nieuwe recepten. Waar de bron het niet zegt, is het een gedragstest in gewone taal (bijvoorbeeld "doe de auto op slot en luister"), nergens een bewering dat die test is uitgevoerd.

## Aantal nieuwe recepten per merk (140)

| Merk | Nieuw | Groepsbestand |
|---|---|---|
| Volkswagen (Golf Mk7) | 21 | `vag_golf.json` |
| Skoda (Octavia 3, Octavia 4, Scala) | 26 | `skoda.json` |
| BMW (G20, G05/F95, G30 genoemd) | 24 | `bmw_more.json` |
| Mercedes (E-Klasse W213; W205/W211 alleen benoemd) | 13 | `mercedes.json` |
| Ford (vooral F-150 Raptor; Ranger, Explorer, Bronco Sport in draden) | 8 | `ford_more.json` |
| Toyota (Prius, deels Corolla Hybrid) | 8 | `toyota.json` |
| Kia (Ceed 2010, EV9 2024, Sportage, Telluride) | 16 | `hyundai_kia.json` |
| Renault/Dacia (Clio IV, algemene parameterlijst) | 16 | `renault_dacia.json` |
| Tesla | 2 | `tesla.json` |
| Fiat/Jeep/Ram/Alfa (AlfaOBD algemeen) | 2 | `fca_alfaobd.json` |
| Alfa Giulia/Stelvio (alleen benoemd, geen waarden) | 4 | `alfa_named.json` |
| Hyundai, Audi, Seat/Cupra, Peugeot/Citroen, Volvo, Mini, Lexus | 0 | zie hieronder |

Het totaal in de bibliotheek is nu 193 (46 oude, 7 catalogusitems van de Giulia en 140 nieuwe). Vertrouwen van de nieuwe: 107 een bron, 13 fabrikant of handleiding (Kia), 4 meerdere bronnen, 16 niet bevestigd.

## Per merk: wat geopend is en wat niet

### Volkswagen en Skoda (VCDS, OBDeleven)
- Geopend: https://mk7hq.co.uk/coding (grote lijst Golf Mk7 en 7.5, met modulenummers en waarschuwingen), https://www.wolfeden.org/cars/golf-r/mods/vcds-tweaks.html (Golf R Mk7, 8 tweaks), drie lijsten met namen van OBDeleven one-click apps op vag-coding.net: Octavia 3 (5E, 2013-2020), Scala (NW, 2019+), Octavia 4 (NX, 2020+). De pagina's tonen "een selectie van ~50" uit langere lijsten.
- Niet geopend: obdeleven.com (403), de Ross-Tech wiki (zoekresultaat zonder modelpagina), het Scribd-bestand "VCDS Coding List".
- Niet bevestigd: wat een one-click app precies wijzigt (de lijsten tonen alleen namen), en of dezelfde functie bij Golf 7 op een Seat Leon 3 of Audi A3 8V werkt. Een Seat-forumantwoord zegt zelfs dat Golf Mk7-apps niet op een Leon (PQ35) werken. Daarom zijn er geen recepten voor Audi, Seat of Cupra gemaakt; de bestaande VAG-recepten blijven staan.
- De Golf-recepten dragen `models: ["golf"]` en `makes: ["volkswagen"]`. De Skoda-recepten dragen de modellen waarvoor de lijst geldt.

### BMW en Mini
- Geopend: https://bimmerbench.com/coding/g20/ (optielijst G20 met moeilijkheidsgraad en module-namen; de lijst laat rijhulpinstellingen met opzet weg), https://bimmercode.app/cars/g05 (opties X5 G05/F95 voor de facelift), https://bimmercode.app/ (hoofdpagina, geen modellijst).
- Alleen als zoekresultaat: bimmerpost G30-draad over start-stop-geheugen. Niet geopend.
- Niet bevestigd: de bimmerbench-lijst komt volgens de pagina zelf uit BimmerCode en Carly, dus de twee pagina's zijn niet onafhankelijk. Voor Mini, F-serie en I-/U-serie is geen lijst geopend: 0 recepten. Digitale snelheid, "bimmercode needle sweep" en andere forumwensen zijn niet als recept opgenomen zonder pagina.
- Bij benzine-uitvoeringen met latere software meldt BimmerCode dat uitzetten van start-stop via codering niet meer werkt; dat staat in het recept.

### Mercedes
- Geopend: https://mbito.app/blogs/news/w213-e-class-pre-facelift-coding-the-complete-guide-to-mercedes-hidden-features-2016-2020 (verkoopgids van de toolmaker; 18 functies, hier samengevoegd tot 12 recepten).
- Alleen titel of zoekresultaat: mbworld W205-"what can be retrofitted", mbclub W211-draad over inklapbare spiegels (het enige recept dat daaruit komt staat op `none`).
- Niet bevestigd: elke MBito-functie. Er is geen tweede bron en geen onafhankelijke test. Carly-ondersteuning voor Mercedes is niet gevonden. Vediamo en DTS Monaco zijn vakwerk; er zijn geen stappen of optiecodes opgenomen.
- Niet opgenomen: "LED-koplampshow" (alleen voor stilstaande auto, verlichting), "Advanced Car Diagnostics" (geen functie).

### Ford
- Geopend: https://fordraptorforum.com/threads/forscan-changes-tweak-your-truck.52149/page-148 (F-150 Raptor Gen 2, wat wel en niet lukte).
- Alleen zoekresultaat: andere FORScan-draden over spiegels (ford-trucks, explorerst, ranger5g, broncosport) en de Motorcraft As-Built-pagina. Ford-trucks.com gaf 403.
- Niet gevonden: bronnen voor Europese personenauto's (Focus, Fiesta, Kuga, Mondeo). De zoekopdracht gaf enkel pick-ups en SUV's uit de VS. Eén Fiesta-draad zegt dat globale ruiten daar niet werkten. Daarom 8 recepten, vooral Raptor, waarvan 3 niet bevestigd of met gemengd resultaat.
- Het wijzigen van As-Built vraagt volgens zoekresultaten een uitgebreide FORScan-licentie en een back-up van de oorspronkelijke gegevens. Dat staat in de hardware-regel.

### Toyota en Lexus
- Geopend: https://www.priuschat.com/goto/post?id=1892737 (Prius Gen III, Customize-route en vijf opties).
- Niet leesbaar of geen toegang: het Toyota-handboekfragment (pdf op priuschat), toyotaownersclub (403), clublexus (403), obdii365 (verlopen certificaat).
- Alleen zoekresultaat: handboeken op autorepairshq (Camry 2011, Venza 2009, Lexus LS/CT/IS F) met "Customize Parameters". De hoofdlijn: per model verschillen opties; sommige pieper kan niet worden aangepast. Voor Lexus is geen recept gemaakt (1 bestaand blijft).
- De gordelpieper uit (Prius-bericht) is bewust niet opgenomen.

### Hyundai en Kia
- Geopend: manualslib Kia Ceed (2010, pagina 163: lamp- en instellingenmenu) en Kia EV9 2024 (pagina 168: persoonlijke instellingen).
- Alleen zoekresultaat: vehq Sportage-gids, tellurideforum (onderhoudsinterval). Dealerblogs ("hidden Hyundai menu") zijn SEO-pagina's en niet gebruikt.
- Niet bevestigd: dat Hyundai- of Kia-auto's te coderen zijn (bestaand recept zegt dat Carly en OBDeleven niet werkten volgens één eigenaar). De nieuwe Kia-recepten zijn menu-instellingen van de auto zelf. Voor Hyundai zelf is geen eigen handleidingpagina geopend: 0 recepten.

### Renault en Dacia (DDT4All)
- Geopend: https://cliosport.net/threads/ddt4all-modifications.826511 (Clio IV 2016, 8 wijzigingen van één eigenaar), https://ini64.tistory.com/22 (Koreaanse blog met een groot aantal parameters voor Fluence, Megane, Clio, Arkana, Koleos en Duster), https://github.com/cedricp/ddt4all (GPL-3.0, waarschuwing dat het een werk in uitvoering is).
- Alleen zoekresultaat: GitHub-discussie 956 (recent gebouwde modellen met dichte toegang).
- Niet bevestigd: de blog wijst de parameters niet toe aan een model en noemt Dacia niet; "Duster" staat er bij Renault. Daarom staan makes `renault` en `dacia` bij de lijstrecepten en is het model op de lijst gezet in `reported_for`. De parameternamen komen uit de blog en zijn kort geciteerd als zoekterm in het hulpmiddel.
- Niet opgenomen: motor starten zonder koppeling of rem, hill-start-assist uit, kinderslot, hands-free toegang (beveiliging), alarm aan of uit.

### Peugeot en Citroen
- Geopend: niets nuttigs. Zoekresultaten waren forumdraden en pagina's van verkopers van nagemaakte kabels. De enige concrete vraag (bandenspanningswaarschuwing uit voor winterbanden) had geen antwoord en gaat over een veiligheidsfunctie. 0 nieuwe recepten. Het bestaande recept `psa_diagbox` blijft de enige vermelding.

### Tesla
- Alleen zoekresultaten (nieuwsberichten over Dog Mode en Sentry Mode, 2019): twee recepten, beide `onbevestigd`. Een zogenaamd verborgen servicemenu is niet opgenomen (alleen een lage-kwaliteitsbron, en het is bedoeld voor servicecentra). Coderen van een Tesla is niet onderzocht.

### Fiat, Jeep, Ram en Alfa Romeo
- Geopend: https://alfaobd.com/ (modellen, functies, kabelkleuren grijs/geel/blauw, SGW-omzeiling vanaf modeljaar 2018, geen omzeiling voor Tonale, Grand Cherokee WL en Ram 2025/26).
- Alleen zoekfragment: https://www.giuliaforums.com/threads/desirable-proxi-configurations.59285/page-14 (lijst van één bijdrager die benoemt welk onderwerp in het configuratieblok zit). Daarom 4 recepten "alleen benoemd" (afstandsstart/schemerlicht/tip-start, verwarmde stoelen, alarmlichten bij hard remmen, dagrijlichtmenu) zonder byte of waarde en zonder stappen.
- Niet gevonden: een betrouwbare lijst met opties per model voor Renegade, Compass, 500X, Panda of Tipo. De site van AlfaOBD zegt het in het algemeen en verwijst naar het helpbestand van het programma. Een zoekresultaat meldt dat cruise control op een Renegade 1.6 pas na PROXI-uitlijning werkte (het bestaande recept `fca_renegade_cruise` dekt dat).
- Niet opgenomen: elektronische sleutels, odometer, DPF-regeneratie en ABS-ontluchting van de AlfaOBD-lijst.

## Wat we niet hebben kunnen bevestigen (samenvatting)
1. Geen enkele functie is door AutoCAN of door ons op een echte auto uitgeprobeerd.
2. Bij 16 recepten rust de bewering op zoekresultaten of een niet-leesbare pagina; ze staan op `onbevestigd`.
3. Of een functie bij jouw bouwjaar of uitvoering bestaat, kan alleen de tool tonen terwijl hij verbonden is. De recepten zeggen dat in `reported_for` en `hardware_needed`.
4. Voor Audi, Seat, Cupra, Hyundai, Mini, Lexus, Volvo en Peugeot/Citroen is geen eigen, openbaar gedocumenteerde optielijst geopend. Voor die merken blijven de bestaande merkbrede recepten de enige vermelding.
5. De toolmakers (MBito, BimmerCode, OBDeleven, AlfaOBD, DDT4All) beschrijven hun eigen mogelijkheden; een tweede bron ontbreekt vrijwel overal.

## Licenties en herkomst
Er is geen data van derden gebundeld: geen WiCAN-profielen, geen danardi78, BACCAble, Multiecuscan- of AlfaOBD-inhoud en geen bytetabellen. De recepten zijn eigen formuleringen van feiten (optienamen, modulen, voorwaarden) met de bron-URL in elk item. DDT4All is GPL-3.0; er is geen code of data van DDT4All overgenomen.
