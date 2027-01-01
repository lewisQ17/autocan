"""The first round along a car (autocan/v9/giulia/visit.py), on the simulated Giulia, and the list of computers it should have."""
import json

import pytest

from autocan.v9.giulia import modules
from autocan.v9.giulia.visit import Visits

BASE = "/api/v9/giulia"


@pytest.fixture(autouse=True)
def short(monkeypatch):
    from autocan.vehicles import probe
    monkeypatch.setattr(Visits, "listen_s", 1.0)
    monkeypatch.setattr(probe, "PACE_S", 0.0)
    monkeypatch.setattr(probe, "PACE_SGW_S", 0.0)


def ecu(addr, name="x", ident=(), bus=0):
    return {"key": f"k{addr:x}", "tx_id": 0x18DA00F1 | addr << 8, "extended": True, "name": name, "bus": bus, "identification": list(ident)}


async def test_a_round_answers_everything_and_changes_nothing(app):
    ad = await app.connect(proxi=True, proxi_did=0x2023, service=True, obdb=True)
    sent, watching = [], len(app.session.agg.observers)
    ask = ad.request
    async def spy(req):
        sent.append(req.payload[0])
        return await ask(req)
    ad.request = spy
    assert (await app.call("GET", f"{BASE}/visit"))["applies"] is False                    # the chassis number is not read yet
    await app.job(await app.call("POST", "/api/scan", {}))
    st = await app.call("GET", f"{BASE}/visit")
    assert st["applies"] and st["model"] == "Giulia" and st["visit"] is None
    await app.job(await app.call("POST", f"{BASE}/visit", {}), 90)
    assert set(sent) <= {0x01, 0x02, 0x03, 0x06, 0x07, 0x09, 0x0A, 0x19, 0x22, 0x3E, 0x10}
    st = await app.call("GET", f"{BASE}/visit")
    v = st["visit"]
    assert v["block"]["found"] and v["block"]["length"] > 200 and "hex" not in v["block"] and v["block"]["meanings"]
    assert v["block"]["copies"] and all(c["same"] for c in v["block"]["copies"])
    assert v["values"]["answered"] > 15 and v["values"]["asked"] >= 70 and v["values"]["silent"]
    assert len(v["bus"]["ids"]) > 10 and not v["bus"]["filtered"] and v["bus"]["checksum"]["ok"] and not v["bus"]["checksum"]["wrong"]
    assert v["modules"] and v["problems"] == []
    assert any(x["id"] == "alfa_band_links_voor_druk" for x in v["values"]["compare"])
    assert v["checks"] and all(c["same"] for c in v["checks"])
    assert not app.session.monitor_running and len(app.session.agg.observers) == watching


async def test_owner_answers_stay_and_the_export_points_at_nobody(app):
    await app.connect(proxi=True, proxi_did=0x2023, obdb=True)
    await app.job(await app.call("POST", "/api/scan", {}))
    await app.call("POST", f"{BASE}/visit/answer", {"id": "banden", "answer": "x"}, status=400)
    await app.job(await app.call("POST", f"{BASE}/visit", {}), 90)
    key = (await app.call("GET", f"{BASE}/visit"))["visit"]["values"]["compare"][0]["id"]
    await app.call("POST", f"{BASE}/visit/answer", {"id": key, "answer": "klopt"})
    await app.call("POST", f"{BASE}/visit/answer", {"id": key, "answer": "misschien"}, status=400)
    st = await app.call("POST", f"{BASE}/visit/answer", {"id": "gateway", "answer": "ja, van Jan Janssens"})
    assert st["visit"]["answers"] == {key: "klopt"}
    from autocan.extras.common import JsonStore
    assert next(iter(JsonStore(app.session.home / "giulia_visits.json", dict).data.values()))["answers"] == {key: "klopt"}     # on disk, per car
    out = await app.call("GET", f"{BASE}/visit/export")
    text = json.dumps(out)
    vin = app.session.vehicle["vin"]
    kept = json.loads((app.session.home / "giulia_visits.json").read_text("utf-8"))[vin]
    assert vin not in text and "Janssens" not in text and kept["block"]["hex"] not in text and "SIMHW" not in text
    assert next(x for x in out["values"] if x["owner"])["owner"] == "klopt" and all("value" not in x for x in out["values"])


async def test_only_a_person_starts_it_and_only_for_these_cars(app):
    await app.connect()
    await app.call("POST", f"{BASE}/visit", {}, status=400)                                 # the car is not known yet
    await app.call("POST", f"{BASE}/visit", {}, status=403, headers={})


async def test_oil_level_warns_when_the_engine_is_cold(app):
    ad = await app.connect(obdb=True)
    await app.job(await app.call("POST", "/api/scan", {}))
    await app.call("POST", "/api/vehicle/profile", {"make": "Alfa Romeo", "model": "Giulia", "engine": "2.0 benzine"})
    ad.car.state.oil_c = 30
    cold = await app.call("POST", f"{BASE}/reading", {"what": "olie", "engine": "2.0"})
    assert cold["answered"] and cold["level"] == "warn" and any(i["unit"] == "L" or "liter" in i["name"] for i in cold["items"])
    await app.call("POST", f"{BASE}/reading", {"what": "roetfilter", "engine": "2.0"}, status=400)
    other = await app.call("POST", "/api/garage", {"name": "Andere", "make": "Alfa Romeo", "model": "Giulia", "vin": "ZARFAEBN5K7000001"})
    car = other.get("id") or other["car"]["id"]
    assert "niet de auto" in (await app.call("POST", f"{BASE}/reading", {"what": "olie", "engine": "2.0", "car": car}, status=400))["error"]
