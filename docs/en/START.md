# Starting AutoCAN, no prior knowledge needed

AutoCAN reads what your car reports itself (fault codes, battery voltage, live values) and explains it in plain language. It works for any car with an OBD port, of any make. Everything stays on your own computer.

> **Honest up front.** AutoCAN has never been tried on a real car. It only reads and by default changes nothing in your car.
> Start with reading, and [tell what did and did not work](https://github.com/lewisQ17/autocan/issues).

## What do you need?

| What | Why |
|---|---|
| A computer (Mac, Windows or Linux, also a Raspberry Pi) | AutoCAN runs on it |
| An OBD adapter | The small plug that fits the port of your car. Which one suits you best is shown in AutoCAN at *Test adapter* |
| Internet, **only for the download** | Not needed afterwards, also not in the car |

## Installing

Pick your file on **[GitHub Releases](https://github.com/lewisQ17/autocan/releases/latest)**. The program is not signed (that costs money every year), so your computer warns you the first time.

| Computer | File | How to open it |
|---|---|---|
| **Mac** with an Apple chip | `AutoCAN-macOS-arm64.dmg` | Drag AutoCAN to Applications and open it. If your Mac refuses, go to *System Settings > Privacy & Security* and choose *Open Anyway* |
| **Mac** with Intel | `AutoCAN-macOS-intel.dmg` | As above. The Apple menu, *About This Mac*, tells which chip you have |
| **Windows** | `AutoCAN-Windows-Setup.exe` | Double-click. At *Windows protected your PC*: *More info*, then *Run anyway*. Rather not install anything: unzip `AutoCAN-Windows.zip` and open `AutoCAN.exe` |
| **Linux**: Ubuntu 22.04, Debian 12 or newer | `AutoCAN-Linux-x64.deb` | `sudo apt install ./AutoCAN-Linux-x64.deb`, then AutoCAN is in your menu |
| **Linux**: others | `AutoCAN-Linux-x64.AppImage` | Right-click, *Properties*, *Allow executing*, and open it |
| **Raspberry Pi** (64-bit) | `AutoCAN-Linux-arm64.deb` | As for Ubuntu |

Want to be sure the file arrived intact? Every release has a `SHA256SUMS.txt`. Type `shasum -a 256 <file>` (Mac, Linux) or `certutil -hashfile <file> SHA256` (Windows) and compare.

On Mac and Windows you get a window of its own. When you close it, AutoCAN stops and lets go of your adapter. On Linux your browser opens; there AutoCAN stops when you close the terminal window or type *Ctrl+C* in it.

![The first screen](../screenshots/home.png)

## Connecting your car

On the first screen (*Home*) there is a card **New here? This is how you start** with drawings. In short:

1. Find the OBD port: a slot with 16 holes, usually under the dashboard on the driver's side.
2. Push the adapter in. Switch the ignition on (the engine may stay off).
3. Connect the adapter to your computer, in one of three ways:
   - **Cable**: cable into the computer.
   - **Bluetooth**: pair the adapter in your computer's Bluetooth settings (if it asks for a code: 1234 or 0000). An adapter labelled "Bluetooth LE" or "BLE" does not need pairing.
   - **Wi-Fi**: connect your computer to the Wi-Fi network of the adapter (the name is on the adapter). Your computer then has no internet for a while.
4. Go to **Connect**, press *Search again* and then *Connect* next to your adapter.
5. Go to *Home* and press *Start scan*. After 10 to 30 seconds you see whether your car has fault codes, what they mean and whether you can drive.

![Connect](../screenshots/connect.png)

## When the adapter or the car does not cooperate

| What you see | What to do |
|---|---|
| Your adapter is not in the list | **Cable**: another USB port, no hub. **Bluetooth**: pair it first in the settings of your computer. **Wi-Fi**: your computer has to be on the Wi-Fi network of the adapter. Then press *Search again* |
| *No adapter answers* | See whether a light is on. Pull it out for ten seconds and try again. Close other apps that use it, also on your phone |
| *Your car does not answer* | Switch the ignition on, or start the engine. An electric car: put it in *Ready* |
| Connecting works, but little comes in | Cheap adapters can do less. *Test adapter* says in plain words what yours can and cannot do |
| Some modules say nothing | They may sit on other pins of the port, or behind the security gateway of the car. That is not your mistake |
| *A file with your data was damaged* | Put your latest backup back (see below). The old file is still there, with `.corrupt` after its name |

Does AutoCAN do something odd? *Help > Report a problem* makes a message that you read and post yourself. *Settings > Log > Save the log* gives a file without chassis numbers that you can add.

## Learning, changing and sharing

AutoCAN does not know everything about every car. What you find out, you can add yourself:

- **Learn a setting** (*Functions*, at the bottom). Choose a computer of your car and have it read. Then change one thing in the car, for example in the menu, and
  have it read again. AutoCAN shows what became different. You name it, and after that you can apply it or put it back. That only works standing still, with a
  cable, and after a backup. AutoCAN never writes like this to the dashboard, the keys or the gateway.
- **Tell what you know** (*Garage*, at your car, *What you and other owners know*): the amount of oil, a known problem, a job without tools.
- **Scripts, car packs and signal files** you make or load at *Scripts* and *Discover*.
- **Share** (*Share what works*): AutoCAN makes the text, you read it and post it on GitHub yourself. After approval everybody can add it.

## Watching on your phone

Double-click **`start-telefoon`** (`.command`, `.bat` or `.sh`) instead of `start`. The home screen then shows an address and a pairing code. Open that address on your phone (it must be on the same Wi-Fi as your computer) and type the code once. Use this only on a Wi-Fi network you trust, never on a public network. If your computer is connected to the Wi-Fi of a Wi-Fi adapter, your phone usually cannot reach it.

With the `.deb` program from *Installing* this also works on Linux: start `autocan --lan` in a terminal. On Mac and Windows you need the start files for it.

## Keeping your data or taking it along

At the bottom of *Export*: **Make a backup**. Everything you made in AutoCAN is then in one file. Save it on another disk and write down the restore code if there is one. On another computer choose *Restore from a backup* there, close AutoCAN and start it again. Passwords and permissions are not in it.

## Updating and removing

- **Updating**: install the new version over the old one. *Settings* tells you whether there is a new one. Your data is kept apart, in `.autocan` in your personal folder, so it stays. What stays the same in versions 1.x is in [STABILITY.md](../STABILITY.md).
- **Removing**: throw AutoCAN away (Mac), or remove it like any other program (Windows, Linux). If you also want to get rid of your data, delete the `.autocan` folder in your personal folder.

## Starting from the source code

For those who want to help build, or would rather not use a ready-made program. The start files do all the work, but you need:

- **Python 3.11 or newer**. If you do not have it yet, the start file tells you exactly what to do.
- **[Rust](https://rustup.rs)**, because one small part is built on your own computer. On a Mac also `xcode-select --install`, on Windows also *Visual Studio Build Tools* (workload "Desktop development with C++").

1. **Unpack the folder.** You got AutoCAN as a zip file. Double-click it and drag the folder to your Desktop or Documents. Do not start the program from inside the zip file itself.
2. **Double-click the start file for your computer:**

   | Computer | File |
   |---|---|
   | Mac | `start.command` |
   | Windows | `start.bat` |
   | Linux, Raspberry Pi | `start.sh` (in the file manager: double-click, or in a terminal `./start.sh`) |

3. **Wait a moment.** The first time, AutoCAN creates its own space and downloads the parts (1 to 3 minutes). You can see what is happening in the black window. Then your browser opens with AutoCAN automatically. The next time it starts in a few seconds.

Keep the black window open as long as you use AutoCAN. Close the window to stop. If you double-click the start file again while AutoCAN is already running, it simply opens the browser.

A window of its own is possible too: `pip install -e '.[desktop]'` and then `autocan-desktop`.

The start file tells you in plain language what is wrong:

| Message or problem | What to do |
|---|---|
| *Er is geen geschikte Python* (no suitable Python found) or *Je Python is te oud* (your Python is too old) | Go to <https://www.python.org/downloads/>, download the latest Python and install it. **Windows**: tick *Add python.exe to PATH* at the bottom. Then double-click again. |
| *Geen internet* (no internet) | Connect to the internet (home Wi-Fi is fine) and double-click again. It continues where it stopped. No internet available? See *Installing without internet* below. |
| *Python mist een onderdeel* (Python is missing a part) (Linux) | Type `sudo apt install python3-venv` in a terminal and double-click again. |
| *Beveiligde verbinding geweigerd* (secure connection refused) | A work or school network does not let the download through. Try the hotspot of your phone. |
| *Een onderdeel past niet bij deze Python* (a part does not fit this Python) | Install Python 3.12 (python.org, *Looking for a specific release*) and double-click again. |
| **Mac**: *cannot be opened because it is not from an identified developer* | Right-click `start.command`, choose *Open* and then *Open* again. You only need to do this once. |
| **Mac**: *you do not have permission to open this file* | The zip program did not carry over the execute permission. Type `chmod +x ` in Terminal (with a space after it), drag `start.command` into the window and press Enter. |
| **Windows**: *Windows protected your PC* | Click *More info* and then *Run anyway*. |
| **Windows**: a window about the firewall | Choose *Allow* for private networks. This is only needed for the phone. |
| *Poort is niet beschikbaar* (port is not available) | Is AutoCAN already running somewhere? Close the other window, or start with `start.sh --port 8743` (or the same addition in `start.bat`). |
| The window closes immediately | Start the file from a terminal, then the message stays visible. |

Still not working? Add `install.log` to your report, from the `.autocan` folder in your personal folder.

### Installing without internet

On a computer **with** internet, with the same operating system and the same Python version as the computer without internet:

```
python scripts/download-onderdelen.py
```

Then copy the whole AutoCAN folder (with `install/wheels` in it) to the other computer and double-click the start file there. It uses that folder and needs no internet. (A computer with a different Python or a different system needs different parts.)

### For those who want to do it in a terminal

```
python3 install/bootstrap.py            # same as double-clicking
python3 install/bootstrap.py --check    # set everything up but do not start
```

Other options (`--port`, `--lan`, `--no-browser`) are described in the chapter *Installing and starting* of the README. How the start files work and how to test them is in `docs/DEVELOPERS.md`.
