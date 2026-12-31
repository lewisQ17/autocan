"""v8: new statements of the script language."""
from __future__ import annotations

import pytest
from rig import Car

from autocan.script.builtins import crc8
from autocan.script.errors import ScriptError
from autocan.script.fmt import format_script
from autocan.script.parser import parse

FULL = '''script "Alles"
onthoud ritten = 0
onthoud laatste = [1, 2]

functie dubbel(x)
  geef x * 2

functie meld(n)
  melding "n is {n}"

bij start rit
  zet ritten = ritten + 1
  herhaal 3 keer met i
    roep meld(dubbel(i))
  lees uds 0x7E0 "22 F1 90" als antwoord
  lees obd koelvloeistof als temp
  lees foutcodes als codes
  log "{antwoord[0]} {temp} {codes[0]} {crc8(antwoord)} {samen(laatste, \\"-\\")}"
  zeg "Klaar {ritten}"
  publiceer ritten_nu = ritten "x"
  schrijf "rit" ritten, "=1+1"
  start timer na_start 2s

bij timer na_start
  melding "timer"

bij bericht 0x123 bus 1
  log "{data[1]} {lengte} {bit(data[0], 3)} {xor(data)} {som(data)}"

bij verandering versnelling
  log "{vorige}>{waarde}"

bij motor start
  log "motor aan"

bij motor stop
  log "motor uit"

bij verbonden
  log "verbonden"

bij toets "m"
  log "toets"

bij tijd 07:30
  log "halfacht"

bij schuif "Grens" van 0 tot 10 stap 2
  log "schuif {waarde} {schuif(\\"Grens\\")}"

bij schakelaar "Aan"
  log "schakelaar {waarde}"

bij knop "Druk"
  log "knop"
'''


def test_parse_format_and_validate_everything():
    car = Car()
    result = car.engine.validate(FULL)
    assert result["ok"], result
    formatted = format_script(FULL)
    assert "bij tijd 07:30" in formatted and "[1, 2]" in formatted and "antwoord[0]" in formatted
    assert format_script(formatted) == formatted
    parse(formatted)


@pytest.mark.parametrize("bad, word", [
    ('functie f(x)\n  geef f(x)\nelke 1s\n  log "{f(1)}"\n', "zichzelf"),
    ('functie f()\n  melding "x"\nelke 1s\n  log "{f()}"\n', "meer dan rekenen"),
    ('elke 1s\n  roep niets()\n', "ken ik niet"),
    ('functie f(a)\n  geef a\nelke 1s\n  log "{f(1, 2)}"\n', "verwacht"),
    ('elke 1s\n  geef 1\n', "functie"),
    ('elke 1s\n  verwacht snelheid > 1 binnen 1s\n', "test"),
    ('elke 1s\n  herhaal 1000 keer\n    log "x"\n', "hoogstens"),
    ('elke 1s\n  lees uds 0x7E0 "2E F1 90 00" als x\n', "veranderen"),
    ('elke 1s\n  lees uds 0x7E0 "11 01" als x\n', "veranderen"),
    ('elke 1s\n  zet x = lengte(1, 2)\n', "lengte"),
])
def test_refused(bad, word):
    with pytest.raises(ScriptError) as e:
        parse(bad)
    assert word in " ".join(d.msg for d in e.value.errors), e.value.errors


def test_new_words_stay_usable_as_names():
    parse('elke 1s\n  zet keer = 1\n  zet bericht = keer + 1\n  log "{bericht}"\n')


def test_crc8_is_sae_j1850():
    assert crc8(tuple(b"123456789")) == 0x4B


async def test_events_values_and_outputs(tmp_path):
    car = Car(tmp_path)
    car.set("koelvloeistof", 20)
    car.set("versnelling", 1)
    car.set("toerental", 0)
    sid = car.add(FULL)
    await car.run(0.3)
    car.engine.trip_started()
    car.engine.link("verbonden")
    car.set("versnelling", 2)
    car.set("toerental", 900)
    assert car.engine.key("M") == 1
    car.engine.on_frame(type("F", (), {"arb_id": 0x123, "bus": 1, "data": b"\x08\x05"})())
    car.engine.on_frame(type("F", (), {"arb_id": 0x123, "bus": 0, "data": b"\x00\x00"})())
    await car.run(1.0)
    car.set("versnelling", 2)
    car.set("toerental", 0)
    await car.run(2.0)
    log = car.logged("log")
    assert car.texts().count("Alles: n is 0") == 0          # label comes from the notify port
    assert [t for t in car.texts() if t.startswith("n is")] == ["n is 0", "n is 2", "n is 4"]
    crc = int(crc8(tuple(b"\x62\xf1\x90AB")))
    assert f"98 88 P0420 {crc} 1-2" in log, log
    assert "5 2 ja 13 13" in log and len([x for x in log if x.startswith("5 2")]) == 1
    assert "1>2" in log and "motor aan" in log and "motor uit" in log and "verbonden" in log and "toets" in log
    assert "timer" in car.texts()
    assert car.said == ["Klaar 1"]
    assert car.bus.get("script.ritten_nu").value == 1
    csv = car.engine.outputs.read(sid, "rit.csv")
    assert ",1,'=1+1" in csv                                 # no spreadsheet formulas
    assert car.asked[0] == ("uds", 0x7E0, None, "22 F1 90")

    # kept values survive a restart and can be reset
    again = Car(tmp_path)
    assert again.engine.values_of(sid)["kept"]["ritten"] == "1"
    assert again.engine.reset_values(sid)["kept"]["ritten"] == "0"


async def test_timer_cancel_and_time_of_day(tmp_path):
    import time
    car = Car()
    car.clock.t = time.mktime((2026, 3, 2, 7, 29, 59, 0, 0, -1))
    car.add('bij toets "a"\n  start timer t 1s\nbij toets "b"\n  stop timer t\nbij timer t\n  log "af"\nbij tijd 07:30\n  log "tijd"\n')
    car.engine.key("a")
    await car.run(0.2)
    car.engine.key("b")
    await car.run(3.0)
    assert car.logged("log") == ["tijd"]
    car.engine.key("a")
    await car.run(1.5)
    assert car.logged("log") == ["tijd", "af"]


async def test_tiles(tmp_path):
    car = Car(tmp_path)
    sid = car.add(FULL.replace("bij start rit", "bij einde rit"))
    kinds = {c["name"]: c for c in car.engine.controls()}
    assert kinds["Grens"]["value"] == 0 and kinds["Aan"]["value"] is False and kinds["Druk"]["kind"] == "knop"
    car.engine.control(sid, "schuif", "Grens", 99)
    car.engine.control(sid, "schakelaar", "Aan", True)
    car.engine.control(sid, "knop", "Druk")
    await car.run(0.5)
    assert {"schuif 10 10", "schakelaar ja", "knop"} <= set(car.logged("log"))
    assert Car(tmp_path).engine.values.tiles(sid) == {"schuif:Grens": 10.0, "schakelaar:Aan": True}


def test_csv_is_capped(tmp_path, monkeypatch):
    from autocan.script import limits
    from autocan.script.state import Outputs
    from autocan.session.errors import BadRequest
    monkeypatch.setattr(limits, "MAX_CSV_BYTES", 60)
    out = Outputs(tmp_path)
    out.append("s", "a", (1,), 0)
    with pytest.raises(BadRequest):
        for _ in range(5):
            out.append("s", "a", (1,), 0)
    for name in "bcde":
        out.append("s", name, (1,), 0)
    with pytest.raises(BadRequest):
        out.append("s", "f", (1,), 0)


async def test_stuur_needs_approval_of_this_exact_text():
    car = Car()
    text = 'bij toets "a"\n  stuur bericht 0x123 [1, 2, 0x10] bus 1\n'
    sid = car.add(text)
    car.engine.key("a")
    await car.run(0.3)
    assert car.frames == [] and any("goedgekeurd" in x for x in car.logged("geweigerd"))
    from autocan.script.state import text_hash
    from autocan.session.errors import BadRequest
    with pytest.raises(BadRequest):
        car.engine.approve(sid, text_hash(text + " "))
    assert car.engine.approve(sid, text_hash(text))["approved"]
    car.clock.t += 10
    car.engine.key("a")
    await car.run(0.3)
    assert car.frames == [(0x123, b"\x01\x02\x10", 1, False, False)]
    car.engine.update(sid, text + "# veranderd\n")
    car.engine.update(sid, text)                      # even back to the old text the approval is gone
    assert not car.engine.get(sid)["approved"]
    car.clock.t += 10
    car.engine.key("a")
    await car.run(0.3)
    assert len(car.frames) == 1


async def test_test_sequence_report():
    car = Car()
    car.set("toerental", 0)
    sid = car.add('test "start"\n  verwacht toerental > 500 binnen 2s "Motor loopt"\n'
                  '  verwacht bericht 0x200 binnen 1s\n  verwacht snelheid > 10 binnen 1s\n', enabled=False)
    car.engine.run_test(sid, "start")
    await car.run(0.5)
    car.set("toerental", 900)
    await car.run(0.2)
    car.engine.on_frame(type("F", (), {"arb_id": 0x200, "bus": 0, "data": b"\x01"})())
    await car.run(3.0)
    report = car.engine.test_report(sid)
    assert report["running"] is False and report["passed"] is False
    assert [r["ok"] for r in report["results"]] == [True, True, False]
    assert report["results"][0]["what"] == "Motor loopt" and report["results"][0]["after_s"] >= 0.4


def test_debugger_stops_at_a_line_and_steps():
    from autocan.script.dryrun import DryRun
    script = parse('bij start rit\n  zet a = 1\n  zet a = a + 1\n  log "{a}"\n')
    events = [{"t": 0.0, "event": "start_rit"}, {"t": 1.0, "key": "speed", "value": 0}]
    run = DryRun(script, events, breakpoints=[3])
    assert run.go() == 3 and run.rt.debug_state()["a"] == "1"
    assert run.go(stepping=True) == 4 and run.rt.debug_state()["a"] == "2"
    assert run.go() is None and run.done
    assert [e["text"] for e in run.report()["entries"] if e["kind"] == "log"] == ["2"]


async def test_odd_start_value_and_test_run_keeps_nothing(tmp_path):
    car = Car(tmp_path)
    sid = car.add('onthoud x = -"a"\nonthoud n = 0\ntest "t"\n  zet n = n + 1\n  verwacht n == 1 binnen 1s\n'
                  'elke 1s\n  log "{n}"\n')
    car.engine.run_test(sid, "t")
    await car.run(0.5)
    assert car.engine.test_report(sid)["passed"] is True
    assert car.engine.values.values(sid) == {}
