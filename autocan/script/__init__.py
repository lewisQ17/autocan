"""AutoCAN script language (Dutch): a small, closed language for automations.

    script "Naam"
    cooldown 5s                 (optioneel, standaard voor 'als')
    max per minuut 30           (optioneel)
    verouderd na 3s             (optioneel: wanneer een signaal als onbekend telt)

    als <voorwaarde> [gedurende 5s] [cooldown 30s]     reageert op verandering naar waar; 'anders' op verandering naar onwaar
      <opdrachten>
    anders
      <opdrachten>
    zolang <voorwaarde> elke 2s [gedurende 5s] [cooldown 10s]
    elke 5m
    bij foutcode nieuw | P0420, P0171
    bij start rit | bij einde rit

    bij bericht 0x123 [bus 1] | bij verandering <signaal> | bij verbonden | bij verbroken | bij motor start|stop
    bij tijd 07:30 | bij toets "m" | bij timer naam | bij knop|schakelaar "Naam" | bij schuif "Naam" van 0 tot 10 stap 1
    onthoud naam = waarde       (blijft bewaard na een herstart)
    functie naam(a, b)          (met `geef waarde`; aanroepen in een berekening of met `roep`)
    test "naam"                 (alleen met de knop; `verwacht <voorwaarde>|bericht 0x123 binnen 5s ["tekst"]`)

Opdrachten: doe <geleerde actie>, melding [info|ok|waarschuwing|alarm] "tekst {signaal}", zeg "...", log "...",
markeer "...", lees/vraag <PID>, lees uds 0x7E0 "22 F1 90" [van 0x7E8] als x, lees obd <signaal> als x,
lees foutcodes als x, start/stop opname, start timer naam 10s, stop timer naam, wacht, zet, als/anders,
herhaal N keer [met i] (hoogstens 100), schrijf "bestand" a, b (CSV), publiceer naam = waarde ["eenheid"] (script.naam),
stuur bericht 0x123 [1, 2] [bus 1] [uitgebreid] en antwoord 0x123 [..] (alleen simulator).

`stuur` en `antwoord` werken pas nadat een mens precies die tekst goedkeurde, en gaan door dezelfde beveiliging als
zelf zenden; nooit naar een diagnose-adres. Lezen kan alleen met leesdiensten.

No Python is reachable: a hand-written parser builds a closed tree, the interpreter only walks it. Loops are bounded and
functions cannot recurse, so a run always ends; depth, node and step limits bound the rest (limits.py).
"""
from .dryrun import dry_run, timeline_from_samples, timeline_from_trip
from .engine import ActionPort, ScriptEngine
from .errors import Diagnostic, ScriptError, ScriptNotFound
from .fmt import format_script
from .lint import lint
from .names import known_names
from .nodes import Script
from .parser import parse
from .store import ScriptStore, list_examples

__all__ = ["parse", "Script", "ScriptEngine", "ActionPort", "ScriptStore", "ScriptError", "ScriptNotFound", "Diagnostic",
           "format_script", "lint", "known_names", "dry_run", "timeline_from_samples", "timeline_from_trip", "list_examples"]
