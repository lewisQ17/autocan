"""'Schrijven met een extern toestel' (docs/research/tune-extwrite.md): package, checklist, read-only before/after check.
Real TuneManager on a temp home; no car. Nothing here was tested on a real ECU."""
from __future__ import annotations

import json
import zipfile
import io

import pytest

from autocan.core.model import Blocked
from autocan.session.errors import BadRequest
from autocan.tune.manager import TuneBlocked, TuneManager
from autocan.tune.pro import extwrite as xw

SIZE = 4096
DEF = {"format": "autocan-caldef", "version": 1, "name": "xw", "family": "mm10ja", "image_size": SIZE, "tables": [
    {"name": "Ontsteking A", "address": "0x100", "rows": 1, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "deg",
     "category": "ontsteking", "role": "ignition_base"},
    {"name": "EGR doel", "address": "0x300", "rows": 1, "cols": 4, "dtype": "u8", "unit": "%"},
]}
KEY = "mm10ja:HW1:SW1:SER12345"


def stock_bytes() -> bytes:
    b = bytearray(SIZE)
    for i in range(4):
        b[0x100 + 2 * i:0x102 + 2 * i] = (150 + i).to_bytes(2, "big")
    b[0x300:0x304] = bytes([10, 12, 14, 16])
    return bytes(b)


@pytest.fixture
def env(tmp_path):
    m = TuneManager(None, home=tmp_path)
    d = m.defs.import_def(json.dumps(DEF).encode(), "xw.json")["id"]
    stock = m.store.import_image(stock_bytes(), None, "import", "stock")
    m.store.mark_stock(stock.id, human=True, ecu_key=KEY)
    ew = xw.ExtWrite(None, m, home=tmp_path)
    return m, ew, d, stock.id


def edited(m, d, stock, value=14.5):
    res = m.apply({"image": stock, "def": d, "edits": [{"table": "Ontsteking A", "row": 0, "col": 1, "value": value,
                                                         "reason": "test"}], "profile": "koppel"}, human=True)
    return res["image"]["id"]


# ------------------------------------------------------------------ package: refusals
def test_agent_can_never_make_the_package(env):
    m, ew, d, stock = env
    with pytest.raises(Blocked):
        ew.create_job({"image": edited(m, d, stock), "def": d}, human=False, author="agent")


def test_refuses_the_stock_image_itself(env):
    _m, ew, d, stock = env
    with pytest.raises(BadRequest):
        ew.create_job({"image": stock, "def": d}, human=True, author="mens")


def test_refuses_without_a_stock_image(tmp_path):
    m = TuneManager(None, home=tmp_path)
    d = m.defs.import_def(json.dumps(DEF).encode(), "xw.json")["id"]
    other = bytearray(stock_bytes())
    other[0x100] ^= 0x01
    img = m.store.import_image(bytes(other), None, "import", "derde")
    ew = xw.ExtWrite(None, m, home=tmp_path)
    with pytest.raises((BadRequest, TuneBlocked)) as e:
        ew.create_job({"image": img.id, "def": d}, human=True, author="mens")
    assert "stock" in str(e.value).lower()


def test_refuses_a_change_in_a_forbidden_table(env):
    m, ew, d, stock = env
    bad = bytearray(stock_bytes())
    bad[0x300] = 99                                         # "EGR doel" = emissions: forbidden (T2)
    img = m.store.import_image(bytes(bad), None, "import", "knoeien")
    m.store.get(img.id)
    with pytest.raises((TuneBlocked, BadRequest)):
        ew.create_job({"image": img.id, "def": d}, human=True, author="mens")


# ------------------------------------------------------------------ package: content
def test_package_keeps_size_and_layout_and_has_a_manifest(env, tmp_path):
    m, ew, d, stock = env
    new = edited(m, d, stock)
    job = ew.create_job({"image": new, "def": d}, human=True, author="mens")
    data = ew.package_file(job["id"], "bin", human=True)
    assert len(data) == SIZE == m._image(stock).size
    diff = [i for i in range(SIZE) if data[i] != stock_bytes()[i]]
    assert diff and all(0x102 <= i < 0x104 for i in diff)   # only the edited cell
    man = job["manifest"]
    assert man["stock_sha256"] == stock and man["new_sha256"] == new and man["size"] == SIZE
    assert man["ecu"]["family"] == "mm10ja" and man["ecu"]["key"] == KEY
    assert man["changed_bytes"]["count"] == len(diff)
    assert [t["table"] for t in man["changed_tables"]] == ["Ontsteking A"]
    assert man["limits_checked"] and "checksum" in man["external_tool_nl"].lower()
    assert man["unknown_nl"]                                 # what we do not know stays listed, never guessed
    assert set(job["files"]) == {"bin", "manifest.json", "manifest.txt"}
    txt = ew.package_file(job["id"], "manifest.txt", human=True).decode()
    assert new[:12] in txt and "onbekend" in txt.lower()
    assert json.loads(ew.package_file(job["id"], "manifest.json", human=True))["new_sha256"] == new
    assert (tmp_path / "tune" / "extwrite" / job["id"] / "job.json").exists()


def test_package_files_are_human_only(env):
    m, ew, d, stock = env
    job = ew.create_job({"image": edited(m, d, stock), "def": d}, human=True, author="mens")
    with pytest.raises(Blocked):
        ew.package_file(job["id"], "bin", human=False)


def test_agent_request_goes_through_requests_export_and_runs_nothing(env):
    m, ew, d, stock = env
    new = edited(m, d, stock)
    out = ew.request_package({"image": new, "def": d, "reason": "klaarzetten voor de Autotuner"}, author="claude")
    assert out["request"]["kind"] == "export" and out["request"]["state"] == "wacht"
    assert ew.list_jobs() == []                              # nothing was made


# ------------------------------------------------------------------ checklist
def _job(env):
    m, ew, d, stock = env
    return ew, ew.create_job({"image": edited(m, d, stock), "def": d}, human=True, author="mens")


def test_checklist_needs_everything_and_is_human_only(env):
    ew, job = _job(env)
    full = {"power_ok": "lader", "serial": "SER12345", "backup_kept": True, "tool": "Autotuner", "mode": "bench"}
    with pytest.raises(Blocked):
        ew.set_checklist(job["id"], full, human=False)
    done = ew.set_checklist(job["id"], full, human=True)
    assert done["checklist_done"] is True and done["checklist"]["tool"] == "Autotuner"
    for k, bad in (("serial", "ANDERS"), ("backup_kept", False), ("tool", ""), ("mode", "magie"), ("power_ok", "nee")):
        j = ew.set_checklist(job["id"], {**full, k: bad}, human=True)
        assert j["checklist_done"] is False, k


def test_checklist_accepts_battery_voltage_over_12_6(env):
    ew, job = _job(env)
    base = {"serial": "SER12345", "backup_kept": True, "tool": "KESS3", "mode": "bench"}
    assert ew.set_checklist(job["id"], {**base, "power_ok": "accu", "battery_v": 12.7}, human=True)["checklist_done"]
    assert not ew.set_checklist(job["id"], {**base, "power_ok": "accu", "battery_v": 12.5}, human=True)["checklist_done"]
    assert not ew.set_checklist(job["id"], {**base, "power_ok": "accu"}, human=True)["checklist_done"]


def test_backup_is_checked_in_the_store_not_just_ticked(env):
    ew, job = _job(env)
    assert job["checklist_view"]["stock_backup_ok"] is True


# ------------------------------------------------------------------ compare (pure)
def snap(**kw):
    base = {"dids": {"F188": "SW1", "F191": "HW1"}, "mode09": {"04": "CAL1", "06": "AABBCCDD"}, "dtcs": {"03": [], "07": [], "0A": []},
            "monitors": {"mil": False, "raw": "00076100"}}
    for k, v in kw.items():
        base[k].update(v) if isinstance(base[k], dict) else base.__setitem__(k, v)
    return base


def test_compare_states_gelijk_veranderd_niet_uitgelezen():
    before = snap()
    after = snap(dids={"F188": "SW2", "F191": None}, mode09={"06": "11223344"})
    rows = {r["key"]: r for r in xw.compare(before, after)["rows"]}
    assert rows["did:F188"]["state"] == "veranderd"
    assert rows["did:F191"]["state"] == "niet_uitgelezen"
    assert rows["mode09:04"]["state"] == "gelijk"
    assert rows["mode09:06"]["state"] == "veranderd"
    assert "emissie" in rows["mode09:06"]["note_nl"].lower()


def test_compare_without_before_never_guesses():
    c = xw.compare(None, snap())
    assert c["rows"] and all(r["state"] == "niet_uitgelezen" for r in c["rows"]) and c["summary_nl"]


def test_compare_new_dtcs_listed_not_cleared():
    c = xw.compare(snap(), snap(dtcs={"03": ["P0300"]}))
    row = next(r for r in c["rows"] if r["key"] == "dtc:03")
    assert row["state"] == "veranderd" and row["new"] == ["P0300"] and row["gone"] == []


def test_unchanged_cvn_is_not_proof_nothing_changed():
    row = next(r for r in xw.compare(snap(), snap())["rows"] if r["key"] == "mode09:06")
    assert row["state"] == "gelijk" and "bewijst niet" in row["note_nl"]


def test_advice_text_has_learn_drive_and_logs_link(env):
    ew, job = _job(env)
    adv = ew.status()["after_advice_nl"]
    assert any("rustig" in a.lower() for a in adv)
    assert ew.status()["logs_link"] == {"tab": "logs"}


def test_only_read_services_are_allowed_for_the_check():
    assert xw.READ_SIDS <= {0x01, 0x02, 0x03, 0x07, 0x09, 0x0A, 0x22}


def test_no_forbidden_services_in_module_source():
    src = open(xw.__file__, encoding="utf-8").read().lower()
    for word in ("seed", "securityaccess", "0x27", "0x2e", "0x34", "0x36", "0x31"):
        assert word not in src.replace("zonder seed-key", "").replace("geen seed-key", ""), word


def test_eviction_removes_directory_only_for_finished_jobs(env):
    from autocan.tune.pro import extwrite as xwm
    m, ew, d, stock = env
    xwm.MAX_JOBS = 2
    try:
        a = ew.create_job({"image": edited(m, d, stock, 14.5), "def": d}, human=True, author="mens")
        ew.jobs[a["id"]]["state"] = "afgerond"
        ew.jobs[a["id"]]["created"] = 1
        b = ew.create_job({"image": edited(m, d, stock, 14.6), "def": d}, human=True, author="mens")
        c = ew.create_job({"image": edited(m, d, stock, 14.7), "def": d}, human=True, author="mens")
        assert a["id"] not in ew.jobs and not (ew.dir / a["id"]).exists()
        assert b["id"] in ew.jobs and c["id"] in ew.jobs
        e = ew.create_job({"image": edited(m, d, stock, 14.8), "def": d}, human=True, author="mens")
        assert {b["id"], c["id"], e["id"]} <= set(ew.jobs)           # unfinished jobs are never evicted
    finally:
        xwm.MAX_JOBS = 30
