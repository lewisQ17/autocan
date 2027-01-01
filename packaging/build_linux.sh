#!/usr/bin/env bash
# Build the Linux packages: dist/autocan_<version>_<arch>.deb and dist/AutoCAN-<version>-<arch>.AppImage (x86_64 or arm64, whatever this
# machine is). Run it on a build machine with an OLD glibc (Ubuntu 22.04): a program runs on the same or a newer one, not on an older one.
# Needs: Python 3.11+, Rust, dpkg-deb, mksquashfs, curl. Not signed.
#   packaging/build_linux.sh            build and pack
#   packaging/build_linux.sh --pack     only pack an existing dist/AutoCAN (AUTOCAN_RUNTIME=<file> skips the download)
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
if [ "${1:-}" != "--pack" ]; then
  "$PY" -m venv build/venv
  . build/venv/bin/activate
  python -m pip install --upgrade pip maturin
  (cd native && maturin build --release --out ../build/wheels)
  python -m pip install build/wheels/autocan_native-*.whl
  python -m pip install -c constraints.txt -e . 'pyinstaller>=6.10'
  python -m PyInstaller --noconfirm --clean --distpath dist --workpath build/pyi packaging/autocan.spec
  PY=python
fi
test -x dist/AutoCAN/autocan
VERSION="$("$PY" -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"
ARCH="$(dpkg --print-architecture)"          # amd64 or arm64
# The small program in front of an AppImage that mounts it (MIT, github.com/AppImage/type2-runtime, release 20251108), pinned by checksum.
RUNTIME_TAG=20251108
case "$ARCH" in
  amd64) CPU=x86_64;  SHA=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d ;;
  arm64) CPU=aarch64; SHA=00cbdfcf917cc6c0ff6d3347d59e0ca1f7f45a6df1a428a0d6d8a78664d87444 ;;
  *) echo "Voor $ARCH maken we geen pakket." >&2; exit 1 ;;
esac

# ---- .deb: the program in /opt/autocan, the command `autocan`, a menu entry and a service that is off until you enable it
D=build/deb
rm -rf "$D"; mkdir -p "$D/DEBIAN" "$D/opt" "$D/usr/bin" "$D/usr/share/applications" "$D/usr/share/pixmaps" "$D/usr/share/doc/autocan" "$D/lib/systemd/system"
cp -a dist/AutoCAN "$D/opt/autocan"
ln -s /opt/autocan/autocan "$D/usr/bin/autocan"
cp packaging/linux/autocan.desktop "$D/usr/share/applications/"
cp packaging/art/AutoCAN-256.png "$D/usr/share/pixmaps/autocan.png"
cp packaging/linux/autocan@.service "$D/lib/systemd/system/"
cp LICENSE "$D/usr/share/doc/autocan/copyright"; cp THIRD_PARTY.md "$D/usr/share/doc/autocan/"
cat > "$D/DEBIAN/control" <<CONTROL
Package: autocan
Version: $VERSION
Architecture: $ARCH
Maintainer: AutoCAN contributors <noreply@github.com>
Installed-Size: $(du -sk "$D/opt" | cut -f1)
Depends: libc6, zlib1g
Recommends: bluez
Section: utils
Priority: optional
Homepage: https://github.com/lewisQ17/autocan
Description: Read and explain your car through OBD and CAN
 Runs on this computer and opens in your browser. Reads only, unless you allow more.
CONTROL
chmod -R go-w "$D"
dpkg-deb --root-owner-group --build "$D" "dist/autocan_${VERSION}_${ARCH}.deb"

# ---- AppImage: one file that runs without installing. An AppImage is that runtime followed by a squashfs of this folder.
A=build/appdir
rm -rf "$A"; mkdir -p "$A"
cp -a dist/AutoCAN "$A/opt"
cp packaging/linux/autocan.desktop "$A/"; cp packaging/art/AutoCAN-256.png "$A/autocan.png"; cp LICENSE THIRD_PARTY.md "$A/"
printf '#!/bin/sh\nexec "$(dirname "$(readlink -f "$0")")/opt/autocan" "$@"\n' > "$A/AppRun"; chmod 755 "$A/AppRun"
RT="${AUTOCAN_RUNTIME:-}"
if [ -z "$RT" ]; then
  RT=build/runtime
  curl -fsSL --retry 3 -o "$RT" "https://github.com/AppImage/type2-runtime/releases/download/$RUNTIME_TAG/runtime-$CPU"
  echo "$SHA  $RT" | sha256sum -c -
fi
rm -f build/app.squashfs
mksquashfs "$A" build/app.squashfs -root-owned -noappend -comp zstd -quiet -no-progress
OUT="dist/AutoCAN-$VERSION-$CPU.AppImage"
cat "$RT" build/app.squashfs > "$OUT"; chmod 755 "$OUT"
ls -l dist/*.deb dist/*.AppImage
