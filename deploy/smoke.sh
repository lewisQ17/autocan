#!/usr/bin/env bash
# Smoke test of a packaged AutoCAN: it starts, answers on this computer, shows its own version, hides the simulator and stops cleanly.
#   deploy/smoke.sh <command that starts autocan ...>        for example: deploy/smoke.sh ./AutoCAN-0.9.0-x86_64.AppImage
set -euo pipefail
PORT="${PORT:-8797}"; WORK="$(mktemp -d)"; export AUTOCAN_HOME="$WORK/home"
if curl -s -m 2 -o /dev/null "http://127.0.0.1:$PORT/"; then echo "poort $PORT is al bezet"; exit 1; fi
# a group of its own: an AppImage that unpacks itself stays in between, and a signal to it alone does not reach the program
setsid "$@" --no-browser --port "$PORT" > "$WORK/log" 2>&1 < /dev/null &
P=$!
trap 'kill -- -$P 2>/dev/null || true; rm -rf "$WORK"' EXIT
for _ in $(seq 1 60); do
  sleep 1
  curl -fs -m 3 "http://127.0.0.1:$PORT/api/state" -o "$WORK/state.json" && break
  kill -0 $P 2>/dev/null || break
done
[ -s "$WORK/state.json" ] || { echo "AutoCAN startte niet:"; tail -40 "$WORK/log"; exit 1; }
WANT="$(sed -n 's/^version = "\(.*\)"/\1/p' "$(dirname "$0")/../pyproject.toml" | head -1)"
python3 - "$WORK/state.json" "$WANT" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
if d.get("dev_tools") or d.get("version") != sys.argv[2]:
    sys.exit(f"verkeerde stand: dev_tools={d.get('dev_tools')} versie={d.get('version')}, verwacht {sys.argv[2]}")
PY
curl -fs "http://127.0.0.1:$PORT/" | grep -q AutoCAN
kill -TERM -- -$P
for _ in $(seq 1 30); do kill -0 -- -$P 2>/dev/null || break; sleep 1; done
if kill -0 -- -$P 2>/dev/null; then echo "AutoCAN stopte niet na 30 seconden"; exit 1; fi
echo "ROOKTEST OK: versie $WANT"
