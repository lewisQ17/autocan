# AutoCAN starten, zonder voorkennis

AutoCAN leest wat je auto zelf meldt (foutcodes, accuspanning, live-waarden) en legt het uit in gewone taal. Het werkt voor elke auto
met een OBD-poort, van elk merk. Alles blijft op je eigen computer.

> **Eerlijk vooraf.** AutoCAN is nog nooit op een echte auto uitgeprobeerd. Het leest alleen en zet standaard niets aan je auto om.
> Begin met lezen, en [vertel wat wel en niet werkte](https://github.com/lewisQ17/autocan/issues).

## Wat heb je nodig?

| Wat | Waarom |
|---|---|
| Een computer (Mac, Windows of Linux, ook een Raspberry Pi) | Daar draait AutoCAN op |
| Een OBD-adapter | Het stekkertje dat in de poort van je auto past. Welke het best bij jou past staat in AutoCAN bij *Adapter testen* |
| Internet, **alleen om te downloaden** | Daarna niet meer, ook niet in de auto |

## Installeren

Kies je bestand op **[GitHub Releases](https://github.com/lewisQ17/autocan/releases/latest)**. Het programma is niet ondertekend (dat kost elk
jaar geld), daarom waarschuwt je computer de eerste keer.

| Computer | Bestand | Zo open je het |
|---|---|---|
| **Mac** met Apple-chip | `AutoCAN-macOS-arm64.dmg` | Sleep AutoCAN naar Programma's en open het. Weigert je Mac, ga dan naar *Systeeminstellingen > Privacy en beveiliging* en kies *Toch openen* |
| **Mac** met Intel | `AutoCAN-macOS-intel.dmg` | Zoals hierboven. Welke chip je hebt, staat in het Apple-menu bij *Over deze Mac* |
| **Windows** | `AutoCAN-Windows-Setup.exe` | Dubbelklik. Bij *Windows heeft uw pc beschermd*: *Meer info*, dan *Toch uitvoeren*. Liever niets installeren: pak `AutoCAN-Windows.zip` uit en open `AutoCAN.exe` |
| **Linux**: Ubuntu 22.04, Debian 12 of nieuwer | `AutoCAN-Linux-x64.deb` | `sudo apt install ./AutoCAN-Linux-x64.deb`, daarna staat AutoCAN in je menu |
| **Linux**: andere | `AutoCAN-Linux-x64.AppImage` | Rechtermuisknop, *Eigenschappen*, *Uitvoeren toestaan*, en openen |
| **Raspberry Pi** (64-bit) | `AutoCAN-Linux-arm64.deb` | Zoals bij Ubuntu |

Zeker weten dat het bestand goed is aangekomen? Bij elke uitgave staat `SHA256SUMS.txt`. Typ `shasum -a 256 <bestand>` (Mac, Linux) of
`certutil -hashfile <bestand> SHA256` (Windows) en vergelijk.

Op Mac en Windows krijg je een eigen venster. Sluit je dat, dan stopt AutoCAN en laat het je adapter los. Op Linux opent je browser; AutoCAN stopt daar
als je het terminalvenster sluit of er *Ctrl+C* in typt.

![Het eerste scherm](screenshots/home.png)

## Je auto aansluiten

Op het eerste scherm (*Thuis*) staat een kaart **Nieuw hier? Zo begin je** met tekeningen. Kort:

1. Zoek de OBD-poort: een gleuf met 16 gaatjes, meestal onder het dashboard aan de kant van de bestuurder.
2. Steek de adapter erin. Zet het contact aan (de motor mag uit blijven).
3. Verbind de adapter met je computer, op een van drie manieren:
   - **Kabel**: kabel in de computer.
   - **Bluetooth**: koppel de adapter in de Bluetooth-instellingen van je computer (vraagt hij een code: 1234 of 0000). Een adapter voor
     "Bluetooth LE" of "BLE" hoef je niet te koppelen.
   - **Wifi**: verbind je computer met het wifi-netwerk van de adapter (de naam staat op de adapter). Je computer heeft dan even geen internet.
4. Ga naar **Verbinden**, druk op *Zoek opnieuw* en dan op *Verbind* bij je adapter.
5. Ga naar *Thuis* en druk op *Start scan*. Na 10 tot 30 seconden zie je of je auto foutcodes heeft, wat ze betekenen en of je kunt rijden.

![Verbinden](screenshots/connect.png)

## Als de adapter of de auto niet meewerkt

| Wat je ziet | Wat doe je |
|---|---|
| Je adapter staat niet in de lijst | **Kabel**: andere USB-poort, geen verdeeldoos. **Bluetooth**: koppel hem eerst in de instellingen van je computer. **Wifi**: je computer moet op het wifi-netwerk van de adapter zitten. Druk daarna op *Zoek opnieuw* |
| *Er antwoordt geen adapter* | Kijk of er een lampje op brandt. Trek hem er tien seconden uit en probeer opnieuw. Sluit andere apps die hem gebruiken, ook op je telefoon |
| *Je auto antwoordt niet* | Zet het contact aan. Start anders de motor. Bij een elektrische auto: zet hem op *Ready* |
| Verbinden lukt, maar er komt weinig binnen | Goedkope adapters kunnen minder. *Adapter testen* zegt in gewone taal wat de jouwe wel en niet kan |
| Sommige modules zeggen niets | Die zitten soms op andere pennen van de poort, of achter de beveiligde poort van de auto. Dat is geen fout van jou |
| *Een bestand met je gegevens was beschadigd* | Zet je laatste reservekopie terug (zie hieronder). Het oude bestand staat er nog, met `.corrupt` achter de naam |

Doet AutoCAN iets raars? *Help > Probleem melden* maakt een bericht dat je zelf naleest en plaatst. *Instellingen > Logboek > Logboek opslaan*
geeft een bestand zonder chassisnummers dat je erbij kunt voegen.

## Iets leren, aanpassen en delen

AutoCAN weet niet alles van elke auto. Wat jij ontdekt, kun je zelf toevoegen:

- **Een instelling leren** (*Functies*, onderaan). Kies een computer van je auto en laat hem uitlezen. Verander daarna één ding in de auto, bijvoorbeeld in
  het menu, en laat opnieuw lezen. AutoCAN toont wat er anders werd. Je geeft het een naam, en kunt het daarna toepassen of terugzetten. Dat kan alleen
  stilstaand, met een kabel, en na een back-up. In het dashboard, de sleutels en de gateway schrijft AutoCAN zo nooit.
- **Vertellen wat je weet** (*Garage*, bij je auto, *Wat jij en andere eigenaars weten*): oliehoeveelheid, een gekend probleem, een klus zonder gereedschap.
- **Scripts, autopakketten en signaalbestanden** maak of laad je bij *Scripts* en *Ontdekken*.
- **Delen** (*Deel wat werkt*): AutoCAN maakt de tekst, jij leest ze na en plaatst ze zelf op GitHub. Na goedkeuring kan iedereen het toevoegen.

## Op je telefoon meekijken

Dubbelklik **`start-telefoon`** (`.command`, `.bat` of `.sh`) in plaats van `start`. Op *Thuis* verschijnt dan een adres en een koppelcode.
Open dat adres op je telefoon (die moet op dezelfde wifi zitten als je computer) en typ de code één keer. Gebruik dit alleen op een wifi
die je vertrouwt, nooit op een openbaar netwerk. Zit je computer op de wifi van een wifi-stekker, dan kan je telefoon er meestal niet bij.

Met het `.deb`-programma uit *Installeren* gaat het op Linux ook: start `autocan --lan` in een terminal. Op Mac en Windows heb je er de startbestanden voor nodig.

## Je gegevens bewaren of meenemen

Bij *Exporteren* onderaan: **Maak een reservekopie**. Alles wat je in AutoCAN maakte zit dan in één bestand. Sla het op een andere schijf op en schrijf de herstelcode op
als die erbij staat. Op een andere computer kies je daar *Terugzetten uit een reservekopie*, sluit je AutoCAN en start je het opnieuw. Wachtwoorden en toestemmingen zitten er
niet in.

## Bijwerken en verwijderen

- **Bijwerken**: installeer de nieuwe versie over de oude. Bij *Instellingen* zie je of er een nieuwe is. Je gegevens staan apart, in `.autocan` in
  je persoonlijke map, dus ze blijven. Wat in versies 1.x hetzelfde blijft, staat in [STABILITY.md](STABILITY.md).
- **Verwijderen**: gooi AutoCAN weg (Mac), of verwijder het zoals elk ander programma (Windows, Linux). Wil je ook je gegevens kwijt, verwijder
  dan de map `.autocan` in je persoonlijke map.

## Zelf starten vanuit de broncode

Voor wie wil meebouwen, of liever geen kant-en-klaar programma gebruikt. De startbestanden doen al het werk, maar je hebt dit nodig:

- **Python 3.11 of nieuwer**. Heb je het nog niet, dan zegt het startbestand precies wat je moet doen.
- **[Rust](https://rustup.rs)**, omdat een klein onderdeel op je eigen computer gebouwd wordt. Op een Mac ook `xcode-select --install`, op Windows
  ook *Visual Studio Build Tools* (onderdeel "Desktop development with C++").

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

Een eigen venster kan ook: `pip install -e '.[desktop]'` en dan `autocan-desktop`.

Het startbestand zegt in gewone taal wat er mis is:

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

Blijft het misgaan? Stuur dan `install.log` mee, uit de map `.autocan` in je persoonlijke map.

### Zonder internet installeren

Op een computer **met** internet, met hetzelfde besturingssysteem en dezelfde Python-versie als de computer zonder internet:

```
python scripts/download-onderdelen.py
```

Kopieer daarna de hele AutoCAN-map (met `install/wheels` erin) naar de andere computer en dubbelklik daar op het startbestand. Het
gebruikt die map en heeft geen internet nodig. (Een computer met een andere Python of een ander systeem heeft andere onderdelen nodig.)

### Voor wie het in een terminal wil doen

```
python3 install/bootstrap.py            # hetzelfde als dubbelklikken
python3 install/bootstrap.py --check    # alles klaarzetten maar niet starten
```

Andere opties (`--port`, `--lan`, `--no-browser`) staan in het hoofdstuk *Installeren en starten* van de README. De werking van de
startbestanden en hoe je ze test staat in `docs/DEVELOPERS.md`.
