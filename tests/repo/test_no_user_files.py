"""What people bring themselves never belongs in this public repository: firmware, map files, tool projects, own recordings, keys, chassis
numbers. AutoCAN opens such files from the user's own folder; it does not ship them."""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# firmware and read-outs, tuning projects and definitions, flash containers, service data, recordings, documents, keys
BRING_YOURSELF = re.compile(r"\.(bin|ori|mod|hex|s19|srec|mot|frf|sgo|vbf|odx|pdx|cdd|ols|olsx|kp|xdf|adx|a2l|dam|damos|drt|winolsskript|eep|eeprom|dump|mpc|"
                            r"blf|mf4|mdf|dat|pcap|pcapng|rlog|ld|pdf|docx?|xlsx?|zip|rar|7z|exe|dll|dylib|pem|key|p12|pfx|sqlite|db)(\.gz)?$", re.I)
OURS = {"autocan/web/assets/car3d-model.bin", "autocan/web/assets/car3d-masks.bin"}         # the 3D car, baked by scripts/car3d
SAMPLES = re.compile(r"^tests/.+/(data|samples)/")                                           # a small free sample, its licence next to it
VIN = re.compile(r"(?<![A-Z0-9])[A-HJ-NPR-Z][A-HJ-NPR-Z0-9]{2}[A-HJ-NPR-Z0-9]{8}[A-HJ-NPR-Z0-9][0-9]{5}(?![A-Z0-9])")


def files() -> list[str]:
    r = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    if r.returncode or not r.stdout:
        pytest.skip("geen git-map")
    return [f for f in r.stdout.split("\0") if f]


def test_no_files_that_people_bring_themselves():
    found = [f for f in files() if BRING_YOURSELF.search(f) and f not in OURS and not SAMPLES.match(f)]
    assert not found, f"Dit hoort in de eigen map van de gebruiker, niet in de openbare code: {found[:10]}"


def test_samples_are_small_and_licensed():
    for f in files():
        if SAMPLES.match(f) and BRING_YOURSELF.search(f):
            p = ROOT / f
            assert p.stat().st_size < 300_000, f
            assert any("LICENSE" in q.name.upper() for q in p.parent.iterdir()), f"{f}: geen licentie ernaast"


def test_shipped_data_holds_no_chassis_number():
    """Made-up numbers in tests are fine; in what the program ships there may be none."""
    bad = []
    for f in files():
        if f.startswith("autocan/") and f.endswith((".json", ".dbc", ".script", ".csv", ".md")):
            for m in VIN.findall((ROOT / f).read_text(encoding="utf-8", errors="replace")):
                bad.append((f, m[:3] + "…"))
    assert not bad, bad[:10]
