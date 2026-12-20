"""Signal discovery: statistics, analysis on synthetic drives, bounded probing, recorder, store and the confirm/request flow.
Everything is synthetic; nothing here touches a car."""
from __future__ import annotations

import asyncio
import json
import math
import random

import pytest

from autocan.core.model import AdapterTimeout, Blocked
from autocan.session.errors import BadRequest
from autocan.session.signals import SignalBus
from autocan.tune.manager import TuneManager
from autocan.tune.pro import discover as dc
from autocan.vehicles.custom_pids import CustomPidStore
from autocan.vehicles.expr import compile_expr


from discover_helpers import make_trace


@pytest.fixture(scope="module")
def trace():
    return make_trace()


def by_did(res, did):
    return next((p for p in res["proposals"] if p["did"] == did), None)


# ---------------------------------------------------------------- statistics
def test_pearson_spearman_fit_basics():
    x = [float(i) for i in range(50)]
    y = [2.0 * v + 3.0 for v in x]
    assert dc.pearson(x, y) == pytest.approx(1.0)
    assert dc.pearson(x, [5.0] * 50) is None                       # constant: no correlation to claim
    assert dc.spearman(x, [v ** 3 for v in x]) == pytest.approx(1.0)
    f = dc.fit_linear(x, y)
    assert f["a"] == pytest.approx(2.0) and f["b"] == pytest.approx(3.0) and f["r2"] == pytest.approx(1.0)
    assert dc.fit_linear([1.0] * 5, [1.0, 2, 3, 4, 5]) is None


def test_residualise_removes_linear_dependence():
    z1 = [float(i % 10) for i in range(60)]
    z2 = [float((i * 7) % 13) for i in range(60)]
    y = [3 * a - 2 * b + 5 for a, b in zip(z1, z2)]
    res = dc.residualise(y, z1, z2)
    assert res is not None and max(abs(v) for v in res) < 1e-6
    assert dc.residualise(y, [1.0] * 60, [1.0] * 60) is None


def test_every_interpretation_expression_matches_its_function():
    data = bytes([0x12, 0xF3, 0x80, 0x7F, 0x01])
    for it in dc.interpretations(len(data)):
        assert compile_expr(it["expr"]).evaluate(data) == pytest.approx(it["fn"](data)), it["id"]


def test_scaled_expression_evaluates_to_fit():
    e = dc.scaled_expression("A*256+B", 0.1, -50.0)
    assert compile_expr(e).evaluate(bytes([0x03, 0xE8])) == pytest.approx(50.0)
    e2 = dc.scaled_expression("A", -2.0, 10.0)
    assert compile_expr(e2).evaluate(bytes([3])) == pytest.approx(4.0)


# ---------------------------------------------------------------- analysis
def test_boost_did_found_with_scaling_and_high_confidence(trace):
    res = dc.analyse_trace(trace, refs_wanted=["boost", "rpm", "load", "advance"])
    p = by_did(res, "1A2B")
    assert p and p["matches"] == "boost" and p["kind"] == "gelijkend"
    assert p["evidence"]["r"] > 0.97 and p["confidence"] == "hoog"
    fit = p["evidence"]["fit"]
    assert fit["a"] == pytest.approx(0.1, rel=0.05) and fit["b"] == pytest.approx(-50.0, abs=3.0)
    assert p["interp"].startswith("u16be@0")
    assert "boost" in p["text_nl"].lower() or "turbodruk" in p["text_nl"].lower()
    v = compile_expr(p["expression"]).evaluate((900).to_bytes(2, "big") + b"\0\0")        # raw 900 -> 90*? sanity: finite
    assert math.isfinite(v)
    assert res["events"]["wot_windows"] >= 5


def test_rpm_did_matches_rpm(trace):
    p = by_did(dc.analyse_trace(trace, refs_wanted=["boost", "rpm", "load"]), "2000")
    assert p and p["matches"] == "rpm" and p["evidence"]["r"] > 0.99


def test_noise_and_constant_never_get_a_meaning(trace):
    res = dc.analyse_trace(trace)
    assert by_did(res, "BEEF") is None and by_did(res, "4444") is None
    reasons = {s["did"]: s["reason"] for s in res["skipped"]}
    assert "4444" in reasons and "verandert nooit" in reasons["4444"]
    assert "BEEF" in reasons


def test_two_equal_references_make_it_ambiguous_and_cap_confidence(trace):
    res = dc.analyse_trace(trace, refs_wanted=["boost", "map"])           # map = boost + 100 in the synthetic drive
    p = by_did(res, "1A2B")
    assert p is not None and p["evidence"]["ambiguous_with"] in ("boost", "map")
    assert p["confidence"] in ("laag", "geen") and any("bijna even goed" in w for w in p["held_back_by"])


def test_without_wot_window_confidence_is_not_high():
    tr = make_trace(wot=False, knock=False)
    res = dc.analyse_trace(tr, refs_wanted=["boost", "rpm", "load"])
    p = by_did(res, "1A2B")
    assert res["events"]["wot_windows"] == 0 and any("vol-gas" in n for n in res["notes"])
    assert p is None or p["confidence"] != "hoog"


def test_short_recording_is_skipped_not_guessed():
    tr = make_trace()
    cut = {k: (v[:40] if isinstance(v, list) else v) for k, v in tr.items() if k != "refs"}
    cut["refs"] = {k: v[:40] for k, v in tr["refs"].items()}
    res = dc.analyse_trace(cut)
    assert res["proposals"] == [] and all("te weinig" in s["reason"] for s in res["skipped"])


def test_knock_did_is_only_a_candidate(trace):
    res = dc.analyse_trace(trace, refs_wanted=["klop", "retard", "boost", "rpm", "load"])
    p = by_did(res, "3000")
    assert p is not None and p["kind"] == "klop_kandidaat"
    assert p["confidence"] in ("laag", "middel")                          # never "hoog"
    assert "kandidaat" in p["text_nl"] and "onbekend" in p["text_nl"]
    assert p["evidence"]["knock"]["events"] >= 3


def test_consecutive_knock_dids_get_a_group_hint_without_naming_cylinders():
    props = [{"kind": "klop_kandidaat", "did": f"{0x3000 + i:04X}", "length": 1} for i in range(4)]
    dc._mark_cylinder_groups(props)
    assert all("onbekend" in p["group_hint_nl"] for p in props)


def test_grade_requires_unique_values_and_halves():
    m = {"r": 0.99, "n": 300, "spearman": 0.99, "r_diff": 0.9, "r_half": [0.99, 0.99]}
    assert dc.grade(m, unique=40, wot_ok=True, ambiguous=False, knock=False)[0] == "hoog"
    assert dc.grade(m, unique=4, wot_ok=True, ambiguous=False, knock=False)[0] == "laag"
    assert dc.grade({**m, "r_half": [0.99, -0.2]}, unique=40, wot_ok=True, ambiguous=False, knock=False)[0] != "hoog"
    assert dc.grade(m, unique=40, wot_ok=True, ambiguous=False, knock=True)[0] != "hoog"
    assert dc.grade({**m, "r": 0.3}, unique=40, wot_ok=True, ambiguous=False, knock=False)[0] == "geen"


# ---------------------------------------------------------------- probing
def test_parse_dids_limits():
    assert dc.parse_dids(["1a2b", "0x1A2B", "F190"]) == [0x1A2B, 0xF190]
    assert dc.parse_dids({"from": "1000", "to": "1003"}) == [0x1000, 0x1001, 0x1002, 0x1003]
    with pytest.raises(BadRequest):
        dc.parse_dids({"from": "0000", "to": "FFFF"})                   # no full sweep of the ECM
    with pytest.raises(BadRequest):
        dc.parse_dids(["xyz"])
    with pytest.raises(BadRequest):
        dc.parse_dids({"from": "2000", "to": "1000"})
    with pytest.raises(BadRequest):
        dc.parse_dids([f"{i:04X}" for i in range(dc.MAX_WINDOW + 1)])


class FakeJob:
    def __init__(self):
        self.notes = []

    def update(self, *a, **k):
        pass

    def note(self, text):
        self.notes.append(text)


class FakeUds:
    sent: list[int] = []
    answers = {0x1A2B: b"\x01\x02", 0x1A2D: b"\x00\x10"}

    def __init__(self, *a, **k):
        pass

    async def read_did(self, did, timeout=1.0):
        FakeUds.sent.append(did)
        if did in FakeUds.answers:
            return FakeUds.answers[did]
        raise AdapterTimeout("geen antwoord")


async def test_prober_reads_only_requested_dids_with_0x22(monkeypatch):
    import autocan.session.didscan as ds
    monkeypatch.setattr(ds, "Uds", FakeUds)
    FakeUds.sent = []
    pr = dc.Prober(lambda: object(), pace=0, sweep_gap=0)
    out = await pr.run(FakeJob(), {"key": "ecm", "tx_id": 0x7E0, "rx_id": 0x7E8}, [0x1A2B, 0x1A2C, 0x1A2D])
    assert [d["did"] for d in out["dids"]] == ["1A2B", "1A2D"]
    assert set(FakeUds.sent) == {0x1A2B, 0x1A2C, 0x1A2D}              # nothing outside the window
    assert out["dids"][0]["changed"] is False and out["complete"] is True


# ---------------------------------------------------------------- recorder
class RecUds:
    def __init__(self):
        self.n = 0

    async def read_did(self, did, timeout=1.0):
        self.n += 1
        if did == 0x0BAD:
            raise AdapterTimeout("x")
        return bytes([self.n % 256, 1])


async def test_recorder_round_robin_saves_trace_and_respects_rate(tmp_path):
    bus = SignalBus()
    now = [1000.0]
    bus.publish("rpm", 2500.0, t=now[0])

    async def fake_sleep(s):
        now[0] += max(s, 0.001)
        bus.publish("rpm", 2500.0, t=now[0])

    rec = dc.CandidateRecorder(lambda: RecUds(), bus, tmp_path, clock=lambda: now[0], sleep=fake_sleep)
    rid = rec.start("ecm", [0x1A2B, 0x1A2C], per_did_hz=1.0, refs=["rpm", "boost"], max_seconds=10)
    await rec._task
    st = rec.status()
    assert not st["active"] and st["last_id"] == rid
    tr = json.loads((tmp_path / "tune" / "discover" / "traces" / f"{rid}.json").read_text())
    assert tr["did"][:4] == ["1A2B", "1A2C", "1A2B", "1A2C"]
    assert tr["refs"]["rpm"][0] == 2500.0 and tr["refs"]["boost"][0] is None     # unknown stays empty
    gaps = [b - a for a, b in zip(tr["t"], tr["t"][1:])]
    assert min(gaps) >= 0.45                                                        # 2 DIDs x 1 Hz = 2 reads/s
    assert tr["stopped_reason"].startswith("De opname stopte na")


async def test_recorder_stops_when_module_stays_silent(tmp_path):
    now = [0.0]

    async def fake_sleep(s):
        now[0] += max(s, 0.01)

    rec = dc.CandidateRecorder(lambda: RecUds(), SignalBus(), tmp_path, clock=lambda: now[0], sleep=fake_sleep)
    rec.start("ecm", [0x0BAD], max_seconds=100)
    await rec._task
    assert "antwoordde" in rec.stopped_reason


def test_recorder_validates_input(tmp_path):
    rec = dc.CandidateRecorder(lambda: RecUds(), SignalBus(), tmp_path)
    with pytest.raises(BadRequest):
        rec.start("ecm", list(range(9)))
    with pytest.raises(BadRequest):
        rec.start("ecm", [1], per_did_hz=5)
    with pytest.raises(BadRequest):
        rec.start("ecm", [1], refs=["bestaat_niet"])


# ---------------------------------------------------------------- store + confirm flow
class Signer:
    def sign(self, purpose, obj):
        import hashlib
        return hashlib.sha256((purpose + json.dumps(obj, sort_keys=True, default=str)).encode()).hexdigest()

    def check_sig(self, purpose, obj, mac):
        return mac == self.sign(purpose, obj)


class FakeVeh:
    def __init__(self, path):
        self.customs = CustomPidStore(path)


class FakeSession:
    def __init__(self, tmp):
        self.vehicles = FakeVeh(tmp / "custom_pids.json")
        self.bus = SignalBus()

    def _ecu(self, key):
        return {"key": key, "tx_id": 0x7E0, "rx_id": 0x7E8, "name": "ECM"}


@pytest.fixture
def dm(tmp_path):
    d = dc.DiscoverManager(FakeSession(tmp_path), None, home=tmp_path, store=dc.DiscoverStore(tmp_path, Signer()))
    return d


def _analysed(dm, tr):
    dm.store.save_trace(tr)
    return dm.analyse({"trace": tr["id"], "refs": ["boost", "rpm", "load"]}, author="agent")


def test_confirm_is_human_only_and_creates_custom_pid(dm, trace, tmp_path):
    res = _analysed(dm, trace)
    p = next(x for x in res["proposals"] if x["did"] == "1A2B")
    with pytest.raises(Blocked):
        dm.confirm(p["id"], {"confirm": True, "name": "boost_ecm"}, human=False)
    with pytest.raises(BadRequest):
        dm.confirm(p["id"], {"name": "boost_ecm"}, human=True)           # no confirm flag
    out = dm.confirm(p["id"], {"confirm": True, "name": "boost_ecm"}, human=True)
    assert out["custom_pid_saved"] and out["confirmed"]["log_entry"]["did"] == "1A2B"
    saved = dm.session.vehicles.customs.list()
    assert saved[0]["command"] == "221A2B" and saved[0]["header"] == "7E0" and saved[0]["confidence"] != "verified"
    assert "autocan-discover" in saved[0]["source"]
    with pytest.raises(BadRequest):
        dm.confirm(p["id"], {"confirm": True, "name": "boost2"}, human=True)    # already confirmed
    # the log entry is exactly what the tune logger accepts
    tm = TuneManager(None, home=tmp_path / "tm")
    cfg = tm.set_log_config({"dids": [out["confirmed"]["log_entry"]]})
    assert cfg["dids"][0]["name"] == "boost_ecm"


def test_low_confidence_needs_explicit_accept(dm):
    tr = make_trace(wot=False, knock=False)
    dm.store.save_trace({**tr, "id": "tr_" + "1" * 12})
    res = dm.analyse({"trace": "tr_" + "1" * 12, "refs": ["map", "boost"]}, author="agent")
    low = next(x for x in res["proposals"] if x["confidence"] in ("laag", "geen"))
    with pytest.raises(BadRequest) as e:
        dm.confirm(low["id"], {"confirm": True, "name": "iets"}, human=True)
    assert "lage zekerheid" in str(e.value)
    assert dm.confirm(low["id"], {"confirm": True, "name": "iets", "accept_low": True}, human=True)["confirmed"]


def test_agent_request_changes_nothing_until_human_approves(dm, trace):
    res = _analysed(dm, trace)
    p = next(x for x in res["proposals"] if x["did"] == "1A2B")
    with pytest.raises(BadRequest):
        dm.request_confirm(p["id"], {"name": "boost_ecm"}, author="agent:x")            # a reason is required
    rq = dm.request_confirm(p["id"], {"name": "boost_ecm", "reason": "voor de koppelanalyse"}, author="agent:x")
    assert rq["status"] == "wacht" and dm.session.vehicles.customs.list() == []
    with pytest.raises(BadRequest):
        dm.request_confirm(p["id"], {"name": "boost_ecm", "reason": "nog eens"}, author="agent:x")  # one open request per proposal
    with pytest.raises(Blocked):
        dm.approve_request(rq["id"], {}, human=False)
    with pytest.raises(Blocked):
        dm.reject_request(rq["id"], {}, human=False)
    out = dm.approve_request(rq["id"], {}, human=True)
    assert out["request"]["status"] == "goedgekeurd" and len(dm.session.vehicles.customs.list()) == 1
    with pytest.raises(BadRequest):
        dm.approve_request(rq["id"], {}, human=True)                                    # one-shot


def test_knock_candidates_are_always_named_kandidaat(dm, trace):
    dm.store.save_trace(trace)
    res = dm.analyse({"trace": trace["id"], "refs": ["klop", "retard", "boost", "rpm", "load"]})
    p = next(x for x in res["proposals"] if x["did"] == "3000")
    rq = dm.request_confirm(p["id"], {"name": "klop1", "reason": "kandidaat bekijken"}, author="agent:x")
    out = dm.approve_request(rq["id"], {"accept_low": True}, human=True)
    assert out["confirmed"]["name"].startswith("kandidaat_")


def test_tampered_state_file_is_ignored(tmp_path, trace):
    st = dc.DiscoverStore(tmp_path, Signer())
    st.add_proposals([{"id": "pr_" + "a" * 12, "status": "voorstel", "evidence": {"r": 1}}])
    st.confirmed["x"] = {"id": "x"}
    st.save()
    path = st.path
    raw = json.loads(path.read_text())
    raw["confirmed"].append({"id": "evil"})
    path.write_text(json.dumps(raw))
    again = dc.DiscoverStore(tmp_path, Signer())
    assert again.confirmed == {} and "beschadigd" in again.integrity


def test_unknown_trace_and_bad_ids(dm):
    with pytest.raises(BadRequest):
        dm.store.load_trace("../../etc/passwd")
    with pytest.raises(Exception):
        dm.store.load_trace("tr_" + "9" * 12)
