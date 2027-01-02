# PyInstaller spec for AutoCAN (macOS: AutoCAN.app, Windows: dist/AutoCAN/AutoCAN.exe, Linux: dist/AutoCAN/autocan).
# Build: see packaging/build_macos.sh, build_windows.ps1 and build_linux.sh (run on a build machine, not on the owner's Mac).
# On Linux it is the program that opens the browser, not the own window: that window needs libraries that differ per distribution.
# One spec for all systems; it bundles every non-Python file of the autocan package (web UI, DBC/OBDb/DTC data) and the Rust
# module autocan_native (install the wheel built by maturin from native/ first, otherwise this spec stops with a clear message).
import sys
from importlib.metadata import version
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).resolve().parent
ICONS = Path(SPECPATH).resolve() / "icons"
LINUX = sys.platform.startswith("linux")

try:
    import autocan_native  # noqa: F401
except ImportError:
    raise SystemExit("autocan_native ontbreekt: bouw eerst het Rust-onderdeel (maturin build --release in native/) en installeer de wheel.")

sys.path.insert(0, str(ROOT / "packaging"))
import licences  # noqa: E402
licences.write(ROOT / "build" / "licences")

datas = [(str(ROOT / "build" / "licences"), "licences"), (str(ROOT / "LICENSE"), "."), (str(ROOT / "THIRD_PARTY.md"), ".")] + collect_data_files("autocan") + copy_metadata("autocan")          # its version number; autocan/web, dbc, kb, ... (everything that is not .py)
hidden = (
    collect_submodules("autocan")
    + ([] if LINUX else collect_submodules("webview"))
    + collect_submodules("can.interfaces")     # python-can loads its interfaces by name at run time
    + collect_submodules("bleak")
    + collect_submodules("serial")
    + ["autocan_native"]
)

a = Analysis(
    [str(ROOT / "packaging" / ("entry_linux.py" if LINUX else "entry.py"))],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "PyInstaller"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="autocan" if LINUX else "AutoCAN",
    console=LINUX,            # windowed app; --smoke output is checked through the exit code
    icon=None if LINUX else str(ICONS / ("AutoCAN.ico" if sys.platform == "win32" else "AutoCAN.icns")),
)
coll = COLLECT(exe, a.binaries, a.datas, name="AutoCAN")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="AutoCAN.app",
        icon=str(ICONS / "AutoCAN.icns"),
        bundle_identifier="local.autocan.desktop",
        version=version("autocan"),
        info_plist={
            "CFBundleName": "AutoCAN",
            "CFBundleDisplayName": "AutoCAN",
            "NSHighResolutionCapable": True,
            "NSBluetoothAlwaysUsageDescription": "AutoCAN gebruikt Bluetooth om met je OBD-stekker te praten.",
            "NSLocalNetworkUsageDescription": "AutoCAN gebruikt je netwerk om een wifi-stekker te bereiken.",
        },
    )
