"""Every verdict both ways, and what is said when there is not enough to judge."""
import math
import random

import pytest

from autocan.session.errors import BadRequest
from autocan.v9.health import cyl, dpf, ev
from autocan.v9.health.book import Book


def pack(**kw):
    cells = {str(i): 3.80 + 0.002 * (i % 3) for i in range(1, 97)}
    return {"t": 1000.0, "phase": "rest", "soh": 94.0, "soc": 60.0, "volt": 365.0, "amp": 1.0, "block": False, "cells": cells, "step": 0.001, "sure": True, "min": None, "max": None,
            "temps": {"1": 20.0, "2": 21.0}, "temp_min": None, "temp_max": None, **kw}


def under(r, sag, weak=None, more=1.0, amp=120.0):
    return {**r, "phase": "load", "amp": amp, "cells": {n: v - sag * (more if n == weak else 1) for n, v in r["cells"].items()}}


def by(res, pid):
    return next((p for p in res["parts"] if p["id"] == pid), None)


def test_a_healthy_battery_and_one_with_a_weak_cell():
    good = pack()
    res = ev.judge(good, under(good, 0.1))
    assert res["verdict"] == "goed" and not res["missing"]
    low = pack(cells={**good["cells"], "37": 3.66})
    res = ev.judge(low, None)
    assert res["verdict"] == "slecht" and "Nummer 37" in by(res, "rest")["text"] and "belasting" in res["missing"][0]
    res = ev.judge(good, under(good, 0.1, "12", 1.8))
    assert res["verdict"] == "let op" and "Nummer 12 zakt 1,8 keer" in by(res, "load")["text"]
    assert ev.judge(good, under(good, 0.1, "12", 3.0))["verdict"] == "slecht"


def test_wear_of_the_whole_battery():
    assert [ev.judge(pack(soh=x), None)["verdict"] for x in (94, 76, 62)] == ["goed", "let op", "slecht"]


def test_no_verdict_about_cells_when_the_measurement_does_not_allow_it():
    weak = {**pack()["cells"], "37": 3.66}
    for kw, word in (({"amp": 45.0}, "geen rust"), ({"soc": 4.0}, "bijna leeg"), ({"soc": 99.0}, "bijna vol")):
        res = ev.judge(pack(cells=weak, soh=None, temps={}, **kw), None)
        assert res["verdict"] == "onbekend" and any(word in m for m in res["missing"]), kw
    res = ev.judge(pack(), under(pack(), 0.01, "12", 5, amp=8.0))
    assert by(res, "load") is None and any("maar 8 A" in m for m in res["missing"])
    res = ev.judge(pack(), under(pack(), -0.05))
    assert by(res, "load") is None and any("geladen" in m for m in res["missing"])
    assert ev.judge(None, None)["verdict"] == "onbekend"
    assert any("geen spanning per cel" in m for m in ev.judge(pack(cells={}, soh=None), None)["missing"])


def test_a_coarse_meter_does_not_make_a_cell_bad():
    res = ev.judge(pack(cells={**{str(i): 3.80 for i in range(1, 97)}, "5": 3.74}, step=0.02), None)
    assert by(res, "rest")["verdict"] == "goed"                                 # 60 mV with steps of 20 mV may be 40 mV


def test_blocks_of_an_older_hybrid_are_judged_in_percent():
    blocks = {str(i): 15.5 for i in range(1, 15)}
    assert ev.judge(pack(block=True, cells=blocks, soh=None, step=0.01), None)["verdict"] == "goed"
    assert ev.judge(pack(block=True, cells={**blocks, "4": 15.1}, soh=None, step=0.01), None)["verdict"] == "slecht"


def test_only_the_lowest_and_highest_cell():
    r = pack(cells={}, min=3.79, max=3.81, step=0)
    assert by(ev.judge(r, {**r, "min": 3.60, "max": 3.64, "amp": 90.0}), "load")["verdict"] == "goed"
    assert by(ev.judge(r, {**r, "min": 3.40, "max": 3.64, "amp": 90.0}), "load")["verdict"] == "slecht"


def test_filter_both_ways():
    assert dpf.judge({"soot_pct": 40})["verdict"] == "goed"
    assert dpf.judge({"soot_pct": 97})["verdict"] == "let op" and dpf.judge({"soot_pct": 130})["verdict"] == "slecht"
    assert "Het filter zit voor 98 %" in by(dpf.judge({"soot_mass": 23.5, "soot_limit": 24.0}), "soot")["text"]
    assert dpf.filled({"soot_mass": 23.5, "soot_limit": 24.0}) == 97.9 and dpf.filled({"soot_mass": 23.5}) is None
    res = dpf.judge({"soot_mass": 23.5})
    assert res["verdict"] == "onbekend" and "niet hoeveel er in het filter past" in by(res, "soot")["text"]      # grams without a limit say nothing
    assert dpf.judge({"avg_km": 110})["verdict"] == "let op" and dpf.judge({"avg_km": 600})["verdict"] == "goed"
    assert by(dpf.judge({"soot_pct": 40, "active": 1}), "active")["text"].startswith("De auto brandt het filter nu schoon. Rij rustig door")
    assert by(dpf.judge({"soot_pct": 40, "adblue_pct": 3}), "adblue")["verdict"] == "slecht"
    assert dpf.judge({"adblue_pct": 60})["verdict"] == "onbekend"                                                # AdBlue alone says nothing about the filter
    assert dpf.judge({})["missing"]


def test_burns_per_100_km_need_enough_kilometres():
    burns = [{"t": i, "done": True} for i in range(3)]
    assert "0,8 per 100 km" in by(dpf.judge({"soot_pct": 40}, {"km": 360, "burns": burns}), "watched")["text"]
    assert by(dpf.judge({"soot_pct": 40}, {"km": 360, "burns": burns}), "watched")["verdict"] == "let op"
    assert by(dpf.judge({"soot_pct": 40}, {"km": 900, "burns": burns}), "watched")["verdict"] == "goed"
    assert by(dpf.judge({"soot_pct": 40}, {"km": 60, "burns": burns}), "watched") is None
    assert by(dpf.judge({"soot_pct": 40}, {"km": 900, "burns": [{"t": 1, "done": False}, {"t": 2, "done": False}]}), "cut")


def mis(*avg, now=0, fails=None):
    return {str(i + 1): {"avg": a, "now": now, "fails": fails == i + 1, "max": 150} for i, a in enumerate(avg)}


def test_cylinders_both_ways():
    assert cyl.judge({"misfires": mis(1, 2, 0, 1), "warmups": 80})["verdict"] == "goed"
    res = cyl.judge({"misfires": mis(1, 90, 0, 1), "warmups": 80})
    assert res["verdict"] == "let op" and res["weak"] == "2" and "bobine" in by(res, "next")["text"]
    assert cyl.judge({"misfires": mis(1, 190, 0, 1, fails=2), "warmups": 80})["verdict"] == "slecht"
    res = cyl.judge({"misfires": mis(40, 35, 44, 38), "warmups": 80})
    assert res["verdict"] == "let op" and res["weak"] is None and "gezamenlijks" in by(res, "misfire")["text"]
    res = cyl.judge({"misfires": mis(0, 0, 0, 0), "warmups": 2})
    assert res["verdict"] == "onbekend" and "pas gewist" in res["missing"][0]
    assert cyl.judge({})["verdict"] == "onbekend"
    assert "verstuiver 2" in by(cyl.judge({"misfires": mis(1, 90, 0, 1), "warmups": 80, "fuel": "diesel"}), "next")["text"]


def test_corrections_are_compared_with_the_other_cylinders():
    def lst(**v):
        return {"lists": [{"kind": "correction", "name": "x", "unit": "", "sure": True, "values": {k[1:]: x for k, x in v.items()}}]}
    assert cyl.judge(lst(c1=0.011, c2=0.094, c3=-0.006))["verdict"] == "let op"
    assert cyl.judge(lst(c1=0.011, c2=0.004, c3=-0.006))["verdict"] == "goed"
    assert cyl.judge(lst(c1=0, c2=0, c3=0, c4=0))["verdict"] == "goed"


def idle_trace(rate, weak, rpm=800, seconds=20, seed=3):
    """Engine speed of a four-cylinder that idles: four pushes per cycle, one of them smaller when `weak`."""
    rnd, t, v, angle = random.Random(seed), [], [], 0.0
    for i in range(int(seconds * rate)):
        x = rpm + 6 * math.sin(2 * math.pi * 4 * angle) + 4 * math.sin(i / rate * 0.9) + rnd.gauss(0, 3)
        x -= weak * math.cos(2 * math.pi * (angle % 1 - 0.3)) if weak else 0
        t.append(i / rate)
        v.append(float(round(x)))
        angle += x / 120 / rate
    return t, v


def test_idling_evenly_and_unevenly():
    assert cyl.idle(*idle_trace(100, 0))["verdict"] == "goed"
    res = cyl.idle(*idle_trace(100, 9))
    assert res["verdict"] == "let op" and 7 < res["wave"] < 11 and res["rpm"] in range(795, 806)
    assert cyl.idle(*idle_trace(100, 30))["verdict"] == "slecht"


def test_idling_refuses_what_it_cannot_judge():
    with pytest.raises(BadRequest, match="komt 5,0 keer per seconde binnen.*minstens 33"):
        cyl.idle(*idle_trace(5, 9, seconds=40))
    with pytest.raises(BadRequest, match="stationair draaien gevonden"):
        cyl.idle(*idle_trace(100, 9, rpm=2400))
    with pytest.raises(BadRequest, match="stationair draaien gevonden"):
        cyl.idle(*idle_trace(100, 9, seconds=4))


def test_history_and_trend(tmp_path):
    now = [1_700_000_000.0]
    b = Book(tmp_path, lambda: now[0])
    b.add("VIN1", "ev", pack(t=now[0]), "g1")
    b.add("VIN1", "ev", pack(t=now[0] + 40 * 86400, cells={**pack()["cells"], "7": 3.70}))
    v = b.ev("VIN1")
    assert len(v["history"]) == 2 and v["history"][0]["spread"] == 0.104 and "groter dan op" in v["trend"]
    assert Book(tmp_path).ev("VIN1")["history"] == v["history"]                      # kept on disk
    assert b.for_purchase("VIN1")["verdict"] == "slecht" and b.for_purchase("VIN2") is None
    now[0] += 400 * 86400
    assert b.for_purchase("VIN1") is None                                            # too old to tell a buyer
    b.add("VIN1", "cyl", {"t": 1.0, "misfires": mis(0, 2, 0)})
    b.add("VIN1", "cyl", {"t": 2.0, "misfires": mis(0, 50, 0)})
    assert "Cilinder 2 slaat vaker over" in b.cyl("VIN1")["trend"]
    assert b.remove("VIN1", "cyl", 2.0) and not b.remove("VIN1", "cyl", 2.0)
    b.drop_garage_car("g1")
    assert b.ev("VIN1")["history"] == []


def test_load_of_another_day_is_not_compared_with_rest(tmp_path):
    b = Book(tmp_path)
    b.add("V", "ev", pack(t=1000.0))
    b.add("V", "ev", {**under(pack(), 0.1, "3", 3), "t": 1000.0 + 3 * 86400})
    assert b.ev("V")["load"] is None and b.ev("V")["verdict"] == "goed"
