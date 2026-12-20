import asyncio

import pytest

from autocan.core.model import Blocked
from autocan.script import limits as L
from helpers import Rig

pytestmark = pytest.mark.asyncio

EDGE = 'als snelheid > 50\n  melding "hoog"\nanders\n  melding "laag"\n'


async def test_edge_fires_once_then_anders():
    r = Rig()
    r.add(EDGE)
    r.set("snelheid", 10)
    await r.step()
    r.set("snelheid", 60)
    await r.step()
    r.set("snelheid", 70)
    r.clock.t += 20
    r.set("snelheid", 70)
    await r.step()
    assert r.texts() == ["hoog"]
    r.clock.t += 20
    r.set("snelheid", 20)
    await r.step()
    assert r.texts() == ["hoog", "laag"]


async def test_initial_true_needs_transition():
    r = Rig()
    r.add(EDGE)
    r.set("snelheid", 60)
    await r.step()
    await r.step(n=3)
    assert r.texts() == []


async def test_unknown_never_fires_and_warns():
    r = Rig()
    sid = r.add(EDGE)
    await r.step(n=3)
    assert r.texts() == []
    st = r.engine.status()
    assert any(w["id"] == sid and "snelheid" in w["msg"] for w in st["warnings"])


async def test_stale_does_not_fire_anders_and_true_after_gap_no_refire():
    r = Rig()
    r.add(EDGE)
    r.set("snelheid", 10)
    await r.step()
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == ["hoog"]
    r.clock.t += 5          # older than stale_after
    await r.step()
    assert r.texts() == ["hoog"]
    assert any("verouderd" in w["msg"] for w in r.engine.status()["warnings"])
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == ["hoog"]     # true -> unknown -> true is no new edge


async def test_rising_edge_across_a_gap_fires():
    r = Rig()
    r.add(EDGE)
    r.set("snelheid", 10)
    await r.step()
    r.clock.t += 10
    await r.step()
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == ["hoog"]


async def test_cooldown_stops_flapping_and_final_state_wins():
    r = Rig()
    r.add('als snelheid > 50 cooldown 10s\n  melding "hoog"\nanders\n  melding "laag"\n')
    r.set("snelheid", 10)
    await r.step()
    r.set("snelheid", 60)
    await r.step()                  # fires hoog at t0
    for v in (10, 60, 10, 60, 10):
        r.clock.t += 0.5
        r.set("snelheid", v)
        await r.step()
    assert r.texts() == ["hoog"]    # flapping suppressed
    r.clock.t += 12                 # cooldown over, condition still false -> pending fall applies
    r.set("snelheid", 10)
    await r.step()
    assert r.texts() == ["hoog", "laag"]


async def test_gedurende_requires_continuous_truth():
    r = Rig()
    r.add('als snelheid > 50 gedurende 2s\n  melding "hoog"\n')
    r.set("snelheid", 10)
    await r.step()
    r.set("snelheid", 60)
    await r.step()
    r.clock.t += 1
    r.set("snelheid", 10)
    await r.step()
    r.clock.t += 1
    r.set("snelheid", 60)
    await r.step()
    r.clock.t += 1
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == []
    r.clock.t += 1.5
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == ["hoog"]


async def test_zolang_repeats_at_interval_and_stops():
    r = Rig()
    r.add('zolang snelheid > 50 elke 2s\n  melding "x"\n')
    r.set("snelheid", 60)
    await r.step()
    assert len(r.notes) == 1
    r.set("snelheid", 60)
    await r.step(dt=1)
    assert len(r.notes) == 1
    r.set("snelheid", 60)
    await r.step(dt=1.5)
    assert len(r.notes) == 2
    r.set("snelheid", 10)
    await r.step(dt=5)
    assert len(r.notes) == 2


async def test_elke_is_a_timer():
    r = Rig()
    r.add('elke 10s\n  melding "tik"\n')
    await r.step()
    assert r.notes == []
    await r.step(dt=10)
    assert len(r.notes) == 1
    await r.step(dt=5)
    assert len(r.notes) == 1
    await r.step(dt=5)
    assert len(r.notes) == 2


async def test_foutcode_specific_and_new():
    r = Rig()
    r.add('bij foutcode P0420\n  melding "cat {foutcode}"\nbij foutcode nieuw\n  melding "nieuw {foutcode}"\n')
    r.engine.dtcs_seen(["P0420"])       # first read = baseline for 'nieuw'
    await r.step()
    assert r.texts() == ["cat P0420"]
    r.engine.dtcs_seen(["P0420", "P0171"])
    await r.step(n=2)
    assert r.texts() == ["cat P0420", "nieuw P0171"]
    r.engine.dtcs_seen(["P0420", "P0171"])
    await r.step(n=2)
    assert len(r.texts()) == 2          # already known
    r.engine.dtcs_seen(["P0171"])
    r.engine.dtcs_seen(["P0171", "P0420"])
    await r.step(n=2)
    assert "cat P0420" in r.texts()[2:] and "nieuw P0420" in r.texts()[2:]


async def test_trip_events_and_recording():
    r = Rig()
    r.add('bij start rit\n  start opname "n"\nbij einde rit\n  stop opname\n')
    r.engine.trip_started()
    await r.step()
    r.engine.trip_ended()
    await r.step()
    assert r.records == [("start", "n"), ("stop", "")]


async def test_wacht_is_non_blocking():
    r = Rig()
    r.add('bij start rit\n  wacht 5s\n  melding "later"\n')
    r.add('elke 1s\n  melding "tik"\n')
    r.engine.trip_started()
    await r.step()
    await r.step(dt=1, n=3)
    assert "later" not in r.texts() and r.texts().count("tik") >= 2    # other script kept running
    await r.step(dt=1, n=3)
    assert "later" in r.texts()


async def test_wacht_tot_times_out_and_continues_on_true():
    r = Rig()
    r.add('bij start rit\n  wacht tot snelheid > 50 max 5s\n  melding "gehaald"\n')
    r.engine.trip_started()
    await r.step()
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == ["gehaald"]
    r.notes.clear()
    r.engine.trip_started()
    r.set("snelheid", 0)
    await r.step()
    await r.step(dt=6)
    assert r.texts() == []
    assert any("niet op tijd" in w["msg"] for w in r.engine.status()["warnings"])


async def test_max_per_minute_cap():
    r = Rig()
    r.add('max per minuut 3\nzolang snelheid > 0 elke 1s\n  melding "x"\n')
    for _ in range(10):
        r.set("snelheid", 5)
        await r.step(dt=1.1)
    assert len(r.notes) == 3
    assert any("per minuut" in w["msg"] for w in r.engine.status()["warnings"])
    r.clock.t += 61
    r.set("snelheid", 5)
    await r.step()
    assert len(r.notes) == 4


async def test_doe_goes_through_guard_then_send():
    r = Rig()
    r.add('als snelheid < 5\n  doe spiegels_omlaag\n')
    r.set("snelheid", 20)
    await r.step()
    r.set("snelheid", 1)
    await r.step(n=2)
    assert r.sent == ["spiegels_omlaag"] and r.guard.checked == ["spiegels_omlaag"]


async def test_blocked_stops_the_run():
    r = Rig()
    r.guard.block = "Snelheid onbekend."
    r.add('als snelheid < 5\n  doe spiegels_omlaag\n  melding "gedaan"\n')
    r.set("snelheid", 20)
    await r.step()
    r.set("snelheid", 1)
    await r.step(n=2)
    assert r.sent == [] and r.texts() == []
    assert any("Snelheid onbekend" in w["msg"] for w in r.engine.status()["warnings"])
    assert any(e["kind"] == "geweigerd" for e in r.engine.log_entries())


async def test_unlearned_action_refused():
    r = Rig()
    r.add('als snelheid < 5\n  doe bestaat_niet\n')
    r.set("snelheid", 20)
    await r.step()
    r.set("snelheid", 1)
    await r.step(n=2)
    assert r.sent == [] and r.guard.checked == []
    assert any("niet geleerd" in e["text"] for e in r.engine.log_entries())


async def test_guard_exception_fails_closed():
    r = Rig()
    def boom(action):
        raise RuntimeError("stuk")
    r.guard.check_action_send = boom
    r.add('als snelheid < 5\n  doe spiegels_omlaag\n')
    r.set("snelheid", 20)
    await r.step()
    r.set("snelheid", 1)
    await r.step(n=2)
    assert r.sent == []
    assert any("beveiliging" in e["text"] for e in r.engine.log_entries())


async def test_no_guard_refuses():
    r = Rig()
    r.engine.guard = None
    r.add('als snelheid < 5\n  doe spiegels_omlaag\n')
    r.set("snelheid", 20)
    await r.step()
    r.set("snelheid", 1)
    await r.step(n=2)
    assert r.sent == []


async def test_engine_wide_doe_cap():
    r = Rig()
    L_before = L.ENGINE_DOE_PER_MINUTE
    assert L_before == 20
    r.add('max per minuut 60\nzolang snelheid > 0 elke 1s\n  doe spiegels_omlaag\n')
    r.add('max per minuut 60\nzolang snelheid > 0 elke 1s\n  doe spiegels_terug\n')
    for _ in range(30):
        r.set("snelheid", 5)
        await r.step(dt=1.01)
    assert len(r.sent) == 20


async def test_estop_blocks_everything_and_cancels_runs():
    r = Rig()
    r.add('als snelheid > 50\n  melding "hoog"\n')
    r.add('bij start rit\n  wacht 5s\n  melding "later"\n')
    r.engine.trip_started()
    await r.step()
    assert r.engine.status()["active_runs"] == 1
    r.engine.estop("test")
    assert r.guard.estop and r.engine.status()["estop"] and r.engine.status()["active_runs"] == 0
    r.set("snelheid", 10)
    await r.step()
    r.set("snelheid", 60)
    await r.step(dt=10)
    assert r.texts() == []
    with pytest.raises(Blocked):
        r.engine.release_estop()
    r.engine.release_estop(confirm=True)
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == []      # state is fresh; a true at release is no edge
    r.set("snelheid", 10)
    await r.step()
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == ["hoog"]


async def test_estop_set_elsewhere_is_honoured():
    r = Rig()
    r.add('elke 1s\n  melding "tik"\n')
    r.guard.estop = True
    await r.step(dt=2, n=2)
    assert r.notes == []


async def test_error_isolation_one_script_faults_others_run(monkeypatch):
    r = Rig()
    bad = r.add('elke 1s\n  melding "a"\n')
    r.add('elke 1s\n  melding "b"\n')
    rt = r.engine._runtimes[bad]
    def boom(*a):
        raise RuntimeError("kapot")
    monkeypatch.setattr(rt, "_exec", boom)
    await r.step()
    await r.step(dt=1.2, n=3)
    assert "b" in r.texts()
    st = r.engine.get(bad)
    assert st["running"] is False and st["fault"]
    assert r.engine.status()["warnings"]


async def test_notify_exception_does_not_crash():
    r = Rig()
    def boom(*a):
        raise RuntimeError("ui stuk")
    r.engine.notify = boom
    r.add('elke 1s\n  melding "a"\n')
    await r.step()
    await r.step(dt=1.2)
    assert any(e["kind"] == "fout" for e in r.engine.log_entries())


async def test_action_timeout(monkeypatch):
    monkeypatch.setattr(L, "ACTION_TIMEOUT", 0.05)
    r = Rig()
    async def hang(action):
        await asyncio.sleep(30)
    r.engine.actions.send = hang
    r.add('als snelheid < 5\n  doe spiegels_omlaag\n  melding "na"\n')
    r.set("snelheid", 20)
    await r.step()
    r.set("snelheid", 1)
    await r.step()
    await asyncio.sleep(0.15)
    await r.step()
    assert r.texts() == []          # failed send stops the run
    assert any("antwoord" in w["msg"] for w in r.engine.status()["warnings"])


async def test_stop_cancels_pending_sends():
    r = Rig()
    started = asyncio.Event()
    cancelled = []
    async def hang(action):
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
    r.engine.actions.send = hang
    r.engine.start()
    r.add('als snelheid < 5\n  doe spiegels_omlaag\n')
    r.set("snelheid", 20)
    await r.step()
    r.set("snelheid", 1)
    await r.step()
    await asyncio.wait_for(started.wait(), 1)
    await asyncio.wait_for(r.engine.stop(), 3)
    assert cancelled == [True]


async def test_real_loop_ticks_and_stops():
    r = Rig()
    r.engine.tick_s = 0.01
    r.clock = None
    import time
    r.engine.clock = time.time
    r.engine.start()
    r.add('als snelheid > 50\n  melding "hoog"\n')
    r.bus.publish("speed", 10)
    await asyncio.sleep(0.05)
    r.bus.publish("speed", 60)
    await asyncio.sleep(0.05)
    await asyncio.wait_for(r.engine.stop(), 2)
    assert r.texts() == ["hoog"]
    assert r.engine.status()["running"] is False


async def test_kleene_logic_and_unknown_arithmetic():
    r = Rig()
    r.add('als achteruit of snelheid > 50\n  melding "of"\n')
    r.add('als achteruit en snelheid > 50\n  melding "en"\n')
    r.set("achteruit", False)
    r.set("snelheid", 10)
    await r.step()
    r.clock.t += 5                  # achteruit goes stale, snelheid does not
    r.set("snelheid", 60)
    await r.step()
    assert r.texts() == ["of"]      # snelheid true decides 'of'; 'en' stays unknown


async def test_division_by_zero_is_unknown():
    r = Rig()
    r.add('als snelheid / 0 > 1\n  melding "x"\n')
    r.set("snelheid", 10)
    await r.step(n=2)
    assert r.notes == []
    assert any("nul" in w["msg"] for w in r.engine.status()["warnings"])


async def test_type_mix_is_unknown():
    r = Rig()
    r.add('als versnelling > 2\n  melding "x"\n')
    r.set("versnelling", "R")
    await r.step(n=2)
    assert r.notes == []
    assert any("mengt" in w["msg"] for w in r.engine.status()["warnings"])


async def test_gem_window_needs_data():
    r = Rig()
    r.add('als gem(snelheid, 10s) > 50\n  melding "x"\n')
    r.set("snelheid", 100)
    await r.step(n=2)
    assert r.notes == []
    assert any("weinig" in w["msg"] for w in r.engine.status()["warnings"])
    for _ in range(12):
        r.set("snelheid", 10)
        await r.step(dt=1)
    for _ in range(12):
        r.set("snelheid", 100)
        await r.step(dt=1)
    assert r.texts() == ["x"]


async def test_verschil_and_min_max_window():
    r = Rig()
    r.add('als verschil(toerental, 10s) > 1000\n  melding "stijgt"\n')
    r.add('als max(toerental, 10s) > 6000\n  melding "hoog"\n')
    for v in [1000] * 8:
        r.set("toerental", v)
        await r.step(dt=1)
    for v in [2000, 4000, 7000]:
        r.set("toerental", v)
        await r.step(dt=1)
    assert sorted(r.texts()) == ["hoog", "stijgt"]


async def test_tijd_sinds_and_bekend():
    r = Rig()
    r.add('als tijd_sinds(achteruit) > 5\n  melding "al even"\n')
    r.add('als niet bekend(snelheid)\n  melding "weg"\n')
    r.set("achteruit", True)
    r.set("snelheid", 5)
    await r.step()
    r.set("achteruit", False)
    r.set("snelheid", 5)
    await r.step(dt=2)
    assert r.notes == []
    r.set("achteruit", False)
    r.set("snelheid", 5)
    await r.step(dt=5)
    assert "al even" in r.texts()
    r.clock.t += 10
    await r.step()
    assert "weg" in r.texts()


async def test_variables_and_interpolation():
    r = Rig()
    r.add('bij start rit\n  zet n = 2\n  zet n = n * 21\n  melding "n={n} v={snelheid} a={afgerond(10 / 3, 1)}"\n')
    r.set("snelheid", 12.5)
    r.engine.trip_started()
    await r.step()
    assert r.texts() == ["n=42 v=12.5 a=3.3"]


async def test_unknown_in_text_says_onbekend():
    r = Rig()
    r.add('bij start rit\n  melding "v={snelheid}"\n')
    r.engine.trip_started()
    await r.step()
    assert r.texts() == ["v=onbekend"]


async def test_nested_als_on_unknown_runs_neither_branch():
    r = Rig()
    r.add('bij start rit\n  als snelheid > 5\n    melding "ja"\n  anders\n    melding "nee"\n  melding "klaar"\n')
    r.engine.trip_started()
    await r.step()
    assert r.texts() == ["klaar"]


async def test_lees_calls_port_with_pid():
    r = Rig()
    r.add('bij start rit\n  lees toerental\n  vraag 0x0D\n')
    r.engine.trip_started()
    await r.step(n=3)
    assert r.reads == [0x0C, 0x0D]


async def test_markeer_records_rendered_text():
    r = Rig()
    r.add('bij start rit\n  markeer "punt {1 + 1}"\n')
    r.engine.trip_started()
    await r.step()
    assert r.records == [("mark", "punt 2")]


async def test_async_record_is_awaited():
    r = Rig()
    done = []
    async def rec(op, note):
        done.append(op)
    r.engine.record = rec
    r.add('bij start rit\n  start opname\n')
    r.engine.trip_started()
    await r.step(n=2)
    assert done == ["start"]


async def test_update_replaces_running_script():
    r = Rig()
    sid = r.add('elke 1s\n  melding "oud"\n')
    await r.step()
    r.engine.update(sid, 'elke 1s\n  melding "nieuw"\n')
    await r.step()
    await r.step(dt=1.2)
    assert r.texts() == ["nieuw"]


async def test_disable_stops_script():
    r = Rig()
    sid = r.add('elke 1s\n  melding "x"\n')
    await r.step()
    r.engine.disable(sid)
    await r.step(dt=3)
    assert r.notes == [] and r.engine.get(sid)["running"] is False


async def test_new_scripts_start_disabled():
    r = Rig()
    info = r.engine.create('elke 1s\n  melding "x"\n')
    assert info["enabled"] is False and info["running"] is False


async def test_status_lists_only_scripts_that_can_act():
    """The web Noodstop shows only while a script can act on the car (a `doe` step); warn-only scripts must not raise it."""
    r = Rig()
    warn = r.add(EDGE)
    act = r.add('als snelheid < 5\n  doe spiegels_omlaag\n')
    st = r.engine.status()
    assert sorted(st["enabled"]) == sorted([warn, act])
    assert st["enabled_actions"] == [act]
