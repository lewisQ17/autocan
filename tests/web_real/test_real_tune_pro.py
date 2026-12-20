"""The v5 "Tunen" pro features clicked through in a real browser against the REAL backend (`python -m autocan --sim`, own AUTOCAN_HOME,
the simulator with its fake tune ECU; no mock). A human path from A to Z: first test, checksums, formats, map finder -> definition,
pro editor (range, +5 %, undo/redo, check, axis, apply), log + dyno (+ sheet with column mapping), workshop (customer, vehicle,
file history, job, report, signed exchange) and the AI tab (an agent asks for an apply, the human approves). Console errors and failed
requests fail the run. Skipped without node/playwright-core/Chrome. Simulator only: nothing here was tried on a real car or ECU."""
from __future__ import annotations

import os
import random
import struct
import sys

import pytest

from autocan.sim.tune_ecu import SIM_FLASH_SIZE, sim_checksum_fix
from real_helpers import real_app, run_node
from test_real_app import HERE, NODE, ROOT

pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")

sys.path.insert(0, str(ROOT / "tests" / "tune" / "pro" / "mapfind"))
from mapfind_fixture import LOAD, RPM, u16_map  # noqa: E402


def stock_image() -> bytes:
    """A 16 KiB image for the simulated tune ECU: random filler, one 8 x 6 u16 map with its axes at 0x1000, the simulator's CRC fixed."""
    img = bytearray(random.Random(7).randbytes(SIM_FLASH_SIZE))
    blk = struct.pack(">8H", *RPM) + struct.pack(">6H", *LOAD)
    blk += b"".join(struct.pack(">H", u16_map(r, c)) for r in range(6) for c in range(8))
    img[0x1000:0x1000 + len(blk)] = blk
    return sim_checksum_fix(bytes(img))


# German-looking headers on purpose: AutoCAN cannot guess them, the human maps the columns and units by hand.
SHEET = "Drehzahl;Leistung;Moment\n" + "\n".join(f"{r};{p:.1f};{t:.1f}" for r, p, t in (
    (2000, 52.0, 248.0), (2500, 71.0, 271.0), (3000, 88.0, 280.0), (3500, 104.0, 284.0), (4000, 118.0, 282.0),
    (4500, 128.0, 271.0), (5000, 135.0, 258.0), (5500, 138.0, 240.0), (6000, 134.0, 213.0))) + "\n"


def test_tune_pro_clickthrough_on_the_real_backend(tmp_path):
    fx = tmp_path / "fx"
    fx.mkdir()
    (fx / "stock.bin").write_bytes(stock_image())
    (fx / "dyno-blad.csv").write_text(SHEET, encoding="utf-8")
    with real_app(tmp_path, "--sim", wait_connected=True) as (base, home):
        res = run_node("ui_tune_pro.mjs", base, os.environ.get("TUNE_PRO_SHOTS") or str(tmp_path / "shots"), str(fx), timeout=900)
        print(res.stdout[-9000:])
        assert res.returncode == 0, res.stdout[-6000:] + res.stderr[-1500:]
        log = (home / "server.log").read_text()
        assert "Traceback" not in log, log[-3000:]
