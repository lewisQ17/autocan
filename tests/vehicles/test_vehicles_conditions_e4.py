"""E4: conditions in custom values. A value can be limited by a plain condition on another known value, and the formula can pick
one of two results. Unknown inputs give no value. The poller (and the probe) send nothing while the condition is false."""
import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.session.errors import BadRequest
from autocan.session.jobs import JobRunner
from autocan.session.signals import SignalBus
from autocan.vehicles.commands import command_from_expression
from autocan.vehicles.condition import Condition, allowed_signals, hold_reason, parse_condition
from autocan.vehicles.custom_export import to_autocan_json, to_torque_csv
from autocan.vehicles.custom_pids import CustomPidStore, entry_to_command
from autocan.vehicles.expr import ExprError, compile_expr
from autocan.vehicles.importers import parse_import
from autocan.vehicles.poller import MfrPoller
from autocan.vehicles.probe import Prober
from autocan.vehicles.routes import add_routes
from test_vehicles_custom_routes_v32 import errors
from vehicles_fakes import FakeAdapter, FakeJob

ENTRY = {"name": "Oliedruk", "header": "7E0", "command": "221940", "expression": "(A*256+B)/10", "unit": "bar"}
ASK = bytes.fromhex("221940")
ANSWER = bytes.fromhex("62194001F4")                                   # 50.0 bar


def ev(text, data=b"", answer=None):
    return compile_expr(text).evaluate(data, answer)


# ---- the formula chooses between two results -----------------------------------------------------
def test_comparisons_and_if_choose_between_two_results():
    assert ev("if(A>127, A-256, A)", bytes([200])) == -56 and ev("if(A>127, A-256, A)", bytes([100])) == 100
    assert ev("A>5", bytes([6])) == 1 and ev("A>5", bytes([5])) == 0 and ev("A>=5", bytes([5])) == 1
    assert ev("A==3", bytes([3])) == 1 and ev("A!=3", bytes([3])) == 0 and ev("A<=2", bytes([3])) == 0
    assert ev("if([B3:B4]>=1000, [B3:B4]/10, [B3:B4])", b"", bytes([0x62, 0x19, 0x40, 0x04, 0x00])) == 102.4
    assert ev("if((A>5)&(B<3), 1, 0)", bytes([9, 1])) == 1 and ev("if((A>5)&(B<3), 1, 0)", bytes([9, 7])) == 0
    assert ev("A+1>5", bytes([5])) == 1                                # arithmetic binds tighter than a comparison
    assert ev("if(0, 1, 2)") == 2 and ev("if(2, 1, 2)") == 1          # any number is a test: 0 = no


def test_only_the_chosen_branch_is_evaluated():
    assert ev("if(A>0, 7, 1/0)", bytes([1])) == 7                       # the division by zero is never reached
    assert ev("if(A>0, B, 5)", bytes([0])) == 5                         # byte B is missing but not needed
    with pytest.raises(ExprError):
        ev("if(A>0, B, 5)", bytes([1]))                                 # needed and missing: unknown, not a guess
    with pytest.raises(ExprError):
        ev("if(B>0, 1, 2)", bytes([1]))                                 # the test itself cannot be read: unknown


@pytest.mark.parametrize("text", ["if(A)", "if(A,1)", "if(A,1,2,3)", "if A", "A<B<C", "A<<", "if(A,1,", "A=1", "A!B", "A if B else C"])
def test_if_and_comparison_mistakes_are_refused_in_plain_dutch(text):
    with pytest.raises(ExprError) as e:
        compile_expr(text)
    assert str(e.value)


def test_shifts_and_old_formulas_still_work():
    assert ev("(A>>4)&1", bytes([0x10])) == 1 and ev("A<<2", bytes([3])) == 12 and ev("(A*256+B)/10", bytes([1, 0xF4])) == 50.0


# ---- the condition itself -------------------------------------------------------------------------
def test_condition_parse_and_text():
    c = parse_condition({"signal": "rpm", "op": ">", "value": "500"})
    assert c == Condition("rpm", ">", 500.0) and c.to_json() == {"signal": "rpm", "op": ">", "value": 500}
    assert c.text_nl() == "alleen als Motortoerental boven 500 is"
    assert c.text_nl("het toerental") == "alleen als het toerental boven 500 is"
    assert parse_condition({"signal": "speed", "op": "<=", "value": "2,5"}).to_json()["value"] == 2.5
    assert parse_condition(None) is None and parse_condition({}) is None and parse_condition("") is None


@pytest.mark.parametrize("bad", [
    "rpm", [1], {"op": ">", "value": 1}, {"signal": "", "op": ">", "value": 1}, {"signal": "rp m", "op": ">", "value": 1},
    {"signal": "rpm", "op": "=>", "value": 1}, {"signal": "rpm", "op": ">"}, {"signal": "rpm", "op": ">", "value": "veel"},
    {"signal": "rpm", "op": ">", "value": True}, {"signal": "rpm", "op": ">", "value": float("inf")}, {"signal": "x" * 200, "op": ">", "value": 1},
])
def test_bad_conditions_are_refused(bad):
    with pytest.raises(BadRequest) as e:
        parse_condition(bad)
    assert str(e.value)


def test_condition_is_true_false_or_unknown_never_a_guess():
    bus = SignalBus()
    c = Condition("rpm", ">", 500)
    assert c.evaluate(bus) is None                                      # nothing known
    bus.publish("rpm", 800, "tpm", "obd", "", time.time())
    assert c.evaluate(bus) is True
    bus.publish("rpm", 450, "tpm", "obd", "", time.time())
    assert c.evaluate(bus) is False
    bus.publish("rpm", 9000, "tpm", "obd", "", time.time() - 60)       # an old number says nothing about now
    assert c.evaluate(bus) is None
    bus.publish("rpm", "n.v.t.", "", "obd", "", time.time())
    assert c.evaluate(bus) is None
    bus.publish("rpm", float("nan"), "", "obd", "", time.time())
    assert c.evaluate(bus) is None
    bus.publish("rpm", True, "", "obd", "", time.time())
    assert Condition("rpm", "==", 1).evaluate(bus) is True


def test_every_operator():
    bus = SignalBus()
    bus.publish("v", 10, t=time.time())
    got = {op: Condition("v", op, 10).evaluate(bus) for op in (">", ">=", "<", "<=", "==", "!=")}
    assert got == {">": False, ">=": True, "<": False, "<=": True, "==": True, "!=": False}


def test_allowed_signals_and_reasons():
    bus = SignalBus()
    cmd = command_from_expression(header="7E0", command_id="221940", expr_text="A", name="x", unit="", vmin=None, vmax=None,
                                  source="t", when=Condition("rpm", ">", 500))
    ok, why = allowed_signals(cmd.signals, bus)
    assert ok == [] and "nog niet bekend" in why
    bus.publish("rpm", 100, t=time.time())
    ok, why = allowed_signals(cmd.signals, bus)
    assert ok == [] and why.startswith("Wacht tot") and "500" in why and hold_reason(cmd, bus) == why
    bus.publish("rpm", 900, t=time.time())
    ok, why = allowed_signals(cmd.signals, bus)
    assert ok == cmd.signals and why is None and hold_reason(cmd, bus) is None
    plain = command_from_expression(header="7E0", command_id="221941", expr_text="A", name="y", unit="", vmin=None, vmax=None, source="t")
    assert hold_reason(plain, SignalBus()) is None                      # no condition: never held


# ---- store: kept, checked, exported, imported ---------------------------------------------------------
def test_store_keeps_condition_in_canonical_form_and_after_reload(tmp_path):
    st = CustomPidStore(tmp_path / "c.json")
    e = st.add({**ENTRY, "condition": {"signal": " rpm", "op": ">", "value": "500"}})
    assert e["condition"] == {"signal": "rpm", "op": ">", "value": 500}
    assert entry_to_command(e).signals[0].when == Condition("rpm", ">", 500.0)
    assert CustomPidStore(tmp_path / "c.json").list()[0]["condition"] == e["condition"]
    assert "condition" not in st.add({**ENTRY, "name": "Zonder", "condition": {}})
    out = st.update(e["id"], {"condition": {"signal": "speed", "op": "<", "value": 5}})
    assert out["condition"] == {"signal": "speed", "op": "<", "value": 5}
    assert "condition" not in st.update(e["id"], {"condition": None})
    with pytest.raises(BadRequest):
        st.add({**ENTRY, "name": "Slecht", "condition": {"signal": "rpm", "op": "boven", "value": 1}})
    with pytest.raises(BadRequest):
        st.update(e["id"], {"condition": {"signal": "rpm", "op": ">", "value": "x"}})


def test_a_condition_cannot_point_back_at_itself_or_in_a_circle(tmp_path):
    st = CustomPidStore(tmp_path / "c.json")
    a = st.add({**ENTRY, "name": "Waarde A"})
    b = st.add({**ENTRY, "name": "Waarde B", "command": "221941", "condition": {"signal": f"mfr.cp_{a['id']}", "op": ">", "value": 0}})
    with pytest.raises(BadRequest) as e:
        st.update(a["id"], {"condition": {"signal": f"mfr.cp_{a['id']}", "op": ">", "value": 0}})
    assert "terugverwijzen" in str(e.value)
    with pytest.raises(BadRequest):
        st.update(a["id"], {"condition": {"signal": f"mfr.cp_{b['id']}", "op": ">", "value": 0}})        # A -> B -> A
    c = st.add({**ENTRY, "name": "Waarde C", "command": "221942", "condition": {"signal": f"mfr.cp_{b['id']}", "op": "<", "value": 9}})
    assert c["condition"]["signal"] == f"mfr.cp_{b['id']}"                # a chain that ends is fine


def test_autocan_export_keeps_the_condition_and_import_brings_it_back(tmp_path):
    st = CustomPidStore(tmp_path / "c.json")
    st.add({**ENTRY, "condition": {"signal": "rpm", "op": ">=", "value": 500}})
    st.add({**ENTRY, "name": "Zonder", "command": "221941"})
    text = to_autocan_json(st.list())
    obj = json.loads(text)
    assert obj["pids"][0]["condition"] == {"signal": "rpm", "op": ">=", "value": 500} and "condition" not in obj["pids"][1]
    res = parse_import("x.json", text.encode())
    assert not res.skipped and res.entries[0]["condition"] == {"signal": "rpm", "op": ">=", "value": 500}
    other = CustomPidStore(tmp_path / "d.json")
    added, skipped = other.add_many(res.entries)
    assert len(added) == 2 and not skipped and other.list()[0]["condition"] == {"signal": "rpm", "op": ">=", "value": 500}
    assert entry_to_command(other.list()[0]).signals[0].when.signal == "rpm"
    bad = json.loads(text)
    bad["pids"][0]["condition"] = {"signal": "rpm", "op": "??", "value": 1}
    res2 = parse_import("x.json", json.dumps(bad).encode())
    assert len(res2.skipped) == 1 and "vergelijking" in res2.skipped[0]["reason"]


def test_torque_export_leaves_out_what_torque_cannot_say():
    plain = {**ENTRY, "id": "a", "expression": "A"}
    cond = {**ENTRY, "id": "b", "name": "Met voorwaarde", "expression": "A", "condition": {"signal": "rpm", "op": ">", "value": 500}}
    two = {**ENTRY, "id": "c", "name": "Twee uitkomsten", "expression": "if(A>127, A-256, A)"}
    text, skipped = to_torque_csv([plain, cond, two])
    assert [s["name"] for s in skipped] == ["Met voorwaarde", "Twee uitkomsten"]
    assert "voorwaarden" in skipped[0]["reason"] and "Met voorwaarde" not in text and "Twee uitkomsten" not in text


# ---- the poller: nothing is sent while the condition is false -------------------------------------------
def cond_cmd(cond, **kw):
    return command_from_expression(header="7E0", command_id="221940", expr_text="([A:B])/10", name="Oliedruk", unit="bar", vmin=None,
                                   vmax=None, source="t", sig_id="cp_oliedruk", when=cond, **kw)


async def until(fn, timeout=3.0):
    end = asyncio.get_running_loop().time() + timeout
    while not fn():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("niet bereikt")
        await asyncio.sleep(0.01)


def poller(ad, bus):
    p = MfrPoller(lambda: ad, bus, pace=0.0, request_timeout=0.05)
    return p


async def test_poller_sends_nothing_while_the_condition_is_false_or_unknown_then_reads_and_stops_again():
    import autocan.vehicles.poller as pm
    old = pm.RECHECK_S
    pm.RECHECK_S = 0.02
    try:
        ad = FakeAdapter({(0x7E0, ASK): ANSWER})
        bus = SignalBus()
        p = poller(ad, bus)
        await p.start([cond_cmd(Condition("rpm", ">", 500))])
        await asyncio.sleep(0.3)
        assert ad.sent == [] and bus.get("mfr.cp_oliedruk") is None            # rpm unknown: no request, no value
        assert "nog niet bekend" in next(iter(p.status()["held"].values()))
        bus.publish("rpm", 300, t=time.time())
        await asyncio.sleep(0.3)
        assert ad.sent == [] and bus.get("mfr.cp_oliedruk") is None            # rpm known and too low: still nothing
        assert "Wacht tot" in next(iter(p.status()["held"].values()))
        keep = asyncio.create_task(_keep_publishing(bus, "rpm", 900))
        await until(lambda: bus.get("mfr.cp_oliedruk") is not None)
        assert bus.get("mfr.cp_oliedruk").value == pytest.approx(50.0) and ad.sent and p.status()["held"] == {}
        keep.cancel()
        bus.publish("rpm", 100, t=time.time())
        await asyncio.sleep(0.05)
        n = len(ad.sent)
        await asyncio.sleep(0.5)
        assert len(ad.sent) <= n + 1                                           # back below 500: no more requests (at most one in flight)
        await p.stop()
    finally:
        pm.RECHECK_S = old


async def _keep_publishing(bus, key, value):
    while True:
        bus.publish(key, value, t=time.time())
        await asyncio.sleep(0.02)


async def test_poller_reads_a_shared_answer_but_publishes_only_the_values_whose_condition_holds():
    import autocan.vehicles.poller as pm
    old = pm.RECHECK_S
    pm.RECHECK_S = 0.02
    try:
        a = cond_cmd(Condition("speed", ">", 10))
        a.signals[0].id = "cp_snel"
        b = command_from_expression(header="7E0", command_id="221940", expr_text="[A:B]", name="Ruw", unit="", vmin=None, vmax=None,
                                    source="t", sig_id="cp_ruw")
        a.signals.append(b.signals[0])                                         # one request, two values, one with a condition
        ad = FakeAdapter({(0x7E0, ASK): ANSWER})
        bus = SignalBus()
        bus.publish("speed", 0, t=time.time())
        p = poller(ad, bus)
        await p.start([a])
        await until(lambda: bus.get("mfr.cp_ruw") is not None)
        assert bus.get("mfr.cp_ruw").value == 500 and bus.get("mfr.cp_snel") is None     # the free one is read, the gated one is not published
        keep = asyncio.create_task(_keep_publishing(bus, "speed", 50))
        await until(lambda: bus.get("mfr.cp_snel") is not None)
        assert bus.get("mfr.cp_snel").value == pytest.approx(50.0)
        keep.cancel()
        await p.stop()
    finally:
        pm.RECHECK_S = old


async def test_poller_without_conditions_behaves_as_before():
    ad = FakeAdapter({(0x7E0, ASK): ANSWER})
    bus = SignalBus()
    p = poller(ad, bus)
    await p.start([cond_cmd(None)])
    await until(lambda: bus.get("mfr.cp_oliedruk") is not None)
    assert p.status()["held"] == {}
    await p.stop()


async def test_probe_does_not_ask_while_the_condition_is_not_true():
    bus = SignalBus()
    held = cond_cmd(Condition("rpm", ">", 500))
    free = command_from_expression(header="7E0", command_id="221941", expr_text="A", name="Vrij", unit="", vmin=None, vmax=None, source="t")
    ad = FakeAdapter({(0x7E0, ASK): ANSWER, (0x7E0, bytes.fromhex("221941")): bytes.fromhex("6219410A")})
    pr = Prober(lambda: ad, None, pace=0.0, request_timeout=0.05, hold=lambda c: hold_reason(c, bus))
    res = await pr.run(FakeJob(), [held, free])
    assert res["commands"][held.key]["state"] == "overgeslagen" and "Probeer opnieuw" in res["commands"][held.key]["reason"]
    assert res["commands"][free.key]["state"] == "antwoordt"
    assert all(r.payload != ASK for r in ad.sent)
    bus.publish("rpm", 800, t=time.time())
    res2 = await pr.run(FakeJob(), [held])
    assert res2["commands"][held.key]["state"] == "antwoordt"


# ---- over HTTP: add, edit, export, import ------------------------------------------------------------------
@pytest.fixture
async def env(tmp_path):
    ad = FakeAdapter({})
    s = SimpleNamespace(home=tmp_path, bus=SignalBus(), vehicle=None, adapter=ad, conn=SimpleNamespace(connected_adapter=lambda: ad),
                        sgw=SimpleNamespace(status=lambda: {"effective": "onbekend"}), jobs=JobRunner(lambda j: None),
                        agg=SimpleNamespace(table=lambda: []), mark_state=lambda: None)
    app = web.Application(middlewares=[errors])
    add_routes(app, s)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        c.session_ns = s
        yield c


async def test_http_condition_roundtrip_edit_export_import(env):
    body = {**ENTRY, "condition": {"signal": "rpm", "op": ">", "value": 500}}
    r = await env.post("/api/custom-pids", json=body)
    assert r.status == 200
    pid = (await r.json())["added"][0]
    assert pid["condition"] == {"signal": "rpm", "op": ">", "value": 500}
    lst = await (await env.get("/api/custom-pids")).json()
    assert lst["pids"][0]["condition"]["signal"] == "rpm"
    bad = await env.post("/api/custom-pids", json={**ENTRY, "name": "Slecht", "condition": {"signal": "rpm", "op": "boven", "value": 1}})
    assert bad.status == 400 and "vergelijking" in (await bad.json())["error"]
    put = await env.put(f"/api/custom-pids/{pid['id']}", json={"condition": {"signal": "speed", "op": "<=", "value": 3}})
    assert (await put.json())["condition"] == {"signal": "speed", "op": "<=", "value": 3}
    exp = await env.get("/api/custom-pids/export?format=autocan")
    text = await exp.text()
    assert json.loads(text)["pids"][0]["condition"]["signal"] == "speed"
    tq = await env.get("/api/custom-pids/export?format=torque&dry=1")
    assert tq.status == 400 or (await tq.json())["skipped"]
    await env.delete(f"/api/custom-pids/{pid['id']}")
    from aiohttp import FormData
    fd = FormData()
    fd.add_field("file", text.encode(), filename="eigen.json")
    imp = await (await env.post("/api/custom-pids/import", data=fd)).json()
    assert imp["added"] == 1
    again = (await (await env.get("/api/custom-pids")).json())["pids"][0]
    assert again["condition"] == {"signal": "speed", "op": "<=", "value": 3}
    clear = await env.put(f"/api/custom-pids/{again['id']}", json={"condition": None})
    assert "condition" not in await clear.json()
