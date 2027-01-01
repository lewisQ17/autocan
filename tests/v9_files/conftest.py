import math

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.core.model import CanFrame
from autocan.extras import logfmt
from autocan.server.app import UI_TOKEN_KEY, make_app
from autocan.session.recorder import recordings_dir
from autocan.v9.files import crcfind

T0 = 1_760_000_000.0
TABLE = crcfind.crc_table(0x2F, 8, False)


def drive(n=3000):
    """0x101: rpm*4 and km/h*100 (high byte first), a counter and a checksum; 0x200: temperature, ten times slower."""
    for i in range(n):
        rpm, kmh = int((2500 + 1500 * math.sin(i / 300)) * 4), int((80 + 40 * math.sin(i / 300)) * 100)
        body = rpm.to_bytes(2, "big") + kmh.to_bytes(2, "big") + bytes([i * 7 % 256, i // 400 % 6, i % 16])
        yield CanFrame(arb_id=0x101, data=body + bytes([crcfind.crc(TABLE, 8, False, body) ^ 0x5A]), ts=T0 + i * 0.01)
        if i % 10 == 0:
            yield CanFrame(arb_id=0x200, data=bytes([60 + i // 200]), ts=T0 + i * 0.01 + 0.002)


RPM = {"id": 0x101, "start": 7, "length": 16, "order": "big", "factor": 0.25, "label": "toeren", "unit": "rpm", "key": "A"}
KMH = {"id": 0x101, "start": 23, "length": 16, "order": "big", "factor": 0.01, "label": "snelheid", "unit": "km/h", "key": "B"}
TEMP = {"id": 0x200, "start": 0, "length": 8, "order": "little", "offset": -40, "label": "temp", "unit": "C", "key": "C"}


def circuit(laps=3, lap_s=60.0, hz=10, start=T0, phase=0.0):
    """Fixes of a round track; every lap takes exactly lap_s."""
    out = []
    for i in range(int((laps + 0.4) * lap_s * hz)):
        t = i / hz
        a = 2 * math.pi * (t + phase) / lap_s
        out.append({"t": start + t, "lat": 50.99 + 0.004 * math.cos(a), "lon": 5.25 + 0.007 * math.sin(a),
                    "spd": 25 + 8 * math.sin(a), "hdg": math.degrees(a) % 360, "alt": 40.0 + math.sin(a)})
    return out


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        c.ui = {"X-AutoCAN-UI": c.server.app[UI_TOKEN_KEY], "Origin": f"http://127.0.0.1:{c.port}"}
        yield c


@pytest.fixture
async def opened(client):
    """The client with the drive above opened as a recording."""
    import asyncio
    logfmt.write_frames(drive(), recordings_dir() / "rit.jsonl", "jsonl")
    await client.post("/api/v8/analyse/open", json={"name": "rit.jsonl"}, headers=client.ui)
    for _ in range(200):
        if (await (await client.get("/api/v8/analyse/open?name=rit.jsonl")).json())["state"] == "ready":
            break
        await asyncio.sleep(0.02)
    return client
