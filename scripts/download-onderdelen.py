#!/usr/bin/env python3
"""Zet alle onderdelen die AutoCAN nodig heeft in install/wheels, voor een computer zonder internet.

    python scripts/download-onderdelen.py            # voor deze computer (zelfde systeem en Python als de computer zonder internet)

Doe dit op een computer MET internet, met hetzelfde besturingssysteem en dezelfde Python-versie als de computer zonder internet.
Kopieer daarna de hele AutoCAN-map (met install/wheels erin) naar die computer. start.command, start.bat en start.sh gebruiken die
map vanzelf en hebben dan geen internet nodig. Standaard alleen kant-en-klare onderdelen; lukt dat niet, dan zegt pip welk onderdeel.
"""
from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    dest = ROOT / "install" / "wheels"
    dest.mkdir(parents=True, exist_ok=True)
    print(f"Downloaden naar {dest} met Python {sys.version.split()[0]} ...")
    res = subprocess.run([sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--only-binary=:all:", "-d", str(dest), *deps])
    if res.returncode != 0:
        print("Downloaden mislukte. Heb je internet, en heeft deze Python pip?")
        return 1
    native = ROOT / "native"
    if (native / "pyproject.toml").is_file():       # the Rust part (autocan-native) is built here, so the other computer needs no Rust
        res = subprocess.run([sys.executable, "-m", "pip", "wheel", "--disable-pip-version-check", "--no-deps", "-w", str(dest), str(native)])
        if res.returncode != 0:
            print("Het Rust-onderdeel (native/) bouwen mislukte. Heb je Rust (https://rustup.rs) en internet?")
            return 1
    print(f"Klaar: {len(list(dest.glob('*.whl')))} bestanden. Kopieer de hele AutoCAN-map naar de computer zonder internet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
