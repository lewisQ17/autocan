import re
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan.service.pdf_report import PdfWriter, extract_text, page_count, render_report_pdf, wrap, text_width


def _rep(n_dtc=0, n_act=0):
    mods = [{"key": "ecm", "name": "Motor (ECM)", "dtcs": [{"code": f"P{i:04d}", "title_nl": f"Storing {i} café"} for i in range(n_dtc)]},
            {"key": "abs", "name": "ABS", "dtcs": []}]
    after = {"t": 1.8e9, "battery_v": 12.6, "modules": [{"key": "ecm", "name": "Motor (ECM)", "dtcs": []}, {"key": "abs", "name": "ABS", "dtcs": []}]}
    return {"id": "a" * 12, "label": "Motorlampje", "started": 1.8e9, "finished": 1.8e9 + 60, "vin_masked": "ZAR********123456",
            "car_nl": "Alfa Romeo Giulia 2023", "before": {"t": 1.8e9, "battery_v": 12.4, "modules": mods}, "after": after,
            "actions": [{"recipe_name_nl": f"Reset {i}", "module_name": "ECM", "state": "klaar", "verify": [{"text_nl": "terug gelezen", "result": "ok"}]} for i in range(n_act)],
            "diff": {"fixed": [f"P{i:04d}" for i in range(n_dtc)], "new": [], "still": []}}


def test_basic_pdf():
    b = render_report_pdf(_rep(2, 1), adapter="Flipper CAN3", coding_changes=[{"module": "BCM", "name_nl": "Lichten", "backup_id": "b1"}],
                          odometer={"summary_nl": "Alle modules tonen dezelfde stand."})
    assert b.startswith(b"%PDF-") and b.rstrip().endswith(b"%%EOF")
    assert page_count(b) == len(extract_text(b)) == 1
    t = extract_text(b)[0]
    for s in ["Motorlampje", "ZAR********123456", "Flipper CAN3", "Storing 1 café", "Reset 0", "b1", "dezelfde stand", "Handtekening", "Niet getest"]:
        assert s in t


def test_xref_offsets_valid():
    b = render_report_pdf(_rep(3))
    start = int(re.search(rb"startxref\n(\d+)", b).group(1))
    assert b[start:start + 4] == b"xref"
    offs = re.findall(rb"(\d{10}) 00000 n", b)
    for i, o in enumerate(offs, 1):
        assert b[int(o):].startswith(f"{i} 0 obj".encode())


def test_long_lists_paginate_and_repeat_header():
    b = render_report_pdf(_rep(120, 60))
    n = page_count(b)
    assert n >= 3
    txt = extract_text(b)
    assert len(txt) == n and "P0119" in "".join(txt)
    assert all(f"pagina {i + 1} van {n}" in t for i, t in enumerate(txt))


def test_vin_mask_option():
    full = "ZARFAEEN5P7123456"
    assert full not in extract_text(render_report_pdf(_rep(), vin=full))[0]
    assert full in extract_text(render_report_pdf(_rep(), vin=full, mask=False))[0]


def test_unknown_chars_and_parens_safe():
    r = _rep(); r["label"] = "Test (a) \\ \u20ac \u4e2d"
    b = render_report_pdf(r)
    assert "Test (a) \\ \u20ac ?" in extract_text(b)[0]


def test_open_report_and_empty():
    r = _rep(); r["after"] = None; r["finished"] = None; r["actions"] = []
    t = extract_text(render_report_pdf(r))[0]
    assert "nog niet afgesloten" in t and "Geen handelingen" in t and "Geen codeerwijzigingen" in t


def test_wrap_respects_width_and_long_words():
    for ln in wrap("x" * 300 + " kort woord " * 20, 10, 200):
        assert text_width(ln, 10) <= 200 + 1


async def test_route_returns_pdf(tmp_path, monkeypatch):
    from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, error_mw
    from autocan.service import tools_routes
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    from autocan.service.report import WorkshopReport
    sess = SimpleNamespace(vehicle={"vin": "ZARFAEEN5P7123456", "ecus": [], "vin_info": {}}, bus=SimpleNamespace(get=lambda k: None))
    app = web.Application(middlewares=[error_mw]); app[UI_TOKEN_KEY] = "t"
    tools_routes.add_routes(app, sess)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        h = {UI_HEADER: "t", "Origin": "http://127.0.0.1"}
        rid = (await (await c.post("/api/v6/report/start", json={"label": "Klacht"}, headers=h)).json())["id"]
        r = await c.get(f"/api/v6/report/{rid}.pdf")
        assert r.status == 200 and r.content_type == "application/pdf"
        assert "attachment" in r.headers["Content-Disposition"]
        body = await r.read()
        assert body.startswith(b"%PDF-") and "ZARFAEEN5P7123456" not in extract_text(body)[0]
        full = await (await c.get(f"/api/v6/report/{rid}.pdf?vin=full", headers=h)).read()
        assert "ZARFAEEN5P7123456" in extract_text(full)[0]
        assert (await c.get("/api/v6/report/ffffffffffff.pdf")).status == 404


async def test_route_vin_is_the_report_car_and_full_only_for_the_human(tmp_path, monkeypatch):
    from autocan.server.app import UI_HEADER, UI_TOKEN_KEY, error_mw
    from autocan.service import tools_routes
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    sess = SimpleNamespace(vehicle={"vin": "ZARFAEEN5P7123456", "ecus": [], "vin_info": {}}, bus=SimpleNamespace(get=lambda k: None))
    app = web.Application(middlewares=[error_mw]); app[UI_TOKEN_KEY] = "t"
    tools_routes.add_routes(app, sess)
    async with TestClient(TestServer(app, host="127.0.0.1")) as c:
        h = {UI_HEADER: "t", "Origin": "http://127.0.0.1"}
        rid = (await (await c.post("/api/v6/report/start", json={"label": "Klacht"}, headers=h)).json())["id"]
        # no UI token: never the full VIN
        t = extract_text(await (await c.get(f"/api/v6/report/{rid}.pdf?vin=full")).read())[0]
        assert "ZARFAEEN5P7123456" not in t
        t = extract_text(await (await c.get(f"/api/v6/report/{rid}.pdf?vin=full", headers={**h, "Authorization": "Bearer x"})).read())[0]
        assert "ZARFAEEN5P7123456" not in t
        # another car connected now: the PDF still shows the report's own (masked) car, never the new one
        sess.vehicle = {"vin": "WBA00000000999999", "ecus": [], "vin_info": {}}
        for q in ("", "?vin=full"):
            t = extract_text(await (await c.get(f"/api/v6/report/{rid}.pdf{q}", headers=h)).read())[0]
            assert "999999" not in t and "123456" in t
