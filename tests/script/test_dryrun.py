import pytest

from autocan.script import ActionPort, ScriptEngine, dry_run, parse, timeline_from_samples, timeline_from_trip
from helpers import Rig


def tl(*pts):
    return [{"t": t, "key": k, "value": v} for t, k, v in pts]


def kinds(rep, kind):
    return [e for e in rep["entries"] if e["kind"] == kind]


def test_reports_what_would_happen():
    s = parse('als snelheid > 50\n  melding "hoog"\n')
    rep = dry_run(s, tl((0, "snelheid", 10), (1, "snelheid", 60), (2, "snelheid", 60)))
    m = kinds(rep, "melding")
    assert [e["text"] for e in m] == ["hoog"] and m[0]["offset_s"] == pytest.approx(1, abs=0.3)
    assert "niets verzonden" in rep["note"]


def test_never_transmits_even_when_action_exists():
    sent = []

    async def send(action):
        sent.append(action)

    r = Rig(actions=ActionPort(lookup=lambda n: {"name": n, "max_speed_kmh": 30}, send=send, names=lambda: ["a"]))
    rep = r.engine.dry_run('als snelheid < 5\n  doe a\n', tl((0, "snelheid", 20), (1, "snelheid", 2), (2, "snelheid", 2)))
    assert sent == [] and r.guard.checked == []
    assert [e["text"] for e in kinds(rep, "doe")] == ["a"]


def test_doe_unlearned_is_reported_as_refused():
    s = parse('als snelheid < 5\n  doe x\n  melding "na"\n')
    rep = dry_run(s, tl((0, "snelheid", 20), (1, "snelheid", 2)), lookup=lambda n: None)
    assert "nog niet geleerd" in kinds(rep, "doe")[0]["note"]
    assert kinds(rep, "melding") == []      # refused doe stops the run


def test_speed_gate_note():
    s = parse('als achteruit\n  doe a\n')
    rep = dry_run(s, tl((0, "achteruit", False), (1, "achteruit", True), (1, "snelheid", 50), (2, "achteruit", True)),
                  lookup=lambda n: {"max_speed_kmh": 30})
    assert "boven de limiet" in kinds(rep, "doe")[0]["note"]


def test_wacht_runs_in_virtual_time():
    s = parse('bij start rit\n  wacht 5s\n  melding "later"\n')
    pts = tl(*[(float(i), "snelheid", 1) for i in range(10)]) + [{"t": 0.0, "event": "start_rit"}]
    rep = dry_run(s, pts)
    assert kinds(rep, "melding")[0]["offset_s"] == pytest.approx(5, abs=0.5)


def test_foutcode_event_in_timeline():
    s = parse('bij foutcode nieuw\n  melding "{foutcode}"\n')
    rep = dry_run(s, [{"t": 0.0, "event": "foutcode", "code": "p0300"}, {"t": 1.0, "key": "x", "value": 1}])
    assert kinds(rep, "melding")[0]["text"] == "P0300"


def test_stale_gap_in_recording_warns():
    s = parse('als snelheid > 50\n  melding "x"\n')
    rep = dry_run(s, tl((0, "snelheid", 10), (10, "snelheid", 60), (11, "snelheid", 60)))
    assert any("verouderd" in w for w in rep["warnings"])
    assert [e["text"] for e in kinds(rep, "melding")] == ["x"]


def test_rate_limit_is_simulated():
    s = parse('max per minuut 2\nzolang snelheid > 0 elke 1s\n  melding "x"\n')
    rep = dry_run(s, tl(*[(float(i), "snelheid", 5) for i in range(10)]))
    assert len(kinds(rep, "melding")) == 2 and len(kinds(rep, "overgeslagen")) > 0


def test_empty_timeline_is_empty_not_invented():
    rep = dry_run(parse('elke 1s\n  melding "x"\n'), [])
    assert rep["entries"] == [] and "geen opgenomen signalen" in rep["note"]


def test_timeline_adapters():
    samples = [{"t": 0, "snelheid": 10, "tekst": "a"}, {"t": 1, "values": {"snelheid": 20}}]
    t = timeline_from_samples(samples)
    assert {"t": 0.0, "key": "snelheid", "value": 10} in t and {"t": 1.0, "key": "snelheid", "value": 20} in t
    trip = timeline_from_trip({"samples": [{"t": 0, "v": 10.0, "n": 900.0, "onbekend_veld": 3}, {"t": 2, "v": 20.0}]})
    assert {"t": 0.0, "key": "snelheid", "value": 10.0} in trip and {"t": 0.0, "key": "toerental", "value": 900.0} in trip
    assert not any(e.get("key") == "onbekend_veld" for e in trip)
    assert any(e.get("event") == "start_rit" for e in trip) and any(e.get("event") == "einde_rit" for e in trip)


def test_trip_events_fire_in_dry_run():
    s = parse('bij start rit\n  melding "start"\nbij einde rit\n  melding "einde"\n')
    rep = dry_run(s, timeline_from_trip({"samples": [{"t": 0, "v": 1}, {"t": 5, "v": 1}]}))
    assert [e["text"] for e in kinds(rep, "melding")] == ["start", "einde"]


def test_malformed_timeline_entries_are_skipped():
    s = parse('elke 1s\n  log "x"\n')
    rep = dry_run(s, [1, "a", {"t": "x", "key": "a"}, {"t": True, "key": "a"}, {"t": 0, "key": "a", "value": 1}, {"t": 3, "key": "a", "value": 1}])
    assert rep["ok"]


async def test_engine_dry_run_uses_recent_live_signals():
    r = Rig()
    r.engine.start()
    r.bus.publish("snelheid", 10, t=1000.0)
    r.bus.publish("snelheid", 60, t=1001.0)
    r.bus.publish("snelheid", 60, t=1002.0)
    rep = r.engine.dry_run('als snelheid > 50\n  melding "x"\n')
    await r.engine.stop()
    assert rep["source"] == "recente live-signalen" and [e["text"] for e in kinds(rep, "melding")] == ["x"]


def test_invalid_text_raises_script_error():
    from autocan.script import ScriptError
    r = Rig()
    with pytest.raises(ScriptError):
        r.engine.dry_run("als <")
