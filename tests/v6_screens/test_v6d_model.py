"""Pure logic of the v6 screens (autocan/web/js/screens/v6/model.js), run in node. Skipped without node."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node niet gevonden")


@pytest.fixture(scope="module")
def res() -> dict:
    r = subprocess.run([NODE, "--no-warnings", str(HERE / "model_units.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------- statusBits
def test_status_bits_has_all_eight_with_plain_names(res):
    bits = res["bitsAF"]
    assert [b["bit"] for b in bits] == list(range(8))
    assert [b["on"] for b in bits] == [True, True, True, True, False, True, False, True]   # 0xAF = 1010 1111
    assert all(b["name_nl"] and b["explain_nl"] for b in bits)
    assert len({b["name_nl"] for b in bits}) == 8
    assert all(b["on"] is False for b in res["bits0"])


def test_status_bits_null_byte_is_unknown_not_zero(res):
    for key in ("bitsNull", "bitsUndef"):
        bits = res[key]
        assert len(bits) == 8
        assert all(b["on"] is None and b["state_nl"] == "onbekend" for b in bits)


# ---------------------------------------------------------------- topologyLayout
def _overlap(a, b):
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def test_layout_is_deterministic_and_never_overlaps_for_twenty_modules(res):
    L = res["l20"]
    assert res["l20same"], "input order must not change the drawing"
    nodes = L["nodes"]
    assert len(nodes) == 20
    boxes = nodes + [L["gateway"]]
    for i, a in enumerate(boxes):
        assert 0 <= a["x"] and a["x"] + a["w"] <= L["width"]
        assert 0 <= a["y"] and a["y"] + a["h"] <= L["height"]
        for b in boxes[i + 1:]:
            assert not _overlap(a, b), (a, b)


def test_layout_buses_are_lines_and_gateway_sits_in_the_middle(res):
    L = res["l20"]
    assert [b["index"] for b in L["buses"]] == [0, 1]
    ys = [b["y"] for b in L["buses"]]
    assert ys == sorted(ys) and ys[0] < ys[1]
    g = L["gateway"]
    assert g["key"] == "sgw"
    assert abs((g["x"] + g["w"] / 2) - L["width"] / 2) < 1
    for b in L["buses"]:
        assert b["x1"] < g["x"] and b["x2"] > g["x"] + g["w"]
        assert g["y"] <= b["y"] <= g["y"] + g["h"], "every bus line runs through the gateway"
    for n in L["nodes"]:
        line = next(b for b in L["buses"] if b["index"] == n["bus"])
        assert abs((n["y"] + n["h"] / 2) - line["y"]) < 70, "a module sits next to its own bus line"


def test_layout_handles_empty_unknown_and_missing_buses(res):
    assert res["l0"]["nodes"] == [] and res["l0"]["gateway"] is not None
    assert [b["index"] for b in res["lNoBuses"]["buses"]] == [0, 2]
    assert len(res["lNoBuses"]["nodes"]) == 3
    assert res["lNullBus"]["nodes"][0]["bus"] == 0


# ---------------------------------------------------------------- wizardStage
def test_wizard_stages_before_a_run(res):
    w = res["wiz"]
    assert w["noRecipe"]["stage"] == "uitleg" and not w["noRecipe"]["startEnabled"]
    assert w["start"]["stage"] == "uitleg"
    assert w["paramsAsked"]["stage"] == "parameters"
    assert w["paramsSkipped"]["stage"] == "controle", "no parameters: skip that page"
    assert w["controleNoPre"]["stage"] == "controle" and not w["controleNoPre"]["startEnabled"]


def test_start_needs_every_check_ok_approval_and_onbevestigd_confirmation(res):
    w = res["wiz"]
    assert w["okApprove"]["startEnabled"] is True and w["okApprove"]["reasons_nl"] == []
    for key in ("okNoApprove", "onbNotConfirmed", "fout", "onbekend", "noToken", "notRunnable", "expired", "badParam"):
        assert w[key]["stage"] == "controle", key
        assert w[key]["startEnabled"] is False, key
        assert w[key]["reasons_nl"], key
    assert w["onbConfirmed"]["startEnabled"] is True
    assert w["fresh"]["startEnabled"] is True
    assert w["goodParam"]["startEnabled"] is True
    assert any("Accu" in r for r in w["fout"]["reasons_nl"])
    assert any("niet bewezen" in r for r in w["onbNotConfirmed"]["reasons_nl"])


def test_wizard_during_and_after_a_run(res):
    w = res["wiz"]
    for key in ("running", "waiting"):
        assert w[key]["stage"] == "loopt" and w[key]["startEnabled"] is False
    for st, v in w["done"].items():
        assert v["stage"] == "klaar" and v["startEnabled"] is False, st


# ---------------------------------------------------------------- runView
def test_run_view_counts_down_to_the_deadline(res):
    v = res["rv"]["loopt"]
    assert v["remaining_s"] == 65 and v["countdown_nl"] == "1:05"
    assert v["final"] is False and v["can_stop"] is True and v["success"] is False
    assert v["progress"] == {"done": 1, "total": 3}
    late = res["rv"]["late"]
    assert late["remaining_s"] == 0


def test_run_view_only_says_gelukt_when_the_api_said_so(res):
    rv = res["rv"]
    assert rv["gelukt"]["success"] is True and rv["gelukt"]["final"] is True and rv["gelukt"]["state_nl"] == "Gelukt"
    assert rv["gelukt"]["remaining_s"] is None and rv["gelukt"]["can_stop"] is False
    for st, v in rv["others"].items():
        assert v["success"] is False, st
        assert "Gelukt" not in v["state_nl"], st
    assert rv["others"]["raar"]["state_nl"] == "Onbekende toestand"
    assert rv["verifyAllOkButStopped"]["success"] is False
    assert rv["nullRun"]["success"] is False and rv["nullRun"]["final"] is False


# ---------------------------------------------------------------- recipeBadge
def test_recipe_badges(res):
    b = res["badge"]
    assert b["klaar"] == {"kind": "klaar", "mark": "ok", "text_nl": "Klaar"}
    assert b["onbevestigd"] == {"kind": "onbevestigd", "mark": "warn", "text_nl": "Onbevestigd"}
    assert b["leren"] == {"kind": "leren_nodig", "mark": "unknown", "text_nl": "Leren nodig"}
    assert b["eigen"]["kind"] == "eigen" and b["eigen"]["text_nl"] == "Eigen recept"
    assert b["eigenNew"]["text_nl"] == "Eigen recept, nog niet getest"
    assert b["none"]["kind"] == "unknown"


# ---------------------------------------------------------------- small helpers
def test_helpers(res):
    good, bad = res["dids"]
    assert good == {"dids": [0xF190, 0xF18C, 0x22, 0x1234], "bad": []}
    assert bad["dids"] == [] and bad["bad"] == ["xyz", "12345"]
    assert res["paramProblems"][0] == [] and res["paramProblems"][2] == []
    assert res["paramProblems"][1] and "Code" in res["paramProblems"][1][0]
    assert res["match"] == "b" and res["noMatch"] is None
    c = res["clear"]
    assert c["ok"]["enabled"] is True
    for k in ("lock", "none", "notRead"):
        assert c[k]["enabled"] is False and c[k]["why_nl"], k
    assert res["countdown"] == ["1:05", "0:00", "1:00:05", ""]
    assert res["numeric"] == [12.5, 500, None, None, None]


# ---------------------------------------------------------------- module ident contract (real server shape)
def test_ident_rows_use_identification_list_from_real_server(res):
    assert [r["did"] for r in res["identReal"]] == [0xF187, 0xF195]
    assert res["identOld"][0]["did"] == 0xF195
    assert res["identNone"] == [] and res["identNull"] == []


def test_ident_summary_from_object(res):
    labels = [r[0] for r in res["identSummary"]]
    assert labels == ["Onderdeelnummer", "Hardware", "Software", "Leverancier"]
    assert res["identSummary"][3][1] == "Bosch"
    assert res["identSummaryArr"] == []


def test_wissen_handoff_opens_confirm_once_only_when_allowed(res):
    assert res["autoAsk"] == [True, False, False, False, False]
