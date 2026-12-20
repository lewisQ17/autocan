"""One-tap packs, the "teach this button" hints and the .script download/upload, over the real HTTP layer with the real engine.
Fabricated evidence only (a diesel Volkswagen, an electric BYD, a petrol Alfa Romeo); nothing here touched a car."""
import io
import zipfile
from types import SimpleNamespace

import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer

from autocan.kb import pids as kb_pids
from autocan.script import bundles
from autocan.script.library import Library
from autocan.script.library.compat import Context, check
from autocan.script.library.manager import LibraryManager, learn_json, ready_nl
from autocan.script.routes import add_routes
from autocan.server.app import error_mw
from lib_helpers import make_engine

LIB = Library()
KEY_OF = {p.pid: p.key for p in kb_pids.all()}


def pid_keys(*pids):
    return {KEY_OF[p] for p in pids}


CARS = {
    # what a diesel Golf, a battery-electric car and a petrol Alfa Romeo answer (PID numbers as in autocan/sim/cars.py)
    "golf": dict(make="Volkswagen", model="Golf", year=2019, engine="2.0 TDI diesel", supported=pid_keys(0x04, 0x05, 0x0B, 0x0C, 0x0D, 0x0F, 0x11, 0x2F, 0x33, 0x42, 0x5C, 0x5E, 0x7C, 0xA6),
                 seen={"speed", "rpm", "coolant_temp", "ecu_voltage", "fuel_level", "oil_temp", "dpf_temp"}),
    "ev": dict(make="BYD", model="Atto 3", year=2023, engine="elektrisch", supported=pid_keys(0x01, 0x0D, 0x1C, 0x42, 0x5B, 0xA6),
               seen={"speed", "ecu_voltage", "hybrid_batt_life"}),
    "alfa": dict(make="Alfa Romeo", model="Giulia", year=2018, engine="2.0 turbo benzine", supported=pid_keys(0x04, 0x05, 0x0B, 0x0C, 0x0D, 0x0F, 0x11, 0x2F, 0x33, 0x42, 0x5C),
                 seen={"speed", "rpm", "coolant_temp", "ecu_voltage", "fuel_level", "oil_temp", "map", "baro"}),
}


class _Learned:
    def __init__(self, actions=()):
        self.items = [{"kind": "actie", "slug": s, "tested": t} for s, t in actions]

    def list(self):
        return self.items


async def make_client(car="golf", actions=()):
    c = CARS[car]
    engine = make_engine()
    for k in c["seen"]:
        engine.bus.publish(k, 1.0)
    session = SimpleNamespace(scripts=engine, bus=engine.bus, learned=_Learned(actions),
                              vehicle={"ecus": [{"supported_pids": [p.pid for p in kb_pids.all() if p.key in c["supported"]]}]},
                              vehicle_profile=lambda: {k: c[k] for k in ("make", "model", "year", "engine")},
                              conn=SimpleNamespace(connected_adapter=lambda: object()))
    app = web.Application(middlewares=[error_mw])
    mgr = add_routes(app, session)
    client = TestClient(TestServer(app))
    await client.start_server()
    return client, engine, mgr, session


@pytest.fixture
async def golf():
    c, e, m, s = await make_client("golf")
    yield c, e, m, s
    await c.close()


# ---- the packs themselves -----------------------------------------------------------------------------------------------------------
def test_there_are_the_six_packs_a_beginner_asked_for_and_every_script_exists():
    ids = {b.id for b in bundles.BUNDLES}
    assert {"dagelijks", "accu", "circuit", "diesel", "elektrisch", "opnames"} <= ids
    for b in bundles.BUNDLES:
        assert 5 <= len(b.scripts) <= 14 and len(set(b.scripts)) == len(b.scripts), b.id
        assert b.what and b.name
        for sid in b.scripts:
            ls = LIB.get(sid)
            assert ls is not None, f"{b.id}: {sid} bestaat niet in de bibliotheek"
            assert not ls.needs.actions, f"{b.id}: {sid} bedient iets in de auto; dat hoort niet in een pakket"


async def test_packs_show_what_fits_this_car_before_anything_is_loaded(golf):
    c, engine, _, _ = golf
    r = await (await c.get("/api/scripts/packs")).json()
    by = {p["id"]: p for p in r["items"]}
    assert r["car"]["make"] == "Volkswagen" and engine.store.all() == []
    diesel = by["diesel"]
    assert diesel["counts"]["ja"] >= 3 and diesel["to_install"] >= 3 and "passen zeker" in diesel["summary_nl"]
    ev = by["elektrisch"]
    assert ev["counts"]["nee"] >= 4 and "passen niet" in ev["summary_nl"]
    bad = next(i for i in ev["items"] if i["id"] == "ev-batterij-laag")
    assert bad["compatible"] == "nee" and "niet door" in bad["why"] and not bad["installed"]
    assert all(set(i) >= {"id", "name", "compatible", "why", "installed", "learn"} for p in r["items"] for i in p["items"])


async def test_loading_a_pack_adds_only_the_fitting_scripts_and_leaves_them_off(golf):
    c, engine, _, _ = golf
    r = await (await c.post("/api/scripts/packs/elektrisch/install")).json()
    assert r["ok"] and r["skipped"], r
    assert {x["id"] for x in r["skipped"]} >= {"ev-batterij-laag", "ev-verbruik-schatting"}
    assert all(x["why"] for x in r["skipped"]) and "past niet bij deze auto" in r["summary_nl"]
    stored = engine.store.all()
    assert len(stored) == len(r["added"]) and all(not s.enabled for s in stored)
    again = await (await c.post("/api/scripts/packs/elektrisch/install")).json()
    assert again["added"] == [] and set(again["already"]) == {x["id"] for x in r["added"]}
    p = await (await c.get("/api/scripts/packs/elektrisch")).json()
    assert p["installed"] == len(r["added"])


async def test_diesel_pack_on_a_diesel_loads_everything_and_enabling_stays_a_separate_step(golf):
    c, engine, _, _ = golf
    r = await (await c.post("/api/scripts/packs/diesel/install")).json()
    assert r["ok"] and len(r["added"]) + len(r["skipped"]) == len(bundles.get("diesel").scripts)
    assert {"dpf-regeneratie-bezig", "korte-ritten-roetfilter"} <= {x["id"] for x in r["added"]}
    assert not any(s.enabled for s in engine.store.all())


async def test_unknown_pack_is_a_plain_404(golf):
    c, *_ = golf
    r = await c.post("/api/scripts/packs/bestaat-niet/install")
    assert r.status == 404 and "bestaat niet" in (await r.json())["error"]
    assert (await c.get("/api/scripts/packs/nee")).status == 404


async def test_an_electric_car_gets_the_electric_pack_as_fitting():
    c, engine, _, _ = await make_client("ev")
    try:
        p = await (await c.get("/api/scripts/packs/elektrisch")).json()
        fits = {i["id"] for i in p["items"] if i["compatible"] != "nee"}
        assert {"ev-batterij-laag", "ev-batterij-rit-logboek", "ev-12v-accu-controle"} <= fits
        d = await (await c.get("/api/scripts/packs/diesel")).json()
        assert d["counts"]["nee"] >= 5
        assert any("dieselmotor" in i["why"] or "niet door" in i["why"] for i in d["items"] if i["compatible"] == "nee")
    finally:
        await c.close()


# ---- "Leer deze knop" -------------------------------------------------------------------------------------------------------------------
def test_learn_hints_follow_the_state_of_every_button():
    items = learn_json({"spiegels_omlaag": "ontbreekt", "spiegels_terug": "niet_getest"})
    assert items[0]["learn_url"] == "#discover?leer=spiegels_omlaag" and not items[0]["ready"] and "Nog niet aangeleerd" in items[0]["state_nl"]
    assert "nog niet getest" in items[1]["state_nl"]
    assert ready_nl(items).startswith("Nog niet klaar: leer eerst spiegels omlaag, spiegels terug")
    done = learn_json({"spiegels_omlaag": "klaar"})
    assert ready_nl(done).startswith("Klaar") and ready_nl([]) is None


async def test_a_script_reports_that_it_is_ready_once_its_buttons_are_taught_and_tested():
    c, engine, mgr, session = await make_client("alfa")
    try:
        it = await (await c.get("/api/scripts/library/spiegels-omlaag-bij-achteruit")).json()
        assert it["compatible"] == "nee" and [x["slug"] for x in it["learn"]] == ["spiegels_omlaag", "spiegels_terug"]
        assert it["ready_nl"].startswith("Nog niet klaar") and "leer eerst" in it["ready_nl"]
        session.learned.items = [{"kind": "actie", "slug": "spiegels_omlaag", "tested": True}, {"kind": "actie", "slug": "spiegels_terug", "tested": False}]
        mid = await (await c.get("/api/scripts/library/spiegels-omlaag-bij-achteruit")).json()
        assert mid["compatible"] == "deels" and [x["state"] for x in mid["learn"]] == ["klaar", "niet_getest"]
        session.learned.items[1]["tested"] = True
        done = await (await c.get("/api/scripts/library/spiegels-omlaag-bij-achteruit")).json()
        assert done["ready_nl"].startswith("Klaar") and all(x["ready"] for x in done["learn"])
        chk = await (await c.post("/api/scripts/check", json={"text": it["text"]})).json()
        assert chk["valid"] and chk["ready_nl"].startswith("Klaar") and len(chk["learn"]) == 2
    finally:
        await c.close()


async def test_a_script_without_buttons_has_no_learn_block(golf):
    c, *_ = golf
    it = await (await c.get("/api/scripts/library/motor-te-warm")).json()
    assert it["learn"] == [] and it["ready_nl"] is None


# ---- .script files: download and upload ----------------------------------------------------------------------------------------------------
async def test_download_one_library_script_and_one_of_mine_and_upload_it_again(golf):
    c, engine, *_ = golf
    r = await c.get("/api/scripts/library/motor-te-warm/download")
    assert r.status == 200 and 'filename="motor-te-warm.script"' in r.headers["Content-Disposition"]
    text = await r.text()
    assert text == LIB.get("motor-te-warm").text and text.startswith("# beschrijving:")
    inst = await (await c.post("/api/scripts/library/motor-te-warm/install")).json()
    mine = await c.get(f"/api/scripts/{inst['script_id']}/download")
    assert mine.status == 200 and "# bibliotheek: motor-te-warm" in await mine.text()
    # the file a person downloads, edited a little, uploads as a new script (switched off)
    edited = text.replace("Motor te warm", "Motor te warm (mijn versie)").replace("> 105", "> 100")
    form = FormData()
    form.add_field("file", edited.encode(), filename="mijn-versie.script", content_type="text/plain")
    up = await (await c.post("/api/scripts/upload", data=form)).json()
    assert up["installed"] == 1 and up["results"][0]["status"] == "geinstalleerd" and "toegevoegd" in up["summary_nl"]
    assert not up["results"][0]["enabled"]
    names = [s.id for s in engine.store.all()]
    assert len(names) == 2
    dup = FormData()
    dup.add_field("file", edited.encode(), filename="mijn-versie.script", content_type="text/plain")
    again = await (await c.post("/api/scripts/upload", data=dup)).json()
    assert again["installed"] == 0 and again["results"][0]["status"] == "al_aanwezig"
    assert (await c.get("/api/scripts/bestaat-niet/download")).status == 404
    assert (await c.get("/api/scripts/library/bestaat-niet/download")).status == 404


async def test_upload_of_a_zip_and_of_a_broken_script_report_per_file(golf):
    c, engine, *_ = golf
    good = LIB.get("tank-bijna-leeg").text
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("tank.script", good)
        zf.writestr("stuk.script", 'script "stuk"\nals snelheid >\n  melding "x"\n')
        zf.writestr("leesmij.txt", "geen script")
    form = FormData()
    form.add_field("file", buf.getvalue(), filename="pakket.zip", content_type="application/zip")
    r = await (await c.post("/api/scripts/upload", data=form)).json()
    states = {x["file"]: x["status"] for x in r["results"]}
    assert states["tank.script"] == "geinstalleerd" and states["stuk.script"] == "ongeldig" and r["installed"] == 1
    assert any(x["file"] == "leesmij.txt" and x["status"] == "overgeslagen" for x in r["results"])
    z = await c.get("/api/scripts/export.zip")
    names = zipfile.ZipFile(io.BytesIO(await z.read())).namelist()
    assert any(n.endswith(".script") for n in names) and "manifest.json" in names


async def test_every_library_script_round_trips_as_a_file():
    c, engine, *_ = await make_client("golf")
    try:
        for ls in LIB.all()[:12]:
            r = await c.get(f"/api/scripts/library/{ls.id}/download")
            assert r.status == 200 and await r.text() == ls.text
    finally:
        await c.close()
