#!/usr/bin/env bash
# AutoCAN starten op Linux, Raspberry Pi en macOS (op een Mac: dubbelklik start.command).
# De eerste keer maakt dit zelf een eigen omgeving en installeert alles; daarna start het meteen.
# Extra opties gaan door naar AutoCAN, bv.:  ./start.sh --lan   of   ./start.sh --port 8743
# Het echte werk staat in install/bootstrap.py. Dit bestand zoekt alleen een Python om dat mee te starten.
cd "$(dirname "$0")" || exit 1
ROOT="$(pwd)"

# Linux: een dubbelklik in de bestandsbeheerder geeft geen venster. Open dan zelf een terminalvenster.
if [ ! -t 1 ] && [ "$(uname -s)" = "Linux" ] && [ -z "${AUTOCAN_IN_TERMINAL:-}" ] && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  export AUTOCAN_IN_TERMINAL=1
  for t in x-terminal-emulator gnome-terminal konsole xfce4-terminal mate-terminal lxterminal xterm; do
    command -v "$t" >/dev/null 2>&1 || continue
    case "$t" in
      gnome-terminal) exec "$t" -- bash "$ROOT/start.sh" "$@" ;;
      xfce4-terminal|mate-terminal) exec "$t" -x bash "$ROOT/start.sh" "$@" ;;
      *) exec "$t" -e bash "$ROOT/start.sh" "$@" ;;
    esac
  done
fi

any_python() {   # een Python van 3.8 of nieuwer om bootstrap.py mee te draaien (die zoekt zelf de juiste, 3.11 of nieuwer)
  local p n
  if [ -z "${AUTOCAN_ONLY_PATH:-}" ]; then
    for p in /Library/Frameworks/Python.framework/Versions/3.{12,13,11,14}/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
      [ -x "$p" ] && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' 2>/dev/null && { echo "$p"; return 0; }
    done
  fi
  for n in python3.12 python3.13 python3.11 python3.14 python3 python; do
    p="$(command -v "$n" 2>/dev/null)" || continue
    # Op een Mac zonder 'Command Line Tools' opent /usr/bin/python3 een installatievenster: sla dat over.
    if [ "$p" = "/usr/bin/python3" ] && [ "$(uname -s)" = "Darwin" ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
    "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' 2>/dev/null && { echo "$p"; return 0; }
  done
  return 1
}

pauze() {
  if [ -t 0 ] && [ -t 1 ]; then
    echo
    read -r -p "Druk op Enter om dit venster te sluiten… " _
  fi
}

if [ ! -f "$ROOT/install/bootstrap.py" ]; then
  echo "AutoCAN kan nog niet starten: het startbestand staat niet in de AutoCAN-map."
  echo "Pak het zip-bestand eerst helemaal uit en start dan het bestand in de uitgepakte map."
  pauze
  exit 2
fi

PY="$(any_python)" || {
  echo
  echo "AutoCAN kan nog niet starten: er staat geen Python op je computer."
  echo "AutoCAN heeft Python 3.11 of nieuwer nodig."
  echo
  case "$(uname -s)" in
    Darwin) echo "  1. Ga naar https://www.python.org/downloads/ en download de nieuwste Python voor macOS."
            echo "  2. Open het bestand en klik overal op 'Ga verder' tot het klaar is."
            echo "  3. Dubbelklik daarna opnieuw op start.command." ;;
    *)      echo "  Typ in een terminal:  sudo apt install python3 python3-venv     (Ubuntu, Debian, Raspberry Pi OS)"
            echo "                        sudo dnf install python3                  (Fedora)"
            echo "  Start daarna opnieuw: ./start.sh" ;;
  esac
  pauze
  exit 2
}

"$PY" "$ROOT/install/bootstrap.py" "$@"
rc=$?

if [ $rc -ne 0 ]; then
  if [ $rc -ne 2 ]; then
    echo
    echo "AutoCAN stopte met een fout. Lees de meldingen hierboven."
  fi
  # Linux: wie USB-adapters gebruikt moet in de groep 'dialout' zitten.
  if [ "$(uname -s)" = "Linux" ] && ! id -nG 2>/dev/null | grep -qwE 'dialout|uucp'; then
    echo "Tip voor een USB-stekker: voeg jezelf toe aan de groep 'dialout' met  sudo usermod -aG dialout \$USER  en log opnieuw in."
  fi
  pauze
fi
exit $rc
