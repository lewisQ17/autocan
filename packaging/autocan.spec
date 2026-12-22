# PyInstaller spec for AutoCAN (macOS: AutoCAN.app, Windows: dist/AutoCAN/AutoCAN.exe).
# Build: see packaging/build_macos.sh and packaging/build_windows.ps1 (run on a build machine, not on the owner's Mac).
# One spec for both systems; it bundles every non-Python file of the autocan package (web UI, DBC/OBDb/DTC data) and the Rust
# module autocan_native (install the wheel built by maturin from native/ first, otherwise this spec stops with a clear message).
import sys
from importlib.metadata import version
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
ICONS = Path(SPECPATH).resolve() / "icons"

try:
    import autocan_native  # noqa: F401
except ImportError:
    raise SystemExit("autocan_native ontbreekt: bouw eerst het Rust-onderdeel (maturin build --release in native/) en installeer de wheel.")

datas = [(str(ROOT / "LICENSE"), "."), (str(ROOT / "THIRD_PARTY.md"), ".")] + collect_data_files("autocan")          # autocan/web, dbc, kb, ... (everything that is not .py)
hidden = (
    collect_submodules("autocan")
    + collect_submodules("webview")
    + collect_submodules("can.interfaces")     # python-can loads its interfaces by name at run time
    + collect_submodules("bleak")
    + collect_submodules("serial")
    + ["autocan_native"]
)

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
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
    name="AutoCAN",
    console=False,            # windowed app; --smoke output is checked through the exit code
    icon=str(ICONS / ("AutoCAN.ico" if sys.platform == "win32" else "AutoCAN.icns")),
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
