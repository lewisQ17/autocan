"""v6 shell logic (docs/V6.md section 7), run in node: the tree, the status bar, the theme, the module tabs, document tabs and the
default plain-Dutch explanations. Skipped without node."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


@pytest.fixture(scope="module")
def res(node) -> dict:
    r = subprocess.run([node, "--no-warnings", str(HERE / "v6s_units.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


TOP = ["voertuig", "diagnose", "service", "coderen", "gegevens", "hulp"]


def test_tree_of_a_car_that_was_never_scanned(res):
    n = res["noScan"]
    assert res["groups"] == TOP and n["top"] == TOP               # one navigation source: NAV_GROUPS of app.js
    assert "overige" not in n["top"] and "functies" not in n["top"]
    assert n["allGroups"] is True                                 # groups are always open section headings without an address
    assert n["vehicleLabel"] == "Mijn auto"
    assert n["car"] == ["route:home", "route:connect", "topologie", "route:garage", "route:buying", "route:kilometer"]
    assert n["topoKids"] == [["Nog niet gescand", "unknown"]]
    assert n["anyActive"] is False


@pytest.mark.parametrize("mode", ["onceEenvoudig", "onceExpert"])
def test_every_listed_route_is_in_the_tree_exactly_once(res, mode):
    o = res[mode]
    assert o["counts"] and all(c == 1 for c in o["counts"].values()), o["counts"]
    assert o["module"] == 0                                       # the module screen is reached through Topologie only
    assert ("ecus" in o["counts"]) is (mode == "onceExpert")
    assert o["tour"] == "tour"                                    # Rondleiding comes from the Hulp group, not a hard-coded button


def test_tree_labels_are_the_route_labels(res):
    lab = res["onceExpert"]["labels"]
    assert lab["fn:leren"] == "Meekijken en leren" and lab["fn:actuator"] == "Actuatortests" and lab["route:functions"] == "Functies"
    assert lab["fn:service"] == "Servicefuncties" and lab["route:home"] == "Thuis" and lab["fn:opnames"] == "Opnames"
    assert "Leren van een ander programma" not in lab.values()


def test_tree_modules_with_status_shapes_addresses_and_critical_flag(res):
    mods = {m["id"]: m for m in res["eenvoudig"]["modules"]}
    assert mods["mod:ecm"] == {"id": "mod:ecm", "mark": "err", "addr": "7E0", "critical": True, "hash": "module?key=ecm"}
    assert mods["mod:sgw"]["mark"] == "lock" and mods["mod:sgw"]["addr"] == "…C0F1"
    assert mods["mod:radio"]["mark"] == "unknown" and mods["mod:radio"]["addr"] is None   # unknown status: no made-up state or address
    assert res["addr"] == ["7E0", "…C0F1", None, "7DF"]
    assert res["eenvoudig"]["vehicleLabel"] == "Alfa Romeo · 2023"


def test_tree_recipes_grouped_by_category_in_fixed_order(res):
    e = res["eenvoudig"]
    assert e["cats"] == [["cat:olie", "1", "service?cat=olie"], ["cat:remmen", "2", "service?cat=remmen"], ["cat:adas", "1", "service?cat=adas"]]
    assert e["serviceCount"] == "4" and e["actuatorCount"] == "1"


def test_expert_only_nodes_are_hidden_in_eenvoudig(res):
    assert res["eenvoudig"]["ecmKids"] == 0 and res["expert"]["ecmKids"] == 0   # a module is a leaf: its tabs live on the module screen
    assert res["eenvoudig"]["udslog"] is False and res["expert"]["udslog"] is True
    assert res["onceEenvoudig"]["expertItems"] == [False, False, False]          # Opnames, Modules, UDS-log
    assert res["onceExpert"]["expertItems"] == [True, True, True]
    assert res["onceEenvoudig"]["opnamesHash"] is False and res["onceExpert"]["opnamesHash"] is True
    assert res["eenvoudig"]["overige"] is False and res["expert"]["overige"] is False


def test_active_node_follows_the_address(res):
    assert res["eenvoudig"]["active"] == ["mod:ecm"]
    assert "topologie" in res["eenvoudig"]["open"]
    assert res["expert"]["active"] == ["cat:remmen"] and "fn:service" in res["expert"]["open"]
    assert res["weak"] == ["route:scripts"]
    assert res["activeMore"] == [["fn:actuator"], ["fn:opnames"], ["route:discover"], ["fn:leren"]]
    assert res["unknownModule"] == []                     # an unknown module never highlights another one
    assert res["visible"][:5] == [["voertuig", 1], ["route:home", 2], ["route:connect", 2], ["topologie", 2], ["mod:ecm", 3]]
    assert res["visibleShut"] == ["voertuig", "route:home", "route:connect", "topologie", "route:garage", "route:buying"]


def test_location_line(res):
    c = res["crumbs"]
    assert c["dtc"] == ["Diagnose", "Foutcodes"]
    assert c["ritten"] == ["Diagnose", "Rijden", "Ritten"]
    assert c["module"] == ["Alfa Romeo · 2019", "Topologie", "Motor", "Foutcodes"]
    assert c["remmen"] == ["Service en tests", "Servicefuncties", "Remmen"]
    assert c["actuator"] == ["Service en tests", "Actuatortests"]
    assert c["opnames"] == ["Gegevens", "Opnames"]
    assert c["opnamesEenvoudig"] == ["Diagnose", "Ontdekken"]       # an Expert tab is never shown in Eenvoudig
    assert c["coderenEenvoudig"] == ["Alfa Romeo · 2019", "Topologie", "Motor"]
    assert c["zelftests"] == ["Diagnose", "Foutcodes"]              # a folded SECTION is not a tab
    assert c["scherm"] == ["Diagnose", "Mijn scherm"]               # a tab that repeats the screen name is left out
    assert c["bib"] == ["Gegevens", "Scripts", "Bibliotheek"]
    assert c["leren"] == ["Coderen en leren", "Meekijken en leren"]
    assert c["unknown"] == [] and c["empty"] == []
    assert c["hashes"] == [None, "topologie", "module?key=ecm", None]


def test_status_without_data_says_onbekend_and_invents_nothing(res):
    assert all(v == ["onbekend", "unknown"] for v in res["statusNone"].values())
    assert set(res["statusNone"]) == {"adapter", "bus", "fps", "accu", "sessie", "sgw", "modus", "noodstop"}
    for k, (val, _mark) in res["statusEmpty"].items():
        assert val == "onbekend", k
    for segs in (res["statusNone"], res["statusEmpty"], res["statusNoAdapter"]):
        assert not any(ch.isdigit() for v, _ in segs.values() for ch in v)


def test_status_full_wired_and_wireless(res):
    f = res["statusFull"]
    assert f["adapter"] == ["Flipper CAN3 · kabel", "ok"]
    assert f["bus"][0] == "500 kbit/s · last 23 %"
    assert f["fps"][0] == "707 fr/s" and f["accu"] == ["12,6 V", None]
    assert f["sessie"] == ["Uitgebreid 10 03", "run"] and f["sgw"] == ["vergrendeld", "lock"]
    assert f["modus"][0] == "alleen-lezen" and f["noodstop"][0] == "uit"
    w = res["statusWireless"]
    assert w["adapter"][0] == "vLinker · draadloos" and w["bus"][0] == "snelheid onbekend"
    assert w["accu"] == ["11,8 V", "warn"] and w["noodstop"] == ["actief", "err"] and w["modus"] == ["schrijven aan", "warn"]
    assert res["statusNoAdapter"]["adapter"] == ["niet verbonden", "err"] and res["statusNoAdapter"]["sessie"][0] == "geen"


def test_status_falls_back_to_the_app_state(res):
    a = res["statusApp"]
    assert a["adapter"] == ["Flipper CAN3", "ok"]          # wired unknown: no kabel/draadloos claim
    assert a["fps"][0] == "512 fr/s" and a["accu"][0] == "14,3 V" and a["noodstop"] == ["actief", "err"]
    assert a["bus"][0] == "onbekend" and a["sessie"][0] == "onbekend"


def test_vin_is_masked(res):
    assert res["maskVin"] == ["ZAR********C12345", None, None]


def test_theme_pref_wins_over_server_and_sets_meta(res):
    t = res["theme"]
    assert t["initial"] == "dark" and t["own0"] is False
    assert t["afterServer"] == ["light", "#f4f5f7", False]
    assert t["afterSet"] == ["dark", "dark", "#1b1d22", '"dark"', True]
    assert t["serverIgnored"] == "dark"
    assert t["bad"] == ["dark", "dark"]
    assert t["auto"][:2] == ["auto", "auto"]


def test_nav_module_tabs_and_old_redirects(res):
    assert res["navModule"] == [["ident", "Identificatie", False], ["dtc", "Foutcodes", False], ["live", "Live", False],
                                ["actuatoren", "Actuatoren", False], ["service", "Service", False], ["coderen", "Coderen", True]]
    assert res["navVisible"][0] == ["ident", "dtc", "live", "actuatoren", "service"]
    assert res["navVisible"][1][-1] == "coderen"
    r = res["redirects"]
    assert r[0] == {"route": "dash", "canonical": "dash?tab=waarden"}
    assert r[1] == {"route": "dtc", "canonical": "dtc?tab=zelftests"}
    assert r[2]["route"] == "functions" and "tab=coderen" in r[2]["canonical"] and "x=1" in r[2]["canonical"]
    assert r[3] == {"route": "scripts", "canonical": None}
    assert r[4] == {"route": "module", "canonical": None}
    assert r[5] == {"route": None, "canonical": None}


def test_document_tabs(res):
    d = res["docs"]
    assert d[0] == {"id": "home", "title": "Thuis", "hash": "home"}
    assert d[1]["id"] == d[2]["id"] == "module:ecm" and d[1]["title"] == "Motor"   # one tab per module, whatever its sub-tab
    assert d[3]["id"].startswith("service:oil_reset") and d[4]["id"] == "rapport:r7" and d[5] is None
    assert d[6] == {"id": "service:actuator", "title": "Actuatortests", "hash": "service?kind=actuator"}
    assert d[7]["id"] == "service" and d[7]["title"] == "Servicefuncties"
    assert res["docState1"]["active"] == "b" and [x["title"] for x in res["docState1"]["docs"]] == ["A", "B2", "C"]
    assert res["closeActive"]["id"] == "c" and res["docState2"]["active"] == "c"
    assert res["closeOther"] is None
    assert res["docMax"] == [10, 10, "d13"]


def test_every_route_has_a_default_explanation(res):
    assert {"topologie", "module", "service", "displays", "rapport", "leren", "vervangen", "home", "ecus"} <= set(res["routeIds"])
    assert res["missingExplain"] == []
    assert all(1 <= n <= 2 for n in res["explainLens"])       # one sentence ("bv." counts as a stop for this rough check)
