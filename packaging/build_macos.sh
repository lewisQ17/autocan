#!/usr/bin/env bash
# Build AutoCAN.app and AutoCAN.dmg. Run this on a build machine (GitHub Actions macos-latest or the rea server), NOT on the owner's Mac.
# Needs: Python 3.11+, Rust (rustup). Output: dist/AutoCAN.app, dist/AutoCAN.dmg. Not signed: first start = right-click, Open.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
"$PY" -m venv build/venv
. build/venv/bin/activate
python -m pip install --upgrade pip maturin
(cd native && maturin build --release --out ../build/wheels)
python -m pip install build/wheels/autocan_native-*.whl
python -m pip install -e '.[desktop]'
python packaging/make_icons.py packaging/icons
python -m PyInstaller --noconfirm --clean --distpath dist --workpath build/pyi packaging/autocan.spec
test -d dist/AutoCAN.app
rm -f dist/AutoCAN.dmg
hdiutil create -volname AutoCAN -srcfolder dist/AutoCAN.app -ov -format UDZO dist/AutoCAN.dmg
echo "Klaar: dist/AutoCAN.app en dist/AutoCAN.dmg"
