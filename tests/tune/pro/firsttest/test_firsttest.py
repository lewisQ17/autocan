"""First-test wizard: redaction, the read-only guard, analysis on synthetic data, and a full run on the built-in simulator.
Nothing here touches a car."""
from __future__ import annotations

import json

import pytest

from autocan.core.model import Blocked, DiagRequest
from autocan.session import Session
from autocan.session.errors import BadRequest
from autocan.tune.manager import TuneManager
from autocan.tune.pro import firsttest as ft

VIN = "ZARPAEBN0R7952024"


# ---------------------------------------------------------------- redaction
def test_mask_vin_keeps_wmi_and_year_only():
    m = ft.mask_vin(VIN)
    assert m == "ZAR******R*******" and VIN not in m
    assert ft.mask_vin("ABC") == "***" and ft.mask_vin(None) is None


def test_redact_hides_vin_everywhere_serials_addresses_and_location():
    doc = {"vin": VIN, "text": f"chassis {VIN} gelezen", "hex": VIN.encode().hex(), "hexu": VIN.encode().hex().upper(),
           "serial": "AB123456789", "dids": {"F18C": "SN-998877", "F190": VIN}, "adapter": {"address": "AA:BB:CC:DD:EE:FF"},
           "net": {"address": "192.168.1.20:35000"}, "path": "/home/x/.autocan/tune", "gps_lat": 50.88, "pos": {"longitude": 4.7, "ok": 1},
           "fw": "2.3.0.1", "nested": [{"v": f"x{VIN}y"}]}
    out = ft.redact(doc, VIN, home="/home/x/.autocan")
    s = json.dumps(out)
    assert VIN not in s and VIN.encode().hex() not in s and VIN.encode().hex().upper() not in s
    assert "AB123456789" not in s and "SN-998877" not in s and out["serial"].endswith("789") and set(out["serial"][:-3]) == {"*"}
    assert "AA:BB" not in s and "192.168" not in s and "/home/x" not in s
    assert "gps_lat" not in out and "longitude" not in out["pos"] and out["pos"]["ok"] == 1
    assert out["fw"] == "2.3.0.1"                                  # a firmware version is not an address
    assert out["vin"] == "ZAR******R*******"
    kept = ft.redact({"gps_lat": 50.88}, None, gps=True)
    assert kept["gps_lat"] == 50.88                                # only with the explicit opt-in


def test_vin_like_text_without_known_vin_is_masked_but_plain_words_are_not():
    out = ft.redact({"a": "chassis WAUZZZ8K9DA123456 ok", "b": "ABCDEFGHJKLMNPRST"}, None)       # second has no digit: not a VIN
    assert "WAUZZZ8K9DA123456" not in out["a"] and out["b"] == "ABCDEFGHJKLMNPRST"


# ---------------------------------------------------------------- read-only guard
class FakeAd:
    def __init__(self):
        self.calls = []
        self.info = None

    async def request(self, req):
        self.calls.append(req.payload)
        return ["ok"]


@pytest.mark.parametrize("sid", [0x10, 0x11, 0x14, 0x19, 0x27, 0x2E, 0x2F, 0x31, 0x34, 0x36, 0x37, 0x3E, 0x85, 0x04])
async def test_read_only_adapter_refuses_every_non_read_service(sid):
    ad = FakeAd()
    ro = ft.ReadOnlyAdapter(ad)
    with pytest.raises(Blocked):
        await ro.request(DiagRequest(payload=bytes([sid, 0x00])))
    assert ad.calls == [] and ro.refused == 1


async def test_read_only_adapter_passes_and_counts_reads():
    ad = FakeAd()
    ro = ft.ReadOnlyAdapter(ad)
    for payload in (b"\x01\x0c", b"\x02\x0c\x00", b"\x03", b"\x07", b"\x09\x02", b"\x0a", b"\x22\xf1\x90"):
        await ro.request(DiagRequest(payload=payload))
    assert len(ad.calls) == 7 and ro.sent["22"] == 1 and ro.sent["01"] == 1
    with pytest.raises(Blocked):
        await ro.request(DiagRequest(payload=b""))


def test_module_has_no_write_vocabulary():
    src = open(ft.__file__, encoding="utf-8").read().lower()
    for bad in ("securityaccess", "seed", "send_frame", "0x2e", "0x31", "0x27", "0x34", "dtc_clear", "coding_apply"):
        # allowed only inside the doc/guard text that lists what is refused
        for line in src.splitlines():
            if bad in line:
                assert line.lstrip().startswith(("#", '"""', "*", "(")) or "geweigerd" in line or "refus" in line or "forbid" in line or "never" in line \
                    or "0x10/0x27" in line or "send_frame" in line and "no " in line, line


# ---------------------------------------------------------------- analysis (synthetic)
def make_samples(n=60, rpm=850.0, speed=0.0, **extra):
    t = [1000.0 + i * 0.5 for i in range(n)]
    s = {"t": t, "rpm": [rpm + (i % 3) for i in range(n)], "speed": [speed] * n}
    for k, v in extra.items():
        s[k] = [v] * n if not isinstance(v, list) else v
    return s


def test_idle_good():
    r = ft.analyse_idle(make_samples(coolant=80.0, volt=14.1, stft=1.0, ltft=2.0))
    assert r["status"] == "geslaagd" and not r["attention"]
    assert any("Toerental" in e for e in r["evidence"])


def test_idle_no_rpm_fails_engine_off_unknown_moving_unknown_stall_fails():
    assert ft.analyse_idle({"t": [0, 1, 2], "rpm": [None] * 3, "speed": [0] * 3})["status"] == "mislukt"
    assert ft.analyse_idle(make_samples(rpm=0.0))["status"] == "onbekend"
    assert ft.analyse_idle(make_samples(speed=40.0))["status"] == "onbekend"
    s = make_samples()
    s["rpm"] = [850.0] * 30 + [0.0] * 30
    assert ft.analyse_idle(s)["status"] == "mislukt"


def test_idle_ranges_only_set_attention_never_fail():
    r = ft.analyse_idle(make_samples(rpm=1900.0, volt=12.2, ltft=14.0))
    assert r["status"] == "geslaagd" and r["attention"]
    assert sum("indicatief" in e for e in r["evidence"]) >= 3


def test_idle_gaps_are_unknown_not_pass():
    s = make_samples()
    s["rpm"] = [850.0 if i % 4 == 0 else None for i in range(60)]
    assert ft.analyse_idle(s)["status"] == "onbekend"


def test_drive_states():
    assert ft.analyse_drive({"t": [0, 1], "rpm": [None, None], "speed": [None, None]})["status"] == "mislukt"
    assert ft.analyse_drive(make_samples(speed=0.0))["status"] == "onbekend"
    s = make_samples()
    s["speed"] = [float(i) for i in range(60)]
    s["gear"] = [1.0] * 20 + [2.0] * 20 + [3.0] * 20
    r = ft.analyse_drive(s)
    assert r["status"] == "geslaagd" and r["data"]["gears_seen"] == [1, 2, 3]
    s["rpm"] = [None] * 50 + [900.0] * 10
    assert ft.analyse_drive(s)["status"] == "onbekend"


def test_overall_never_claims_pass_with_missing_or_unknown_steps():
    ok = {"status": "geslaagd", "evidence": [], "summary": "", "data": {}, "attention": False}
    assert ft.overall({})["verdict"] == "onvolledig"
    assert ft.overall({s: ok for s in ft.STEP_IDS})["verdict"] == "geslaagd"
    assert ft.overall({**{s: ok for s in ft.STEP_IDS}, "sgw": {**ok, "status": "onbekend"}})["verdict"] == "onbekend"
    assert ft.overall({"adapter": {**ok, "status": "mislukt"}})["verdict"] == "mislukt"


def test_find_ecu_by_address_then_name():
    ecus = [{"tx_id": 0x7E1, "name": "x"}, {"tx_id": 0x7E0, "name": "y"}, {"tx_id": 0x18DA18F1, "name": "z"}]
    assert ft.find_ecu(ecus, "ecm")["tx_id"] == 0x7E0 and ft.find_ecu(ecus, "tcm")["tx_id"] == 0x7E1
    assert ft.find_ecu([{"tx_id": 0x18DA10F1}], "ecm") is not None
    assert ft.find_ecu([{"tx_id": 0x700, "name": "Versnellingsbak"}], "tcm") is not None
    assert ft.find_ecu([], "ecm") is None


def test_parse_dids_validates():
    assert ft.parse_dids(["f190", "0x1A2B", "F190"]) == [0xF190, 0x1A2B]
    for bad in ("F190", ["ZZZZ"], ["12345"], [1], ["F190"] * 1 + [f"{i:04X}" for i in range(20)]):
        with pytest.raises(BadRequest):
            ft.parse_dids(bad)


# ---------------------------------------------------------------- full run on the simulator
@pytest.fixture
async def rig(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AUTOCAN_HOME", str(home))
    (home / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    s = Session()
    await s.start()
    await s.connect({"kind": "simulator", "transport": "virtual", "address": "giulia"})
    mgr = TuneManager(s, home=home)
    f = ft.FirstTest(s, mgr, home=home, limits={"idle_s": (1, 600, 3), "drive_s": (1, 600, 3)})
    yield s, f
    await s.shutdown()


async def do(f, rid, step, body=None):
    f.start_step(rid, step, body or {})
    await f.wait()
    return f.runs[rid]["results"][step]


async def test_full_run_on_simulator_is_flagged_redacted_and_read_only(rig):
    s, f = rig
    rid = f.new_run({"label": "sim"})["id"]
    assert f.runs[rid]["simulator"] is True
    r = await do(f, rid, "adapter")
    assert r["status"] == "geslaagd" and r["attention"] and any("SIMULATOR" in e for e in r["evidence"])
    b = await do(f, rid, "buses", {"window_s": 1})
    assert b["status"] == "geslaagd" and len(b["data"]["buses"]) == 3 and all(x["frames"] > 0 for x in b["data"]["buses"])
    assert not s.monitor_running                                    # the monitor we started is stopped again
    assert (await do(f, rid, "sgw"))["status"] in ("geslaagd", "onbekend")
    e = await do(f, rid, "ecus")
    assert e["status"] == "geslaagd" and e["data"]["ecus"]["ecm"]["tx_id"] == 0x7E0 and e["data"]["ecus"]["tcm"]["tx_id"] == 0x7E1
    p = await do(f, rid, "obd_pids")
    assert p["status"] == "geslaagd" and p["data"]["tune_capabilities"]["toerental_snelheid"]
    assert (await do(f, rid, "mfr_dids"))["status"] == "onbekend"          # nothing invented when no DIDs were given
    d = await do(f, rid, "mfr_dids", {"dids": ["F190", "1A2B"]})
    assert d["status"] == "onbekend" and d["data"]["answered"] == 1 and {x["status"] for x in d["data"]["dids"]} == {"antwoord", "geweigerd"}
    assert "17 bytes" in " ".join(d["evidence"]) and VIN not in json.dumps(d)                      # content of a DID is never in the report
    assert (await do(f, rid, "idle_log"))["status"] == "geslaagd"
    assert (await do(f, rid, "drive_log"))["status"] == "onbekend"        # the simulator stands still
    h = await do(f, rid, "health")
    assert h["data"]["writes_sent"] == 0

    rep = f.report(rid)
    blob = json.dumps(rep["json"]) + rep["markdown"]
    assert VIN not in blob and VIN.encode().hex() not in blob.lower() and "ZAR******R*******" in blob
    assert rep["json"]["simulator"] is True and rep["json"]["tested_on_real_car"] is False and rep["json"]["redacted"] is True
    assert "SIMULATOR" in rep["markdown"] and "Eindoordeel" in rep["markdown"]
    sent = rep["json"]["bus_requests"]["sent_services_hex"]
    assert set(sent) <= {f"{x:02X}" for x in ft.READ_SIDS} and rep["json"]["bus_requests"]["writes_sent"] == 0
    assert VIN not in json.dumps(f.get_run(rid))                    # what the API returns is redacted too
    assert rep["json"]["overall"]["not_done"] == []
    assert "gps" not in rep["json"]


async def test_one_step_at_a_time_cancel_and_unknown_step(rig):
    s, f = rig
    rid = f.new_run({})["id"]
    f.start_step(rid, "idle_log", {"seconds": 30})
    with pytest.raises(Exception) as ei:
        f.start_step(rid, "adapter")
    assert "al een stap" in str(ei.value)
    assert f.cancel(rid)["cancelled"] is True
    await f.wait()
    assert f.runs[rid]["results"]["idle_log"]["status"] == "onbekend" and f.runs[rid]["results"]["idle_log"].get("cancelled")
    assert not s.live_status()["running"]                           # polling we started is stopped again
    with pytest.raises(Exception):
        f.start_step(rid, "flash")
    with pytest.raises(BadRequest):
        f.start_step(rid, "idle_log", {"seconds": 99999})


async def test_not_connected_is_unknown_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "h2"))
    s = Session()
    await s.start()
    f = ft.FirstTest(s, None, home=tmp_path / "h2")
    rid = f.new_run({})["id"]
    a = await do(f, rid, "adapter")
    assert a["status"] == "mislukt"
    assert (await do(f, rid, "ecus"))["status"] == "onbekend"
    await s.shutdown()


async def test_estop_blocks_reading_steps(rig):
    s, f = rig
    s.guard._estop = True
    rid = f.new_run({})["id"]
    r = await do(f, rid, "obd_pids")
    assert r["status"] == "onbekend" and "noodstop" in " ".join(r["evidence"])
    s.guard._estop = False


async def test_autobaud_restores_bitrate(rig):
    s, f = rig
    ad = s.conn.connected_adapter()
    calls = []
    real = ad.configure_bus

    async def spy(bus, bitrate=None, listen_only=None, **kw):
        calls.append((bus, bitrate, listen_only))
        return await real(bus, bitrate=bitrate, listen_only=listen_only, **kw)
    ad.configure_bus = spy
    b = ad.info.buses[2]
    entry = {"trials": []}
    found = await f._autobaud(b, 0.2, entry)
    assert entry["trials"] and found in (None, 250000, 125000, 1000000)
    assert calls[-1] == (2, 500000, b.listen_only) and b.bitrate == 500000      # restored in the end


async def test_save_is_human_only_and_redacted(rig, tmp_path):
    s, f = rig
    rid = f.new_run({})["id"]
    await do(f, rid, "ecus")
    with pytest.raises(Blocked):
        f.save(rid, human=False)
    out = f.save(rid, human=True)
    assert out["redacted"] is True
    got = f.get_saved(rid)
    assert VIN not in json.dumps(got) and got["json"]["run"] == rid and f.list_saved()[0]["id"] == rid
    with pytest.raises(Exception):
        f.get_saved("../../etc/passwd")


def test_idle_stall_with_mostly_stopped_engine_is_a_failure():
    """Audit 2026-12-16 (firsttest.py, the < 50 % running branch): 10 of 60 samples running, then a stall = mislukt."""
    s = {"t": list(range(60)), "rpm": [850.0] * 10 + [0.0] * 50, "speed": [0] * 60}
    r = ft.analyse_idle(s)
    assert r["status"] == "mislukt" and "afslag" in (r.get("summary") or r.get("title") or "").replace("sloeg af", "afslag")
