import asyncio
import json
from types import SimpleNamespace

import pytest

from autocan.core.model import Blocked
from autocan.session.errors import BadRequest
from autocan.service.displays import DisplayRunner, DisplayStore, decode_channel
from autocan.service.replace import ModuleReplacement
from autocan.service.report import WorkshopReport, mask_vin


class FakeCoding:
    def __init__(self):
        self.blocks = {}
        self.written = []
        self.plans = {}
        self.restored = []

    def catalog(self):
        return {"block": None}

    async def read(self, key, did):
        return {"hex": self.blocks[(key, did)].hex()}

    async def plan(self, key, did, changes, index_base=None):
        for c in changes:
            if c["byte"] == 9:
                raise Blocked("niet in catalogus")
        pid = f"p{len(self.plans)}"
        self.plans[pid] = (key, did, changes)
        return {"plan_id": pid}

    async def apply(self, pid, confirm, charger=False):
        self.written.append(self.plans[pid])
        return {"ok": True, "verified": True, "backup": f"bk_{pid}"}

    async def restore(self, bid, confirm, charger=False):
        self.restored.append(bid)
        return {"ok": True, "verified": True}


def old_new():
    base = bytearray(range(16))
    new = bytearray(base)
    new[4] = 0xAA
    new[9] = 0xBB
    return bytes(base), bytes(new)


async def test_replace_candidates_and_refusals(session, home):
    session.coding = FakeCoding()
    rp = ModuleReplacement(session, home)
    c = {i["key"]: i for i in rp.candidates()["items"]}
    assert c["7A0:7A8"]["offered"] is False and c["7A0:7A8"]["mode"] == "geweigerd"
    assert c["7E0:7E8"]["mode"] == "alleen_recepten"
    assert c["740:748"]["mode"] == "coderen"
    with pytest.raises(BadRequest):
        await rp.snapshot("7A0:7A8", [0x0100])


async def test_replace_body_plan_apply_undo_and_forbidden_dids(session, home):
    cod = session.coding = FakeCoding()
    old, new = old_new()
    cod.blocks[("740:748", 0x2023)] = old
    rp = ModuleReplacement(session, home)
    snap = await rp.snapshot("740:748", [0x2023, 0xF190])
    assert snap["dids"] == ["2023"] and snap["skipped_nl"]
    cod.blocks[("740:748", 0x2023)] = new
    plan = await rp.plan("740:748", snap["snapshot_id"], index_base=0)
    assert [c["byte"] for c in plan["coding_changes"]] == [4]      # byte 9 geweigerd door de codering
    assert plan["refused_nl"]
    with pytest.raises(BadRequest):
        await rp.apply(plan["plan_id"], human=False)
    r = await rp.apply(plan["plan_id"], human=True)
    assert r["applied"] and cod.written and r["backups"]
    u = await rp.undo(plan["plan_id"], human=True)
    assert u["undone"] and cod.restored == r["backups"]


async def test_replace_refused_write_is_not_a_success_and_undo_can_be_retried(session, home):
    cod = session.coding = FakeCoding()
    old, new = old_new()
    for did in (0x2023, 0x2024):
        cod.blocks[("740:748", did)] = old
    rp = ModuleReplacement(session, home)
    snap = await rp.snapshot("740:748", [0x2023, 0x2024])
    for did in (0x2023, 0x2024):
        cod.blocks[("740:748", did)] = new
    plan = await rp.plan("740:748", snap["snapshot_id"], index_base=0)
    good_apply, good_restore = cod.apply, cod.restore

    async def second_refused(pid, confirm, charger=False):
        r = await good_apply(pid, confirm, charger)
        return r if len(cod.written) == 1 else {"ok": False, "verified": False, "written": False, "backup": "bk_no", "explain": "Toegang geweigerd."}

    cod.apply = second_refused
    r = await rp.apply(plan["plan_id"], human=True)
    assert r["applied"] is False and "Toegang geweigerd" in r["text_nl"] and "2024" in r["text_nl"]
    assert [x["verified"] for x in r["results"]] == [True, False] and "bk_no" not in r["backups"] and len(r["backups"]) == 1

    async def refused(bid, confirm, charger=False):
        return {"ok": False, "verified": False, "explain": "Toegang geweigerd."}

    cod.restore = refused
    u = await rp.undo(plan["plan_id"], human=True)
    assert u["undone"] is False and "bewaard" in u["text_nl"]
    cod.restore = good_restore
    assert (await rp.undo(plan["plan_id"], human=True))["undone"] and cod.restored == r["backups"]


async def test_replace_critical_only_recipes(session, home):
    cod = session.coding = FakeCoding()
    cod.blocks[("7E0:7E8", 0x2023)] = bytes(16)
    session.v6.engine = SimpleNamespace(recipes=lambda key, kind=None: [{"id": "proxi_uitlijnen", "category": "module"}, {"id": "olie", "category": "olie"}])
    rp = ModuleReplacement(session, home)
    snap = await rp.snapshot("7E0:7E8", [0x2023])
    plan = await rp.plan("7E0:7E8", snap["snapshot_id"])
    assert plan["coding_changes"] == [] and plan["recipes"] == ["proxi_uitlijnen"]
    with pytest.raises(BadRequest):
        await rp.apply(plan["plan_id"], human=True)
    assert cod.written == []


def test_mask_vin():
    assert mask_vin("ZARFAEBN7J7123456") == "ZAR********123456" and len(mask_vin("ZARFAEBN7J7123456")) == 17


async def test_report_before_after_and_html(session, home):
    session.v6.engine = SimpleNamespace(history=lambda a, b: [{"recipe_name_nl": "Olie <reset>", "module_name": "ECM", "state": "gelukt", "started": a, "ended": b,
                                                              "verify": [{"text_nl": "teruglezen", "result": "ok"}]}])
    wr = WorkshopReport(session, home)
    rep = await wr.start("Motorlamp")
    assert "ZARFAEBN7J7" not in json.dumps(rep) and rep["vin_masked"] == "ZAR********123456"
    session.vehicle["ecus"][0]["dtcs"]["uds"] = []
    session.vehicle["ecus"][1]["dtcs"]["uds"].append({"code": "U0100", "title_nl": "Nieuw"})
    fin = await wr.finish(rep["id"])
    assert fin["diff"] == {"fixed": ["P0300"], "new": ["U0100"], "still": ["B1000"]}
    html = wr.to_html(rep["id"])
    assert "http://" not in html and "https://" not in html and "<script" not in html
    assert "Olie &lt;reset&gt;" in html and "ZAR********123456" in html and "Niet getest op een echte auto" in html and "@page" in html
    with pytest.raises(BadRequest):
        await wr.finish(rep["id"])


def chan(i, did="0x1234", mod="7E0:7E8", **kw):
    return {"id": f"c{i}", "source": "did", "module_key": mod, "did": did, "label_nl": f"K{i}", "unit": "V", "scale": None, **kw}


def test_decode_channel():
    assert decode_channel({"scale": {"start": 1, "len": 2, "signed": False, "factor": 0.1, "offset": 0}}, bytes([0, 1, 0x2C])) == 30.0
    assert decode_channel({"scale": {"start": 0, "len": 1, "signed": True, "factor": 1, "offset": -40}}, b"\xFF") == -41.0
    assert decode_channel({"scale": None}, b"\x01\xAB") == "01AB"
    assert decode_channel({"scale": {"start": 3, "len": 2, "signed": False, "factor": 1, "offset": 0}}, b"\x01") is None


def test_display_caps(home):
    st = DisplayStore(home)
    base = {"name": "A", "rate_hz": 2, "layout": "tabel", "channels": [chan(1)]}
    st.put("a1", base)
    with pytest.raises(BadRequest):
        st.put("a2", {**base, "channels": [chan(i) for i in range(17)]})
    with pytest.raises(BadRequest):
        st.put("a3", {**base, "rate_hz": 11})
    many = [chan(i, mod=f"m{i}") for i in range(12)]
    with pytest.raises(BadRequest):           # 12 modules * 2 Hz = 24 > 20
        st.put("a4", {**base, "channels": many})
    for i in range(29):
        st.put(f"d{i:02d}", base)
    with pytest.raises(BadRequest):
        st.put("zzz", base)
    st.delete("a1")
    assert len(st.list()) == 29


async def test_display_runner_record_roundtrip(session, home):
    async def read_dids(key, dids, *, source="module"):
        assert source == "display"
        return {d: bytes([0, 1, 0x2C]) for d in dids}

    session.v6.modules = SimpleNamespace(read_dids=read_dids)
    st = DisplayStore(home)
    st.put("disp1", {"name": "Test", "rate_hz": 10, "layout": "beide",
                     "channels": [chan(1, scale={"start": 1, "len": 2, "signed": False, "factor": 0.1, "offset": 0}), chan(2, did="0x1235")]})
    run = DisplayRunner(session, st)
    rec = run.record_start("disp1")
    await run.start("disp1")
    await asyncio.sleep(0.35)
    out = await run.stop("disp1")
    assert out["running"] is False
    live = [d for t, d in session.events if t == "v6_live"]
    assert live and live[0]["values"]["c1"] == 30.0 and live[0]["values"]["c2"] == "00012C"
    r = st.recording(rec["recording_id"])
    assert r["display"]["id"] == "disp1" and len(r["samples"]) >= 2 and r["samples"][0]["values"]["c1"] == 30.0
    assert st.recordings()[0]["id"] == rec["recording_id"]
