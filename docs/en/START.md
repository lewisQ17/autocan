# Starting AutoCAN, no prior knowledge needed

AutoCAN reads what your car reports itself (fault codes, battery voltage, live values) and explains it in plain language. It works for any car with an OBD port, of any make. Everything stays on your own computer.

> **Honest up front.** AutoCAN has never been tried on a real car. It only reads and by default changes nothing in your car.
> The start files for Mac have really been tried out (installing, starting, error messages). Those for Windows and Linux have been written
> but not yet run on those systems. If something goes wrong there, please report it.

## What do you need?

| What | Why |
|---|---|
| A computer (Mac, Windows or Linux, also a Raspberry Pi) | AutoCAN runs on it; you operate it in your browser |
| An OBD plug | The small plug that fits the port in your car. Which one suits you best is shown in AutoCAN on the card *Which plug suits me?* (screen *Test adapter*) |
| Internet, **only the first time** | To download some parts (about 10 to 20 megabytes). Not needed afterwards, also not in the car |
| Python 3.11 or newer | The software AutoCAN runs on. If you do not have it yet, the start file tells you exactly what to do |

## Starting in three steps

1. **Unpack the folder.** You got AutoCAN as a zip file. Double-click it and drag the folder to your Desktop or Documents. Do not start the program from inside the zip file itself.
2. **Double-click the start file for your computer:**

   | Computer | File |
   |---|---|
   | Mac | `start.command` |
   | Windows | `start.bat` |
   | Linux, Raspberry Pi | `start.sh` (in the file manager: double-click, or in a terminal `./start.sh`) |

3. **Wait a moment.** The first time, AutoCAN creates its own space and downloads the parts (1 to 3 minutes). You can see what is happening in the black window. Then your browser opens with AutoCAN automatically. The next time it starts in a few seconds.

Keep the black window open as long as you use AutoCAN. Close the window to stop. If you double-click the start file again while AutoCAN is already running, it simply opens the browser.

Starting from source builds one small part on your own computer. That needs build tools: on Windows *Visual Studio Build Tools* (workload "Desktop development with C++") and [Rust](https://rustup.rs), on a Mac `xcode-select --install` and Rust. If you would rather not, use the ready-made program below.

## Connecting your car

On the first screen (*Home*) there is a card **New here? This is how you start** with drawings. In short:

1. Find the OBD port: a slot with 16 holes, usually under the dashboard on the driver's side.
2. Plug the plug in. Switch the ignition on (the engine may stay off).
3. Connect the plug to your computer, in one of three ways:
   - **Cable**: cable into the computer.
   - **Bluetooth**: pair the plug in your computer's Bluetooth settings (if it asks for a code: 1234 or 0000). A plug labelled "Bluetooth LE" or "BLE" does not need pairing.
   - **Wi-Fi**: connect your computer to the Wi-Fi network of the plug (the name is on the plug). Your computer then has no internet for a while.
4. Go to **Connect**, press *Search again* and then *Connect* next to your plug.
5. Go to *Home* and press *Start scan*. After 10 to 30 seconds you see whether your car has fault codes, what they mean and whether you can drive.

## As a program in its own window (without a browser)

Besides the start files, you can also get AutoCAN as an ordinary program: its own window, no browser needed. It is the same AutoCAN, with the same safety rules.

1. **Download.** Pick your file on **[GitHub Releases](https://github.com/lewisQ17/autocan/releases/latest)**: the `.dmg` for your Mac (Apple Silicon or Intel), or the zip or installer for Windows. The build tests itself (the program starts and stops again), but nobody has used it with a real car yet. Please report it if something goes wrong.
2. **Mac.** Open `AutoCAN.dmg` and drag AutoCAN to Applications. The first time: right-click AutoCAN, choose *Open* and then *Open* again (the program is not signed). If your Mac does not offer that: *System Settings > Privacy & Security > Open Anyway*.
3. **Windows.** Unzip the zip file and double-click `AutoCAN.exe` (or run `AutoCAN-Setup.exe`). If Windows shows *Windows protected your PC*, click *More info* and then *Run anyway*.
4. **Using it.** The window opens by itself. If you close the window, AutoCAN stops and your OBD plug is released properly. If you start AutoCAN a second time while it is already running, it says that it is already running (only one AutoCAN at a time can use the plug).

If you have Python, you can also start the window without building: `pip install -e '.[desktop]'` and then `autocan-desktop`. Like the start files, your data is kept in `.autocan` in your personal folder.

## Watching on your phone

Double-click **`start-telefoon`** (`.command`, `.bat` or `.sh`) instead of `start`. The home screen then shows an address and a pairing code. Open that address on your phone (it must be on the same Wi-Fi as your computer) and type the code once. Use this only on a Wi-Fi network you trust, never on a public network. If your computer is connected to the Wi-Fi of a Wi-Fi plug, your phone usually cannot reach it.

## When something goes wrong

The start file tells you in plain language what is wrong. The most common messages:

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

AutoCAN runs but does something odd? *Settings > Log > Save the log* gives a file without chassis numbers that you can add to a report.

Still not working? The message contains the log (`install.log` in the `.autocan` folder in your personal folder). Open an issue on GitHub and add it; take out anything personal first.

## Installing without internet

On a computer **with** internet, with the same operating system and the same Python version as the computer without internet:

```
python scripts/download-onderdelen.py
```

Then copy the whole AutoCAN folder (with `install/wheels` in it) to the other computer and double-click the start file there. It uses that folder and needs no internet. (A computer with a different Python or a different system needs different parts.)

## Keeping your data or taking it along

At the bottom of *Export*: **Make a backup**. Everything you made in AutoCAN is then in one file. Save it on another disk and write down the restore code if there is one. On another computer choose *Restore from a backup* there, close AutoCAN and start it again. Passwords and permissions are not in it.

## Updating and removing

- **Updating**: unpack the new version in a new folder and double-click the start file there. Your data (settings, recordings, scans) is not in the program folder but in `.autocan` in your personal folder, so it stays.
- **Removing**: throw away the AutoCAN folder. If you also want to get rid of your data, delete the `.autocan` folder in your personal folder. Nothing else is installed on your computer.

## For those who want to do it in a terminal

```
python3 install/bootstrap.py            # same as double-clicking
python3 install/bootstrap.py --check    # set everything up but do not start
```

Other options (`--port`, `--lan`, `--no-browser`) are described in the chapter *Installing and starting* of the README. How the start files work and how to test them is in `docs/DEVELOPERS.md`.
