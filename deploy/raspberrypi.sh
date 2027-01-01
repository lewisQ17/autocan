#!/usr/bin/env bash
# AutoCAN als dienst op een Raspberry Pi (Raspberry Pi OS / Debian). Start vanzelf mee, ook zonder scherm.
#
# Gebruik, vanuit de map van AutoCAN:   sudo ./deploy/raspberrypi.sh
# Vanzelf verbinden met een vaste adapter en alles opnemen:   sudo AUTOCAN_ARGS="--connect gvret:/dev/ttyACM0 --opname" ./deploy/raspberrypi.sh
# (--connect last neemt de adapter waarmee je het laatst vanuit het scherm verbond; er wordt alleen gelezen)
# Opnieuw draaien mag: dat werkt AutoCAN bij. Verwijderen:   sudo ./deploy/raspberrypi.sh --remove
#
# Wat dit doet: gebruiker 'autocan' aanmaken (rechten op USB-adapters en Bluetooth), AutoCAN naar /opt/autocan kopiëren, een
# Python-omgeving maken, en een systemd-dienst installeren die AutoCAN start met --lan --no-browser.
# Je gegevens staan in /var/lib/autocan en blijven staan bij bijwerken en verwijderen.
#
# Eerlijk: dit script is niet op een echte Raspberry Pi getest. AutoCAN zelf is nog nooit op een echte auto getest.
set -euo pipefail

NAME=autocan
APP_DIR=/opt/autocan
DATA_DIR=/var/lib/autocan
UNIT=/etc/systemd/system/autocan.service
PORT="${AUTOCAN_PORT:-8742}"
ARGS="${AUTOCAN_ARGS:-}"
case "$ARGS" in *[!A-Za-z0-9_/:.,\ =-]*) echo "AUTOCAN_ARGS bevat een teken dat niet mag." >&2; exit 1 ;; esac      # it ends up in a unit file
SOURCE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ "$(id -u)" -ne 0 ]; then
  echo "Start dit script met sudo: sudo $0" >&2
  exit 1
fi
if ! command -v systemctl >/dev/null 2>&1; then
  echo "Dit systeem heeft geen systemd; deze installatie werkt daar niet." >&2
  exit 1
fi

if [ "${1:-}" = "--remove" ]; then
  systemctl disable --now autocan.service 2>/dev/null || true
  rm -f "$UNIT"
  systemctl daemon-reload
  rm -rf "$APP_DIR"
  echo "AutoCAN is verwijderd. Je gegevens staan nog in $DATA_DIR; wis die map zelf als je ze niet meer wil."
  exit 0
fi

if [ ! -f "$SOURCE/pyproject.toml" ] || [ ! -d "$SOURCE/autocan" ]; then
  echo "Dit script moet in de map 'deploy' van AutoCAN staan." >&2
  exit 1
fi

PY="$(command -v python3 || true)"
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 3.11 of nieuwer ontbreekt. Installeer het (sudo apt install python3 python3-venv)." >&2
  exit 1
fi
if ! "$PY" -c 'import venv, ensurepip' 2>/dev/null; then
  echo "Python-venv ontbreekt. Installeer het (sudo apt install python3-venv)." >&2
  exit 1
fi

# Het Rust-onderdeel (native/) komt uit een kant-en-klare wheel in install/wheels (deploy/Dockerfile.native), anders wordt het hier gebouwd.
NATIVE_WHEEL=0
if ls "$SOURCE"/install/wheels/autocan_native-*.whl >/dev/null 2>&1; then
  NATIVE_WHEEL=1
elif ! command -v cargo >/dev/null 2>&1; then
  echo "Rust ontbreekt (nodig voor het onderdeel native/). Installeer het via https://rustup.rs of zet een autocan_native-wheel in install/wheels." >&2
  exit 1
fi

if ! id "$NAME" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$NAME"
fi
for group in dialout bluetooth; do
  if getent group "$group" >/dev/null 2>&1; then
    usermod -aG "$group" "$NAME"
  fi
done
install -d -o "$NAME" -g "$NAME" -m 0750 "$DATA_DIR"

echo "AutoCAN kopiëren naar $APP_DIR…"
install -d -m 0755 "$APP_DIR"
rm -rf "$APP_DIR/src"
mkdir -p "$APP_DIR/src"
tar -C "$SOURCE" --exclude='.venv' --exclude='.git' --exclude='__pycache__' --exclude='.claude' --exclude='tests' --exclude='target' --exclude='docs/screenshots' -cf - . \
  | tar -C "$APP_DIR/src" -xf -

echo "Python-omgeving maken (de eerste keer duurt dit enkele minuten)…"
if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
  "$PY" -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/python" -m pip install --quiet --upgrade pip
if [ "$NATIVE_WHEEL" = 1 ]; then
  "$APP_DIR/.venv/bin/python" -m pip install --quiet --no-index --find-links "$APP_DIR/src/install/wheels" autocan-native
else
  "$APP_DIR/.venv/bin/python" -m pip install --quiet "$APP_DIR/src/native"      # Rust-onderdeel (autocan-native), gebouwd met maturin
fi
"$APP_DIR/.venv/bin/python" -m pip install --quiet -c "$APP_DIR/src/constraints.txt" "$APP_DIR/src"

cat > "$UNIT" <<UNIT_EOF
[Unit]
Description=AutoCAN (auto uitlezen via OBD/CAN, webinterface op het eigen netwerk)
Wants=network-online.target bluetooth.target
After=network-online.target bluetooth.target

[Service]
Type=simple
User=$NAME
Group=$NAME
Environment=AUTOCAN_HOME=$DATA_DIR
ExecStart=$APP_DIR/.venv/bin/python -m autocan --lan --no-browser --port $PORT $ARGS
Restart=on-failure
RestartSec=5
TimeoutStopSec=120
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA_DIR
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictSUIDSGID=true

[Install]
WantedBy=multi-user.target
UNIT_EOF

systemctl daemon-reload
systemctl enable autocan.service >/dev/null
systemctl restart autocan.service

echo
echo "AutoCAN draait als dienst op poort $PORT."
echo "Open op je telefoon, op hetzelfde netwerk:  http://$(hostname).local:$PORT/  (of het IP-adres van deze Pi)"
echo "De koppelcode zie je zo:                    sudo journalctl -u autocan | grep koppelcode | tail -1"
echo "Stoppen:   sudo systemctl stop autocan      Logboek:   sudo journalctl -u autocan -f"
