# AutoCAN starten, zonder voorkennis

AutoCAN leest wat je auto zelf meldt (foutcodes, accuspanning, live-waarden) en legt het uit in gewone taal. Het werkt voor elke auto
met een OBD-poort, van elk merk. Alles blijft op je eigen computer.

> **Eerlijk vooraf.** AutoCAN is nog nooit op een echte auto uitgeprobeerd. Het leest alleen en zet standaard niets aan je auto om.
> De startbestanden voor Mac zijn echt uitgeprobeerd (installeren, starten, foutmeldingen). Die voor Windows en Linux zijn geschreven
> maar nog niet op die systemen gedraaid. Gaat daar iets mis, meld het dan.

## Wat heb je nodig?

| Wat | Waarom |
|---|---|
| Een computer (Mac, Windows of Linux, ook een Raspberry Pi) | AutoCAN draait daarop, je bedient het in je browser |
| Een OBD-stekker | Het stekkertje dat in de poort van je auto past. Welke het best bij jou past staat in AutoCAN op de kaart *Welke stekker past bij mij?* (scherm *Adapter testen*) |
| Internet, **alleen de eerste keer** | Om een paar onderdelen te downloaden (ongeveer 10 tot 20 megabyte). Daarna niet meer, ook niet in de auto |
| Python 3.11 of nieuwer | Het programma waar AutoCAN op draait. Heb je het nog niet, dan zegt het startbestand precies wat je moet doen |

## Starten in drie stappen

1. **Pak de map uit.** Je kreeg AutoCAN als zip-bestand. Dubbelklik erop en sleep de map naar je Bureaublad of Documenten. Start
   het programma niet vanuit de zip zelf.
2. **Dubbelklik op het startbestand voor jouw computer:**

   | Computer | Bestand |
   |---|---|
   | Mac | `start.command` |
   | Windows | `start.bat` |
   | Linux, Raspberry Pi | `start.sh` (in de bestandsbeheerder: dubbelklik, of in een terminal `./start.sh`) |

3. **Wacht even.** De eerste keer maakt AutoCAN zelf een eigen plek aan en downloadt het de onderdelen (1 tot 3 minuten). Je ziet in
   het zwarte venster wat er gebeurt. Daarna opent je browser vanzelf met AutoCAN. Een volgende keer start het in een paar seconden.

Laat het zwarte venster open zolang je AutoCAN gebruikt. Sluit het venster om te stoppen. Dubbelklik je nog eens terwijl AutoCAN al
draait, dan opent het gewoon de browser.

Starten vanuit de broncode bouwt een klein onderdeel op je eigen computer. Daarvoor is een bouwprogramma nodig: op Windows *Visual Studio
Build Tools* (onderdeel "Desktop development with C++") en [Rust](https://rustup.rs), op een Mac `xcode-select --install` en Rust. Wil je dat
niet, neem dan het kant-en-klare programma hieronder.

## Je auto aansluiten

Op het eerste scherm (*Thuis*) staat een kaart **Nieuw hier? Zo begin je** met tekeningen. Kort:

1. Zoek de OBD-poort: een gleuf met 16 gaatjes, meestal onder het dashboard aan de kant van de bestuurder.
2. Steek de stekker erin. Zet het contact aan (de motor mag uit blijven).
3. Verbind de stekker met je computer, op een van drie manieren:
   - **Kabel**: kabel in de computer.
   - **Bluetooth**: koppel de stekker in de Bluetooth-instellingen van je computer (vraagt hij een code: 1234 of 0000). Een stekker voor
     "Bluetooth LE" of "BLE" hoef je niet te koppelen.
   - **Wifi**: verbind je computer met het wifi-netwerk van de stekker (de naam staat op de stekker). Je computer heeft dan even geen internet.
4. Ga naar **Verbinden**, druk op *Zoek opnieuw* en dan op *Verbind* bij je stekker.
5. Ga naar *Thuis* en druk op *Start scan*. Na 10 tot 30 seconden zie je of je auto foutcodes heeft, wat ze betekenen en of je kunt rijden.

## Als programma in een eigen venster (zonder browser)

Naast de startbestanden kun je AutoCAN ook als gewoon programma krijgen: een eigen venster, geen browser nodig. Het is dezelfde AutoCAN,
met dezelfde veiligheidsregels.

1. **Downloaden.** Kies je bestand bij **[GitHub Releases](https://github.com/lewisQ17/autocan/releases/latest)**: de `.dmg` voor je Mac
   (Apple Silicon of Intel) of de zip of installatie voor Windows. De bouw test zichzelf (het programma start en stopt weer), maar niemand
   heeft het nog met een echte auto gebruikt. Meld het als er iets misgaat.
2. **Mac.** Open `AutoCAN.dmg` en sleep AutoCAN naar Programma's. De eerste keer: rechtermuisknop op AutoCAN, kies *Open* en dan nog eens
   *Open* (het programma is niet ondertekend). Biedt je Mac dat niet aan: *Systeeminstellingen > Privacy en beveiliging > Toch openen*.
3. **Windows.** Pak de zip uit en dubbelklik op `AutoCAN.exe` (of voer `AutoCAN-Setup.exe` uit). Meldt Windows *Windows heeft uw pc
   beschermd*: klik *Meer info* en dan *Toch uitvoeren*.
4. **Gebruiken.** Het venster opent vanzelf. Sluit je het venster, dan stopt AutoCAN en wordt je OBD-stekker netjes losgelaten. Start je
   AutoCAN een tweede keer terwijl het al draait, dan zegt het dat het al draait (er kan maar één AutoCAN tegelijk de stekker gebruiken).

Wie Python heeft kan het venster ook zonder bouwen starten: `pip install -e '.[desktop]'` en dan `autocan-desktop`. Je gegevens staan net als bij de startbestanden in `.autocan` in je persoonlijke map.

5. **Linux.** Kies het `.deb`-bestand (Ubuntu, Debian, Raspberry Pi OS 64-bit): `sudo apt install ./AutoCAN-Linux-x64.deb`, daarna staat AutoCAN in je menu of
   typ je `autocan`. Of neem de `.AppImage`: rechtermuisknop, *Eigenschappen*, *Uitvoeren toestaan*, en openen. Het programma opent je browser. Nodig: Ubuntu 22.04,
   Debian 12 of nieuwer.

## Op je telefoon meekijken

Dubbelklik **`start-telefoon`** (`.command`, `.bat` of `.sh`) in plaats van `start`. Op *Thuis* verschijnt dan een adres en een koppelcode.
Open dat adres op je telefoon (die moet op dezelfde wifi zitten als je computer) en typ de code één keer. Gebruik dit alleen op een wifi
die je vertrouwt, nooit op een openbaar netwerk. Zit je computer op de wifi van een wifi-stekker, dan kan je telefoon er meestal niet bij.

## Als het misgaat

Het startbestand zegt in gewone taal wat er mis is. De meest voorkomende meldingen:

| Melding of probleem | Wat doe je |
|---|---|
| *Er is geen geschikte Python* of *Je Python is te oud* | Ga naar <https://www.python.org/downloads/>, download de nieuwste Python en installeer die. **Windows**: vink onderaan *Add python.exe to PATH* aan. Dubbelklik daarna opnieuw. |
| *Geen internet* | Maak verbinding met internet (thuis-wifi is goed) en dubbelklik opnieuw. Het gaat verder waar het stopte. Geen internet beschikbaar? Zie *Zonder internet installeren* hieronder. |
| *Python mist een onderdeel* (Linux) | Typ in een terminal `sudo apt install python3-venv` en dubbelklik opnieuw. |
| *Beveiligde verbinding geweigerd* | Een werk- of schoolnetwerk laat de download niet door. Probeer de hotspot van je telefoon. |
| *Een onderdeel past niet bij deze Python* | Installeer Python 3.12 (python.org, *Looking for a specific release*) en dubbelklik opnieuw. |
| **Mac**: *kan niet worden geopend omdat het niet van een geïdentificeerde ontwikkelaar is* | Klik met de rechtermuisknop op `start.command`, kies *Open* en dan nog eens *Open*. Dat hoeft maar één keer. |
| **Mac**: *je hebt geen toestemming om dit bestand te openen* | Het zip-programma nam de uitvoerrechten niet mee. Typ in Terminal `chmod +x ` (met een spatie erachter), sleep `start.command` in het venster en druk op Enter. |
| **Windows**: *Windows heeft uw pc beschermd* | Klik op *Meer info* en dan *Toch uitvoeren*. |
| **Windows**: venster over de firewall | Kies *Toestaan* voor privénetwerken. Dat is alleen nodig voor de telefoon. |
| *Poort is niet beschikbaar* | Draait AutoCAN al ergens? Sluit het andere venster, of start met `start.sh --port 8743` (of dezelfde toevoeging bij `start.bat`). |
| Het venster sluit meteen | Start het bestand vanuit een terminal, dan blijft de melding staan. |

Draait AutoCAN wel, maar doet het iets raars? *Instellingen > Logboek > Logboek opslaan* geeft een bestand zonder chassisnummers dat je bij een melding kunt voegen.

Blijft het misgaan? De melding bevat het logboek (`install.log` in de map `.autocan` in je persoonlijke map). Stuur die door.

## Zonder internet installeren

Op een computer **met** internet, met hetzelfde besturingssysteem en dezelfde Python-versie als de computer zonder internet:

```
python scripts/download-onderdelen.py
```

Kopieer daarna de hele AutoCAN-map (met `install/wheels` erin) naar de andere computer en dubbelklik daar op het startbestand. Het
gebruikt die map en heeft geen internet nodig. (Een computer met een andere Python of een ander systeem heeft andere onderdelen nodig.)

## Je gegevens bewaren of meenemen

Bij *Exporteren* onderaan: **Maak een reservekopie**. Alles wat je in AutoCAN maakte zit dan in één bestand. Sla het op een andere schijf op en schrijf de herstelcode op
als die erbij staat. Op een andere computer kies je daar *Terugzetten uit een reservekopie*, sluit je AutoCAN en start je het opnieuw. Wachtwoorden en toestemmingen zitten er
niet in.

## Bijwerken en verwijderen

- **Bijwerken**: pak de nieuwe versie uit in een nieuwe map en dubbelklik daar op het startbestand. Je gegevens (instellingen, opnames,
  scans) staan niet in de programmamap maar in `.autocan` in je persoonlijke map, dus ze blijven.
- **Verwijderen**: gooi de AutoCAN-map weg. Wil je ook je gegevens kwijt, verwijder dan de map `.autocan` in je persoonlijke map.
  Er is verder niets geïnstalleerd op je computer.

## Voor wie het in een terminal wil doen

```
python3 install/bootstrap.py            # hetzelfde als dubbelklikken
python3 install/bootstrap.py --check    # alles klaarzetten maar niet starten
```

Andere opties (`--port`, `--lan`, `--no-browser`) staan in het hoofdstuk *Installeren en starten* van de README. De werking van de
startbestanden en hoe je ze test staat in `docs/DEVELOPERS.md`.
