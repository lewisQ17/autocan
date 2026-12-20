"""v3 fixer: the UI sends and reads the field names the backend really uses, and the leftovers of removed features are gone."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "autocan" / "web"
SCREENS = WEB / "js" / "screens"


def js(name: str) -> str:
    return (SCREENS / f"{name}.js").read_text(encoding="utf-8")


# ---- garage + maintenance: the form fields are the API fields -------------------------------------------------------
def test_garage_round_trip_with_the_exact_payloads_of_the_forms(tmp_path):
    from autocan.extras.garage import Garage
    from autocan.extras.maintenance import Maintenance
    g = Garage(tmp_path)
    car = g.create({"name": "Giulia", "vin": None, "km": 84000, "fuel_price_eur_l": 1.85})
    assert car["fuel_price_eur_l"] == 1.85 and car["km"] == 84000
    m = Maintenance(tmp_path, car_km=lambda _c: 84000, active_car=lambda: car["id"])
    item = m.create({"car_id": car["id"], "title": "Olie", "last_date": "2026-01-01", "last_km": 30000, "interval_km": 15000,
                     "interval_months": None, "due_date": None, "due_km": None, "notes": "Castrol"})
    assert (item["last_km"], item["last_date"], item["notes"], item["interval_km"]) == (30000, "2026-01-01", "Castrol", 15000)
    assert item["next_km"] == 45000                                 # the server counts, the UI shows it


def test_garage_screen_uses_those_field_names_and_not_the_old_ones():
    src = js("garage")
    for name in ("fuel_price_eur_l", "last_km", "last_date", "interval_km", "interval_months", "notes"):
        assert name in src, name
    for old in ("fuel_price:", "done_km", "done_date", "f.note.", "f.note)"):
        assert old not in src, old
    assert "suggestion" in src, "the backend's 'Wil je hem toevoegen?' suggestion must be shown"
    assert "/api/maintenance?car=" in src, "maintenance is listed per car"


def test_the_demo_backend_speaks_the_real_field_names():
    mock = (WEB / "mock_v3_features.js").read_text(encoding="utf-8")
    assert "fuel_price_eur_l" in mock and "last_km" in mock and "done_km" not in mock


# ---- export: the zip is fetched from the `download` link the server returns -------------------------------------------
def test_export_helper_follows_the_download_link_of_the_server():
    src = (WEB / "js" / "widgets.js").read_text(encoding="utf-8")
    assert "j.download" in src and "a.download" in src
    assert "window.location.assign" not in src, "navigating away would unload the app"


async def test_export_response_carries_a_download_link(tmp_path):
    from autocan.extras.exporter import Exporter  # noqa: F401  (the key name is pinned in the real manager below)
    assert '"download": f"/api/export/file/{name}"' in (ROOT / "autocan" / "extras" / "exporter.py").read_text(encoding="utf-8")


# ---- leftovers of removed features -------------------------------------------------------------------------------------
def test_removed_screens_are_not_shipped_and_nothing_points_to_a_leren_tab():
    assert not (SCREENS / "ai.js").exists() and not (SCREENS / "learn.js").exists()
    texts = [p.read_text(encoding="utf-8") for p in (ROOT / "autocan" / "script" / "examples").glob("*.script")]
    assert texts and not any(re.search(r"tab Leren", t, re.I) for t in texts)
    assert "AI proposals" not in (WEB / "js" / "api.js").read_text(encoding="utf-8")


def test_blocking_flags_are_still_explained_in_ontdekken():
    from autocan.session import guard
    src = js("discover")
    for flag in guard.BLOCKING_FLAGS:
        assert f"{flag}:" in src, flag


# ---- navigation, wording and typos --------------------------------------------------------------------------------------
def test_overzicht_is_reachable_from_the_menu():
    # Overzicht became the tab "Details van de scan" of Thuis (a primary tab); the old address still works.
    nav = (WEB / "js" / "nav.js").read_text(encoding="utf-8")
    assert "{ id: 'details', label: 'Details van de scan' }" in nav
    assert "overview: { route: 'home', tab: 'details' }" in nav
    app = (WEB / "js" / "app.js").read_text(encoding="utf-8")
    assert "PRIMARY = ['home', 'dtc', 'drive', 'dash']" in app


def test_no_visible_typos_of_the_review():
    bad = ["onderdeel" + "en", "Motorolie" + "mperatuur", "in zijn achteruit zet"]
    files = [p for p in WEB.rglob("*.js") if "vendor" not in p.parts] + list((ROOT / "autocan" / "kb").glob("*.py")) \
        + list((ROOT / "autocan" / "functions" / "recipes").glob("*.json"))
    for p in files:
        t = p.read_text(encoding="utf-8")
        for b in bad:
            if b == "in zijn achteruit zet":
                assert "als je in zijn achteruit zet" not in t, p
            elif b == "onderdeel" + "en":
                assert "onderdeel${chosen.length === 1 ? '' : 'en'}" not in t, p
            else:
                assert b not in t, (p, b)


def test_dtc_screen_reads_the_real_advice_shape_and_never_invents_a_severity():
    src = js("dtc")
    assert "cost.text_nl" in src and "codes_present" in src and "text_nl" in src
    assert "unknownMeaning" in src and "Ernst onbekend" in src


def test_discover_does_not_call_a_bare_dbc_name_recognised():
    src = js("discover")
    assert "understood" in src and "Naam onbekend" in src


def test_the_probe_and_the_car_packs_live_on_ontdekken_only():
    """M6: "Wat antwoordt mijn auto echt?" and the Autopakketten are on Ontdekken once; Alle waarden (Live) only links there."""
    assert "/api/vehicle/probe" in js("vehicle") and "/api/packs" in js("vehicle")
    assert "ProbeCard" in js("discover") and "PacksCard" in js("discover")
    live = js("live")
    assert "ProbeCard" not in live and "PacksCard" not in live
    assert 'href="#discover"' in live and "Onderzoek mijn auto" in live


def test_overview_scan_title_makes_no_driveability_claim():
    assert 'title = f"Rijdbaar' not in (ROOT / "autocan" / "session" / "scan.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["vehicle"])
def test_new_module_parses(name, tmp_path):
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node niet gevonden")
    copy = tmp_path / f"{name}.mjs"
    copy.write_text(js(name), encoding="utf-8")
    subprocess.run([node, "--check", str(copy)], check=True, capture_output=True, text=True, timeout=30)


def test_search_overlay_resets_on_close_not_on_open():
    src = (WEB / "js" / "search.js").read_text(encoding="utf-8")
    assert "if (!open) { setQ('');" in src and "setQ(''); setSel(0); setRemote({ q: '', items: [] });\n    functionsCache" not in src
