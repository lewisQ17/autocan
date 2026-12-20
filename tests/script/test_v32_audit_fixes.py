"""Fixes found by auditing the script library against every simulated car (v3.2)."""
import logging

from autocan.script.names import canonical, pid_key_of, resolve_pid, signal_names, subkey_pids
from autocan.session.errors import BadRequest
from helpers import Rig


async def test_a_mark_without_a_running_recording_lands_in_the_script_log_and_the_script_goes_on(caplog):
    """Before: BadRequest('Er loopt geen opname.') was logged with a traceback and the moment was lost silently."""
    r = Rig()

    def no_recording(op, note):
        raise BadRequest("Er loopt geen opname.")
    r.engine.record = no_recording
    r.add('bij start rit\n  markeer "punt"\n  melding "daarna"\n')
    with caplog.at_level(logging.ERROR, logger="autocan.script.engine"):
        r.engine.trip_started()
        await r.step(n=3)
    assert r.notes and r.notes[-1][1] == "daarna"                      # the script was not stopped by the missing recording
    entries = [e for e in r.engine.log_entries(50) if e.get("kind") == "markeer"]
    assert entries and "niet in een opname" in entries[0]["text"] and "punt" in entries[0]["text"]
    assert not [rec for rec in caplog.records if rec.exc_info]         # and no traceback in the app log


async def test_other_recording_failures_still_stop_the_script_with_a_plain_error():
    r = Rig()

    def broken(op, note):
        raise BadRequest("De schijf is vol.")
    r.engine.record = broken
    r.add('bij start rit\n  start opname "x"\n  melding "daarna"\n')
    r.engine.trip_started()
    await r.step(n=3)
    assert any(e.get("kind") == "fout" and "schijf" in e["text"] for e in r.engine.log_entries(50))


def test_sub_values_of_a_pid_are_known_names_and_resolve_to_their_pid():
    """`mil`, `dtc_count` come from PID 01 and `def_level` from PID 9B: a script that reads them must get them polled."""
    assert subkey_pids()["mil"] == 0x01 and subkey_pids()["def_level"] == 0x9B
    assert resolve_pid("motorlampje") == 0x01 and resolve_pid("adblue") == 0x9B and resolve_pid("snelheid") == 0x0D
    assert pid_key_of("def_level") == "def_sensor" and pid_key_of("speed") == "speed" and pid_key_of("niet_bestaand") is None
    assert {"mil", "def_level", "runtime_0"} <= signal_names()
    assert canonical("hybride_accu") == "hybrid_batt_life" and resolve_pid("hybride_accu") == 0x5B


def test_a_primary_pid_key_always_wins_over_a_sub_value_of_another_pid():
    assert resolve_pid("maf") == 0x10 and resolve_pid("coolant_temp") == 0x05          # also published by 0x66 / 0x67 as sub-values


# ---- a car that reports often still gets its long averages (final review) ------------------------------------------------
def test_a_fast_signal_still_covers_the_longest_window():
    from autocan.script import limits as L
    from autocan.script.interp import SignalHistory
    h = SignalHistory()
    h.watch(["verbruik"])
    t = 1000.0
    for i in range(int(L.MAX_WINDOW * 20)):                 # 20 per second for the longest window: far more than the buffer holds
        h.add("verbruik", t + i * 0.05, 7.0)
    now = t + L.MAX_WINDOW * 20 * 0.05
    pts = h.samples("verbruik", now - L.MAX_WINDOW)
    assert len(pts) <= L.HISTORY_SAMPLES
    assert pts[-1][0] - pts[0][0] >= L.MAX_WINDOW - 5, "the buffer must span the whole window, or gem(x, 10m) never has enough data"


def test_the_waiting_messages_are_plain_dutch():
    import inspect
    from autocan.script import interp
    warn_lines = [ln for ln in inspect.getsource(interp).splitlines() if "self.warn(" in ln and ln.strip().startswith("self.warn(f")]
    assert warn_lines and not [ln for ln in warn_lines if "Signaal" in ln or "wordt het wel uitgelezen" in ln]
    assert any("Even geduld" in ln for ln in warn_lines)
