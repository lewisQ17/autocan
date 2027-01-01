"""The send list: modes, counters and checksums, DBC encoding, saved lists, and that every frame meets the guard again."""
from __future__ import annotations

import asyncio
import time

import pytest

from autocan.can.sendlist import CHECKSUMS, parse_row
from autocan.core.model import Blocked
from autocan.session.errors import BadRequest
from autocan.session.guard import simulator_traffic
from can_helpers import MIRROR, area, as_real_car, call, connect, row, sent, sess, until


async def state(c, ident="r1"):
    return (await call(c, "GET", "/state"))["rows"].get(ident)


async def ended(c, ident="r1", timeout=5.0):
    async def look():
        s = await state(c, ident)
        return s if s and s["state"] != "running" else None
    return await until(look, timeout)


# ---- bytes ------------------------------------------------------------------------------------------
def test_checksums_match_their_published_check_values():
    msg = b"123456789"
    fn = {k: (lambda d, v=v: v[0](d, v[1], v[2])) for k, v in CHECKSUMS.items()}
    assert fn["crc8_j1850"](msg) == 0x4B and fn["crc8_autosar"](msg) == 0xDF
    assert fn["xor"](msg) == 0x31 and fn["sum"](msg) == 0xDD


def test_counter_and_checksum_per_message():
    r = parse_row(row(data="11 22 0E 00".replace(" ", ""), mods=[
        {"kind": "checksum", "byte": 3, "algo": "xor", "from": 0, "to": 3},
        {"kind": "counter", "byte": 2, "low": 0, "bits": 4, "step": 1}]))
    got = [r.payload(n).hex() for n in range(4)]
    assert [g[4:6] for g in got] == ["0e", "0f", "00", "01"]                      # wraps inside its own four bits
    for g in got:
        d = bytes.fromhex(g)
        assert d[3] == d[0] ^ d[1] ^ d[2]                                         # after the counter, and never over itself
    hi = parse_row(row(data="0500", mods=[{"kind": "counter", "byte": 0, "low": 4, "bits": 4, "step": 3}]))
    assert [hi.payload(n)[0] for n in range(3)] == [0x05, 0x35, 0x65]


@pytest.mark.parametrize("bad", [
    {"can_id": 0x800}, {"data": "abc"}, {"mode": "always"}, {"mode": "every", "every_ms": 1}, {"count": 0}, {"bus": 99}, {"id": "../x"}, {"can_id": True},
    {"mods": [{"kind": "counter", "byte": 9}]}, {"mods": [{"kind": "checksum", "byte": 0, "algo": "md5"}]}, {"mode": "on"}, {"data": "00" * 9},
    {"mods": [{"kind": "script", "byte": 0}]}])
def test_bad_rows_are_refused(bad):
    with pytest.raises(BadRequest):
        parse_row(row(**bad))


# ---- running on the simulator ----------------------------------------------------------------------
async def test_every_mode_and_sent_frames_show_as_sent(client):
    await connect(client)
    await call(client, "POST", "/send/start", {"rows": [
        row(id="a", data="01000000"),
        row(id="b", data="02000000", mode="count", count=5, every_ms=20),
        row(id="c", data="03000000", mode="every", every_ms=20)]})
    assert (await ended(client, "a"))["sent"] == 1
    b = await ended(client, "b")
    assert b["state"] == "done" and b["sent"] == 5
    await until(lambda: sum(f.data[0] == 3 for f in sent(client, MIRROR)) > 8)
    await call(client, "POST", "/send/stop", {"id": "c"})
    assert (await state(client, "c"))["state"] == "stopped"
    n = len(sent(client))
    await asyncio.sleep(0.1)
    assert len(sent(client)) == n                                      # stopped is stopped
    data = [f.data[0] for f in sent(client)]
    assert data.count(1) == 1 and data.count(2) == 5
    page = await call(client, "GET", "/stream?ids=3C0&limit=300")
    assert any(f["tx"] for f in page["frames"]) and any(not f["tx"] for f in page["frames"])


async def test_the_rate_is_the_rate_that_was_asked(client):
    await connect(client)
    await call(client, "POST", "/send/start", {"rows": [row(mode="count", count=26, every_ms=20)]})
    await ended(client)
    t = [f.ts for f in sent(client, MIRROR)]
    assert 0.45 < t[-1] - t[0] < 0.8


async def test_answer_when_a_message_arrives(client):
    await connect(client)
    await call(client, "POST", "/send/start", {"rows": [row(mode="on", on={"bus": 1, "id": 0x3C1, "extended": False}, delay_ms=5)]})
    await until(lambda: len(sent(client, MIRROR)) >= 3)
    got = sum(1 for f in area(client).buffer.select() if f.rx and f.bus == 1 and f.arb_id == 0x3C1)
    assert len(sent(client, MIRROR)) <= got + 1
    await call(client, "POST", "/send/stop", {})
    assert area(client).rows.on_frame not in sess(client).agg.observers         # no listener stays behind
    await call(client, "POST", "/api/monitor/stop", {})
    out = await call(client, "POST", "/send/start", {"rows": [row(mode="on", on={"bus": 1, "id": 1})]}, status=400)
    assert "monitor" in out["error"]


async def test_seat_heating_with_counter_and_checksum_works_on_the_simulator(client):
    """The simulated seat module only listens to the next counter value with the right CRC: proof that the modifiers are right."""
    await connect(client)
    body = sess(client).conn.adapter.car.body
    r = row(can_id=0x3D0, data="0300000000000000", mode="count", count=1, mods=[
        {"kind": "counter", "byte": 6, "low": 0, "bits": 4, "step": 1},
        {"kind": "checksum", "byte": 7, "algo": "crc8_j1850", "from": 0, "to": 6, "init": 0, "xorout": 0x0A}])

    async def attempt():
        nxt = (body.counter_sent.get("SEAT_HEAT_SWITCH_SIM", 0) + 1) & 0x0F
        await call(client, "POST", "/send/start", {"rows": [{**r, "data": f"030000000000{nxt:02x}00"}]})
        await ended(client)
        await asyncio.sleep(0.02)
        return body.seat_drv == 3
    await until(attempt)


# ---- the guard, for every frame ---------------------------------------------------------------------
async def test_every_frame_passes_session_send_and_the_guard(client, monkeypatch):
    await connect(client)
    s, seen = sess(client), []
    real_send, real_check = s.send, s.guard.check_raw_send

    async def send(body, *, human=False):
        seen.append("send")
        return await real_send(body, human=human)

    def check(arb, bus):
        seen.append("guard")
        return real_check(arb, bus)
    monkeypatch.setattr(s, "send", send)
    monkeypatch.setattr(s.guard, "check_raw_send", check)
    await call(client, "POST", "/send/start", {"rows": [row(mode="count", count=4, every_ms=10)]})
    await ended(client)
    assert seen == ["send", "guard"] * 4


async def test_critical_ids_are_refused_also_on_the_simulator(client):
    await connect(client)
    await call(client, "POST", "/send/start", {"rows": [row(can_id=0x1F6, bus=0, mode="every")]})
    st = await ended(client)
    assert st["state"] == "refused" and st["sent"] == 0 and "rijkritisch" in st["reason"]
    assert not sent(client)


async def test_changing_diagnostic_services_never_leave_from_here(client):
    await connect(client)
    await call(client, "PUT", "/api/settings", {"allow_write": True})
    for i, data in enumerate(["0414ffffff000000", "022e010000000000", "0210020000000000", "ffffffff"]):
        await call(client, "POST", "/send/start", {"rows": [row(id=f"d{i}", can_id=0x740, bus=0, data=data)]})
        assert (await ended(client, f"d{i}"))["state"] == "refused"
    await call(client, "POST", "/send/start", {"rows": [row(id="lees", can_id=0x7DF, bus=0, data="02010c5555555555")]})
    assert (await ended(client, "lees"))["state"] == "done"            # a read is fine


@pytest.mark.parametrize("what", ["estop", "setting", "disconnect"])
async def test_stops_at_once(client, what):
    await connect(client)
    await call(client, "POST", "/send/start", {"rows": [row(mode="every", every_ms=20), row(id="slow", mode="every", every_ms=600_000)]})
    await until(lambda: len(sent(client)) > 3)
    if what == "estop":
        await call(client, "POST", "/api/scripts/estop", {})
    elif what == "setting":
        await call(client, "PUT", "/api/settings", {"allow_send": False})
    else:
        await call(client, "POST", "/api/disconnect", {})
    a, b = await ended(client, timeout=1.0), await ended(client, "slow", timeout=1.0)     # also the one that sleeps ten minutes
    assert a["state"] in ("stopped", "refused") and a["reason"] and b["state"] == "stopped" and b["reason"]
    n = len(sent(client))
    await asyncio.sleep(0.1)
    assert len(sent(client)) == n
    await call(client, "POST", "/send/start", {"rows": [row(id="x")]}, status=403 if what != "disconnect" else 403)


async def test_nothing_runs_after_shutdown(home):
    from aiohttp.test_utils import TestClient, TestServer

    from autocan.server.app import make_app
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        await connect(c)
        await call(c, "POST", "/send/start", {"rows": [row(mode="every", every_ms=20)]})
        run = area(c).rows.runs["r1"]
    assert run.state == "stopped" and run.task.done()
    assert not [t for t in asyncio.all_tasks() if t.get_name().startswith("can-")]


async def test_sending_off_is_refused_before_it_starts(client):
    await connect(client, send=False)
    out = await call(client, "POST", "/send/start", {"rows": [row()]}, status=403)
    assert "Zenden staat uit" in out["error"] and not area(client).rows.runs


# ---- a real car --------------------------------------------------------------------------------------
async def test_a_real_car_keeps_all_rules(client):
    await connect(client)
    as_real_car(client)
    out = await call(client, "POST", "/send/start", {"rows": [row(mode="every", every_ms=100)]}, status=400)
    assert "2 losse berichten" in out["error"]
    await call(client, "POST", "/send/start", {"rows": [row(id="bus0", bus=0, can_id=0x3C0)]})
    assert "comfortbus" in (await ended(client, "bus0"))["reason"]
    await call(client, "POST", "/send/start", {"rows": [row(id="ok", mode="count", count=3, every_ms=530)]})
    got = await ended(client, "ok")
    assert got["state"] == "done", got
    await asyncio.sleep(1.1)
    sess(client).guard._known_speed = lambda: 80.0          # the simulated car keeps reporting its own speed
    await call(client, "POST", "/send/start", {"rows": [row(id="fast")]})
    assert "80 km/u" in (await ended(client, "fast"))["reason"]


async def test_a_real_car_without_a_known_speed_refuses(client):
    await connect(client)
    as_real_car(client, speed=None)
    await call(client, "POST", "/send/start", {"rows": [row()]})
    st = await ended(client)
    assert st["state"] == "refused" and "snelheid is niet gekend" in st["reason"] and not sent(client)


async def test_two_rows_together_do_not_beat_the_rate_limit(client):
    await connect(client)
    as_real_car(client)
    await call(client, "POST", "/send/start", {"rows": [row(id=f"r{i}") for i in range(5)]})
    st = [await ended(client, f"r{i}") for i in range(5)]
    assert sorted(x["state"] for x in st) == ["done", "done", "refused", "refused", "refused"] and len(sent(client)) == 2


async def test_the_exception_needs_both_locks(client):
    """Marked traffic on a real car and unmarked traffic on the simulator both get the full rules (docs/V8.md rule 4)."""
    await connect(client)
    g = sess(client).guard
    with pytest.raises(Blocked, match="comfortbus"):
        g.check_raw_send(0x3C0, 0)
    with simulator_traffic():
        for _ in range(20):
            g.check_raw_send(0x3C0, 0)
        with pytest.raises(Blocked, match="rijkritisch"):
            g.check_raw_send(0x1F6, 0)
        as_real_car(client)
        with pytest.raises(Blocked, match="comfortbus"):
            g.check_raw_send(0x3C0, 0)
        g.simulation = None
        with pytest.raises(Blocked):
            g.check_raw_send(0x3C0, 0)


# ---- DBC and saved lists ------------------------------------------------------------------------------
async def test_message_from_a_dbc_is_encoded_with_cantools(client):
    await connect(client)
    got = (await call(client, "GET", "/dbc/messages?q=mirror_switch"))["messages"]
    assert got[0]["id"] == MIRROR and got[0]["db"] == "autocan_giulia_body_sim"
    info = await call(client, "GET", "/dbc/message?db=autocan_giulia_body_sim&name=MIRROR_SWITCH_SIM")
    names = {s["name"]: s for s in info["signals"]}
    assert names["SW_SELECT"]["max"] == 3
    dbc = {"db": "autocan_giulia_body_sim", "message": "MIRROR_SWITCH_SIM", "signals": {"SW_SELECT": 1, "SW_DIR": 2}}
    chk = await call(client, "POST", "/send/check", {"row": row(can_id=0, data="", dbc=dbc)})
    assert chk["row"]["can_id"] == MIRROR and chk["problem"] is None
    name, sigs = sess(client).dbc.decode(MIRROR, False, bytes.fromhex(chk["data"][0]))
    assert {s["name"]: s["value"] for s in sigs}["SW_DIR"] not in (0, None)
    before = sess(client).conn.adapter.car.body.accepted
    await call(client, "POST", "/send/start", {"rows": [row(can_id=0, data="", dbc=dbc)]})
    await until(lambda: sess(client).conn.adapter.car.body.accepted > before)               # the simulated mirror moved
    bad = await call(client, "POST", "/send/check", {"row": row(dbc={**dbc, "signals": {"SW_SELECT": 9}})}, status=400)
    assert "SW_SELECT" in bad["error"]
    await call(client, "POST", "/send/check", {"row": row(dbc={**dbc, "signals": {"BESTAAT_NIET": 1}})}, status=400)


async def test_lists_are_kept_on_disk(client, home):
    rows = [row(label="Spiegel", mode="every", every_ms=250, mods=[{"kind": "counter", "byte": 1}])]
    await call(client, "POST", "/send/lists", {"name": "Mijn lijst", "rows": rows})
    got = (await call(client, "GET", "/send/lists"))["items"][0]
    assert got["name"] == "Mijn lijst" and got["rows"][0]["mods"] == [{"kind": "counter", "byte": 1, "low": 0, "bits": 8, "step": 1}]
    assert (home / "can" / "sendlists.json").exists()
    await call(client, "POST", "/send/lists", {"name": "Stuk", "rows": [row(data="x")]}, status=400)
    assert (await call(client, "DELETE", "/send/lists/Mijn%20lijst"))["items"] == []
    await call(client, "DELETE", "/send/lists/Mijn%20lijst", status=404)


async def test_a_run_does_not_flood_the_log(client):
    await connect(client)
    await call(client, "POST", "/send/start", {"rows": [row(mode="count", count=30, every_ms=10)]})
    await ended(client)
    lines = [x["msg"] for x in sess(client).log_lines(300)["lines"]]
    assert not [x for x in lines if x.startswith("CAN-bericht zenden")] and any("bericht r1 gestart" in x for x in lines)
    s = sess(client)
    s.bus.publish("speed", 0.0, "km/u", "obd", "Snelheid", time.time())
    await call(client, "POST", "/api/send", {"bus": 1, "id": MIRROR, "extended": False, "data": "00000000"})
    assert [x for x in s.log_lines(300)["lines"] if x["msg"].startswith("CAN-bericht zenden")]      # a single hand-typed frame still is
