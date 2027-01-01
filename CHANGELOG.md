# Changelog

What changed for somebody who uses AutoCAN. The form follows [Keep a Changelog](https://keepachangelog.com). The numbers are below 1.0, so anything can
still change. Every release with its files: [GitHub Releases](https://github.com/lewisQ17/autocan/releases). Nothing in any version was tried on a real car.

## [Unreleased]

### Added
- Backup of everything you made in one file, and back, also on another computer. Passwords and permissions stay out of it, and it says so.
- A log on disk that can be saved for a report (chassis numbers removed), and a message after an unexpected stop.
- Connecting by itself at start, and recording without a screen: `--connect`, `--opname`.
- Command line: `status`, `scan`, `codes`, `opnemen`, `rapport`, `export`, `backup`, `herstel`, `talen`, with `--json`.
- Plug-ins made by others: decoders that run only after you approved exactly that file.
- Scripts: use functions of another script, send a message to a receiver you set up, react to a signal from outside (never towards the car).
- Help on every screen, without internet, and a reference with examples next to the script editor.
- Other languages: a folder is enough, what is missing shows in English.
- Linux: a `.deb`, an AppImage (also 64-bit ARM) and a container.
- A button that looks for a newer version. By itself only after you switch that on.
- Every address of the program documented, also as OpenAPI, and an example client.
- Alfa Romeo Giulia and Stelvio: petrol values, problems, recalls, fluids, own fault codes, 23 bytes of settings explained.
- Map packs (.kp) and tuning projects (.ols) can be opened.

### Changed
- Two programs on one data folder is refused: the second one shows the address of the first.

### Fixed
- Speed above 128 km/h, wheel speeds and acceleration in the signal file of the Giulia.
- A program without package data showed version 0.1.0.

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
