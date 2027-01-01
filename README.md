# AutoCAN

**Diagnosis, service functions, coding and tuning for your own car, in plain language. Free, offline, on your own computer.**

[Download](https://github.com/lewisQ17/autocan/releases/latest) · [First start](docs/en/START.md) · [Nederlands](README.nl.md)

![Home screen: the car in 3D with everything that needs attention](docs/screenshots/home.png)

> **Help wanted: never tested on a real car yet.** Everything was built and tested against a simulated car. If you have a car and an
> OBD adapter, please try it (read-only first) and tell us in an issue what worked and what did not. See [CONTRIBUTING.md](CONTRIBUTING.md).

**Download.** Ready-made programs (Mac Apple Silicon and Intel, Windows, Linux) are on
**[GitHub Releases](https://github.com/lewisQ17/autocan/releases/latest)**. They are unsigned, so your computer will warn you:

- **macOS**: open the `.dmg` and drag AutoCAN to Applications. The first time, right-click (or ctrl-click) AutoCAN and choose
  *Open* > *Open*. If that is not offered: *System Settings > Privacy & Security > Open Anyway*.
- **Windows**: in the SmartScreen dialog choose *More info > Run anyway*.
- **Linux** (from the next version on): the `.deb` (`sudo apt install ./AutoCAN-Linux-x64.deb`, then `autocan`) or the `.AppImage` (make it executable and open it).
- Prefer to run from source? Use `start.command` / `start.bat` / `start.sh` (below).

**Safety in short.** AutoCAN is read-only by default. Writing to the car (UDS write services, free CAN frames, tuning) is off until you
switch it on, asks for confirmation and must never be used while driving. More under *Safety* below.

**Use at your own risk.** AutoCAN is free software (GPL-3.0-or-later, see [LICENSE](LICENSE)) and comes with no warranty of any kind.
Whatever you do with your car is at your own risk; the authors are not liable for damage to your car, adapter or computer.
Contribute: [CONTRIBUTING.md](CONTRIBUTING.md) · [Code of Conduct](CODE_OF_CONDUCT.md) · [Security](SECURITY.md) · [Third-party licences](THIRD_PARTY.md)

| | |
|---|---|
| ![Inside the 3D car](docs/screenshots/inside.png) Take a seat in the car and look around | ![X-ray view of the 3D car](docs/screenshots/x-ray.png) X-ray view: tap a part to see what is wrong with it |
| ![Fault codes](docs/screenshots/fault-codes.png) Fault codes, with an answer to the question: can I drive? | ![Pre-purchase check](docs/screenshots/purchase.png) Buying a used car? See what the car itself reveals |
| ![Overview of all modules](docs/screenshots/modules.png) Every module in the car, with its own fault codes | ![Service functions](docs/screenshots/service.png) Service functions, each marked with how certain it is |
| ![Live values](docs/screenshots/live.png) Live values with graphs | ![Tuning](docs/screenshots/tuning.png) Reading and comparing maps |

<sub>Screenshots of the simulated car.</sub>

AutoCAN reads what your car tells you through the OBD port and explains it in plain English or Dutch (it follows your browser, and you can switch in Settings): fault codes, battery voltage, check-engine light, live values. It is meant for **cars with an OBD port, of any make** (**not yet tested on a single real car**, see below), also if you know nothing about cars.
It runs entirely on your own computer (also without internet, so also in the car) and you operate it in your browser.
There is no account, no subscription and no chatbot. AutoCAN sends nothing to the internet unless you switch on a connection yourself. To share what you learned, AutoCAN makes a GitHub post that you read and post yourself ([what is in it](docs/CONTRIBUTIONS.md)).

**How to start.** You do not need to know anything about terminals. Double-click the start file for your computer (`start.command` on a Mac, `start.bat` on Windows, `start.sh` on Linux). The first time, it sets itself up and opens the browser; the first screen shows, in steps and drawings, which plug you need and how to connect it. Everything is in **[docs/en/START.md](docs/en/START.md)**.

**Which cars?** The basic readout (fault codes, self-tests, battery, standard values, the chassis number with an explanation) follows the standard that cars in Europe have had to follow since 2001 (petrol) or 2004 (diesel). In practice, cars sometimes report less than the standard requires, and we have not yet been able to try it on a single real car. On top of that comes extra data per make, from open sources and always with a confidence level attached:

- **Per make and model**: the bundled signal lists from [OBDb](https://github.com/OBDb) (about 60 makes) show which extra values a car transmits, and AutoCAN tries, read-only, whether your car really provides them.
- **Decoding messages**: 58 bundled DBC files from [opendbc](https://github.com/commaai/opendbc) (including the Volkswagen Group, Toyota, Ford, Hyundai, Tesla, Mazda, Volvo, BMW, Mercedes, GM, Chrysler/FCA). These are files for **related** cars, not always yours; whatever AutoCAN is not sure of stays unknown.
- **Functions**: 210 recipes (including Alfa Romeo, Skoda, BMW, VW Golf 7, Kia, Renault/Dacia, Mercedes, Ford, Toyota, Tesla) that explain what your car can do, what AutoCAN can change itself, and how it can learn the rest.
- **Your own files**: your PID list from Torque or Car Scanner, your own DBC, a car pack, your own scripts.

Alfa Romeo is **one example** of what make-specific support looks like (see *Example: Alfa Romeo / FCA* further on), not the goal of the program. For your make the support may be thinner; AutoCAN then says what it does and does not know instead of guessing.

**What it is not.** Not a garage, not a replacement for a manufacturer's diagnostic tool, and not a built-in chatbot. It has **never been tested on a real car**: everything below was built and tested on a simulated car and simulated connections, which only developers use to test the software (see `docs/DEVELOPERS.md`). Do not rely on it, certainly not for anything that writes.

**What can it do?**

- **Full scan**: chassis number (VIN) with explanation, battery voltage, check-engine light, self-tests (readiness), fault codes (stored, pending and permanent) with explanations, causes and severity, plus the snapshot taken at the moment of the fault (freeze frame). You get a short summary: *OK*, *attention* or *serious*.
- **Deep scan**: searches for all modules (ECUs) via UDS, including those that do not answer on OBD (ABS, airbag, body, instrument cluster…), and reads their identification and their own fault codes.
- **Live values**: engine speed, speed, temperatures, fuel trims… with graphs.
- **CAN monitor**: all traffic on the bus, per message with frequency, changed bits and decoded signals via DBC files (bundled or your own file).
- **Record and play back**: record a trip (JSONL, Vector ASC or CSV) and play it back later as if it were the car.
- **CAN workbench**: a filter and "ignore what moves now" to find one button, conversations between modules (ISO-TP, KWP, UDS, J1939) put back together, a search for unknown signals, your own DBC files made and edited in the app, a send list, playing back a part of a recording and halving it until one message is left. Sending is off until you switch it on; random messages exist only on the simulated car. Other programs can connect over the GVRET network protocol.
- **Look into recordings**: open and compare recordings of millions of messages (including BLF, TRC, candump and CSV files), jump to any moment, graph any range of bits.
- **UDS console** for advanced users.
- **Backup**: everything you made in one file, and back, also on another computer (*Export*). Passwords and permissions stay out of it.
- **Help on every screen**, without internet, and examples next to the script editor.
- **Trucks and newer cars**: J1939 (read only), and diagnostics through a network cable (DoIP, read only).
- **Driving**: dashboard with gear (only where the car itself reports the gear; the estimate from engine speed and speed works only for a car whose gear ratios are known, and is not verified), engine speed, boost pressure, knock indicator (indirect, from the ignition), temperatures, fuel consumption (estimate), 0-100 and more.
- **Trips**: start automatically as soon as the car moves. Timeline of events (hard braking, cold engine under load…), a score out of 100 with an explanation per part, and tips. All of these are estimates from the OBD values.
- **Health of the drive battery**: at an electric or hybrid car a deep scan also reads what the battery computer says about the remaining capacity (the standard value, or the make's own one from OBDb), and the pre-purchase check judges it. If two sources contradict each other, it says so.
- **Inspection and history**: "ready / not ready / unknown" for the inspection, per car a history of scans with new and disappeared fault codes, and a printable report for the garage.
- **Scripts**: short rules in Dutch (for example `"als achteruit en snelheid < 15, doe spiegels_omlaag"`, which means: if reverse and speed < 15, do mirrors_down), with a library of ready-made scripts that you add with one click, and sharing scripts via `.script` or `.zip`.
- **What does this car know?** (Discover): AutoCAN recognises your car, tries, read-only, which extra values it really provides (open data from OBDb), and shows them under Live, on your dashboard and in scripts. You can load your own PID list (Torque, Car Scanner) or a car pack.
- **Automatic decoding**: while the monitor runs, AutoCAN works out by itself what is being said on the CAN bus: "this is the speed, this is the engine speed". Whatever it does not know stays unknown. Replaces the old *Learn*.
- **Functions**: per car make, what exists, whether it is on or off, and how to switch it on. Coding only on comfort modules, with a mandatory backup and a check afterwards; if AutoCAN cannot do something yet, it says so and shows what is known, the source and how it can learn it.
- **Agents**: a controlled gateway for external programs (MCP, HTTP). You choose in the app how far they may go. See *Agents*.
- **Garage, maintenance, export**: multiple cars, reminders by mileage or date, export everything as a zip (fault codes, trips as CSV/GPX/KML, recordings, settings), convert log files, Home Assistant/MQTT.
- **Adapter doctor**: tests your adapter step by step, says whether it is a clone and what that means for you.
- **For enthusiasts**: dyno estimate, lap times, own alerts, Mode 06, "can I keep driving?" per fault code.
- **Also in there** (everything tried only on simulated cars, nothing on a real car):
  - *Functions*: 210 recipes for Alfa Romeo, Skoda, BMW, VW Golf 7, Kia, Renault/Dacia, Mercedes, Ford, Toyota and Tesla, each with a source, a reliability rating and a line "how to see whether it is on". For each one the app says whether AutoCAN can do it itself or still has to learn it; what it can write is under *Service functions* and *Coding*, see *Safety*. Braking, ESC, speed limiter, immobiliser, mileage and emissions are deliberately left out. Sources: `docs/research/functions-sources.md`.
  - *Chassis number*: the model (Giulia, Stelvio, Tonale, 4C...) follows from the VIN, only where a source supports it (NHTSA). A model that you choose yourself always takes precedence.
  - *Own values*: response address and start setting per value, importing WiCAN profiles, exporting as Torque CSV or as an AutoCAN file, and taking more than one value from the same response.
  - *Trip and circuit*: the route of a trip or lap session (shape, not a map; colour = speed), and a MoTeC CSV. That file has **not** been tried in MoTeC i2. A lap session keeps its route on your computer; deleting the session also deletes the route.
  - *Live*: each value shows how often it is actually refreshed (measured, not requested).
  - *Adapter doctor*: recognises three kinds of fake plugs and spares genuine ones; the dyno also recognises cars that do not report a 100 % pedal at full throttle.
- **Phone**: with `--lan` you open AutoCAN on your phone over your own Wi-Fi. See *On your phone*.
- **Safe by default**: AutoCAN only reads. Write services and free CAN messages are off until you switch them on yourself. Clearing fault codes always asks for confirmation. See *Safety* for the hard rules.

> **Honest**: this has been tested on simulated cars and simulated connections. None of the features (driving, trips, scripts, decoding, coding, agents) has ever been tried on a real car. Do not rely on them.

## Installing and starting

The short way, for everyone: unpack the folder and double-click. The first time, the start file creates its own environment and installs what is needed (1 to 3 minutes, internet required), and then opens the browser. It tells you in plain language what is wrong if there is no Python, if the Python is too old, or if there is no internet.

| System | Start |
|---|---|
| macOS | Double-click `start.command` (the first time: right-click, *Open*, because it is a downloaded file). |
| Windows | Double-click `start.bat`. |
| Linux / Raspberry Pi | Double-click `start.sh`, or type `./start.sh` in a terminal. |

You need **Python 3.11 or newer**. If you do not have it, the start file tells you where to get it. Everything about problems, installing without internet and the phone is in **[docs/en/START.md](docs/en/START.md)**. To stop: close the window or press **Ctrl+C**; the adapter is then shut down cleanly.

You can also install it yourself, for example to set AutoCAN up as a program in its own environment:

```bash
python -m venv .venv && .venv/bin/pip install ./native .   # ./native = small Rust component, needs Rust (rustup.rs)
.venv/bin/autocan                                      # or: .venv/bin/python -m autocan
```

Options: `--port 8742`, `--host 127.0.0.1`, `--lan` (also reachable on your own network, see below), `--no-browser`, `--debug` (more log detail), `--connect last` (connect by itself to the last adapter), `--opname` (record as long as it is connected). Without a screen, for a cron job or your own script: **[docs/CLI.md](docs/CLI.md)**. Everything you set is stored in `~/.autocan/` (settings, recordings, own DBCs); you can choose a different folder with the environment variable `AUTOCAN_HOME`. You open AutoCAN at `http://127.0.0.1:8742`.

> By default AutoCAN only listens on this computer (127.0.0.1).

### On your phone

Double-click `start-telefoon` (`.command`, `.bat` or `.sh`) instead of `start`, or start with `--lan` (or with a `--host` that is not 127.0.0.1; that always goes behind the same pairing). Open the address that AutoCAN shows on the home screen on your phone, and type the pairing code from the home screen there once. After that your phone gets a cookie and pairing is no longer needed. On a Raspberry Pi without a screen, the code is in the log (the log line uses the Dutch word *koppelcode*, which means pairing code): `sudo journalctl -u autocan | grep koppelcode | tail -1`. On the computer where AutoCAN runs, nothing changes.

- The code works once. Too many wrong attempts and pairing is switched off for a while.
- A device that is not paired sees nothing: no screens, no data, no agent access.
- Only the names and IP addresses of this device are accepted, so a malicious website cannot reach AutoCAN by a detour.
- **Traffic on your Wi-Fi is not encrypted.** Use `--lan` only on a network you trust, never on public Wi-Fi.
- Lost your phone? Stop AutoCAN and delete `lan_devices.json` in `~/.autocan/` (or use `DELETE /api/lan/devices` from the app): then every device has to pair again.

### Raspberry Pi as a fixed unit in the car

```bash
sudo ./deploy/raspberrypi.sh            # installs a service that starts automatically, with --lan
sudo ./deploy/raspberrypi.sh --remove   # removes it again; your data in /var/lib/autocan stays
```

To connect by itself and record: `sudo AUTOCAN_ARGS="--connect last --opname" ./deploy/raspberrypi.sh`. This script has not been tested on a real Pi.

### Container

```bash
docker build -f deploy/Dockerfile -t autocan .
docker run -d --name autocan --network host -v autocan:/data autocan
docker logs autocan 2>&1 | grep koppelcode | tail -1      # the code to pair your phone or computer
```

More, such as a USB adapter, is at the top of [deploy/Dockerfile](deploy/Dockerfile).

## Supported adapters

| Type | Examples | Connection | In AutoCAN |
|---|---|---|---|
| ELM327 and clones | cheap ELM327 v1.5/v2.1, Vgate iCar, Veepeak, Konnwei | USB cable, Bluetooth (classic), Bluetooth LE, Wi-Fi | `ELM327 / STN` |
| STN chips | OBDLink SX/EX/MX+/CX, vLinker FS/MC/BM | USB, Bluetooth, BLE | `ELM327 / STN` (OBDLink MX/EX: also MS-CAN on pins 3/11) |
| GVRET (SavvyCAN protocol) | **own Flipper CAN3 rev6 dongle**, ESP32RET, Macchina M2 | USB serial, Wi-Fi (TCP) | `GVRET` — raw CAN, several buses |
| python-can interfaces | CANable/slcan, candleLight/gs_usb, PCAN, Kvaser, Vector, SocketCAN (Linux), IXXAT… | USB / driver | `python-can` |
| J2534 PassThru (SAE J2534-1, 04.04) | Tactrix OpenPort 2.0, Mongoose, Bosch/Drew/Autel PassThru cables | USB / manufacturer's driver | `J2534 PassThru` — raw CAN 500 kbit/s, 11- and 29-bit |
| DoIP (ISO 13400, diagnostics over Ethernet) | a network cable in the OBD port of a newer car, or an adapter that makes one | network | `DoIP (network cable)`: reading modules only, no live CAN traffic |
| Recording | a trip recorded earlier | file | `Play recording` |

**J2534 PassThru.** AutoCAN looks for installed J2534 devices by itself: on Windows in the registry (`PassThruSupport.04.04`, including the 32-bit branch), on Linux and macOS in `~/.passthru/*.json` and `/usr/share/passthru/*.json` (with `name`, `vendor` and `library`). The driver must have the same bit width as Python (64-bit Python does not load a 32-bit DLL). AutoCAN only loads a loose driver file that is not installed if you explicitly confirm it. J2534 has no silent mode: AutoCAN sends nothing while the bus is in listen mode, but the device does acknowledge frames on the bus.
**Not tested with real J2534 hardware**, only with a simulated driver. DoIP neither, only with a small server on the same computer.

On the **Connect** screen, AutoCAN searches by itself for USB ports, Bluetooth devices and CAN interfaces. Choose *Detect automatically* if you do not know what kind of adapter you have: AutoCAN tries ELM327 first and then GVRET. Connection lost (cable, Bluetooth)? AutoCAN reconnects by itself (after 1, 2, 4, 8 and then every 15 s) and resumes the live values and the monitor.

**Difference between ELM327 and raw CAN adapters.** An ELM327 is made for OBD requests. It can also listen in, but then it pauses briefly at every request and loses frames in heavy traffic. It cannot send free CAN messages. A GVRET or python-can adapter sees every frame, can handle several buses at once, and is the better choice for the CAN monitor and recordings.

### macOS and Bluetooth LE

macOS asks for permission for Bluetooth the first time. Allow it for the app in which AutoCAN runs (Terminal, iTerm or the app that opens `start.command`): *System Settings → Privacy & Security → Bluetooth*. Without that permission, AutoCAN finds no BLE adapters. macOS shows BLE devices with a UUID instead of a MAC address; that is normal. Classic Bluetooth adapters (SPP) you pair first in the Bluetooth settings; after that they appear as port `/dev/cu.…`.

### Linux / Raspberry Pi

USB adapters appear as `/dev/ttyUSB0` or `/dev/ttyACM0`. Add yourself to the group `dialout` (`sudo usermod -aG dialout $USER`, then log in again). Switch SocketCAN interfaces (`can0`) on first with `sudo ip link set can0 up type can bitrate 500000`.

## Safety

Learned actions are only sent on a slow comfort bus (known speed up to 125 kbit/s). Engine, brakes and steering are on the fast buses. None of this has been tested on a real car yet.

- **Read-only by default.** Only read services are sent to the car: OBD modes 01/02/03/05/06/07/09/0A and UDS 0x19, 0x22, 0x23, 0x3E and session 10 01/10 03.
- **Everything else is a write service** (UDS 0x2E, 0x2F, 0x31, 0x14, 0x27, 0x11, 0x28, 0x85, 0x3D, 0x34–0x38, programming session, unknown and make-specific services) and is refused until you switch on *Allow write services* in Settings. Only OBD modes go to the broadcast address (7DF).
- **Sending free CAN messages** is refused until you switch on *Send CAN messages*. Never while driving. While that setting is off, the UDS console also only sends to standard diagnostic addresses (7xx, 18DA/18DB).
- **Clearing fault codes** (OBD mode 04) always asks for confirmation. After clearing, the self-tests must run again (needed for the inspection).
- Listen-only buses stay listen-only. GVRET and python-can first connect in listen-only mode (nothing is acknowledged or sent) and only become active when you start a scan, a request or a message.
- The web interface refuses requests from other websites (Host/Origin check), so a web page in your browser cannot control the car.

**Hard rules, cannot be configured and cannot be bypassed via scripts or agents** (all in one place: `session/guard.py`):

1. Messages to safety-critical systems (engine, brakes, steering, airbag, radar, camera) or to diagnostic addresses are never sent as an action.
2. Coding is possible on body and comfort modules. **Since v7 ([docs/en/V7.md](docs/en/V7.md))**, **you yourself**, in the app, can also code the engine, automatic gearbox, ABS/ESC, EPB, power steering, airbag, radar and camera, at your own risk: with a second confirmation that names the module as *safety-critical*, a backup first, reading back after writing, a way back, at standstill (speed known and 0), engine off, adapter with cable, battery at least 12.2 V or a charger, emergency stop off, and a journal. An **own recipe** may also send 0x2E and 0x27 to those modules, with the same second confirmation and (for 0x27) your own, pinned key file. An agent, script or MCP can **never** do this: it only makes a proposal. Free messages and free UDS write requests to safety-critical modules remain refused (UDS console, scripts, agents). AutoCAN never codes the immobiliser, keys (RF hub, keyless) or the gateway; the instrument panel gets no write step from an own recipe (that is where the mileage is stored).
3. Scripts and agents can only send actions that you taught yourself and tested once yourself with confirmation. Free messages from a script or agent do not exist.
4. A learned message with a running counter or checksum is refused: replaying it would be wrong or unsafe.
5. Speed limit: an action requires a fresh, known speed under its limit (never above 30 km/h). Unknown speed means refusal. Coding is only possible at standstill (speed 0 and known).
6. At most 2 times per second per action, and at most 20 messages per time.
7. Without *Send CAN messages*, no actions; without *Allow write services*, no coding. The **emergency stop** (visible as soon as something can run: a script is on, or *Send CAN messages* is on) immediately switches off all scripts and actions, is kept after a restart, and is only lifted when you release it.
8. An agent may only do what you have allowed in the app: level 0 off, 1 read (default), 2 also save scans, recordings and scripts, 3 also switch scripts on and send learned actions, 4 also coding (body and comfort only, never safety-critical). Only the human can set the level, in the app, never an agent, MCP or script. Every call goes through the same safety check as the buttons in the app, and is logged. For anything above the level, an agent makes a **proposal** that you approve. Safety-related settings (seat-belt alarm, driver assistance systems, ESC, legally required lighting, video while driving) are never for agents.
9. Coding: first an automatic backup, battery at least 12.2 V (or a charger confirmed), reading back after writing for checking, and always a way back. A recipe that writes (0x2E) also makes a backup first and then reads back. AutoCAN does not have SecurityAccess algorithms: a recipe that asks for access (0x27) only works with your own approved key file (sha256 pinned); otherwise it says that you need your key file. Seed and key never end up in a log or file. Since v7, flashing is also possible with **your own method plug-in** for a real engine computer (only you, pinned); AutoCAN supplies none itself and does not bypass signatures. **Still forbidden, for legal reasons:** changing the mileage, switching off emissions (EGR, DPF, cat, emission tables), writing the VIN, programming keys, the immobiliser, reading the PIN, RF hub/keyless, leaked seed-key algorithms, bypassing the gateway in software (AutoAuth), decrypting tool files, bypassing signatures and factory flash files ([docs/en/V7.md](docs/en/V7.md) §5).
10. Detecting the Security Gateway is done only by listening in. Nothing that could change anything is ever sent for it.

## Example: Alfa Romeo / FCA (Stellantis)

This is what make-specific knowledge looks like in AutoCAN. For other makes the same principle applies, with different data (see *Which cars?* at the top).

- Cars from FCA from about **model year 2018** (Alfa Romeo Giulia and Stelvio, Jeep, Fiat, Dodge, RAM) have a **Security Gateway (SGW)** behind the OBD port. It lets **reading** through: OBD values, fault codes from all modules and most UDS read requests work. **Clearing fault codes, actuator tests, resets and anything that writes** are blocked without authorised access or an SGW bypass (12+8 cable behind the dashboard). AutoCAN does not do a bypass; a refusal shows as a clear message (NRC 0x33). AutoCAN itself estimates whether there is a gateway (from the VIN/model year, module names, what can be seen on the OBD port and how modules respond; that is only listening in, see rule 10) and shows that estimate with the evidence on *Connect* and *Settings*. You can also set it yourself: automatic, present, not present or bypass cable. With a gateway, reading works normally; coding and actions will mostly be refused, and you will see that with an explanation.
  Sources: [klavkarr — Security Gateway at Alfa Romeo](https://www.klavkarr.com/blog/security-gateway-alfa-romeo),
  [YOUCANIC — FCA Secure Gateway explained](https://www.youcanic.com/fca-security-gateway/).
- The **Giorgio platform** (Giulia/Stelvio) uses **29-bit CAN addresses** for diagnostics (for example `18DA10F1` → engine). AutoCAN recognises 11- and 29-bit automatically.
- The bundled DBC `fca_giorgio` (from opendbc, MIT) decodes engine speed, speed, steering angle, brakes… on the powertrain CAN.

## Scripts

Scripts are small rules in their own closed language (not Python). They are off until you switch them on yourself. The keywords (`script`, `als`, `anders`, `doe`, `melding`, and so on) and the action names are Dutch and are part of the language, so they stay as they are:

```
script "Spiegels omlaag bij achteruit"
als achteruit en snelheid < 15
  doe spiegels_omlaag
  melding "Spiegels omlaag"
anders
  doe spiegels_terug
```

Triggers: `als` (when something changes), `zolang ... elke 2s` (while ... every 2s), `elke 5m` (every 5m), `bij foutcode P0420` (on fault code P0420) or `nieuw` (new), `bij start rit` (on trip start), `bij einde rit` (on trip end). Commands: `doe` (do), `melding` (message), `log`, `markeer` (mark), `lees` (read), `start opname` (start recording), `wacht` (wait), `zet` (set). A signal that is unknown or old makes the condition unknown: nothing is guessed, and the script says so. With *Dry run* you see what a script would do on a trip or recording, without sending anything.

## Automatic decoding

Switch on the monitor and AutoCAN starts looking by itself for what the messages on the CAN bus mean. On the *Discover* screen you see "X of Y messages recognised; we could already read these: speed, engine speed…". Known messages come from a data file (DBC); for the rest, AutoCAN compares them with what the car reports via OBD. What is not certain is shown as uncertain or unknown. This search works by listening in; for it, AutoCAN only sends ordinary OBD read requests.

Learning a button works like this: press the button, look at *what just changed?*, and save that change as an action. Then you test the action once yourself (only then is it really sent). Only after that can a script or agent use it. Messages with a counter or checksum are refused. If this does not work on your car, the Security Gateway probably lets nothing through on the OBD port.

## Agents

AutoCAN has no built-in chat, but it does have a door for external programs. On the *Agents* screen you create a key (you see it only once), choose the level, and see everything an agent did. The default level is 1: read.

```bash
AUTOCAN_AGENT_TOKEN=<key> .venv/bin/python -m autocan mcp --port 8742     # for an MCP client
curl -H 'Authorization: Bearer <key>' http://127.0.0.1:8742/api/agent/guide    # guide for an agent
```

What an agent can never do: change the level, manage keys, approve proposals, release the emergency stop, change settings or adapters, send free CAN messages, or do safety coding. Details are in the app and in `docs/API.md`.

**Honest limit.** The key of the app page (the "UI token") keeps websites, MCP and agents out when they behave properly: a call with an agent key never gets that token. A malicious program that already runs on this computer (with a shell) can fetch the page itself and then pose as you. No token can rule that out. So only give an agent a key if you trust the program, and keep the level as low as you can. The emergency stop and the safety check (speed, comfort bus, backup for writing) apply even then.

## Tuning

The *Tuning* screen shows the maps (tables) of your engine computer, explains what they do, checks changes and analyses data logs. Honest up front:

- **None of this has been tested on a real car or a real engine computer.** Only with the built-in simulator.
- The Alfa Romeo Giulia/Stelvio 2.0 has a Magneti Marelli MM10JA. There is no public, open way to read or write it through the OBD port. So you read the image with a tool (for example Autotuner or KESS3), **import** it into AutoCAN, adjust it, and **export** the adjusted image (with a manifest) to write it back with that tool.
- AutoCAN itself only writes a computer for which a method plug-in exists. One is included: the simulator's. Security keys and signatures of real engine computers are not in AutoCAN. Checksums are, but only for families with an open source and a free licence (VW_Flash, motronic-checksum, medc17-checksum-tool; see `docs/V5.md`); not for the MM10JA.
- Forbidden and always refused: emissions (EGR, particulate filter, catalytic converter, lambda sensors...), mileage, start blocking and VIN. Changes are limited relative to your own stock image; raising torque or boost is only possible once you type in the torque limit of your gearbox. Agents can read, log and make a proposal, but never apply, export or write.
- More power: report it to your insurer. A modified car can fail the inspection.

New in v8 (`docs/V8.md`): a hex view with graph, making your own map definition, taking over tables from a comparable file, shared JSON map lists, VBF and ODX/PDX containers, a backup button that reads the whole computer, choosing which part to write, and recovery after an interrupted write. Writing still only works on the simulated computer until a method for a real one exists.

For pros (v5, `docs/V5.md`): a *first test on your car* (read only), a *map finder* for images without a definition, a *pro editor* (selections, interpolating, smoothing, 3D, comparing), *checksums* from open sources, Intel HEX and S-record, wideband lambda/EGT sensors, a *dyno* estimate with measurement sheets, *Signals* (decoding unknown values) and a *Workshop* with customers and vehicles. Each tab honestly says what it cannot do; the table is in `docs/V5.md`.

Details: `docs/V4.md` (rules T1-T8), `docs/V5.md` (pro) and `docs/API.md` (Tuning).

## Your own files

What people bring themselves is not in this repository: read-outs of engine computers, map files, recordings, keys. You open those in the program and they
stay in your data folder (`~/.autocan`).

Facts about your own car can be kept apart as well. Put them in `~/.autocan/eigen`, in the same place as inside the `autocan` folder, for example
`eigen/kb/data/model_giorgio.json`, `eigen/vehicles/data/packs/ingebouwd/mine.json` or `eigen/dbc/fca_giorgio.dbc`. A file there wins from the bundled one with the
same name. Only data is read (`.json`, `.dbc`, also packed as `.gz`), never code, and recipes that change something in a car are not read from it: those go
through the import, with its checks. `AUTOCAN_EIGEN=0` leaves the folder out.

## Data and licences

AutoCAN bundles open data in `autocan/vehicles/data/` (see `SOURCES.md` there and `GET /api/attribution`):

| What | Source | Licence |
|---|---|---|
| OBDb signals per make and model | [OBDb](https://github.com/OBDb) | CC-BY-SA-4.0 (data bundled separately, attribution required) |
| DBC files | [opendbc](https://github.com/commaai/opendbc) | MIT |
| General fault codes | [OBDex](https://github.com/foerbsnavi/OBDex) | CC0-1.0 |
| Chrysler/Dodge/Jeep fault codes | [Wal33D dtc-database](https://github.com/Wal33D/dtc-database) | MIT |
| 3D car (software, in `autocan/web/vendor/three/`) | [three.js](https://threejs.org) 0.160.0 | MIT (`vendor/three/LICENSE`) |
| Checksums Simos/DSG/Haldex (ported, `autocan/tune/pro/checksum_vwflash*.py`) | [VW_Flash](https://github.com/bri3d/VW_Flash) | BSD-2-Clause |
| Checksums Bosch Motronic BMW DME (`checksum_motronic.py`) | [motronic-checksum](https://github.com/matiss/motronic-checksum) | MIT |
| Checksum verification MED17/EDC17, verification only (`checksum_medc17.py`) | [medc17-checksum-tool](https://github.com/ConnorHowell/medc17-checksum-tool) | MIT |

Not included: danardi78 PIDs, forum lists, BACCAble, WiCAN profiles and the contents of Multiecuscan/AlfaOBD. Importing your own files is possible. Much of this data was collected by other people on their cars and has not been checked on yours: AutoCAN therefore shows a confidence level everywhere, and a value can be wrong if it comes from the set of a different engine type.

## Troubleshooting

| Message / problem | What to do |
|---|---|
| *No response from the car (NO DATA)* / *UNABLE TO CONNECT* | Switch the ignition on (the engine may stay off). Is the plug in properly? Some cars only answer after 5–10 s. |
| *CAN error* / *BUS ERROR* | Wrong bitrate or poor contact. Try *Automatic*; for GVRET/python-can, check the bitrate (usually 500 kbit/s). |
| Port busy / no access | Close other OBD programs. Linux: group `dialout`. Windows: the right COM port, and the driver (CH340/FTDI). |
| BLE adapter not found | Bluetooth on, permission given (macOS), adapter not already paired with a phone app. |
| Clone ELM327 behaves oddly | Cheap clones (v1.5, "v2.1") lack commands. AutoCAN recognises that and adapts; for the CAN monitor, a GVRET or python-can adapter is better. |
| Clearing or writing is refused (NRC 0x33) | Security Gateway or secured access: see *Example: Alfa Romeo / FCA*. |
| Connection keeps dropping | Weak Bluetooth or USB hub. Use a shorter cable; AutoCAN reconnects by itself. |
| Browser shows nothing | Is AutoCAN still running? Open `http://127.0.0.1:8742`. Port busy: start with `--port 8743`. |

The **log** (Settings → Log, and the terminal window) shows exactly what is happening; start with `--debug` for more detail.

## For developers

Building on top of AutoCAN: [every address](docs/API-ROUTES.md) (also as OpenAPI), [an example client](docs/examples/README.md) and [plug-ins](docs/PLUGINS.md). What is wanted: [ROADMAP.md](ROADMAP.md). What changed: [CHANGELOG.md](CHANGELOG.md).

Architecture, contracts, the simulated cars we use for testing, testing the start files and checking the package are in **[docs/DEVELOPERS.md](docs/DEVELOPERS.md)**. The simulated cars are a test tool and are not offered to ordinary users.
