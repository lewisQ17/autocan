# AutoCAN on the command line

`autocan` without a command starts the program. `autocan <command>` does one thing and stops, for a cron job or a script of your own.
The commands themselves are Dutch words. `autocan --help` lists them, `autocan <command> --help` explains one.

None of them writes to a car. Clearing fault codes, coding and sending stay in the app, where a person sees what happens.

## Starting

| Option | |
|---|---|
| `--port 8742`, `--host`, `--lan`, `--no-browser`, `--debug` | see the README |
| `--connect last` | connect by itself to the adapter you used last from the screen, and keep trying until it is there |
| `--connect gvret:/dev/ttyACM0` | the same with a fixed adapter: kind, colon, port or address |
| `--opname` | record as long as that connection is there. It only listens |
| `--script NAME` | switch a saved script on after connecting |

Somebody who presses Connect or Stop in the app takes over: AutoCAN then stops trying by itself. Two programs on one data folder is refused (exit
code 3, with the address of the one that runs). A second one next to it: `AUTOCAN_HOME=/other/folder autocan --port 8743`.

## With the running app (`--port` when it is not 8742)

| Command | |
|---|---|
| `autocan status [--json]` | connection, car, recording |
| `autocan scan [--diep] [--json]` | read the car; `--diep` also looks for every module |
| `autocan codes [--opnieuw] [--json]` | fault codes of the last scan, or read again first |
| `autocan opnemen [--seconden 60] [--formaat jsonl\|asc\|csv] [--notitie TEXT] [--json]` | record CAN traffic; Ctrl+C stops and saves |
| `autocan rapport [-o file.html]` | the report for the garage |
| `autocan export [ITEM ...] [-o file.zip] [--json]` | data as a zip; without an item it lists what there is |
| `autocan dump [--seconden N] [--aantal N]` | messages to the screen |
| `autocan lees 7E0 F190 [--rx 7E8]` | read one value of a module |

## Without a car or a running app

| Command | |
|---|---|
| `autocan opnames [--json]` | the recordings on this computer |
| `autocan omzetten RECORDING asc\|candump\|savvycan\|crtd\|blf\|jsonl\|csv\|trc [-o file]` | convert a recording |
| `autocan controleer file.script` | check a script; exit code 1 when it is not valid |
| `autocan droogtest file.script --opname NAME` | run a script on a recording or trip; nothing is sent |
| `autocan backup [-o file.zip] [--zonder-opnames] [--json]` | everything you made in one file. The restore code is shown once: write it down |
| `autocan herstel file.zip [--code CODE] [--nakijken] [--json]` | check a backup and prepare it; it is put back at the next start |
| `autocan talen [de] [--json]` | which languages there are and what still has to be translated |
| `autocan mcp` | the bridge for an AI program, see the README, Agents |

`--json` gives one JSON document on stdout; messages go to stderr. Exit code 0 = done, 1 = not done, 2 = wrong command line.

## Examples

```bash
# every night at three: a backup on another disk, without the recordings (crontab)
0 3 * * *  autocan backup --zonder-opnames -o /mnt/disk/autocan-$(date +\%F).zip

# a computer that stays in the car (see also deploy/raspberrypi.sh and the autocan@ service of the .deb)
autocan --lan --no-browser --connect last --opname

# stop a build when a shared script is not valid
for f in scripts/*.script; do autocan controleer "$f" || exit 1; done
```
