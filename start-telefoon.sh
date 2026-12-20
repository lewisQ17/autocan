#!/usr/bin/env bash
# AutoCAN starten met toegang vanaf je telefoon (via je eigen wifi, met een koppelcode).
exec bash "$(dirname "$0")/start.sh" --lan "$@"
