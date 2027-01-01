"""Recipe writes (autocan_bits), the block search and the human confirmation, on a fake ECU. All data here is fabricated."""
import json
import sys
from pathlib import Path

import pytest

from autocan.agent import policy
from autocan.core.model import Blocked
from autocan.functions import finder as fnd
from autocan.functions import recipes as rc
from autocan.functions.manager import FunctionsManager
from autocan.session.coding import CodingManager
from autocan.session.errors import BadRequest, NotFound
from autocan.session.guard import Guard
from autocan.session.signals import SignalBus

from func_fixtures import fabricated_proxi

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "learn"))
from learn_fakes import Clock, FakeAdapter, FakeSettings          # noqa: E402

DID = 0x2023
VIN = "ZARFAEBN7J7000000"
BCM = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "bus": 0, "name": "Bodycomputer",
       "identification": [{"did": 0xF197, "name": "n", "value": "BODYCOMPUTER"}]}
ECM = {"key": "7e0", "tx_id": 0x7E0, "rx_id": 0x7E8, "extended": False, "bus": 0, "name": "Motor"}
GIULIA = {"make": "Alfa Romeo", "model": "Giulia", "year": 2019, "engine": None}
FN = "alfa_mirror_autofold"


class Env:
    def __init__(self, tmp, block=None, sgw="omzeild", allow_write=True, recipes_dir=None):
        self.clock = Clock()
        self.bus = SignalBus()
        self.settings = FakeSettings(allow_write=allow_write)
        self.guard = Guard(self.settings, self.bus, [], tmp / "g.json", clock=self.clock)
        self.block = block if block is not None else fabricated_proxi(0)
        self.ad = FakeAdapter({DID: self.block})
        self.ecus = {"740": BCM, "7e0": ECM}

        def find(key):
            if key not in self.ecus:
                raise NotFound("weg")
            return self.ecus[key]

        self.coding = CodingManager(self.guard, lambda: self.ad, tmp / "backups", find, lambda: VIN, lambda: 12.6, clock=self.clock)
        self.sgw_state = sgw
        self.vin = VIN

        self.ecm_answers = True               # False = the engine ECU gives no engine speed (rpm unknown)

        async def refresh():
            self.bus.publish("speed", 0.0, source="obd", t=self.clock())
            if self.ecm_answers:
                self.bus.publish("rpm", 0.0, source="obd", t=self.clock())  # v3.9: engine off must be known

        self.mgr = FunctionsManager(profile=lambda: GIULIA, coding=self.coding, guard=self.guard, vin=lambda: self.vin, settings=self.settings,
                                    signals=lambda k, a: self.bus.fresh(k, a, now=self.clock()), sgw=lambda: {"effective": self.sgw_state},
                                    refresh=refresh, finder=fnd.BlockFinder(lambda: self.ad, pace=0, read_timeout=0.05),
                                    ecus=lambda: [BCM, ECM], battery=lambda: 12.6, recipes_dir=recipes_dir, clock=self.clock)

    @property
    def data(self):
        return bytes(self.ad.dids[DID])

    async def confirm(self, base=None):
        return await self.mgr.confirm_block({"ecu": "740", "did": DID, "confirm": True, **({"index_base": base} if base is not None else {})}, human=True)


class FakeJob:
    def __init__(self):
        self.result = None
        self.notes = []

    def update(self, *_a, **_k):
        pass

    def note(self, line):
        self.notes.append(line)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def item(env, fid=FN, human=True):
    return next(i for i in env.mgr.list_functions(human=human)["items"] if i["id"] == fid)


# ---- recipes -------------------------------------------------------------------------------------------------------------
def test_only_recipes_with_exact_values_are_writable():
    items = rc.load_all()["items"]
    bits = {k: v for k, v in items.items() if v["apply_mode"] == "autocan_bits"}
    assert set(bits) == {"alfa_comfort_windows", "alfa_after_wipe", "alfa_mirror_autofold", "alfa_paddle_logic"}
    f = {k: (v["fields"][0]["byte"], v["fields"][0]["mask"], v["fields"][0]["on"], v["fields"][0]["off"]) for k, v in bits.items()}
    assert f["alfa_comfort_windows"] == (58, 0x02, [0x02], [0x00])
    assert f["alfa_after_wipe"] == (126, 0x20, [0x00], [0x20])         # inverted, as the source says
    assert f["alfa_mirror_autofold"] == (146, 0x20, [0x20], [0x00])
    assert f["alfa_paddle_logic"] == (156, 0x10, [0x00], [0x10])          # "on" is European: the bit is 0
    assert {k for k, v in bits.items() if v["safety_relevant"]} == {"alfa_paddle_logic"}     # how neutral is chosen: a human confirms it, never an agent
    # contested or multi-byte recipes stay with another tool, and say why
    assert items["alfa_front_parking"]["apply_mode"] == "tool" and "8 kanalen" in items["alfa_front_parking"]["why_not_autocan_nl"]
    assert items["alfa_auto_on_comfort"]["apply_mode"] == "tool" and "twee bytes" in items["alfa_auto_on_comfort"]["why_not_autocan_nl"]


def _raw(**over):
    base = {"id": "x_recipe", "name_nl": "n", "what_nl": "w", "category": "comfort", "makes": ["alfa_romeo"], "models": ["giulia"], "reported_for": "r",
            "confidence": "een_bron", "confidence_nl": "c", "sources": ["https://example.org/a"], "hardware_needed": "h", "tool": "t", "risk": "laag",
            "safety_relevant": False, "apply_mode": "autocan_bits", "requires_alignment": True, "steps_nl": ["s"],
            "fields": [{"byte": 146, "mask": "20", "aan": "20", "uit": "00", "label_nl": "l"}]}
    return {**base, **over}


@pytest.mark.parametrize("bad", [
    {"fields": []},
    {"fields": [{"byte": 146, "mask": "20", "aan": "20", "uit": "00"}, {"byte": 147, "mask": "20", "aan": "20", "uit": "00"}]},
    {"fields": [{"byte": 146, "mask": "20", "aan": "20", "uit": "20"}]},
    {"fields": [{"byte": 146, "mask": "20", "aan": "20"}]},
    {"fields": [{"byte": 66, "mask": "20", "aan": "20", "uit": "00"}]},                # forbidden byte
    {"fields": [{"byte": 166, "mask": "04", "aan": "04", "uit": "00"}]},               # a catalog byte
    {"requires_alignment": None},
    {"reading_only": True},
])
def test_vague_recipes_cannot_be_autocan_bits(bad):
    with pytest.raises(rc.RecipeError):
        rc.normalize_item(_raw(**bad), "test")


def test_a_car_pack_never_adds_writable_bytes(tmp_path):
    env = Env(tmp_path)
    env.mgr._pack_items = lambda: [_raw(id="pack_recipe")]
    it = item(env, "pack_recipe")
    assert it["recipe"]["apply_mode"] == "tool" and it["apply"]["stage"] == "tool" and it["can_apply"] != "ja"
    assert 146 in env.coding._bit_fields and "autopakket" in it["apply"]["why_not_nl"]


# ---- finder ---------------------------------------------------------------------------------------------------------------
class SentAdapter(FakeAdapter):
    def __init__(self, dids):
        super().__init__(dids)
        self.sids = []

    async def request(self, req):
        self.sids.append(req.payload[0])
        return await super().request(req)


async def test_finder_only_reads_and_stops_on_the_anchor():
    ad = SentAdapter({0x1000: fabricated_proxi(0), 0x1001: bytes(250)})
    res = await fnd.BlockFinder(lambda: ad, pace=0, read_timeout=0.05).run(FakeJob(), BCM, 0x0FFF, 0x1005)
    assert set(ad.sids) == {0x22} and res["confident"] is True and res["best"]["did"] == 0x1000
    assert res["checked"] == 2                                     # stopped right after the anchor, no sweep to the end
    assert any("OUTPUT-SIT" in r for r in res["best"]["reasons_nl"]) and any("tweede keer" in r for r in res["best"]["reasons_nl"])


async def test_finder_two_equal_candidates_is_not_confident():
    block = bytearray(fabricated_proxi(0, output_sit=False))
    ad = FakeAdapter({0x1000: bytes(block), 0x1001: bytes(block)})
    res = await fnd.BlockFinder(lambda: ad, pace=0).run(FakeJob(), BCM, 0x1000, 0x1002, stop_on_strong=False)
    assert res["confident"] is False and res["best"] is None and len(res["candidates"]) == 2


async def test_finder_ignores_short_blocks_and_needs_a_stable_block():
    class Changing(FakeAdapter):
        async def request(self, req):
            out = await super().request(req)
            if req.payload[0] == 0x22:
                self.dids[0x1000] = bytes(fabricated_proxi(0, overrides={146: self.dids[0x1000][146] ^ 0x20}))
            return out

    ad = Changing({0x1000: fabricated_proxi(0), 0x1001: b"\x01\x02\x03"})
    res = await fnd.BlockFinder(lambda: ad, pace=0).run(FakeJob(), BCM, 0x1000, 0x1002, stop_on_strong=False)
    assert [c["did"] for c in res["candidates"]] == [0x1000]
    assert res["candidates"][0]["stable"] is False and res["confident"] is False


def test_body_computer_only_selection(env):
    assert fnd.pick_body_ecu([ECM, BCM], env.guard)["key"] == "740"
    assert fnd.pick_body_ecu([ECM], env.guard) is None
    radio = {"key": "r", "tx_id": 0x7A0, "rx_id": 0x7A8, "name": "Radio", "identification": [{"did": 0xF197, "value": "RADIO"}]}
    assert fnd.pick_body_ecu([radio], env.guard) is None           # allowed for coding, but not the body computer


# ---- plan / write -----------------------------------------------------------------------------------------------------------
async def _flow_ready(env):
    job = FakeJob()
    await env.mgr.run_scan(job, {"from": DID - 1, "to": DID + 1})
    await env.confirm()
    env.bus.publish("speed", 0.0, source="obd", t=env.clock())
    env.bus.publish("rpm", 0.0, source="obd", t=env.clock())  # v3.9: engine off must be known


async def test_both_directions_only_touch_the_masked_bit(env):
    await _flow_ready(env)
    before = env.data
    plan = await env.mgr.plan(FN, {"want": "aan"}, human=True)
    assert plan["mode"] == "autocan" and plan["plan"]["diff"][0]["after"] == "20" and env.data == before
    res = await env.coding.apply(plan["plan_id"], True, True)
    assert res["verified"] is True and env.data[146] == 0x20 and item(env)["state"] == "aan"
    plan = await env.mgr.plan(FN, {"want": "uit"}, human=True)
    assert plan["plan"]["diff"][0]["after"] == "00"
    res = await env.coding.apply(plan["plan_id"], True, True)
    assert res["verified"] is True and env.data == before and item(env)["state"] == "uit"


async def test_nothing_to_do_is_said_plainly(env):
    await _flow_ready(env)
    plan = await env.mgr.plan(FN, {"want": "uit"}, human=True)
    assert plan["nothing_to_do"] is True and plan["plan"]["diff"] == [] and "al uit" in plan["explain_nl"]


async def test_hex_want_is_refused_for_a_recipe(env):
    await _flow_ready(env)
    with pytest.raises(BadRequest):
        await env.mgr.plan(FN, {"want": "20"}, human=True)


async def test_plan_bits_refuses_what_is_not_a_registered_recipe(env):
    for ch, why in [({"byte": 66, "mask": 0x20, "target": 0x20}, "66"), ({"byte": 166, "mask": 0x04, "target": 0x04}, "catalogus"),
                    ({"byte": 200, "mask": 0x01, "target": 0x01}, "recepten"), ({"byte": 146, "mask": 0x60, "target": 0x20}, "recepten"),
                    ({"byte": 146, "mask": 0x20, "target": 0x10}, "recepten")]:
        with pytest.raises(Blocked, match=why):
            await env.coding.plan_bits("740", DID, ch, 0)
    with pytest.raises(Blocked, match="niet bewezen"):
        await env.coding.plan_bits("740", DID, {"byte": 146, "mask": 0x20, "target": 0x20}, None)


async def test_block_changed_since_confirmation_is_refused(env):
    await _flow_ready(env)
    changed = bytearray(env.data)
    changed[30] ^= 0xFF                                             # a byte AutoCAN never writes
    env.ad.dids[DID] = bytes(changed)
    with pytest.raises(Blocked, match="veranderd op plaatsen"):
        await env.mgr.plan(FN, {"want": "aan"}, human=True)


async def test_anchor_gone_voids_the_proof(env):
    await _flow_ready(env)
    env.mgr._confirmed["block"] = env.mgr._confirmed["block"][:12] + b"\x00" * 10 + env.mgr._confirmed["block"][22:]
    env.ad.dids[DID] = bytes(env.mgr._confirmed["block"])
    with pytest.raises(Blocked, match="OUTPUT-SIT"):
        await env.mgr.plan(FN, {"want": "aan"}, human=True)


async def test_confirmation_is_void_for_another_car(env):
    await _flow_ready(env)
    env.vin = "ZARFAEBN7J7000001"
    assert item(env)["apply"]["stage"] == "zoek_blok"
    with pytest.raises(Blocked, match="Zoek mijn instellingen"):
        await env.mgr.plan(FN, {"want": "aan"}, human=True)


async def test_a_new_search_voids_the_confirmation(env):
    await _flow_ready(env)
    await env.mgr.run_scan(FakeJob(), {"from": DID, "to": DID})
    assert env.mgr.block_status()["state"] == "gevonden"
    with pytest.raises(Blocked, match="Zoek mijn instellingen"):
        await env.mgr.plan(FN, {"want": "aan"}, human=True)


async def test_confirm_needs_a_human_and_the_body_computer(env):
    with pytest.raises(Blocked, match="mens"):
        await env.mgr.confirm_block({"ecu": "740", "did": DID, "confirm": True}, human=False)
    with pytest.raises(Blocked, match="Bevestig"):
        await env.mgr.confirm_block({"ecu": "740", "did": DID}, human=True)
    with pytest.raises(Blocked, match="alleen-lezen"):
        await env.mgr.confirm_block({"ecu": "7e0", "did": DID, "confirm": True}, human=True)


async def test_human_base_against_the_anchor_is_refused(env):
    with pytest.raises(Blocked, match="OUTPUT-SIT"):
        await env.confirm(base=1)


async def test_without_anchor_only_a_human_sets_the_numbering(tmp_path):
    env = Env(tmp_path, block=fabricated_proxi(0, output_sit=False))
    env.bus.publish("speed", 0.0, source="obd", t=env.clock())
    env.bus.publish("rpm", 0.0, source="obd", t=env.clock())  # v3.9: engine off must be known
    conf = await env.confirm()
    assert conf["block"]["base"] is None and conf["block"]["needs_base_choice"] is True
    with pytest.raises(Blocked, match="niet bewezen"):
        await env.mgr.plan(FN, {"want": "aan"}, human=True)
    conf = await env.confirm(base=0)
    assert conf["block"]["base_source"] == "mens"
    plan = await env.mgr.plan(FN, {"want": "aan"}, human=True)
    assert any("zelf" in w for w in plan["warnings_nl"])
    # an agent cannot bring its own numbering
    with pytest.raises(Blocked, match="mens"):
        await env.mgr.plan(FN, {"want": "aan", "index_base": 1}, human=False)


async def test_sgw_and_engine_are_checked_again_right_before_the_write(env):
    await _flow_ready(env)
    plan = await env.mgr.plan(FN, {"want": "aan"}, human=True)
    env.sgw_state = "aanwezig"
    with pytest.raises(Blocked, match="Security Gateway"):
        await env.coding.apply(plan["plan_id"], True, True)
    env.sgw_state = "omzeild"
    env.bus.publish("rpm", 900.0, source="obd", t=env.clock())
    with pytest.raises(Blocked, match="motor"):
        await env.coding.apply(plan["plan_id"], True, True)
    assert env.ad.dids[DID][146] == env.block[146]


# ---- restore --------------------------------------------------------------------------------------------------------------
async def test_restore_is_allowed_for_the_recipe_byte_and_agent_only_when_harmless(env):
    await _flow_ready(env)
    original = env.data
    res = await env.coding.apply((await env.mgr.plan(FN, {"want": "aan"}, human=True))["plan_id"], True, True)
    assert (await env.coding.restore(res["backup"], True, True, agent=True))["verified"] is True and env.data == original
    assert item(env)["state"] == "uit"


async def test_restore_refuses_bits_outside_the_mask(env):
    fields = env.coding._bit_fields
    a = bytearray(env.block)
    b = bytearray(env.block)
    b[146] ^= 0x40                                                  # not the recipe's bit
    with pytest.raises(Blocked):
        CodingManager._check_restore_diff(bytes(a), bytes(b), bit_fields=fields)


def test_restore_of_a_safety_recipe_byte_is_refused_for_an_agent():
    with pytest.raises(Blocked):
        policy.check_recipe_restore({"name": "x", "safety_relevant": True})
    with pytest.raises(Blocked):
        policy.check_recipe_restore({"name": "x"})
    policy.check_recipe_restore({"name": "x", "safety_relevant": False})


async def test_restore_uses_the_numbering_of_the_write(tmp_path):
    env = Env(tmp_path, block=fabricated_proxi(0, output_sit=False, overrides={87: 0xCC, 88: 0x11}))      # byte-88 evidence points the other way
    env.bus.publish("speed", 0.0, source="obd", t=env.clock())
    env.bus.publish("rpm", 0.0, source="obd", t=env.clock())  # v3.9: engine off must be known
    await env.confirm(base=0)
    original = env.data
    res = await env.coding.apply((await env.mgr.plan(FN, {"want": "aan"}, human=True))["plan_id"], True, True)
    assert (await env.coding.restore(res["backup"], True, True))["verified"] is True and env.data == original


# ---- safety relevant recipe (none bundled; the rule must hold when one is added) ----------------------------------------------
async def test_safety_relevant_recipe_keeps_confirmation_and_stays_from_agents(tmp_path):
    d = tmp_path / "recipes"
    d.mkdir()
    (d / "t.json").write_text(json.dumps({"schema": 1, "group": "t", "label": "t", "tool_nl": "", "hardware_nl": "", "items": [_raw(id="t_safe", safety_relevant=True, safety_note_nl="Raakt de veiligheid.")]}), encoding="utf-8")
    env = Env(tmp_path, recipes_dir=d)
    await _flow_ready(env)
    with pytest.raises(Blocked, match="agent"):
        await env.mgr.plan("t_safe", {"want": "aan"}, human=False)
    with pytest.raises(Blocked, match="safety_confirm"):
        await env.mgr.plan("t_safe", {"want": "aan"}, human=True)
    plan = await env.mgr.plan("t_safe", {"want": "aan", "safety_confirm": True}, human=True)
    assert plan["mode"] == "autocan" and plan["plan_id"]
    with pytest.raises(Blocked):
        policy.check_function(item(env, "t_safe", human=False))


def test_agent_policy_allows_a_comfort_recipe(env):
    policy.check_function(item(env, FN, human=False))


# ---- why not -----------------------------------------------------------------------------------------------------------------
def test_each_function_says_why_not_and_what_is_needed(env):
    it = item(env, "alfa_front_parking")
    assert it["can_apply"] == "via_tool" and it["apply"]["button"] is False and "8 kanalen" in it["apply"]["why_not_nl"]
    assert any("adapter" in n for n in it["apply"]["needs_nl"]) and any("Security Gateway-bypass" in n for n in it["apply"]["needs_nl"])
    env.sgw_state = "waarschijnlijk"
    it = item(env)
    assert it["apply"]["stage"] == "sgw" and "bypass" in " ".join(it["apply"]["needs_nl"]).lower()


def test_unknown_model_asks_for_the_model(tmp_path):
    env = Env(tmp_path)
    env.mgr._profile = lambda: {"make": "Alfa Romeo", "model": None}
    it = item(env)
    assert it["can_apply"] == "via_tool" and it["apply"]["stage"] == "kies_model" and "model" in it["apply"]["why_not_nl"]


async def test_preflight_is_plain_and_writes_nothing(env):
    await _flow_ready(env)
    before = env.data
    pre = await env.mgr.preflight(FN, "aan", human=True)
    assert pre["ok"] is True and env.data == before and {c["key"] for c in pre["checks"]} >= {"schrijven", "sgw", "stil", "motor", "contact", "lader", "blok"}
    assert next(c for c in pre["checks"] if c["key"] == "motor")["state"] == "ok"
    env.ecm_answers = False
    env.bus.publish("rpm", 0.0, source="obd", t=env.clock() - 60)          # stale = unknown: v3.9 makes that a blocker
    pre_unknown = await env.mgr.preflight(FN, "aan", human=True)
    motor = next(c for c in pre_unknown["checks"] if c["key"] == "motor")
    assert motor["state"] == "onbekend" and motor["hard"] is True and pre_unknown["ok"] is False
    env.ecm_answers = True
    env.bus.publish("rpm", 0.0, source="obd", t=env.clock())
    assert next(c for c in pre["checks"] if c["key"] == "lader")["state"] == "ok"
    env.settings["allow_write"] = False
    pre = await env.mgr.preflight(FN, "aan", human=True)
    assert pre["ok"] is False and any("Schrijven" in b for b in pre["blockers_nl"])
