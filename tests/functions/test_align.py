"""Proxi alignment without another tool (functions/align.py): the body computer's block is copied to every module that was SEEN to hold
the same block, nothing else. The block below is the public one a Giulia owner posted (multiecuscan.net/forum t=9450, 2023-05-24),
the refusal is the one from a 2024 Giulia (giuliaforums.com 67657): EPS refused byte 166 = B7 and took AF."""
import pytest

from autocan.core.model import Blocked, DiagResponse, NoData
from autocan.functions import proxi as px
from autocan.functions.align import AlignManager, REASON_DID
from autocan.session.coding import CodingManager
from autocan.session.errors import NotFound
from autocan.session.guard import Guard
from autocan.session.sgw import SgwDetector
from autocan.session.signals import SignalBus
from tests.learn.learn_fakes import Clock, FakeSettings

HEAD = ("30 34 36 32 31 30 31 35 39 34 39 4F 55 54 50 55 54 2D 53 49 54 20 18 11 28 4F 0C 40 65 10 40 19 02 02 00 00 00 C0 00 00 00 4B 0C 00 "
        "65 10 40 19 02 02 00 00 00 C0 00 00 00 41 5A E7 81 C9 82 07 F3 50 31 81 07 40 10 30 0A AA 20 04 72 41 FF 63 28 00 43 C2 B8 09 83 AC "
        "24 12 23 07 00 80 00 0C 4E 00 00 1A 04 00 89 00 5B FA 02 07 F5 05 31 20 09 72 15 3D 81 10 7B 00 EA 00 BB 10 13 A4 3D 49 03 03 3A FF "
        "4F A1 00 01 01 00 00 F0 20 08 1E 0A 0A 00 00 20 04 00 0C 1C 00 00 00 40 31 00 00 00 03 00 1A")
FORUM = bytes.fromhex(HEAD.replace(" ", "")).ljust(255, b"\0")
DID = 0x2F10            # invented: the number is found on the car, never assumed
VIN = "ZARFAEBN7P7000000"


def _block(b166):
    b = bytearray(FORUM)
    b[165] = b166
    return bytes(b)


OLD, NEW, BAD = _block(0x23), _block(0xAF), _block(0xB7)


def _ecu(key, sa, f197, name=None, bus=0):
    return {"key": key, "tx_id": 0x18DA00F1 | sa << 8, "rx_id": 0x18DAF100 | sa, "extended": True, "bus": bus, "name": name or f197,
            "identification": [{"did": 0xF197, "name": "n", "value": f197}] if f197 else []}


BCM = _ecu("bcm", 0x40, "BODYCOMPUTER")
EPS = _ecu("eps", 0x30, "EPS STEERING", bus=2)
ABS = _ecu("abs", 0x28, "ABS ESC", bus=2)
CAM = _ecu("half", 0xA6, "CAMERA HALF", bus=2)
RAD = _ecu("dasm", 0xA5, "RADAR DASM", bus=2)
IPC = _ecu("ipc", 0x60, "IPC")
AMP = _ecu("amp", 0x87, None, "Module 87", bus=1)          # reports no name: could be the key module, so never written
RFH = _ecu("rfh", 0xC7, "RF HUB")
ORC = _ecu("orc", 0x58, "AIRBAG ORC")
ECM = _ecu("ecm", 0x10, "ECM")
ALL = [BCM, EPS, ABS, CAM, RAD, IPC, AMP, RFH, ORC, ECM]


class Car:
    """Modules by address; `refuse(key, block)` -> NRC or None."""

    def __init__(self, blocks):
        self.by_tx = {e["tx_id"]: e["key"] for e in ALL}
        self.blocks = dict(blocks)
        self.requests = []
        self.refuse = lambda key, block: None
        self.silent = set()
        self.reason = b""

    async def request(self, req):
        p, key = bytes(req.payload), self.by_tx[req.tx_id]
        self.requests.append((key, p))
        if key in self.silent:
            raise NoData("geen antwoord")
        rx = req.rx_id
        neg = lambda nrc: [DiagResponse(rx, bytes([0x7F, p[0], nrc]))]
        if p[0] == 0x10:
            return [DiagResponse(rx, bytes([0x50, p[1], 0, 50, 1, 244]))]
        if p[0] == 0x22:
            did = p[1] << 8 | p[2]
            if did == REASON_DID and self.reason:
                return [DiagResponse(rx, b"\x62" + p[1:3] + self.reason)]
            if did != DID or key not in self.blocks:
                return neg(0x31)
            return [DiagResponse(rx, b"\x62" + p[1:3] + self.blocks[key])]
        if p[0] == 0x2E:
            nrc = self.refuse(key, p[3:])
            if nrc:
                return neg(nrc)
            self.blocks[key] = p[3:]
            return [DiagResponse(rx, b"\x6e" + p[1:3])]
        return neg(0x11)

    def writes(self):
        return [k for k, p in self.requests if p[0] == 0x2E]

    def services(self):
        return {p[0] for _, p in self.requests}


class Env:
    def __init__(self, tmp, blocks=None, wired=True):
        self.clock, self.bus = Clock(), SignalBus()
        self.settings = FakeSettings(allow_write=True, allow_send=True)
        self.guard = Guard(self.settings, self.bus, [], tmp / "g.json", clock=self.clock)
        self.car = Car(blocks if blocks is not None else {k["key"]: OLD for k in ALL if k is not ECM})
        self.battery, self.wired = 12.8, wired
        self.ecus = ecus = {e["key"]: dict(e) for e in ALL}
        self.vin = VIN

        def find(key):
            if key not in ecus:
                raise NotFound("weg")
            return ecus[key]
        self.coding = CodingManager(self.guard, lambda: self.car, tmp / "backups", find, lambda: self.vin, lambda: self.battery,
                                    SgwDetector(self.settings), clock=self.clock)
        self.confirmed = {"ecu": "bcm", "did": DID, "base": 1}
        self.refreshed = 0

        async def refresh():
            self.refreshed += 1
            self.stopped()
        self.al = AlignManager(self.coding, self.guard, lambda: list(ecus.values()), lambda: self.confirmed, lambda: self.vin,
                               lambda: self.wired, refresh, clock=self.clock)
        self.stopped()

    def stopped(self, speed=0.0, rpm=0.0):
        self.bus.publish("speed", speed, source="obd", t=self.clock())
        self.bus.publish("rpm", rpm, source="obd", t=self.clock())

    async def code_bcm(self, value=0x8C):
        p = await self.coding.plan("bcm", DID, [{"byte": 166, "or": value}])
        r = await self.coding.apply(p["plan_id"], True)
        assert r["ok"], r
        return r

    async def run(self, **kw):
        st = await self.al.survey()
        body = {"confirm": True, "confirm_text": "afstemmen", "modules": [m["key"] for m in st["modules"] if m["state"] == "verschilt"], **kw}
        return await self.al.apply(body, human=True)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def _m(st, key):
    return next(m for m in st["modules"] if m["key"] == key)


# ---- the real block ---------------------------------------------------------------------------------------------------------------
def test_real_giulia_block_counts_from_one_and_byte_88_is_factory_ac():
    r = px.resolve_index_base(FORUM)
    assert r["base"] == 1 and r["conflict"] is False
    assert FORUM[88 - 1] == 0xAC


# ---- survey: reads only -------------------------------------------------------------------------------------------------------------
async def test_survey_before_any_change_only_reads_and_says_whether_alignment_will_be_possible(env):
    st = await env.al.survey()
    assert env.car.services() <= {0x22}
    assert _m(st, "eps")["state"] == "gelijk" and _m(st, "amp")["state"] == "naamloos" and _m(st, "amp")["holds"] is True
    assert _m(st, "ecm")["state"] == "niet_leesbaar"
    assert _m(st, "rfh")["state"] == "nooit"
    assert st["verdict"] == "gelijk" and st["ready"] is True
    assert all(m["key"] != "bcm" for m in st["modules"])


async def test_survey_warns_before_the_change_when_the_steering_cannot_be_read(tmp_path):
    env = Env(tmp_path, {"bcm": OLD, "ipc": OLD})
    st = await env.al.survey()
    assert st["ready"] is False and "eps" in st["missing_roles"]
    assert "garage" in st["summary_nl"]


async def test_survey_shows_the_exact_byte_that_differs_after_coding(env):
    await env.code_bcm()
    st = await env.al.survey()
    assert st["verdict"] == "afstemmen"
    assert _m(st, "eps")["diff"] == [{"byte": 166, "module": "23", "bcm": "af"}]


async def test_a_readable_but_different_kind_of_block_is_never_a_target(env):
    env.car.blocks["ipc"] = b"\x01\x02\x03"
    env.car.blocks["abs"] = bytes(len(OLD))              # right length, but not this block
    await env.code_bcm()
    st = await env.al.survey()
    assert _m(st, "ipc")["state"] == "ander_blok" and _m(st, "abs")["state"] == "ander_blok"


async def test_survey_needs_the_confirmed_block(env):
    env.confirmed = None
    with pytest.raises(Blocked, match="bevestig"):
        await env.al.survey()


# ---- aligning ---------------------------------------------------------------------------------------------------------------------------
async def test_aligns_every_proven_module_steering_first_and_reads_back(env):
    await env.code_bcm()
    env.car.requests.clear()
    r = await env.run()
    assert r["ok"] is True and r["failed"] is None
    assert env.car.writes()[0] == "eps"
    assert env.car.writes()[-1] == "orc"                 # the airbag was the module that hung for two other 2024 owners: last
    assert set(env.car.writes()) == {"eps", "abs", "half", "dasm", "ipc", "orc"}
    assert all(env.car.blocks[k] == NEW for k in ("bcm", "eps", "abs", "half", "dasm", "ipc", "orc"))
    assert env.car.blocks["rfh"] == OLD and env.car.blocks["amp"] == OLD     # keys and nameless modules: never, also not here
    assert sorted(r["not_aligned"]) == ["Module 87", "RF HUB"] and "RF HUB" in r["explain"]
    assert env.car.services() <= {0x10, 0x22, 0x2E}      # no routine, no security access, no reset
    assert env.refreshed >= 6                            # speed and engine are read again for every module
    assert (await env.al.survey())["verdict"] == "gelijk"
    assert {x["module"] for x in env.coding.critical_log()} >= {"EPS STEERING", "ABS ESC"}


async def test_refusal_by_the_steering_puts_everything_back(env):
    """The 2024 Giulia: EPS says no. Nothing may stay half done."""
    await env.code_bcm()
    env.car.refuse = lambda key, b: 0x31 if key == "eps" and b[165] != 0x23 else None
    env.car.reason = b"\xa6\xb7\x87"
    r = await env.run()
    assert r["ok"] is False and r["failed"]["key"] == "eps" and r["failed"]["nrc"] == 0x31
    assert r["failed"]["reason_hex"] == "a6b787"
    assert r["rolled_back"] is True
    assert all(env.car.blocks[k] == OLD for k in ("bcm", "eps", "abs", "half", "dasm", "ipc", "amp"))


async def test_refusal_halfway_rolls_back_the_modules_already_written(env):
    await env.code_bcm()
    env.car.refuse = lambda key, b: 0x22 if key == "abs" and b[165] != 0x23 else None
    r = await env.run()
    assert r["failed"]["key"] == "abs" and r["rolled_back"] is True and "eps" in [x["key"] for x in r["rollback"]]
    assert all(env.car.blocks[k] == OLD for k in ("bcm", "eps", "abs", "ipc"))


async def test_failed_rollback_is_reported_not_hidden(env):
    await env.code_bcm()
    seen = {"abs": False}

    def refuse(key, b):
        if key == "abs":
            seen["abs"] = True
            return 0x31
        return 0x22 if key == "eps" and seen["abs"] else None
    env.car.refuse = refuse
    r = await env.run()
    assert r["ok"] is False and r["rolled_back"] is False
    assert env.car.blocks["eps"] == NEW
    assert "eps" in [x["key"] for x in r["rollback"] if not x["ok"]] and "Niet rijden" in r["explain"]


class _SilentOnce(set):
    """A module that misses exactly one request."""

    def __contains__(self, key):
        hit = super().__contains__(key)
        self.discard(key)
        return hit


def _refuses_and_is_not_read_back(env, takes_it, silent):
    """EPS answers with an NRC and the read-back right after it gets no answer: nobody knows whether it was written."""
    env.car.silent = silent

    def refuse(key, b):
        if key != "eps" or b == OLD:
            return None
        if takes_it:
            env.car.blocks[key] = b
        env.car.silent.add(key)
        return 0x31
    env.car.refuse = refuse


async def test_refusal_with_a_module_that_stays_unreadable_is_not_called_all_put_back(env):
    await env.code_bcm()
    _refuses_and_is_not_read_back(env, takes_it=False, silent=set())
    r = await env.run()
    assert r["failed"]["written"] is None and r["rolled_back"] is False
    assert "eps" in [x["key"] for x in r["rollback"] if not x["ok"]] and "Niet rijden" in r["explain"]


@pytest.mark.parametrize("takes_it", [False, True])
async def test_refusal_with_one_missed_read_back_looks_again(env, takes_it):
    await env.code_bcm()
    _refuses_and_is_not_read_back(env, takes_it, _SilentOnce())
    env.car.requests.clear()
    r = await env.run()
    assert r["failed"]["written"] is None and r["rolled_back"] is True
    assert "eps" in [x["key"] for x in r["rollback"]] and env.car.blocks["eps"] == OLD
    assert env.car.writes().count("eps") == (2 if takes_it else 1)      # only written back when it really changed


async def test_silence_stops_without_a_blind_rollback(env):
    await env.code_bcm()
    st = await env.al.survey()
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]
    env.car.refuse = lambda key, b: (_ for _ in ()).throw(NoData("stil")) if key == "eps" else None
    import autocan.session.coding as c
    c_wait, c.LATE_COMMIT_WAIT_S = c.LATE_COMMIT_WAIT_S, 0
    try:
        r = await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": keys}, human=True)
    finally:
        c.LATE_COMMIT_WAIT_S = c_wait
    assert r["ok"] is False and r["rolled_back"] is None and r["failed"]["written"] is None
    assert env.car.blocks["bcm"] == NEW and env.car.blocks["abs"] == OLD


# ---- refusals before anything is written -------------------------------------------------------------------------------------------------
async def _expect_blocked(env, match, human=True, **body):
    await env.code_bcm()
    st = await env.al.survey()
    env.car.requests.clear()
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]
    with pytest.raises(Blocked, match=match):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": keys, **body}, human=human)
    assert env.car.writes() == []


async def test_agent_can_never_align(env):
    await _expect_blocked(env, "mens", human=False)


async def test_needs_the_typed_word(env):
    await _expect_blocked(env, "afstemmen", confirm_text="ja")


async def test_module_list_must_be_what_the_person_saw(env):
    await _expect_blocked(env, "lijst", modules=["eps"])


async def test_needs_a_cable(tmp_path):
    await _expect_blocked(Env(tmp_path, wired=None), "kabel")


async def test_needs_a_fresh_survey_of_the_same_block(env):
    await env.code_bcm()
    st = await env.al.survey()
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]
    env.car.blocks["bcm"] = _block(0xA7)
    env.car.requests.clear()
    with pytest.raises(Blocked, match="opnieuw"):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": keys}, human=True)
    env.car.blocks["bcm"] = NEW
    env.clock.advance(3600)
    env.stopped()
    with pytest.raises(Blocked, match="opnieuw"):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": keys}, human=True)
    assert env.car.writes() == []


async def test_lane_setting_3_is_refused_because_a_real_2024_steering_refused_it(tmp_path):
    env = Env(tmp_path, {**{k["key"]: OLD for k in ALL}, "bcm": BAD})
    st = await env.al.survey()
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]
    with pytest.raises(Blocked, match="166"):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": keys}, human=True)
    assert env.car.writes() == []


async def test_coding_plan_refuses_filepiloot_on_lane_setting_3(tmp_path):
    env = Env(tmp_path, {"bcm": _block(0x33)})
    with pytest.raises(Blocked, match="stand 3"):
        await env.coding.plan("bcm", DID, [{"byte": 166, "or": 0x8C}])


async def test_battery_and_speed_rules_hold_for_every_module(env):
    await env.code_bcm()
    st = await env.al.survey()
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]
    env.battery = 11.9
    with pytest.raises(Blocked, match="accu"):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": keys}, human=True)
    assert env.car.writes() == ["bcm"]


async def test_battery_sagging_halfway_stops_cleanly(env):
    await env.code_bcm()
    st = await env.al.survey()
    keys = [m["key"] for m in st["modules"] if m["state"] == "verschilt"]

    def refuse(key, b):
        if key == "eps":
            env.battery = 11.5
        return None
    env.car.refuse = refuse
    r = await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": keys}, human=True)
    assert r["ok"] is False and r["rolled_back"] is None and [x["key"] for x in r["done"]] == ["eps"]
    assert "accu" in r["explain"].lower()
    # after charging, the same button simply finishes the rest
    env.battery, env.car.refuse = 12.9, (lambda key, b: None)
    r = await env.run()
    assert r["ok"] is True and env.car.blocks["abs"] == NEW


async def test_refusal_in_a_second_run_also_undoes_what_the_first_run_wrote(env):
    await env.code_bcm()

    def sag(key, b):
        if key == "eps":
            env.battery = 11.5
        return None
    env.car.refuse = sag
    assert (await env.run())["ok"] is False and env.car.blocks["eps"] == NEW
    env.battery = 12.9
    env.car.refuse = lambda key, b: 0x31 if key == "abs" and b != OLD else None
    r = await env.run()
    assert r["failed"]["key"] == "abs" and r["rolled_back"] is True
    assert all(env.car.blocks[k] == OLD for k in ("bcm", "eps", "abs", "half"))


async def test_body_computer_goes_back_to_what_the_modules_hold_not_just_one_change(env):
    """Two changes were made before aligning: undoing only the last one would leave the body computer different from the rest."""
    await env.code_bcm()
    env.clock.advance(5)
    env.stopped()
    p = await env.coding.plan("bcm", DID, [{"byte": 167, "or": 0x08}])
    assert (await env.coding.apply(p["plan_id"], True))["ok"]
    env.car.refuse = lambda key, b: 0x31 if key == "eps" and b != OLD else None
    r = await env.run()
    assert r["rolled_back"] is True and env.car.blocks["bcm"] == OLD


async def test_an_old_alignment_backup_from_before_the_change_is_never_used(env):
    await env.code_bcm()
    assert (await env.run())["ok"] is True                # everything on NEW, with alignment backups holding OLD
    env.clock.advance(60)
    env.stopped()
    p = await env.coding.plan("bcm", DID, [{"byte": 167, "or": 0x08}])
    assert (await env.coding.apply(p["plan_id"], True))["ok"]
    env.car.blocks["ipc"] = env.car.blocks["bcm"]          # some other tool already did this one
    env.car.refuse = lambda key, b: 0x31 if key == "eps" and b != NEW else None
    r = await env.run()
    assert env.car.blocks["ipc"] != OLD and env.car.blocks["bcm"] == NEW and r["rolled_back"] is False
    assert "Niet rijden" in r["explain"]


async def test_says_beforehand_that_the_key_module_holds_the_block_too_and_stays_behind(env):
    st = await env.al.survey()
    assert _m(st, "rfh")["state"] == "nooit" and _m(st, "rfh")["holds"] is True
    assert "RF HUB" in st["summary_nl"] and "garage" in st["summary_nl"]
    del env.car.blocks["rfh"]
    st = await env.al.survey()
    assert _m(st, "rfh")["holds"] is False and "RF HUB" not in st["summary_nl"]


# ---- found by review, 2026-12-22 --------------------------------------------------------------------------------------------------------
async def test_a_key_module_that_reports_no_name_is_never_written(env):
    env.ecus["rfh"].update(name="Module 18DAC7F1", identification=[])
    env.ecus["amp"].update(tx_id=0x18DA87F1)
    await env.code_bcm()
    r = await env.run()
    assert r["ok"] is True and env.car.blocks["rfh"] == OLD and "rfh" not in env.car.writes()


async def test_the_rf_hub_address_is_refused_whatever_name_it_reports(env):
    env.ecus["rfh"].update(name="BODY HUB", identification=[{"did": 0xF197, "name": "n", "value": "BODY HUB"}])
    await env.code_bcm()
    await env.run()
    assert env.car.blocks["rfh"] == OLD


async def test_refuses_to_start_when_the_way_back_is_missing(env):
    """Another program changed the body computer: AutoCAN has no backup that matches what the modules hold."""
    env.car.blocks["bcm"] = NEW
    st = await env.al.survey()
    with pytest.raises(Blocked, match="back-up"):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": [m["key"] for m in st["modules"] if m["state"] == "verschilt"]},
                           human=True)
    assert env.car.writes() == []


async def test_an_older_backup_with_another_block_is_not_a_way_back(env):
    await env.code_bcm()
    assert (await env.run())["ok"]
    other = _block(0x27)
    for k in ("eps", "abs", "half", "dasm", "ipc", "orc"):
        env.car.blocks[k] = other                          # another tool aligned everything on something else
    st = await env.al.survey()
    env.car.requests.clear()
    with pytest.raises(Blocked, match="back-up"):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": [m["key"] for m in st["modules"] if m["state"] == "verschilt"]},
                           human=True)
    assert env.car.writes() == []


async def test_success_of_the_way_back_is_read_not_assumed(env):
    await env.code_bcm()
    env.car.refuse = lambda key, b: 0x31 if key == "abs" and b != OLD else None
    real = env.coding.align_restore

    async def lying(*a, **kw):
        await real(*a, **kw)
        env.car.blocks["eps"] = NEW                         # the module loses it again after the read-back
        return {"ok": True, "explain": ""}
    env.coding.align_restore = lying
    r = await env.run()
    assert r["rolled_back"] is False and "EPS" in r["explain"]


async def test_nothing_else_is_written_while_the_run_lasts(env):
    import asyncio
    from autocan.core.model import Busy
    await env.code_bcm()
    env.clock.advance(1)
    env.stopped()
    p = await env.coding.plan("bcm", DID, [{"byte": 167, "or": 0x08}])
    seen = []
    bcm_backup = next(x["id"] for x in env.coding.backups() if x["ecu"]["key"] == "bcm")

    async def intruder():
        assert env.coding.write_lock.locked()
        if not seen:                                        # the plan is dropped as soon as a module is written
            with pytest.raises(Busy):
                await env.coding.apply(p["plan_id"], True)
        with pytest.raises(Busy):
            await env.coding.restore(bcm_backup, True)
        seen.append(1)
    inner = env.al._refresh

    async def refresh():
        await inner()
        await asyncio.create_task(intruder())
    env.al._refresh = refresh
    r = await env.run()
    assert r["ok"] is True and len(seen) >= 6 and env.car.blocks["bcm"] == NEW
    assert not env.coding.write_lock.locked()


async def test_body_computer_changed_by_something_else_during_the_run_is_not_called_ok(env):
    await env.code_bcm()

    def meddle(key, b):
        env.car.blocks["bcm"] = _block(0xA7)
        return None
    env.car.refuse = meddle
    r = await env.run()
    assert r["ok"] is False and "bodycomputer" in r["explain"].lower()


async def test_a_new_change_makes_the_old_overview_and_result_disappear(env):
    await env.al.survey()
    await env.code_bcm()
    assert env.al.status()["verdict"] == "onbekend" and env.al.status()["ready"] is False
    assert (await env.run())["ok"] and env.al.status()["last_run"]["ok"]
    env.clock.advance(1)
    env.stopped()
    p = await env.coding.plan("bcm", DID, [{"byte": 167, "or": 0x08}])
    await env.coding.apply(p["plan_id"], True)
    assert env.al.status()["last_run"] is None


async def test_the_result_belongs_to_one_car(env):
    await env.code_bcm()
    assert (await env.run())["ok"]
    env.vin = "ZARFAEBN7P7000001"
    assert env.al.status()["last_run"] is None


async def test_a_module_that_had_the_block_and_is_silent_now_blocks_the_run(env):
    await env.al.survey()
    await env.code_bcm()
    env.car.silent.add("ipc")
    st = await env.al.survey()
    assert "IPC" in st["problem_nl"] and st["ready"] is False
    with pytest.raises(Blocked, match="IPC"):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": [m["key"] for m in st["modules"] if m["state"] == "verschilt"]},
                           human=True)
    env.car.silent.clear()
    assert (await env.run())["ok"] is True


async def test_no_answer_to_the_session_request_is_silence_not_a_refusal(env):
    await env.code_bcm()
    st = await env.al.survey()
    real = env.car.request

    async def request(req):
        if env.car.by_tx[req.tx_id] == "half" and bytes(req.payload)[0] == 0x10:
            raise NoData("stil")
        return await real(req)
    env.car.request = request
    r = await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": [m["key"] for m in st["modules"] if m["state"] == "verschilt"]},
                           human=True)
    assert r["rolled_back"] is None and env.car.blocks["eps"] == NEW and "Niet rijden" in r["explain"]


async def test_an_unfinished_run_survives_a_restart_of_autocan(env):
    import asyncio
    await env.code_bcm()
    st = await env.al.survey()

    def die(key, b):
        if key == "abs":
            raise asyncio.CancelledError                    # power gone
        return None
    env.car.refuse = die
    with pytest.raises(asyncio.CancelledError):
        await env.al.apply({"confirm": True, "confirm_text": "afstemmen", "modules": [m["key"] for m in st["modules"] if m["state"] == "verschilt"]},
                           human=True)
    env.car.refuse = lambda key, b: None
    fresh = AlignManager(env.coding, env.guard, lambda: list(env.ecus.values()), lambda: env.confirmed, lambda: env.vin, lambda: True, env.al._refresh,
                         clock=env.clock)
    last = fresh.status()["last_run"]
    assert last["ok"] is False and "EPS" in last["explain"] and "Niet rijden" in last["explain"]
    env.al = fresh
    assert (await env.run())["ok"] is True
    again = AlignManager(env.coding, env.guard, lambda: [], lambda: env.confirmed, lambda: env.vin, lambda: True, env.al._refresh, clock=env.clock)
    assert again.status()["last_run"] is None


async def test_two_modules_under_one_key_are_not_written(env):
    env.al._ecus = lambda: [*env.ecus.values(), dict(EPS, bus=1)]
    await env.code_bcm()
    st = await env.al.survey()
    assert {m["state"] for m in st["modules"] if m["key"] == "eps"} == {"nooit"}


async def test_another_car_does_not_wipe_the_warning_about_an_unfinished_run(env):
    env.al._remember({"vin": VIN, "ok": False, "done": [], "current": "EPS", "explain": ""})
    env.vin = "ZARFAEBN7P7000001"
    env.al._remember({"vin": env.vin, "ok": False, "done": [], "current": "ABS", "explain": ""})
    env.al._remember(None)
    assert env.al.status()["last_run"] is None
    env.vin = VIN
    assert "EPS" in env.al.status()["last_run"]["explain"]


async def test_without_a_coding_service_the_status_still_answers(env):
    al = AlignManager(None, env.guard, lambda: [], lambda: None, lambda: VIN, lambda: None, env.al._refresh)
    assert al.status()["verdict"] == "onbekend" and al.status()["last_run"] is None
