#!/usr/bin/env bash
# AutoCAN starten op een Mac: dubbelklik dit bestand.
# Waarschuwt je Mac dat het bestand van een onbekende ontwikkelaar is? Klik dan met de rechtermuisknop op dit bestand,
# kies 'Open' en daarna nog eens 'Open'. Dat hoeft maar één keer.
# Het echte werk staat in start.sh en install/bootstrap.py.
exec bash "$(dirname "$0")/start.sh" "$@"
