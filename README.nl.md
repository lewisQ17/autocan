English: [README.md](README.md)

# AutoCAN

> **Hulp gezocht: nog nooit op een echte auto getest.** Alles is gebouwd en getest op een nagebootste auto. Heb je een auto en een
> OBD-stekker, probeer het (eerst alleen lezen) en vertel in een issue wat wel en niet werkte. Zie [CONTRIBUTING.md](CONTRIBUTING.md).

**Downloaden.** Kant-en-klare programma's (Mac Apple Silicon en Intel, Windows, Linux) staan onder
**[GitHub Releases](https://github.com/lewisQ17/autocan/releases/latest)**. Ze zijn niet ondertekend, dus je computer waarschuwt:

- **macOS**: open de `.dmg` en sleep AutoCAN naar Programma's. De eerste keer: klik met rechts (of ctrl-klik) op AutoCAN en kies
  *Open* > *Open*. Als dat niet kan: *Systeeminstellingen > Privacy en beveiliging > Toch openen*.
- **Windows**: kies in het SmartScreen-scherm *Meer info > Toch uitvoeren*.
- **Linux** (vanaf de volgende versie): het `.deb`-bestand (`sudo apt install ./AutoCAN-Linux-x64.deb`, daarna `autocan`) of de `.AppImage`
  (uitvoerbaar maken en openen).
- Liever zelf starten? Gebruik `start.command` / `start.bat` / `start.sh` (hieronder).

**Veiligheid in het kort.** Standaard leest AutoCAN alleen. Schrijven naar de auto (UDS-schrijfdiensten, vrije CAN-berichten, tunen)
staat uit tot jij het aanzet, vraagt bevestiging en hoort nooit tijdens het rijden. Meer onder *Veiligheid* verderop.

**Op eigen risico.** AutoCAN is vrije software (GPL-3.0-or-later, zie [LICENSE](LICENSE)) en wordt geleverd zonder enige garantie.
Wat je met je auto doet, doe je op eigen risico; de makers zijn niet aansprakelijk voor schade aan auto, adapter of computer.
Meedoen: [CONTRIBUTING.md](CONTRIBUTING.md) · [Gedragscode](CODE_OF_CONDUCT.md) · [Beveiliging](SECURITY.md) · [Licenties van onderdelen](THIRD_PARTY.md)

AutoCAN leest wat je auto via de OBD-poort vertelt en legt het uit in gewone taal (Nederlands of Engels): foutcodes, accuspanning,
motorlampje, live-waarden. Het is bedoeld voor **auto's met een OBD-poort, van elk merk** (**nog op geen enkele echte auto getest**, zie hieronder), ook als je niets van auto's kent.
Het draait volledig op je eigen computer (ook zonder internet, dus ook in de auto) en je bedient het in de browser.
Er is geen account, geen abonnement en geen chatbot. AutoCAN stuurt niets naar het internet, tenzij je zelf een koppeling aanzet. Wil je delen wat je leerde, dan maakt AutoCAN een GitHub-bericht dat je zelf naleest en plaatst ([wat erin staat](docs/CONTRIBUTIONS.md)).

**Zo begin je.** Je hoeft geen terminal te kennen. Dubbelklik op het startbestand voor jouw computer (`start.command` op een Mac,
`start.bat` op Windows, `start.sh` op Linux). De eerste keer zet het zichzelf klaar en opent het de browser; op het eerste scherm
staat in stappen en tekeningen welke stekker je nodig hebt en hoe je hem aansluit. Alles staat in **[docs/START.md](docs/START.md)**.

**Welke auto's?** Het basis-uitlezen (foutcodes, zelftests, accu, standaardwaarden, het chassisnummer met uitleg) volgt de norm die
auto's in Europa sinds 2001 (benzine) of 2004 (diesel) moeten volgen. In de praktijk geven auto's soms minder door dan de norm
vraagt, en we hebben het nog op geen enkele echte auto kunnen proberen. Daarbovenop komt per merk extra, uit open gegevens en altijd
met een zekerheid erbij:

- **Per merk en model**: de meegeleverde signaallijsten van [OBDb](https://github.com/OBDb) (zo'n 60 merken) tonen welke extra
  waarden een auto doorgeeft, en AutoCAN probeert alleen-lezen of jouw auto ze echt geeft.
- **Berichten ontcijferen**: 58 meegeleverde DBC-bestanden van [opendbc](https://github.com/commaai/opendbc) (onder andere
  Volkswagen-groep, Toyota, Ford, Hyundai, Tesla, Mazda, Volvo, BMW, Mercedes, GM, Chrysler/FCA). Dat zijn bestanden van **verwante**
  auto's, niet altijd van de jouwe; wat AutoCAN niet zeker weet, blijft onbekend.
- **Functies**: 210 recepten (onder andere Alfa Romeo, Skoda, BMW, VW Golf 7, Kia, Renault/Dacia, Mercedes, Ford, Toyota, Tesla) die
  uitleggen wat je auto kan, wat AutoCAN zelf kan veranderen en hoe het de rest leert.
- **Je eigen bestanden**: je PID-lijst uit Torque of Car Scanner, een eigen DBC, een autopakket, eigen scripts.

Alfa Romeo is hier **één voorbeeld** van hoe merkspecifieke ondersteuning eruitziet (zie *Voorbeeld: Alfa Romeo / FCA* verderop), niet
het doel van het programma. Voor jouw merk kan de ondersteuning dunner zijn; AutoCAN zegt dan wat het wel en niet weet in plaats van te
gokken.

**Wat het niet is.** Geen garage, geen vervanging van een diagnosetoestel van het merk, en geen ingebouwde chatbot. Het is **nog nooit
op een echte auto getest**: alles hieronder is gebouwd en getest op een nagebootste auto en nagebootste verbindingen, die alleen
ontwikkelaars gebruiken om de software te testen (zie `docs/DEVELOPERS.md`). Reken er niet op, zeker niet voor iets dat schrijft.

**Wat kan het?**

- **Volledige scan**: chassisnummer (VIN) met uitleg, accuspanning, motorlampje, zelftests (readiness),
  foutcodes (opgeslagen, in afwachting en permanent) met uitleg, oorzaken en ernst, plus de momentopname bij
  de fout (freeze frame). Je krijgt een korte samenvatting: *in orde*, *let op* of *ernstig*.
- **Diepe scan**: zoekt alle modules (ECU's) via UDS, ook die niet op OBD antwoorden (ABS, airbag,
  carrosserie, instrumentenpaneel…), leest hun identificatie en hun eigen foutcodes.
- **Live-waarden**: toerental, snelheid, temperaturen, brandstofcorrecties… met grafieken.
- **CAN-monitor**: al het verkeer op de bus, per bericht met frequentie, gewijzigde bits en ontcijferde
  signalen via DBC-bestanden (meegeleverd of je eigen bestand).
- **Opnemen en afspelen**: een rit opnemen (JSONL, Vector ASC of CSV) en later afspelen alsof het de auto is.
- **CAN-werkbank**: een filter en "negeer wat nu beweegt" om één knop te vinden, gesprekken tussen modules (ISO-TP, KWP, UDS, J1939) weer aan elkaar
  gezet, zoeken naar onbekende signalen, eigen DBC-bestanden maken en bewerken in de app, een zendlijst, en een stuk van een opname afspelen en
  halveren tot er één bericht overblijft. Zenden staat uit tot je het aanzet; willekeurige berichten bestaan alleen op de nagebootste auto.
- **Opnames onderzoeken**: opnames van miljoenen berichten openen en vergelijken (ook BLF, TRC, candump en CSV), naar elk moment springen, elk stuk
  bits in een grafiek zetten.
- **Vrachtwagens en nieuwere auto's**: J1939 (alleen lezen), en diagnose via een netwerkkabel (DoIP, alleen lezen).
- **Accu van een elektrische of hybride auto**: een diepe scan leest ook wat de accucomputer over de resterende capaciteit zegt, en de
  aankoopcontrole beoordeelt dat. Spreken twee bronnen elkaar tegen, dan staat dat er.
- **Flashbestanden nakijken**: een bestand openen (ook VBF en ODX-F), zien wat erin zit en de schrijfactie eerst oefenen zonder auto.
- **UDS-console** voor gevorderden.
- **Reservekopie**: alles wat je maakte in één bestand, en weer terug, ook op een andere computer (*Exporteren*). Wachtwoorden en
  toestemmingen zitten er niet in.
- **Hulp op elk scherm**, zonder internet, en voorbeelden naast de scripteditor.
- **Rijden**: dashboard met versnelling (alleen waar de auto zelf de versnelling doorgeeft; de schatting uit toeren en snelheid werkt alleen voor een auto waarvan de verhoudingen bekend zijn, en is niet geverifieerd), toeren, turbodruk, klop-indicatie
  (indirect, uit de ontsteking), temperaturen, verbruik (schatting), 0-100 en meer.
- **Ritten**: starten vanzelf zodra de auto rijdt. Tijdlijn van gebeurtenissen (hard remmen, koude motor belast…),
  score op 100 met uitleg per onderdeel, en tips. Allemaal schattingen uit de OBD-waarden.
- **Keuring en geschiedenis**: "klaar / niet klaar / onbekend" voor de keuring, per auto een geschiedenis van scans met
  nieuwe en verdwenen foutcodes, en een afdrukbaar rapport voor de garage.
- **Scripts**: kleine regels in het Nederlands ("als achteruit en snelheid < 15, doe spiegels_omlaag"), met een
  bibliotheek van kant-en-klare scripts die je in één klik toevoegt, en scripts delen via `.script` of `.zip`.
- **Wat kent deze auto?** (Ontdekken): AutoCAN herkent je auto, probeert alleen-lezen welke extra waarden hij echt
  geeft (open data van OBDb) en toont die bij Live, op je dashboard en in scripts. Je eigen PID-lijst (Torque, Car Scanner)
  of een autopakket kan je inladen.
- **Automatisch ontcijferen**: terwijl de monitor loopt zoekt AutoCAN zelf uit wat er op de CAN-bus gezegd wordt:
  "dit is de snelheid, dit de toeren". Wat het niet weet, blijft onbekend. Vervangt het oude *Leren*.
- **Functies**: per automerk wat er bestaat, of het aan of uit staat, en hoe je het aanzet. Coderen alleen op
  comfortmodules, met verplichte back-up en controle achteraf; wat AutoCAN nog niet kan, zegt
  het eerlijk, met wat er bekend is, de bron en hoe het dat kan leren.
- **Agents**: een veilige deur voor externe programma's (MCP, HTTP). Jij kiest in de app hoever ze mogen. Zie *Agents*.
- **Garage, onderhoud, exporteren**: meerdere auto's, herinneringen op kilometers of datum, alles exporteren als zip
  (foutcodes, ritten als CSV/GPX/KML, opnames, instellingen), logbestanden omzetten, Home Assistant/MQTT.
- **Adapter-dokter**: test je adapter stap voor stap, zegt of het een kloon is en wat dat voor jou betekent.
- **Voor liefhebbers**: dyno-schatting, rondetijden, eigen alarmen, Mode 06, "kan ik doorrijden?" per foutcode.
- **Zit er ook in** (alles alleen op nagebootste auto's geprobeerd, niets op een echte auto):
  - *Functies*: 210 recepten voor Alfa Romeo, Skoda, BMW, VW Golf 7, Kia, Renault/Dacia, Mercedes, Ford, Toyota en Tesla,
    elk met bron en betrouwbaarheid en een regel "hoe zie je of het aan staat". Bij elk staat of AutoCAN het zelf kan
    of nog moet leren; wat het kan schrijven staat in de app bij *Servicefuncties* en *Coderen* (zie *Veiligheid*). Remmen, ESC, snelheidsbegrenzer, immobilizer, kilometerstand en uitstoot ontbreken bewust.
    Bronnen: `docs/research/functions-sources.md`.
  - *Chassisnummer*: het model (Giulia, Stelvio, Tonale, 4C...) volgt uit de VIN, alleen waar een bron het ondersteunt (NHTSA).
    Een model dat je zelf kiest gaat altijd voor.
  - *Eigen waarden*: antwoordadres en start-instelling per waarde, WiCAN-profielen importeren, exporteren als Torque-CSV of
    AutoCAN-bestand, en meer dan een waarde uit hetzelfde antwoord halen.
  - *Rit en circuit*: de route van een rit of ronde-sessie (vorm, geen kaart; kleur = snelheid), en een MoTeC-CSV. Dat bestand is
    **niet** geprobeerd in MoTeC i2. Een ronde-sessie bewaart zijn route op je computer; verwijderen wist hem ook.
  - *Live*: bij elke waarde staat hoe vaak ze echt ververst (gemeten, niet gevraagd).
  - *Adapter-dokter*: herkent drie soorten namaakstekkers en spaart echte; de dyno herkent ook auto's die bij vol gas geen 100 % pedaal melden.
- **Telefoon**: met `--lan` open je AutoCAN op je telefoon via je eigen wifi. Zie *Op je telefoon*.
- **Veilig standaard**: AutoCAN leest alleen. Schrijfdiensten en vrije CAN-berichten staan uit tot je ze zelf
  aanzet. Foutcodes wissen vraagt altijd een bevestiging. Zie *Veiligheid* voor de harde regels.

> **Eerlijk**: dit is getest op nagebootste auto's en gesimuleerde verbindingen. Niets van de functies
> (rijden, ritten, scripts, ontcijferen, coderen, agents) is ooit op een echte auto uitgeprobeerd. Reken daar niet op.

## Installeren en starten

De korte weg, voor iedereen: pak de map uit en dubbelklik. De eerste keer maakt het startbestand zelf een eigen omgeving en
installeert het wat nodig is (1 tot 3 minuten, internet nodig), en opent daarna de browser. Het zegt in gewone taal wat er mis is
als er geen Python is, als die te oud is of als er geen internet is.

| Systeem | Starten |
|---|---|
| macOS | Dubbelklik `start.command` (de eerste keer: rechtsklik, *Open*, omdat het een gedownload bestand is). |
| Windows | Dubbelklik `start.bat`. |
| Linux / Raspberry Pi | Dubbelklik `start.sh`, of typ `./start.sh` in een terminal. |

Je hebt **Python 3.11 of nieuwer** nodig. Heb je dat niet, dan zegt het startbestand waar je het haalt. Alles over problemen, zonder
internet installeren en de telefoon staat in **[docs/START.md](docs/START.md)**. Stoppen: sluit het venster of druk op **Ctrl+C**; de
adapter wordt dan netjes afgesloten.

Zelf installeren kan ook, bijvoorbeeld om AutoCAN als programma in een eigen omgeving te zetten:

```bash
python -m venv .venv && .venv/bin/pip install ./native .   # ./native = klein Rust-onderdeel, vraagt Rust (rustup.rs)
.venv/bin/autocan                                      # of: .venv/bin/python -m autocan
```

Opties: `--port 8742`, `--host 127.0.0.1`, `--lan` (ook bereikbaar op je eigen netwerk, zie hieronder), `--no-browser`, `--debug`
(meer logboek), `--connect last` (vanzelf verbinden met de laatste adapter), `--opname` (opnemen zolang er verbinding is). Zonder scherm,
voor een taak 's nachts of je eigen script: **[docs/CLI.md](docs/CLI.md)**. Alles wat je instelt staat in `~/.autocan/` (instellingen, opnames, eigen DBC's); een andere map kies je met de
omgevingsvariabele `AUTOCAN_HOME`. Je opent AutoCAN op `http://127.0.0.1:8742`.

> AutoCAN luistert standaard alleen op deze computer (127.0.0.1).

### Op je telefoon

Dubbelklik `start-telefoon` (`.command`, `.bat` of `.sh`) in plaats van `start`, of start met `--lan` (of een `--host` die geen
127.0.0.1 is; dat gaat altijd achter dezelfde koppeling). Open het adres dat AutoCAN op het hoofdscherm toont op je telefoon, en typ
daar één keer de koppelcode van het hoofdscherm. Daarna krijgt je telefoon een cookie en is koppelen niet meer nodig. Op een
Raspberry Pi zonder scherm staat de code in het logboek:
`sudo journalctl -u autocan | grep koppelcode | tail -1`. Op de computer waar AutoCAN draait verandert niets.

- De code werkt één keer. Te veel foute pogingen en koppelen staat even uit.
- Een toestel dat niet gekoppeld is, krijgt niets te zien: geen schermen, geen gegevens, geen agent-toegang.
- Alleen namen en IP-adressen van dit toestel worden aanvaard, zodat een kwaadaardige website niet via een omweg bij
  AutoCAN kan.
- **Het verkeer op je wifi is niet versleuteld.** Gebruik `--lan` alleen op een netwerk dat je vertrouwt, nooit op openbare wifi.
- Telefoon kwijt? Stop AutoCAN en verwijder `lan_devices.json` in `~/.autocan/` (of `DELETE /api/lan/devices` vanuit de app):
  dan moet elk toestel opnieuw koppelen.

### Raspberry Pi als vaste plek in de auto

```bash
sudo ./deploy/raspberrypi.sh            # installeert een dienst die vanzelf start, met --lan
sudo ./deploy/raspberrypi.sh --remove   # weer weg; je gegevens in /var/lib/autocan blijven staan
```

Vanzelf verbinden en opnemen: `sudo AUTOCAN_ARGS="--connect last --opname" ./deploy/raspberrypi.sh`. Dit script is niet op een echte Pi getest.

### Container

```bash
docker build -f deploy/Dockerfile -t autocan .
docker run -d --name autocan --network host -v autocan:/data autocan
docker logs autocan 2>&1 | grep koppelcode | tail -1      # de code om je telefoon of computer te koppelen
```

Meer, zoals een USB-adapter, staat bovenaan in [deploy/Dockerfile](deploy/Dockerfile).

## Ondersteunde adapters

| Soort | Voorbeelden | Verbinding | In AutoCAN |
|---|---|---|---|
| ELM327 en klonen | goedkope ELM327 v1.5/v2.1, Vgate iCar, Veepeak, Konnwei | USB-kabel, Bluetooth (klassiek), Bluetooth LE, WiFi | `ELM327 / STN` |
| STN-chips | OBDLink SX/EX/MX+/CX, vLinker FS/MC/BM | USB, Bluetooth, BLE | `ELM327 / STN` (OBDLink MX/EX: ook MS-CAN op pin 3/11) |
| GVRET (SavvyCAN-protocol) | **eigen Flipper CAN3 rev6-dongle**, ESP32RET, Macchina M2 | USB-serieel, WiFi (TCP) | `GVRET` — ruwe CAN, meerdere bussen |
| python-can-interfaces | CANable/slcan, candleLight/gs_usb, PCAN, Kvaser, Vector, SocketCAN (Linux), IXXAT… | USB / driver | `python-can` |
| J2534 PassThru (SAE J2534-1, 04.04) | Tactrix OpenPort 2.0, Mongoose, Bosch/Drew/Autel PassThru-kabels | USB / stuurprogramma van de fabrikant | `J2534 PassThru` — ruwe CAN 500 kbit/s, 11- en 29-bit |
| DoIP (ISO 13400, diagnose via Ethernet) | een netwerkkabel in de OBD-poort van een nieuwere auto, of een adapter die dat maakt | netwerk | `DoIP (netwerkkabel)`: alleen modules lezen, geen live CAN-verkeer |
| Opname | eerder opgenomen rit | bestand | `Opname afspelen` |

**J2534 PassThru.** AutoCAN zoekt geïnstalleerde J2534-toestellen zelf: op Windows in het register
(`PassThruSupport.04.04`, ook de 32-bit-tak), op Linux en macOS in `~/.passthru/*.json` en
`/usr/share/passthru/*.json` (met `name`, `vendor` en `library`). Het stuurprogramma moet dezelfde bitbreedte
hebben als Python (64-bit Python laadt geen 32-bit DLL). Een los stuurprogramma-bestand dat niet geïnstalleerd is,
laadt AutoCAN alleen als je dat uitdrukkelijk bevestigt. J2534 heeft geen stille modus: AutoCAN zendt niets
zolang de bus in luistermodus staat, maar het toestel bevestigt wel frames op de bus.
**Niet getest met echte J2534-hardware**, alleen met een nagebootst stuurprogramma. DoIP ook niet, alleen met een kleine server op dezelfde
computer.

Op het scherm **Verbinden** zoekt AutoCAN zelf naar USB-poorten, Bluetooth-apparaten en CAN-interfaces.
Kies *Automatisch herkennen* als je niet weet wat voor adapter je hebt: AutoCAN probeert eerst ELM327 en daarna
GVRET. Verbinding weg (kabel, Bluetooth)? AutoCAN verbindt vanzelf opnieuw (na 1, 2, 4, 8 en dan elke 15 s) en
hervat live-waarden en de monitor.

**Verschil tussen ELM327 en ruwe CAN-adapters.** Een ELM327 is gemaakt voor OBD-vragen. Hij kan ook
meelezen, maar dan stopt hij even bij elke vraag en raakt hij bij druk verkeer frames kwijt. Vrije CAN-berichten
zenden kan hij niet. Een GVRET- of python-can-adapter ziet elk frame, kan meerdere bussen tegelijk en is de
betere keuze voor de CAN-monitor en opnames.

### macOS en Bluetooth LE

macOS vraagt de eerste keer toestemming voor Bluetooth. Sta dat toe voor de app waarin AutoCAN draait
(Terminal, iTerm of de app die `start.command` opent): *Systeeminstellingen → Privacy en beveiliging →
Bluetooth*. Zonder die toestemming vindt AutoCAN geen BLE-adapters. macOS toont BLE-toestellen met een UUID in
plaats van een MAC-adres; dat is normaal. Klassieke Bluetooth-adapters (SPP) koppel je eerst in de
Bluetooth-instellingen; daarna verschijnen ze als poort `/dev/cu.…`.

### Linux / Raspberry Pi

USB-adapters verschijnen als `/dev/ttyUSB0` of `/dev/ttyACM0`. Zet jezelf in de groep `dialout`
(`sudo usermod -aG dialout $USER`, daarna opnieuw inloggen). SocketCAN-interfaces (`can0`) zet je eerst aan met
`sudo ip link set can0 up type can bitrate 500000`.

## Veiligheid

Geleerde acties gaan alleen uit op een trage comfortbus (bekende snelheid tot 125 kbit/s). Motor, rem en stuur zitten op de snelle bussen. Niets hiervan is al getest op een echte auto.

- **Standaard alleen lezen.** Alleen leesdiensten gaan naar de auto: OBD-modes 01/02/03/05/06/07/09/0A en UDS
  0x19, 0x22, 0x23, 0x3E en sessie 10 01/10 03.
- **Al het andere is een schrijfdienst** (UDS 0x2E, 0x2F, 0x31, 0x14, 0x27, 0x11, 0x28, 0x85, 0x3D, 0x34–0x38,
  programmeersessie, onbekende en merkspecifieke diensten) en wordt geweigerd tot je *Schrijfdiensten toestaan*
  aanzet bij Instellingen. Naar het broadcast-adres (7DF) gaan alleen OBD-modes.
- **Vrije CAN-berichten zenden** wordt geweigerd tot je *CAN-berichten zenden* aanzet. Nooit tijdens het rijden.
  Ook de UDS-console zendt alleen naar standaard diagnose-adressen (7xx, 18DA/18DB) zolang dat uit staat.
- **Foutcodes wissen** (OBD mode 04) vraagt altijd een bevestiging. Na wissen moeten de zelftests opnieuw lopen
  (nodig voor de keuring).
- Luister-only bussen blijven luister-only. GVRET en python-can verbinden eerst alleen luisterend (niets wordt
  bevestigd of gezonden) en gaan pas actief wanneer jij een scan, verzoek of bericht doet.
- De webinterface weigert verzoeken van andere websites (Host/Origin-controle), zodat een webpagina in je browser
  de auto niet kan aansturen.

**Harde regels, niet in te stellen en niet te omzeilen via scripts of agents** (alles op één plek: `session/guard.py`):

1. Berichten naar rijkritische systemen (motor, rem, stuur, airbag, radar, camera) of naar diagnose-adressen worden
   nooit als actie verstuurd.
2. Coderen kan op carrosserie- en comfortmodules. **Sinds v7 ([docs/V7.md](docs/V7.md))** kan **jij zelf**, in de app, ook
   motor, automaat, ABS/ESC, EPB, stuurbekrachtiging, airbag, radar en camera coderen, op eigen risico: met een tweede
   bevestiging die de module bij naam *rijkritisch* noemt, eerst een back-up, lezen na schrijven, een weg terug, bij stilstand
   (snelheid gekend en 0), motor uit, adapter met kabel, accu minstens 12,2 V of een lader, noodstop uit en een journaal.
   Een **eigen recept** mag op die modules ook 0x2E en 0x27 sturen, met dezelfde tweede bevestiging en (voor 0x27) jouw eigen,
   vastgepinde sleutelbestand. Een agent, script of MCP kan dit **nooit**: die maakt alleen een voorstel. Vrije berichten en vrije
   UDS-schrijfverzoeken naar rijkritische modules blijven geweigerd (UDS-console, scripts, agents). Startonderbreker,
   sleutels (RF-hub, keyless) en de gateway codeert AutoCAN nooit; het instrumentenpaneel krijgt geen schrijfstap van een eigen recept
   (daar zit de kilometerstand).
3. Scripts en agents kunnen alleen acties versturen die jij zelf hebt aangeleerd en één keer zelf getest hebt met
   bevestiging. Vrije berichten vanuit een script of agent bestaan niet.
4. Een aangeleerd bericht met een lopende teller of checksum wordt geweigerd: opnieuw afspelen zou fout of onveilig zijn.
5. Snelheidsgrens: een actie vereist een verse, gekende snelheid onder haar limiet (nooit boven 30 km/u). Snelheid
   onbekend betekent weigeren. Coderen kan alleen bij stilstand (snelheid 0 en gekend).
6. Maximaal 2 keer per seconde per actie, maximaal 20 berichten per keer.
7. Zonder *CAN-berichten zenden* geen acties, zonder *Schrijfdiensten toestaan* geen codering. De **noodstop** (zichtbaar zodra iets kan draaien: een script staat aan of *CAN-berichten zenden* staat aan)
   zet alle scripts en acties meteen uit, blijft bewaard na een herstart en gaat alleen uit als jij hem loslaat.
8. Een agent mag alleen wat jij in de app hebt toegestaan: niveau 0 uit, 1 lezen (standaard), 2 ook scans, opnames en
   scripts bewaren, 3 ook scripts aanzetten en geleerde acties sturen, 4 ook coderen (alleen carrosserie en comfort, nooit rijkritisch). Het niveau kan alleen de mens in de
   app zetten, nooit een agent, MCP of script. Elke aanroep gaat door dezelfde veiligheidscontrole als de knoppen in de
   app, en wordt gelogd. Voor wat boven het niveau ligt maakt een agent een **voorstel** dat jij goedkeurt. Veiligheidsgerichte
   instellingen (gordelalarm, rijhulpsystemen, ESC, wettelijke verlichting, video tijdens het rijden) zijn nooit voor agents.
9. Coderen: eerst een automatische back-up, accu minstens 12,2 V (of lader bevestigd), lezen na schrijven ter controle, en
   altijd een weg terug. Een recept dat schrijft (0x2E) maakt ook eerst een back-up en leest daarna terug.
   SecurityAccess-algoritmes heeft AutoCAN niet: een recept dat toegang (0x27) vraagt werkt alleen met jouw eigen,
   goedgekeurde sleutelbestand (sha256 vastgepind); anders zegt het dat je je sleutelbestand nodig hebt. Seed en sleutel komen nooit in een log of bestand. Flashen kan sinds v7 ook met **jouw eigen
   methode-plug-in** voor een echte motorcomputer (alleen jij, vastgepind); AutoCAN levert er zelf geen en omzeilt geen
   handtekening. **Blijft verboden, om wettelijke redenen:** kilometerstand wijzigen, uitstoot uitschakelen (EGR, DPF, kat,
   emissietabellen), VIN schrijven, sleutels programmeren, startonderbreker, PIN lezen, RF-hub/keyless, gelekte seed-key-algoritmes,
   de gateway in software omzeilen (AutoAuth), tool-bestanden ontsleutelen, handtekeningen omzeilen en fabrieksflashbestanden
   ([docs/V7.md](docs/V7.md) §5).
10. De Security Gateway detecteren gebeurt alleen door mee te kijken. Daarvoor wordt nooit iets verstuurd dat iets kan veranderen.

## Voorbeeld: Alfa Romeo / FCA (Stellantis)

Zo ziet merkspecifieke kennis in AutoCAN eruit. Voor andere merken geldt hetzelfde principe met andere gegevens (zie *Welke auto's?* bovenaan).

- Auto's van FCA vanaf ongeveer **modeljaar 2018** (Alfa Romeo Giulia en Stelvio, Jeep, Fiat, Dodge, RAM)
  hebben een **Security Gateway (SGW)** achter de OBD-poort. Die laat **lezen** door: OBD-waarden, foutcodes van
  alle modules en de meeste UDS-leesvragen werken. **Foutcodes wissen, actuatortests, resets en alles wat
  schrijft** worden geblokkeerd zonder geautoriseerde toegang of een SGW-bypass (12+8-kabel achter het
  dashboard). AutoCAN doet geen bypass; een weigering zie je als een duidelijke melding (NRC 0x33).
  AutoCAN schat zelf of er een gateway is (uit VIN/modeljaar, modulenamen, wat er op de OBD-poort te zien is en hoe
  modules antwoorden; dat is alleen meekijken, zie regel 10) en toont die inschatting met de bewijzen op *Verbinden* en
  *Instellingen*. Je kan het ook zelf vastleggen: automatisch, aanwezig, niet aanwezig of bypass-kabel. Met een gateway
  werkt uitlezen gewoon; coderen en acties zullen meestal geweigerd worden, en dat zie je dan ook met uitleg.
  Bronnen: [klavkarr — Security Gateway bij Alfa Romeo](https://www.klavkarr.com/blog/security-gateway-alfa-romeo),
  [YOUCANIC — FCA Secure Gateway uitgelegd](https://www.youcanic.com/fca-security-gateway/).
- Het **Giorgio-platform** (Giulia/Stelvio) gebruikt **29-bit CAN-adressen** voor diagnose
  (bv. `18DA10F1` → motor). AutoCAN herkent 11- en 29-bit automatisch.
- De meegeleverde DBC `fca_giorgio` (uit opendbc, MIT) ontcijfert toerental, snelheid, stuurhoek, remmen…
  op de aandrijf-CAN.

## Scripts

Scripts zijn kleine regels in een eigen, gesloten taal (geen Python). Ze staan uit tot je ze zelf aanzet:

```
script "Spiegels omlaag bij achteruit"
als achteruit en snelheid < 15
  doe spiegels_omlaag
  melding "Spiegels omlaag"
anders
  doe spiegels_terug
```

Triggers: `als` (bij verandering), `zolang ... elke 2s`, `elke 5m`, `bij foutcode P0420` of `nieuw`, `bij start rit`,
`bij einde rit`. Opdrachten: `doe`, `melding`, `log`, `markeer`, `lees`, `start opname`, `wacht`, `zet`. Een signaal dat
onbekend of oud is, maakt de voorwaarde onbekend: er wordt niets geraden en het script zegt het. Met *Droogtest* zie je
wat een script zou doen op een rit of opname, zonder iets te versturen.

## Automatisch ontcijferen

Zet de monitor aan en AutoCAN begint vanzelf te zoeken wat de berichten op de CAN-bus betekenen. Op het scherm *Ontdekken*
zie je "X van Y berichten herkend; dit konden we al lezen: snelheid, toeren…". Bekende berichten komen uit een databestand
(DBC); de rest vergelijkt AutoCAN met wat de auto via OBD zegt. Wat niet zeker is, staat als onzeker of onbekend. Dat zoeken
gebeurt door mee te lezen; AutoCAN verstuurt daarvoor alleen gewone OBD-leesvragen.

Een knop leren gaat zo: druk op de knop, kijk in *wat veranderde er net?*, en bewaar die verandering als actie. Daarna test je
de actie één keer zelf (dan wordt ze echt verstuurd). Pas dan kan een script of agent ze gebruiken. Berichten met teller of
checksum worden geweigerd. Lukt dit niet op jouw auto, dan laat de Security Gateway waarschijnlijk niets door op de OBD-poort.

## Agents

AutoCAN heeft geen ingebouwde chat, maar wel een deur voor externe programma's. Op het scherm *Agents* maak je een sleutel
(je ziet die één keer), kies je het niveau, en zie je alles wat een agent deed. Standaard is het niveau 1: lezen.

```bash
AUTOCAN_AGENT_TOKEN=<sleutel> .venv/bin/python -m autocan mcp --port 8742     # voor een MCP-client
curl -H 'Authorization: Bearer <sleutel>' http://127.0.0.1:8742/api/agent/guide    # handleiding voor een agent
```

Wat een agent nooit kan: het niveau wijzigen, sleutels beheren, voorstellen goedkeuren, de noodstop loslaten, instellingen of
adapters wijzigen, vrije CAN-berichten zenden, veiligheidscodering. Details in de app en in `docs/API.md`.

**Eerlijke grens.** De sleutel van de app-pagina (de "UI-token") houdt websites, MCP en agents tegen die zich netjes gedragen:
een aanroep met een agent-sleutel krijgt die token nooit mee. Een kwaadwillend programma dat al op deze computer draait
(met een shell) kan de pagina zelf ophalen en doet zich dan voor als jij. Dat kan geen token uitsluiten. Geef een agent dus
alleen een sleutel als je het programma vertrouwt, en houd het niveau zo laag als kan. De noodstop en de veiligheidscontrole
(snelheid, comfortbus, backup voor schrijven) gelden ook dan.

## Tunen

Het scherm *Tunen* toont de kaarten (tabellen) van je motorcomputer, legt uit wat ze doen, controleert wijzigingen en analyseert
datalogs. Eerlijk vooraf:

- **Niets hiervan is getest op een echte auto of een echte motorcomputer.** Alleen met de ingebouwde simulator.
- De Alfa Romeo Giulia/Stelvio 2.0 heeft een Magneti Marelli MM10JA. Daarvoor bestaat geen openbare, open manier om via de
  OBD-poort te lezen of te schrijven. Je leest het beeld dus met een tool (bijvoorbeeld Autotuner of KESS3), **importeert** het in
  AutoCAN, past aan, en **exporteert** het aangepaste beeld (met een manifest) om het met die tool terug te schrijven.
- AutoCAN schrijft zelf alleen een computer waarvoor een methode-plug-in bestaat. Er zit er één in: die van de simulator.
  Beveiligingssleutels en handtekeningen van echte motorcomputers zitten niet in AutoCAN. Checksums wel, maar alleen voor
  families met een open bron en een vrije licentie (VW_Flash, motronic-checksum, medc17-checksum-tool; zie `docs/V5.md`); niet
  voor de MM10JA.
- Verboden en altijd geweigerd: emissie (EGR, roetfilter, katalysator, lambda-schakelaars...), kilometerstand, startblokkering en
  VIN. Wijzigingen zijn begrensd ten opzichte van je eigen stock-beeld; koppel of turbodruk omhoog kan pas als jij de koppelgrens
  van je versnellingsbak intypt. Agents kunnen lezen, loggen en een voorstel maken, nooit toepassen, exporteren of schrijven.
- Meer vermogen: meld het aan je verzekeraar. Een aangepaste auto kan bij de keuring afgekeurd worden.

Voor pro's (v5, `docs/V5.md`): een *eerste test op je auto* (alleen lezen), een *kaartzoeker* voor beelden zonder definitie, een
*pro-editor* (selecties, interpoleren, gladstrijken, 3D, vergelijken), *checksums* uit open bronnen, Intel HEX en S-record,
breedband-lambda/EGT-sensoren, een *dyno*-schatting met meetbladen, *Signalen* (onbekende waarden ontcijferen) en een
*Werkplaats* met klanten en voertuigen. Elke tab zegt eerlijk wat niet kan; de tabel staat in `docs/V5.md`.

Details: `docs/V4.md` (regels T1-T8), `docs/V5.md` (pro) en `docs/API.md` (Tunen).

## Gegevens en licenties

AutoCAN bundelt open data, in `autocan/vehicles/data/` (zie `SOURCES.md` daar en `GET /api/attribution`):

| Wat | Bron | Licentie |
|---|---|---|
| OBDb-signalen per merk en model | [OBDb](https://github.com/OBDb) | CC-BY-SA-4.0 (data apart gebundeld, naamsvermelding verplicht) |
| DBC-bestanden | [opendbc](https://github.com/commaai/opendbc) | MIT |
| Algemene foutcodes | [OBDex](https://github.com/foerbsnavi/OBDex) | CC0-1.0 |
| Chrysler/Dodge/Jeep-foutcodes | [Wal33D dtc-database](https://github.com/Wal33D/dtc-database) | MIT |
| 3D-auto (programmatuur, in `autocan/web/vendor/three/`) | [three.js](https://threejs.org) 0.160.0 | MIT (`vendor/three/LICENSE`) |
| Checksums Simos/DSG/Haldex (overgezet, `autocan/tune/pro/checksum_vwflash*.py`) | [VW_Flash](https://github.com/bri3d/VW_Flash) | BSD-2-Clause |
| Checksums Bosch Motronic BMW DME (`checksum_motronic.py`) | [motronic-checksum](https://github.com/matiss/motronic-checksum) | MIT |
| Checksumcontrole MED17/EDC17, alleen controleren (`checksum_medc17.py`) | [medc17-checksum-tool](https://github.com/ConnorHowell/medc17-checksum-tool) | MIT |

Niet meegeleverd: danardi78-PIDs, forumlijsten, BACCAble, WiCAN-profielen en inhoud van Multiecuscan/AlfaOBD. Eigen bestanden
importeren kan wel. Veel van deze data is door andere mensen op hun auto's verzameld en niet op de jouwe nagekeken: AutoCAN
toont daarom overal een zekerheid, en een waarde kan fout zijn als ze uit de set van een ander motortype komt.

## Problemen oplossen

| Melding / probleem | Wat doen |
|---|---|
| *Geen antwoord van de auto (NO DATA)* / *UNABLE TO CONNECT* | Contact aan (motor mag uit). Zit de stekker goed? Sommige auto's antwoorden pas na 5–10 s. |
| *CAN-fout* / *BUS ERROR* | Verkeerde bitrate of slecht contact. Probeer *Automatisch*; bij GVRET/python-can de bitrate (meestal 500 kbit/s). |
| Poort bezet / geen toegang | Sluit andere OBD-programma's. Linux: groep `dialout`. Windows: juiste COM-poort, driver (CH340/FTDI). |
| BLE-adapter niet gevonden | Bluetooth aan, toestemming gegeven (macOS), adapter niet al gekoppeld met een telefoon-app. |
| Kloon-ELM327 doet vreemd | Goedkope klonen (v1.5, "v2.1") missen commando's. AutoCAN herkent dat en past zich aan; voor de CAN-monitor is een GVRET- of python-can-adapter beter. |
| Wissen of schrijven wordt geweigerd (NRC 0x33) | Security Gateway of beveiligde toegang: zie *Voorbeeld: Alfa Romeo / FCA*. |
| Verbinding valt steeds weg | Zwakke Bluetooth of USB-hub. Gebruik een kortere kabel; AutoCAN verbindt zelf opnieuw. |
| Browser toont niets | Draait AutoCAN nog? Open `http://127.0.0.1:8742`. Poort bezet: start met `--port 8743`. |

Het **logboek** (Instellingen → Logboek, en het terminalvenster) toont precies wat er gebeurt; start met `--debug` voor meer detail.

## Voor ontwikkelaars

Zelf iets bouwen bovenop AutoCAN: [alle adressen](docs/API-ROUTES.md) (ook als OpenAPI), [een voorbeeldprogramma](docs/examples/README.md) en
[plug-ins](docs/PLUGINS.md). Wat gezocht wordt: [ROADMAP.md](ROADMAP.md). Wat er veranderde: [CHANGELOG.md](CHANGELOG.md).

Architectuur, contracten, de nagebootste auto's die we gebruiken om te testen, het testen van de startbestanden en het controleren van
het pakket staan in **[docs/DEVELOPERS.md](docs/DEVELOPERS.md)**. De nagebootste auto's zijn een testinstrument en worden aan gewone
gebruikers niet aangeboden.
