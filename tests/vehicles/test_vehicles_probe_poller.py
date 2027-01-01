"""Probe and poller: read-only, polite, stable (timeouts, dead modules, gateway, clean cancel)."""
import asyncio

import pytest

from autocan.core.model import AdapterError, NotConnected
from autocan.session.signals import SignalBus
from autocan.vehicles.commands import build_request, command_from_expression, commands_from_signalset
from autocan.vehicles.poller import MfrPoller
from autocan.vehicles.probe import Prober
from vehicles_fakes import FakeAdapter, FakeJob, nrc


def sigset(*cmds):
    return {"commands": [{"hdr": h, "rax": r, "cmd": c, "freq": f,
                          "signals": [{"id": sid, "name": sid, "fmt": {"len": 8, "max": 255, "unit": "scalar"}}]}
                         for (h, r, c, f, sid) in cmds]}


def cmds_for(*specs):
    return commands_from_signalset(sigset(*specs), year=2020, source="t", layer="obdb_model")


def prober(adapter, sgw=None, **kw):
    return Prober(lambda: adapter, (lambda: sgw) if sgw else None, pace=0.0, request_timeout=0.05, **kw)


# ---- read-only guarantee -----------------------------------------------------------------------
def test_build_request_refuses_everything_but_read_services():
    c = cmds_for(("7E0", "7E8", {"22": "0001"}, 1, "a"))[0]
    for bad in (0x2E, 0x31, 0x27, 0x10, 0x11, 0x14, 0x2F, 0x04, 0x3E):
        c.service = bad
        with pytest.raises(ValueError):
            build_request(c)


def test_commands_with_other_services_cannot_even_be_built():
    from autocan.vehicles.commands import parse_command_id
    from autocan.vehicles.addressing import AddressError
    for text in ("2E0001FF", "31010203", "2701", "1003", "04", "0400"):
        with pytest.raises(AddressError):
            parse_command_id(text)
    assert parse_command_id("0105") == (1, b"\x05") and parse_command_id("22 04FE") == (0x22, b"\x04\xfe")


async def test_probe_sends_only_read_services_and_classifies_answers():
    cmds = cmds_for(("7E1", "7E9", {"22": "04FE"}, 1, "atf"), ("7E1", "7E9", {"22": "0001"}, 1, "nope"),
                    ("7E1", "7E9", {"22": "0002"}, 1, "sec"), ("7E1", "7E9", {"22": "0003"}, 1, "short"))
    ad = FakeAdapter({(0x7E1, bytes.fromhex("2204FE")): bytes.fromhex("6204FE5A"),
                      (0x7E1, bytes.fromhex("220001")): nrc(0x22, 0x31),
                      (0x7E1, bytes.fromhex("220002")): nrc(0x22, 0x33),
                      (0x7E1, bytes.fromhex("220003")): bytes.fromhex("622003")})        # wrong echo: another DID
    job = FakeJob()
    res = await prober(ad).run(job, cmds)
    assert res["complete"] and res["counts"] == {"antwoordt": 1, "niet_ondersteund": 1, "geweigerd": 1, "onverwacht": 1}
    assert all(r.payload[0] in (0x01, 0x22) for r in ad.sent)
    atf = res["commands"]["7E1.7E9.2204FE"]
    assert atf["state"] == "antwoordt" and atf["data"] == "5a" and atf["signals"]["atf"]["state"] == "ok"
    assert res["commands"]["7E1.7E9.220001"]["nrc"] == 0x31 and res["commands"]["7E1.7E9.220002"]["nrc"] == 0x33
    assert len(ad.sent) == 1 + 4                      # the standard "is the car awake" request + one per command, no retries
    assert any("Klaar" in line for line in job.log)


async def test_probe_does_not_retry_refusals():
    cmds = cmds_for(("7E1", "7E9", {"22": "0002"}, 1, "sec"))
    ad = FakeAdapter({(0x7E1, bytes.fromhex("220002")): nrc(0x22, 0x33)})
    await prober(ad).run(FakeJob(), cmds)
    assert sum(1 for r in ad.sent if r.payload == bytes.fromhex("220002")) == 1


async def test_probe_skips_a_module_that_never_answers():
    specs = [("7E3", "7EB", {"22": f"{i:04X}"}, 1, f"s{i}") for i in range(30)] + [("7E1", "7E9", {"22": "04FE"}, 1, "atf")]
    ad = FakeAdapter({(0x7E1, bytes.fromhex("2204FE")): bytes.fromhex("6204FE5A")})
    res = await prober(ad).run(FakeJob(), cmds_for(*specs))
    silent = [r for r in ad.sent if r.tx_id == 0x7E3]
    assert len(silent) == 4                           # SILENT_NEW_ECU, then the rest of that module is skipped
    assert res["counts"]["overgeslagen"] == 26 and res["counts"]["antwoordt"] == 1


async def test_probe_stops_politely_when_a_security_gateway_blocks_everything():
    specs = [("DA10", "10", {"22": f"{i:04X}"}, 1, f"s{i}") for i in range(40)]
    ad = FakeAdapter(default=lambda req: nrc(0x22, 0x33))
    sgw = {"effective": "aanwezig", "setting": "auto"}
    job = FakeJob()
    res = await prober(ad, sgw).run(job, cmds_for(*specs))
    assert res["complete"] is False and "Security Gateway" in res["stopped"]
    assert len(ad.sent) <= 1 + 6 + 1                  # alive check + SGW_REFUSALS, then it stops: nothing tried around the gateway
    assert all(r.payload[0] == 0x22 for r in ad.sent[1:]) and not any(r.payload[0] in (0x27, 0x10) for r in ad.sent)


async def test_probe_with_likely_gateway_is_not_stopped_by_modules_this_car_does_not_have():
    # An ICE car ignores the electric-car modules that come first in the Alfa profile; a real module later must still be reached.
    specs = [(tx, rx, {"22": f"{i:04X}"}, 1, f"{tx}{i}") for tx, rx in (("7E3", "7EB"), ("7E4", "7EC"), ("7E5", "7ED")) for i in range(6)]
    specs += [("DA18", "18", {"22": "04FE"}, 1, "atf")]
    ad = FakeAdapter({(0x18DA18F1, bytes.fromhex("2204FE")): bytes.fromhex("6204FE5A")})
    res = await prober(ad, {"effective": "waarschijnlijk", "setting": "auto"}).run(FakeJob(), cmds_for(*specs))
    assert res["complete"] is True and res["counts"]["antwoordt"] == 1


async def test_probe_without_gateway_keeps_going_after_refusals():
    specs = [("7E1", "7E9", {"22": f"{i:04X}"}, 1, f"s{i}") for i in range(12)]
    ad = FakeAdapter(default=lambda req: nrc(0x22, 0x33))
    res = await prober(ad, {"effective": "afwezig"}).run(FakeJob(), cmds_for(*specs))
    assert res["complete"] and res["counts"] == {"geweigerd": 12}


async def test_probe_refuses_to_start_when_the_car_is_silent():
    class Silent(FakeAdapter):
        async def request(self, req):
            from autocan.core.model import NoData
            self.sent.append(req)
            raise NoData("stil")
    ad = Silent()
    with pytest.raises(AdapterError) as e:
        await prober(ad).run(FakeJob(), cmds_for(("7E1", "7E9", {"22": "0001"}, 1, "a")))
    assert "contact" in str(e.value) and len(ad.sent) == 1          # only the standard request went out


async def test_probe_cancel_is_clean_and_keeps_partial_results():
    specs = [("7E1", "7E9", {"22": f"{i:04X}"}, 1, f"s{i}") for i in range(200)]
    ad = FakeAdapter(default=lambda req: bytes([0x62]) + req.payload[1:] + b"\x01", delay=0.01)
    saved = []
    p = Prober(lambda: ad, None, pace=0.0, request_timeout=0.05)
    task = asyncio.create_task(p.run(FakeJob(), cmds_for(*specs), on_partial=saved.append))
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert saved and 0 < len(saved[-1]["commands"]) < 200 and saved[-1]["complete"] is False


async def test_probe_hard_timeout_when_the_adapter_hangs():
    class Hang(FakeAdapter):
        async def request(self, req):
            if req.payload == b"\x01\x00":
                return await super().request(req)
            await asyncio.sleep(60)
    import autocan.vehicles.probe as probe_mod
    old = probe_mod.HARD_TIMEOUT
    probe_mod.HARD_TIMEOUT = 0.1
    try:
        res = await asyncio.wait_for(prober(Hang()).run(FakeJob(), cmds_for(("7E1", "7E9", {"22": "0001"}, 1, "a"))), 3)
    finally:
        probe_mod.HARD_TIMEOUT = old
    assert res["counts"] == {"geen_antwoord": 1}


async def test_probe_unsendable_commands_are_listed_not_sent():
    sset = {"commands": [{"hdr": "7E0", "rax": "7E8", "eax": "123", "cmd": {"22": "0001"},
                          "signals": [{"id": "x", "name": "x", "fmt": {"len": 8, "max": 1, "unit": "scalar"}}]}]}
    cmds = commands_from_signalset(sset, year=None, source="t", layer="obdb_model")
    ad = FakeAdapter()
    res = await prober(ad).run(FakeJob(), cmds)
    assert res["counts"] == {"overgeslagen": 1} and "eax" in res["commands"][cmds[0].key]["reason"] and len(ad.sent) == 1


async def test_probe_needs_a_connection():
    with pytest.raises(NotConnected):
        await Prober(lambda: None).run(FakeJob(), [])


# ---- poller ------------------------------------------------------------------------------------
def mkpoller(ad, bus, **kw):
    return MfrPoller(lambda: ad, bus, pace=0.0, request_timeout=0.05, **kw)


async def wait_for(cond, timeout=2.0):
    t = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > t:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


async def test_poller_publishes_mfr_signals_on_the_bus():
    cmd = cmds_for(("7E1", "7E9", {"22": "04FE"}, 0.5, "alfaromeo_atf_t"))[0]
    cmd.signals[0].fmt = {"len": 8, "max": 300, "min": -30, "mul": 1.8, "add": -40, "unit": "fahrenheit"}
    cmd.signals[0].label_nl = "Temperatuur versnellingsbakolie"
    ad = FakeAdapter({(0x7E1, bytes.fromhex("2204FE")): bytes.fromhex("6204FE5A")})
    bus = SignalBus()
    p = mkpoller(ad, bus)
    await p.start([cmd])
    await wait_for(lambda: bus.get("mfr.alfaromeo_atf_t") is not None)
    s = bus.get("mfr.alfaromeo_atf_t")
    assert s.value == pytest.approx(50.0) and s.unit == "°C" and s.source == "mfr" and s.label == "Temperatuur versnellingsbakolie"
    assert bus.fresh("mfr.alfaromeo_atf_t") == pytest.approx(50.0)
    await p.stop()
    assert not p.running and p._task is None
    n = len(ad.sent)
    await asyncio.sleep(0.1)
    assert len(ad.sent) == n                                        # really stopped
    assert all(r.payload == bytes.fromhex("2204FE") for r in ad.sent)


async def test_poller_publishes_nothing_for_an_answer_that_does_not_decode():
    cmd = cmds_for(("7E1", "7E9", {"22": "04FE"}, 0.5, "x"))[0]
    cmd.signals[0].fmt = {"len": 16, "max": 10, "unit": "scalar"}            # needs 2 bytes
    ad = FakeAdapter({(0x7E1, bytes.fromhex("2204FE")): bytes.fromhex("6204FE5A")})
    bus = SignalBus()
    p = mkpoller(ad, bus)
    await p.start([cmd])
    await wait_for(lambda: p.reads >= 1)
    assert bus.get("mfr.x") is None
    await p.stop()


async def test_poller_drops_unsupported_and_refused_commands_and_backs_off_silent_ones():
    cmds = cmds_for(("7E1", "7E9", {"22": "0001"}, 0.5, "unsup"), ("7E1", "7E9", {"22": "0002"}, 0.5, "sec"),
                    ("7E1", "7E9", {"22": "0003"}, 0.5, "silent"), ("7E1", "7E9", {"22": "0004"}, 0.5, "ok"))
    ad = FakeAdapter({(0x7E1, bytes.fromhex("220001")): nrc(0x22, 0x31), (0x7E1, bytes.fromhex("220002")): nrc(0x22, 0x33),
                      (0x7E1, bytes.fromhex("220004")): bytes.fromhex("62000407")})
    bus = SignalBus()
    p = mkpoller(ad, bus)
    await p.start(cmds)
    await wait_for(lambda: "7E1.7E9.220001" in p.dropped and bus.get("mfr.ok") is not None)
    assert "niet ondersteund" in p.dropped["7E1.7E9.220001"]
    sent_unsup = sum(1 for r in ad.sent if r.payload == bytes.fromhex("220001"))
    await asyncio.sleep(0.2)
    assert sum(1 for r in ad.sent if r.payload == bytes.fromhex("220001")) == sent_unsup == 1       # never retried
    assert p._miss.get("7E1.7E9.220003", 0) >= 1 and p._due["7E1.7E9.220003"] > p._clock()         # silent: pushed back
    await p.stop()


async def test_poller_stop_start_cycle_leaves_no_orphan_task():
    cmd = cmds_for(("7E1", "7E9", {"22": "0004"}, 0.5, "ok"))[0]
    ad = FakeAdapter({(0x7E1, bytes.fromhex("220004")): bytes.fromhex("62000407")})
    p = mkpoller(ad, SignalBus())
    for _ in range(3):
        await p.start([cmd])
    first = p._task
    await p.stop()
    assert first.done() and p._task is None


async def test_poller_survives_a_dropped_link_and_resumes():
    cmd = cmds_for(("7E1", "7E9", {"22": "0004"}, 0.5, "ok"))[0]
    ad = FakeAdapter({(0x7E1, bytes.fromhex("220004")): bytes.fromhex("62000407")})
    bus = SignalBus()
    p = mkpoller(ad, bus)
    await p.start([cmd])
    await wait_for(lambda: bus.get("mfr.ok") is not None)
    ad._up = False
    await asyncio.sleep(0.8)
    assert p.running
    ad._up = True
    bus.clear()
    p._due[cmd.key] = 0
    await wait_for(lambda: bus.get("mfr.ok") is not None)
    await p.stop()


async def test_poller_limits_and_rejects_empty():
    from autocan.session.errors import BadRequest
    ad = FakeAdapter()
    p = mkpoller(ad, SignalBus())
    with pytest.raises(BadRequest):
        await p.start([])
    many = cmds_for(*[("7E1", "7E9", {"22": f"{i:04X}"}, 1, f"s{i}") for i in range(200)])
    with pytest.raises(BadRequest):
        await p.start(many)
    with pytest.raises(NotConnected):
        await MfrPoller(lambda: None, SignalBus()).start(many[:3])


async def test_poller_custom_expression_signal():
    cmd = command_from_expression(header="7E1", command_id="2204FE", expr_text="A-40", name="ATF eigen", unit="°C", vmin=None, vmax=None,
                                  source="eigen")
    ad = FakeAdapter({(0x7E1, bytes.fromhex("2204FE")): bytes.fromhex("6204FE5A")})
    bus = SignalBus()
    p = mkpoller(ad, bus)
    await p.start([cmd])
    await wait_for(lambda: bus.get("mfr.atf_eigen") is not None)
    assert bus.get("mfr.atf_eigen").value == 50.0
    await p.stop()
