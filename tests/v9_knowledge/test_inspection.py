"""w9: country rules, live monitor help, in-use counters (simulator)."""
import pytest

from autocan.kb import obd_info
from autocan.v9.knowledge import inspection


def _ready(*open_):
    return [{"name_nl": n, "available": True, "complete": n not in open_} for n in ("Katalysator", "Brandstofdampsysteem (EVAP)", "Zuurstofsensor")]


def _car(year, *open_):
    return {"vin_info": {"model_year": year}, "mil": False, "readiness": _ready(*open_), "vin": None,
            "ecus": [{"tx_id": 0x7E0, "source": "uds", "dtcs": {"stored": [], "pending": [], "permanent": [], "uds": []}}]}


@pytest.mark.parametrize("year, n, may", [(1995, 0, None), (1998, 2, 2), (2001, 1, 1), (None, 0, None)])
def test_american_numbers(year, n, may):
    assert inspection.allowed_open("us", year) == may
    assert inspection.allowed_open("be", year) is None


async def test_the_same_car_per_country(app):
    app.s.vehicle = _car(2015, "Brandstofdampsysteem (EVAP)")
    assert (await app.call("GET", "/inspection"))["country"] == "be"
    us = await app.call("PUT", "/inspection", {"country": "us"})
    assert us["verdict"] == "klaar" and any("2015" in x for x in us["lines"])
    app.s.vehicle = _car(2015, "Brandstofdampsysteem (EVAP)", "Katalysator")
    assert (await app.call("GET", "/inspection"))["verdict"] != "klaar"                    # two open is one too many
    nl = await app.call("PUT", "/inspection", {"country": "nl"})
    assert nl["verdict"] == "onbekend" and any("uitlaat" in x for x in nl["lines"])
    await app.call("PUT", "/inspection", {"country": "xx"}, status=400)
    await app.call("PUT", "/inspection", {"country": "de"}, human=False, status=403)
    for c in inspection.RULES:
        r = await app.call("PUT", "/inspection", {"country": c})
        assert r["rules_nl"] and r["sources"][0]["url"].startswith("https://")


def test_every_monitor_name_has_a_road():
    names = {m["name_nl"] for diesel in (0x00, 0x08) for m in obd_info.readiness(bytes([0, 0x07 | diesel, 0xFF, 0]))}
    assert {n for n in names if "eserveerd" not in n} <= set(inspection.HOW)


async def test_live_help_and_counters(app):
    await app.call("GET", "/inspection/monitors", status=409)
    await app.connect()
    r = await app.call("GET", "/inspection/monitors")
    assert r["items"] and "rpm" in r["values"] and r["open"] == sum(1 for i in r["items"] if not i["done"])
    assert all(i["how_nl"] for i in r["items"])
    assert not any(i["possible_now"] for i in r["items"] if "EVAP" in i["name_nl"])        # a night of standing still cannot be read
    c = (await app.call("GET", "/inspection/counters"))["items"]
    assert c and all(x["possible"] >= 0 and "COMP" not in x["name_nl"] for x in c)
