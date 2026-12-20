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

Opdrachten: doe <geleerde actie>, melding [info|ok|waarschuwing|alarm] "tekst {signaal}", log "...", markeer "...",
lees/vraag <PID>, start opname ["notitie"], stop opname, wacht 5s, wacht tot <voorwaarde> [max 10s], zet x = waarde,
als/anders. Functies: gem, min, max, verschil, tijd_sinds, abs, afgerond, bekend.

No Python is reachable: a hand-written parser builds a closed tree, the interpreter only walks it. No loops exist, so a
run always ends; depth, node and step limits bound the rest (limits.py).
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
