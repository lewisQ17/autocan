# Changelog

What changed for somebody who uses AutoCAN. The form follows [Keep a Changelog](https://keepachangelog.com). What you can count on in
1.x is in [docs/STABILITY.md](docs/STABILITY.md). Every release with its files: [GitHub Releases](https://github.com/lewisQ17/autocan/releases). Nothing in any version was tried on a real car.

## [Unreleased]

## [1.1.0] - 2027-01-02

What AutoCAN does not know about your car, you can now find out, use and share yourself. And a full scan finds all computers of more makes.

### Added
- Learn a setting on **any make**: AutoCAN reads a computer, you change one thing in the car, AutoCAN shows what became different. It remembers in which
  computer it is, can apply it and put it back (a person, standing still, a cable, a backup first, read back after), and you can share it.
- Type what you know about your car in the garage (sizes, known problems, jobs, maintenance) and share it in the same way.

### Changed
- On other makes than Alfa Romeo you can now change a value in a comfort computer yourself, with the same strict confirmation as for the other computers.
- A list of shared things with a kind this version does not know is read anyway, without that kind.

### Fixed
- A full scan of a Volkswagen, Audi, Skoda, Seat or Cupra only found the engine and the gearbox; of a Renault, Dacia, Nissan, Peugeot or Citroën many
  computers stayed unseen. They answer at addresses of their own, and those are asked now.
- The first questions of a scan could run out when the program had only just started; they are asked again then.
- Leaving a page with the 3D car very quickly could give an error on a slow computer.
- The make of an Opel was shown as "VauxhallOpel".

## [1.0.0] - 2027-01-02

The first version that is meant to be complete: every screen does what it says, and what it cannot do it says too.

### Added
- Backup of everything you made in one file, and back, also on another computer. Passwords and permissions stay out of it, and it says so.
- A log on disk that can be saved for a report (chassis numbers removed), and a message after an unexpected stop.
- Connecting by itself at start, and recording without a screen: `--connect`, `--opname`.
- Command line: `status`, `scan`, `codes`, `opnemen`, `rapport`, `export`, `backup`, `herstel`, `talen`, with `--json`.
- Plug-ins made by others: decoders that run only after you approved exactly that file.
- Scripts: use functions of another script, send a message to a receiver you set up, react to a signal from outside (never towards the car).
- Help on every screen, without internet, and a reference with examples next to the script editor.
- A promise of what stays the same in 1.x for your data, scripts, plug-ins and the web addresses.
- The home screen and the status bar say so when the car stops answering, or when a damaged file was set aside.
- *Help* has the guide and *Report a problem*.
- Checksums with every release, and a list with the licences of everything inside the packages, with their texts.
- Older and newer networks: modules over DoIP, older Volkswagen and General Motors cars, K-line cables, trucks, CANopen and boats.
- A workshop book: customers, work orders, estimates, invoices, tyres and costs.
- Searching by symptom, recalls and service facts for more makes.
- Checks of the cylinders, the particulate filter and the battery of electric and hybrid cars.
- A folder of your own (`eigen`) for facts about your car, that win over the supplied ones.
- Other languages: a folder is enough, what is missing shows in English.
- Linux: a `.deb`, an AppImage (also 64-bit ARM) and a container.
- A button that looks for a newer version. By itself only after you switch that on.
- Every address of the program documented, also as OpenAPI, and an example client.
- Alfa Romeo Giulia and Stelvio: petrol and diesel values, problems, recalls, fluids and sizes, own fault codes, which computers the car has, the list of
  messages from the manufacturer to its workshops, bytes of the settings explained. Checked again against handbooks and registers on 2027-01-02: 37 facts
  corrected, among them a recall for the headlights that does not apply to the 2.0.
- Map packs (.kp) and tuning projects (.ols) can be opened.

### Changed
- The guide starts with the ready-made program; building from source comes last.
- Two programs on one data folder is refused: the second one shows the address of the first.

### Fixed
- Speed above 128 km/h, wheel speeds and acceleration in the signal file of the Giulia.
- A program without package data showed version 0.1.0.
- A damaged file in the data folder could keep AutoCAN from starting. It is set aside, and the program says so.
- The Mac and Windows program said nothing when it could not start.
- A setting or an item that could not be saved (full disk) looked saved until the next start.
- Plug-ins and own calculations in Python were always refused on Windows.
- On Linux the ports of the mainboard were listed as unknown adapters.
- A computer that answers on two addresses was listed twice.

### Security
- The address of an adapter could make the program open, and empty, any file of the user. Only real ports are accepted now. Also in 0.8.0: please update.

## [0.8.0] - 2026-12-31

### Added
- CAN workbench: filters, conversations between modules, search for unknown signals, own signal files, send list, playing back a part of a recording.
- Recordings of millions of messages: open, compare, jump, graph any range of bits. BLF, TRC, candump and CSV files.
- Table editor tools, a check of a flash file and a rehearsal before writing.
- OBD over the network (DoIP), trucks (J1939) and older cars (KWP).
- Script language: formatting, debugging, tests, a console.
- Health of the drive battery in the deep scan and the pre-purchase check.

### Changed
- Findings of the safety review fixed; own protocol code checked against four public libraries.

## [0.7.9] - 2026-12-29
- Closing the program no longer cuts off a running alignment; an unknown module is read back after a change.

## [0.7.8] - 2026-12-28
- New app icon.

## [0.7.7] - 2026-12-24
- *All values* starts measuring again when its first start got lost. A scan survives one lost first answer.

## [0.7.6] - 2026-12-23
- 3D car with a complete cabin and a view from the seats; lighter without a graphics card. Tabs fit a 360 pixel phone.

## [0.7.5] and earlier - 2026-12-20 to 2026-12-22
- First public versions: scan, fault codes, live values, CAN monitor, recordings, trips, scripts, functions, coding with backup, tuning, agents, sharing
  what works.

[Unreleased]: https://github.com/lewisQ17/autocan/compare/v0.8.0...test
[0.8.0]: https://github.com/lewisQ17/autocan/releases/tag/v0.8.0
[0.7.9]: https://github.com/lewisQ17/autocan/releases/tag/v0.7.9
[0.7.8]: https://github.com/lewisQ17/autocan/releases/tag/v0.7.8
[0.7.7]: https://github.com/lewisQ17/autocan/releases/tag/v0.7.7
[0.7.6]: https://github.com/lewisQ17/autocan/releases/tag/v0.7.6
[0.7.5]: https://github.com/lewisQ17/autocan/releases/tag/v0.7.5
