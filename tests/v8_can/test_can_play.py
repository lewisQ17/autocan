"""Playing a recording onto the bus, random messages (simulator only) and narrowing down to the one message that does it."""
from __future__ import annotations

import asyncio

import pytest

from autocan.can.area import write_recording
from autocan.can.fuzz import byte_ranges
from autocan.core.model import CanFrame
from autocan.session.errors import BadRequest
from can_helpers import MIRROR, area, as_real_car, call, connect, sent, sess, until

UP = bytes.fromhex("05000000")          # SW_SELECT 1, SW_DIR 1: the simulated left mirror moves


def recording(n=40, gap=0.01, special=None) -> str:
    fs = []
    for i in range(n):
        arb = (0x3C1, 0x3E8, 0x1F6)[i % 3]                  # two comfort ids and a drive-critical one
        fs.append(CanFrame(arb, bytes([i]), ts=5000 + i * gap, bus=1))
    if special is not None:
        fs[special] = CanFrame(MIRROR, UP, ts=5000 + special * gap, bus=1)
    fs.append(CanFrame(0x7E0, bytes.fromhex("0414ffffff"), ts=5000 + n * gap, bus=0))       # clears fault codes: never from here
    fs.append(CanFrame(0x100, b"", ts=5000 + n * gap, bus=0, error=True))
    return write_recording(fs, "proef", None)


async def done(c, key):
    async def look():
        s = (await call(c, "GET", "/state"))[key]
        return s if s and s["state"] != "running" else None
    return await until(look)


async def test_dry_run_counts_and_sends_nothing(client):
    await connect(client)
    name = recording()
    p = await call(client, "POST", "/play/check", {"name": name})
    assert p["total"] == 42 and p["chosen"] == 41 and p["will_send"] == 27 and p["refused_total"] == 14
    why = {r["id"]: r["reason"] for r in p["refused"]}
    assert "rijkritisch" in why[0x1F6] and "14" in why[0x7E0]
    assert p["simulation"] and not p["stretched"] and {i["id"] for i in p["ids"]} == {0x3C1, 0x3E8, 0x1F6, 0x7E0}
    assert not sent(client)
    p = await call(client, "POST", "/play/check", {"name": name, "ids": "3C1", "from_s": 0.1, "to_s": 0.2})
    assert p["chosen"] == p["will_send"] == 3
    await call(client, "POST", "/play/check", {"name": "../settings.json"}, status=400)
    await call(client, "POST", "/play/check", {"name": name, "from_s": 3, "to_s": 1}, status=400)


async def test_play_sends_only_what_was_chosen_in_order(client):
    await connect(client)
    await call(client, "POST", "/play/start", {"name": recording(), "ids": "3C1, 3E8"})
    st = await done(client, "play")
    assert st["state"] == "done" and st["sent"] == st["total"] == 27
    data = [f.data[0] for f in sent(client)]
    assert data == [i for i in range(40) if i % 3 != 2]
    t = [f.ts for f in sent(client)]
    assert 0.3 < t[-1] - t[0] < 0.8                          # the rhythm of the recording
    await call(client, "POST", "/play/start", {"name": recording(), "ids": "1F6"}, status=400)


async def test_play_stops_with_the_noodstop_and_one_thing_at_a_time(client):
    await connect(client)
    name = recording(200, gap=0.05)
    await call(client, "POST", "/play/start", {"name": name})
    out = await call(client, "POST", "/fuzz/start", {"id_from": 0x100, "id_to": 0x110, "bytes": "00"}, status=400)
    assert "loopt al" in out["error"]
    await until(lambda: len(sent(client)) > 2)
    await call(client, "POST", "/api/scripts/estop", {})
    st = await done(client, "play")
    assert st["state"] in ("stopped", "refused") and "noodstop" in st["reason"]
    n = len(sent(client))
    await asyncio.sleep(0.15)
    assert len(sent(client)) == n


async def test_on_a_real_car_the_recording_is_stretched_not_the_rules(client):
    await connect(client)
    as_real_car(client)
    p = await call(client, "POST", "/play/check", {"name": recording(), "ids": "3C1"})
    assert p["stretched"] and p["seconds"] == pytest.approx(13 * 0.53, abs=0.2) and not p["simulation"]
    fast = await call(client, "POST", "/play/check", {"name": recording(), "ids": "3C1", "bus": 0})
    assert fast["will_send"] == 0 and "comfortbus" in fast["refused"][0]["reason"]
    await call(client, "POST", "/play/start", {"name": recording(), "ids": "3C1", "to_s": 0.1})
    st = await done(client, "play")
    assert st["state"] == "done" and st["sent"] == 4                    # 2 a second: the guard never had to refuse


# ---- random messages ------------------------------------------------------------------------------------
def test_byte_ranges():
    assert byte_ranges("00-0F 10 ??") == [(0, 15), (16, 16), (0, 255)]
    for bad in ("", "00 " * 9, "zz", "100", None):
        with pytest.raises(BadRequest):
            byte_ranges(bad)


async def test_random_messages_stay_in_their_ranges_and_are_logged(client):
    await connect(client)
    body = {"id_from": 0x1F0, "id_to": 0x1FF, "bus": 1, "bytes": "00-0F 10 ??", "rate": 200, "count": 60, "seed": 5}
    await call(client, "POST", "/fuzz/start", body)
    st = await done(client, "fuzz")
    assert st["state"] == "done" and st["sent"] == 60
    out = sent(client)
    g = sess(client).guard
    assert len(out) == 60 and all(0x1F0 <= f.arb_id <= 0x1FF and f.data[0] <= 15 and f.data[1] == 16 and len(f.data) == 3 for f in out)
    assert not [f for f in out if g.is_critical_id(f.arb_id, 1)]          # 1F6 is in the range and never leaves
    log = (await call(client, "GET", "/fuzz/log?limit=60"))["frames"]
    assert [(x["id"], x["d"]) for x in log] == [(f.arb_id, f.data.hex()) for f in out]
    saved = await call(client, "POST", "/fuzz/save", {})
    assert saved["frames"] == 60
    await call(client, "POST", "/fuzz/start", {**body, "count": 5})        # the same seed = the same messages
    await done(client, "fuzz")
    assert [f.data for f in sent(client)[60:]] == [f.data for f in out[:5]]


async def test_random_messages_refuse_on_a_real_car_at_the_start_and_halfway(client):
    await connect(client)
    body = {"id_from": 0x100, "id_to": 0x110, "bus": 1, "bytes": "??", "rate": 50, "count": 500}
    await call(client, "POST", "/fuzz/start", {**body, "id_from": 0x1F6, "id_to": 0x1F6}, status=403)
    await call(client, "POST", "/fuzz/start", body)
    await until(lambda: len(sent(client)) > 3)
    as_real_car(client)
    st = await done(client, "fuzz")
    assert st["state"] == "refused" and "simulator" in st["reason"]
    n = len(sent(client))
    await call(client, "POST", "/fuzz/start", body, status=403)
    assert len(sent(client)) == n


# ---- narrowing down -------------------------------------------------------------------------------------
@pytest.mark.parametrize("special", [0, 17, 39])
async def test_bisect_finds_the_one_message(client, special):
    await connect(client)
    body = sess(client).conn.adapter.car.body
    seen = body.accepted
    st = await call(client, "POST", "/bisect/start", {"name": recording(special=special, gap=0.001)})
    for _ in range(12):
        st = await until(lambda: _phase(client))
        if st["phase"] == "found":
            break
        happened, seen = body.accepted > seen, body.accepted
        await call(client, "POST", "/bisect/answer", {"happened": happened})
    assert st["phase"] == "found" and st["found"]["id"] == MIRROR and st["found"]["d"] == UP.hex() and st["round"] <= 9


async def _phase(client):
    b = (await call(client, "GET", "/state"))["bisect"]
    return b if b["phase"] != "send" else None


async def test_bisect_never_calls_an_untested_message_the_answer(client):
    await connect(client)
    await call(client, "POST", "/bisect/start", {"name": recording(gap=0.001), "ids": "3C1", "to_s": 0.007})
    for i in range(6):
        st = await until(lambda: _phase(client))
        if st["phase"] != "ask":
            break
        await call(client, "POST", "/bisect/answer", {"happened": i == 0})       # all together it works, no half does
    assert st["phase"] == "lost" and st["found"] is None and st["can_undo"]
    await call(client, "POST", "/bisect/undo", {})
    st = (await call(client, "GET", "/state"))["bisect"]
    assert st["phase"] == "ask" and st["testing"] == 1
    n = len(sent(client))
    await call(client, "POST", "/bisect/again", {})
    await until(lambda: len(sent(client)) == n + 1)
    await until(lambda: _phase(client))
    await call(client, "POST", "/bisect/stop", {})
    assert (await call(client, "GET", "/state"))["bisect"]["phase"] == "stopped"


async def test_bisect_from_random_messages_and_refusal_half_way(client):
    await connect(client)
    await call(client, "POST", "/bisect/start", {"source": "fuzz"}, status=400)
    await call(client, "POST", "/fuzz/start", {"id_from": 0x100, "id_to": 0x110, "bus": 1, "bytes": "??", "rate": 500, "count": 8})
    await done(client, "fuzz")
    await call(client, "POST", "/bisect/start", {"source": "fuzz"})
    st = await until(lambda: _phase(client))
    assert st["phase"] == "ask" and st["total"] == 8
    await call(client, "PUT", "/api/settings", {"allow_send": False})
    await call(client, "POST", "/bisect/answer", {"happened": True}, status=403)
    assert area(client).bisect.phase == "ask"                            # the answer is not lost


# ---- findings of the safety review (31 Dec 2026) ----------------------------------------------------------
async def test_random_messages_made_on_the_simulator_never_play_on_a_real_car(client):
    await connect(client)
    await call(client, "POST", "/fuzz/start", {"id_from": 0x100, "id_to": 0x110, "bus": 1, "bytes": "??", "rate": 500, "count": 8})
    await done(client, "fuzz")
    as_real_car(client)
    n = len(sent(client))
    for path in ("/play/start", "/bisect/start"):
        out = await call(client, "POST", path, {"source": "fuzz"}, status=403)
        assert "simulator" in out["error"]
    assert len(sent(client)) == n


async def test_narrowing_down_ends_when_another_connection_is_made(client):
    await connect(client)
    await call(client, "POST", "/fuzz/start", {"id_from": 0x100, "id_to": 0x110, "bus": 1, "bytes": "??", "rate": 500, "count": 8})
    await done(client, "fuzz")
    await call(client, "POST", "/bisect/start", {"source": "fuzz"})
    await until(lambda: area(client).bisect.phase == "ask")
    await call(client, "POST", "/api/disconnect", {})
    await connect(client)
    n = len(sent(client))
    out = await call(client, "POST", "/bisect/answer", {"happened": True}, status=403)
    assert "veranderd" in out["error"] and area(client).bisect.phase == "stopped" and len(sent(client)) == n


async def test_session_changes_never_leave_from_the_send_screen(client):
    await connect(client)
    sender = area(client).sender
    for arb, ext, data in ((0x7DF, False, "021003"), (0x7DF, False, "023E80"), (0x7DF, False, "0104"), (0x7E0, False, "021003"),
                           (0x18DB33F1, True, "021003"), (0x18DA10F1, True, "021002")):
        assert sender.problem(arb, ext, 0, bytes.fromhex(data)), (hex(arb), data)
    assert sender.problem(0x7DF, False, 0, bytes.fromhex("02010C")) is None            # an ordinary OBD question still may
