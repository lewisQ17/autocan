"""Workshop store: records, signatures, file history, jobs, report, search, GDPR."""
from __future__ import annotations

import json

import pytest

from autocan.session.errors import BadRequest, NotFound
from autocan.tune.image import ImageStore
from autocan.tune.pro.workshop import WorkshopStore

VIN = "ZAR94000007123456"


@pytest.fixture
def ws(tmp_path):
    return WorkshopStore(tmp_path, ImageStore(tmp_path), clock=lambda: 1_700_000_000.0)


def mk(ws):
    c = ws.customer_create({"name": "Jan <b>Peeters</b>", "phone": "0470 00 00 00", "email": "jan@example.org"})
    v = ws.vehicle_create({"customer_id": c["id"], "vin": VIN.lower(), "plate": "1-abc-123", "make": "Alfa", "model": "Giulia",
                           "year": 2018, "km": 120000, "ecu_ident": "MM10JA hw1 sw2"})
    return c, v


def test_customer_vehicle_roundtrip_and_validation(ws):
    c, v = mk(ws)
    assert v["vin"] == VIN and v["plate"] == "1-ABC-123" and v["km"] == 120000 and v["trusted"]
    assert ws.customers()[0]["vehicles"] == 1 and ws.customer_get(c["id"])["vehicles"][0]["id"] == v["id"]
    for bad in ({"vin": "TOOSHORT"}, {"vin": "ZAR9400000712345O"}, {"plate": "<x>"}, {"year": 1800}, {"km": -1}, {"km": "abc"}):
        with pytest.raises(BadRequest):
            ws.vehicle_create({"customer_id": c["id"], **bad})
    with pytest.raises(BadRequest, match="al bij"):
        ws.vehicle_create({"customer_id": c["id"], "vin": VIN})
    with pytest.raises(BadRequest):
        ws.customer_create({"name": ""})
    with pytest.raises(NotFound):
        ws.vehicle_create({"customer_id": "wc_000000000000"})
    up = ws.vehicle_update(v["id"], {"km": 100000})
    assert up["warnings"] and "lager" in up["warnings"][0] and len(up["km_log"]) == 2


def test_tampered_file_is_untrusted_and_refuses_writes(ws, tmp_path):
    c, v = mk(ws)
    p = tmp_path / "tune" / "workshop" / "vehicle" / f"{v['id']}.json"
    d = json.loads(p.read_text())
    d["plate"] = "HACK"
    p.write_text(json.dumps(d))
    got = ws.vehicle_get(v["id"])
    assert got["trusted"] is False and "warning" in got
    with pytest.raises(BadRequest, match="handtekening"):
        ws.vehicle_update(v["id"], {"notes": "x"})
    with pytest.raises(BadRequest, match="handtekening"):
        ws.vehicle_add_file(v["id"], {"kind": "image", "ref": "a" * 64, "label": "ori"}, author="mens")


def test_file_history_is_append_only_with_parents(ws):
    _, v = mk(ws)
    e1 = ws.vehicle_add_file(v["id"], {"kind": "image", "ref": "a" * 64, "label": "ori", "note": "uitgelezen"}, author="mens")
    e2 = ws.vehicle_add_file(v["id"], {"kind": "image", "ref": "b" * 64, "label": "stage1", "parent_n": 1}, author="mens")
    assert (e1["n"], e2["n"], e2["parent_n"]) == (1, 2, 1)
    for bad in ({"kind": "x", "ref": "a", "label": "ori"}, {"kind": "log", "ref": "../a", "label": "ori"},
                {"kind": "log", "ref": "a", "label": "stage9"}, {"kind": "log", "ref": "a", "label": "ori", "parent_n": 9}):
        with pytest.raises(BadRequest):
            ws.vehicle_add_file(v["id"], bad, author="mens")
    files = ws.vehicle_get(v["id"])["files"]
    assert [f["label"] for f in files] == ["ori", "stage1"]
    anon = ws.history_anonymous(v["id"])
    assert "vin" not in anon and "plate" not in json.dumps(anon).lower() and VIN not in json.dumps(anon)
    assert anon["files"][1]["parent_n"] == 1


def test_resolver_flags_missing_links(tmp_path):
    w = WorkshopStore(tmp_path, ImageStore(tmp_path), resolve=lambda k, r: r.startswith("a"))
    c = w.customer_create({"name": "K"})
    v = w.vehicle_create({"customer_id": c["id"]})
    w.vehicle_add_file(v["id"], {"kind": "image", "ref": "abc", "label": "ori"}, author="mens")
    w.vehicle_add_file(v["id"], {"kind": "image", "ref": "zzz", "label": "stage1"}, author="mens")
    assert [f["exists"] for f in w.vehicle_get(v["id"])["files"]] == [True, False]


def test_job_lifecycle_and_immutability(ws):
    _, v = mk(ws)
    j = ws.job_create({"vehicle_id": v["id"], "title": "Stage 1", "work_done": "Beeld aangepast", "before_logs": ["l1"],
                       "dyno": {"before": {"power_kw": 140, "torque_nm": 400}, "after": {"power_kw": 155, "torque_nm": 440}},
                       "price_note": "afgesproken 300 euro"})
    assert j["status"] == "open" and j["dyno"]["after"]["power_kw"] == 155 and "niet door AutoCAN" in j["dyno"]["source_nl"]
    up = ws.job_update(j["id"], {"after_logs": ["l2", "l2"], "session_id": "ts_0123456789ab"})
    assert up["after_logs"] == ["l2"]
    for bad in ({"dyno": {"before": {"power_kw": 99999}}}, {"dyno": {"after": {"rpm_power": 5000}}}, {"before_logs": ["../x"]},
                {"title": ""}, {"dyno": "x"}):
        with pytest.raises(BadRequest):
            ws.job_update(j["id"], bad)
    done = ws.job_close(j["id"])
    assert done["status"] == "klaar" and done["closed"]
    with pytest.raises(BadRequest, match="afgesloten"):
        ws.job_update(j["id"], {"title": "x"})
    with pytest.raises(BadRequest):
        ws.job_close(j["id"])
    assert ws.jobs(v["id"])[0]["id"] == j["id"] and ws.vehicle_get(v["id"])["jobs"][0]["status"] == "klaar"


def test_report_escapes_and_carries_legal_and_honesty(ws):
    c, v = mk(ws)
    j = ws.job_create({"vehicle_id": v["id"], "title": "<script>alert(1)</script>", "work_done": "x <img src=x onerror=1>",
                       "dyno": {"before": {"power_kw": 100}, "after": {"power_kw": 110}}})
    ws.vehicle_add_file(v["id"], {"kind": "image", "ref": "a" * 64, "label": "ori"}, author="mens")
    h = ws.report_html(j["id"], workshop="Garage <i>X</i>")
    assert "<script>alert" not in h and "&lt;script&gt;" in h and "<img src=x" not in h and "&lt;b&gt;Peeters" in h
    assert "+10.0 kW (+10.0%)" in h and "verzekeraar" in h and "niet op een echte auto getest" in h
    assert "niet gemeten" in h and "Garage &lt;i&gt;X" in h and "Afdrukken" in h and "geen keuring" in h.lower()


def test_search_everywhere_and_min_length(ws):
    c, v = mk(ws)
    ws.vehicle_add_file(v["id"], {"kind": "log", "ref": "pull_3", "label": "aangepast", "note": "derde trekmeting"}, author="mens")
    ws.job_create({"vehicle_id": v["id"], "title": "Rollenbank dag", "work_done": "turbo gecontroleerd"})
    types = lambda q: {h["type"] for h in ws.search(q)}  # noqa: E731
    assert types("peeters") == {"klant"} and types("giulia") == {"voertuig"} and types(VIN[:8].lower()) == {"voertuig"}
    assert types("trekmeting") == {"bestand"} and types("turbo") == {"opdracht"} and types("1-abc") == {"voertuig"}
    assert ws.search("zzzz-niets") == []
    with pytest.raises(BadRequest):
        ws.search("a")


def test_gdpr_export_and_delete(ws):
    c, v = mk(ws)
    j = ws.job_create({"vehicle_id": v["id"], "title": "T"})
    c2 = ws.customer_create({"name": "Andere klant"})
    name, data = ws.customer_export(c["id"])
    doc = json.loads(data)
    assert name == f"klant-{c['id']}.json" and doc["customer"]["id"] == c["id"] and doc["vehicles"][0]["vin"] == VIN
    assert doc["jobs"][0]["id"] == j["id"] and "gdpr_nl" in doc and "andere" not in data.decode().lower()
    res = ws.customer_delete(c["id"])
    assert res["deleted"] == {"customer": 1, "vehicles": 1, "jobs": 1}
    with pytest.raises(NotFound):
        ws.customer_get(c["id"])
    assert ws.vehicles() == [] and ws.jobs() == [] and [x["id"] for x in ws.customers()] == [c2["id"]]
    assert ws.search("peeters") == [] and ws.search(VIN[:8]) == []
