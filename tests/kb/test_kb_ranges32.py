"""v3.2: the ranges added for more live values (timing_advance, abs_load, fuel_rate) use only numbers that are written in the kb's own PID
texts, apply only to a petrol car in the idle+warm situation, and give "onbekend" for a diesel (unknown stays unknown)."""
from autocan.kb import ranges
from autocan.kb._pid_texts import TEXTS


def test_new_ranges_match_the_numbers_in_the_pid_texts():
    assert "5-20" in TEXTS[0x0E][3] and "15-30" in TEXTS[0x43][3] and "0,7-1,5" in TEXTS[0x5E][3]
    r = ranges.RANGES
    assert (r["timing_advance"]["rules"][0]["lo"], r["timing_advance"]["rules"][0]["hi"]) == (5, 20)
    assert (r["abs_load"]["rules"][0]["lo"], r["abs_load"]["rules"][0]["hi"]) == (15, 30)
    assert (r["fuel_rate"]["rules"][0]["lo"], r["fuel_rate"]["rules"][0]["hi"]) == (0.7, 1.5)
    for key in ("timing_advance", "abs_load", "fuel_rate"):
        assert r[key]["petrol_only"] and r[key]["source_nl"].startswith("kb.pids")
        assert r[key]["rules"][0]["when"] == ["stationair", "opgewarmd"]


def test_verdicts_need_petrol_and_the_idle_situation():
    idle = {"rpm": 800, "speed": 0, "coolant": 90}
    assert ranges.assess("timing_advance", 12, idle, pid=0x0E, fuel="benzine")["verdict"] == "normaal"
    assert ranges.assess("timing_advance", 30, idle, pid=0x0E, fuel="benzine")["verdict"] == "afwijkend"
    assert ranges.assess("timing_advance", 12, idle, pid=0x0E, fuel="diesel")["verdict"] == "onbekend"
    assert ranges.assess("timing_advance", 12, idle, pid=0x0E, fuel=None)["verdict"] == "onbekend"
    assert ranges.assess("abs_load", 22, {"rpm": 2500, "speed": 80, "coolant": 90}, pid=0x43, fuel="benzine")["verdict"] == "onbekend"
    assert ranges.assess("fuel_rate", 1.0, idle, pid=0x5E, fuel="benzine")["verdict"] == "normaal"
