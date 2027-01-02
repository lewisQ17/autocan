"""The Giulia parts of the screens, drawn in node against the real app (screens.mjs)."""
import asyncio
import json
import shutil
from pathlib import Path

import pytest

from autocan.v9.giulia.visit import Visits

NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="node ontbreekt")
async def test_modules_screen_and_car_card(app, monkeypatch):
    from autocan.vehicles import probe
    monkeypatch.setattr(Visits, "listen_s", 1.0)
    monkeypatch.setattr(probe, "PACE_S", 0.0)
    monkeypatch.setattr(probe, "PACE_SGW_S", 0.0)
    await app.connect(proxi=True, proxi_did=0x2023, obdb=True)
    await app.job(await app.call("POST", "/api/scan", {}))
    base = str(app.c.make_url("/")).rstrip("/")
    p = await asyncio.create_subprocess_exec(NODE, "--no-warnings", str(Path(__file__).parent / "screens.mjs"), base, app.ui["X-AutoCAN-UI"],
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), 90)
    except asyncio.TimeoutError:
        p.kill()
        raise
    assert p.returncode == 0, err.decode()[-3000:]
    got = json.loads(out.decode().strip().splitlines()[-1])
    bad = [s for s in got["steps"] if not s[1]]
    assert not bad, json.dumps(bad[:2], ensure_ascii=False)[:3000]
    assert not got["errors"] and len(got["steps"]) >= 12, got["errors"][:3]
