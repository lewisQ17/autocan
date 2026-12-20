"""LibraryManager with the REAL ScriptEngine and script store: install, upload, export, check, session evidence."""
import io
import zipfile
from types import SimpleNamespace

import pytest

from autocan.script import packs
from autocan.script.library import Context, Library, LibraryManager, context_from_session, marker_id
from autocan.session.errors import BadRequest, NotFound
from autocan.session.signals import SignalBus
from lib_helpers import SIMPLE, full_context, make_engine, make_manager, zip_bytes

LIB = Library()


def test_listing_has_everything_the_contract_asks_for():
    mgr, _ = make_manager(full_context())
    out = mgr.listing()
    assert len(out["items"]) >= 116 and out["counts"]["ja"] + out["counts"]["nee"] == len(out["items"])
    assert 0 < out["counts"]["nee"] < out["counts"]["ja"]                      # other makes and diesel-only scripts are "nee" for a petrol Alfa
    it = next(i for i in out["items"] if i["id"] == "motor-te-warm")
    for key in ("id", "name", "description", "category", "difficulty", "needs_signals", "needs_actions", "compatible", "why", "text", "installed"):
        assert key in it
    assert it["compatible"] == "ja" and it["installed"] is False and it["category"] == "motor_beschermen"
    assert it["notes"] and it["sources"] and it["category_label"] == "Motor beschermen"
    assert {c["id"] for c in out["categories"]} >= {"motor_beschermen", "accu", "comfort", "opnames"}
    assert out["car"] == {"make": "Alfa Romeo", "model": "Giulia", "year": 2018, "engine": "2.0 turbo benzine"}


def test_listing_without_a_car_is_honest_about_it():
    mgr, _ = make_manager()                                  # no evidence at all
    out = mgr.listing()
    assert out["counts"]["ja"] == 0 and "geen auto verbonden" in out["evidence"]["note_nl"]
    assert out["car"] is None and out["evidence"]["connected"] is False


def test_listing_filters():
    mgr, _ = make_manager(full_context())
    assert {i["category"] for i in mgr.listing(category="accu")["items"]} == {"accu"}
    assert all("accu" in (i["name"] + i["description"] + i["category_label"]).lower() for i in mgr.listing(query="accu")["items"])
    nee = mgr.listing(compatible="nee")["items"]
    assert nee and all(i["compatible"] == "nee" and i["why"] for i in nee)
    assert not any(i["id"] == "motor-te-warm" for i in nee)


def test_install_adds_a_script_that_is_off_and_marks_the_listing():
    mgr, engine = make_manager(full_context())
    res = mgr.install("motor-te-warm")
    assert res["ok"] and not res["already"] and res["enabled"] is False and "UIT" in res["message_nl"]
    stored = engine.store.get(res["script_id"])
    assert stored.enabled is False and marker_id(stored.text) == "motor-te-warm"
    assert engine.get(res["script_id"])["valid"] is True
    item = mgr.get("motor-te-warm")
    assert item["installed"] and item["installed_as"] == res["script_id"] and item["enabled"] is False


def test_install_is_idempotent_and_unknown_id_is_404():
    mgr, engine = make_manager()
    first = mgr.install("accu-logboek")
    second = mgr.install("accu-logboek")
    assert second["already"] and second["script_id"] == first["script_id"] and len(engine.store.ids()) == 1
    with pytest.raises(NotFound):
        mgr.install("bestaat-niet")
    with pytest.raises(NotFound):
        mgr.install("../../etc/passwd")
    with pytest.raises(NotFound):
        mgr.get("")


def test_every_library_script_installs_through_the_real_engine_and_stays_off():
    mgr, engine = make_manager()
    for s in LIB.all():
        mgr.install(s.id)
    infos = engine.list_scripts()
    assert len(infos) == len(LIB.all()) and all(i["valid"] and not i["enabled"] and not i["running"] for i in infos)
    assert not [i for i in infos if [w for w in i["warnings"] if w["level"] == "waarschuwing"] and not i["actions"]]
    assert all(i["fault"] is None for i in infos)


def test_install_works_with_a_directory_store(tmp_path):
    mgr, engine = make_manager(directory=tmp_path / "scripts")
    res = mgr.install("ijsgevaar")
    assert (tmp_path / "scripts" / f"{res['script_id']}.script").is_file()
    assert mgr.get("ijsgevaar")["installed"]


# ---- upload ------------------------------------------------------------------------------------------------------------
def test_upload_single_script():
    mgr, engine = make_manager(full_context())
    res = mgr.upload("mijn.script", SIMPLE.format(name="Snelheid").encode())
    assert res["installed"] == 1 and res["results"][0]["status"] == "geinstalleerd" and "nog uit" in res["summary_nl"]
    r0 = res["results"][0]
    assert engine.store.get(r0["id"]).enabled is False and r0["compatible"] in ("ja", "deels")


def test_upload_reports_syntax_errors_with_line_numbers_and_installs_nothing():
    mgr, engine = make_manager()
    res = mgr.upload("kapot.script", b'script "Kapot"\nals snelheid >\n  melding "x"\n')
    r0 = res["results"][0]
    assert r0["status"] == "ongeldig" and r0["errors"] and r0["errors"][0]["line"] == 2 and res["installed"] == 0
    assert engine.store.ids() == []


def test_upload_unknown_signal_name_is_an_error_with_a_suggestion():
    mgr, _ = make_manager()
    res = mgr.upload("x.script", b'script "X"\nals toerentall > 1\n  melding "x"\n')
    assert res["results"][0]["status"] == "ongeldig" and "toerental" in str(res["results"][0]["errors"])


def test_upload_zip_mixed_results_and_duplicates():
    mgr, engine = make_manager()
    data = zip_bytes({"a.script": SIMPLE.format(name="Eerste"), "b.script": 'als x >', "c.txt": "hoi",
                      "d.script": SIMPLE.format(name="Eerste")})
    res = mgr.upload("pack.zip", data)
    statuses = sorted(r["status"] for r in res["results"])
    assert statuses == ["al_aanwezig", "geinstalleerd", "ongeldig", "overgeslagen"]
    assert res["installed"] == 1 and len(engine.store.ids()) == 1
    again = mgr.upload("pack.zip", data)
    assert again["installed"] == 0 and any(r["status"] == "al_aanwezig" for r in again["results"])


def test_upload_zip_slip_installs_nothing_at_all():
    mgr, engine = make_manager()
    with pytest.raises(BadRequest):
        mgr.upload("x.zip", zip_bytes({"ok.script": SIMPLE.format(name="Ok"), "../x.script": SIMPLE.format(name="Kwaad")}))
    assert engine.store.ids() == []


def test_upload_stops_politely_when_the_store_is_full(monkeypatch):
    from autocan.script import store as store_mod
    monkeypatch.setattr(store_mod, "MAX_SCRIPTS", 2)
    mgr, engine = make_manager()
    data = zip_bytes({f"s{i}.script": SIMPLE.format(name=f"Naam {i}") for i in range(5)})
    res = mgr.upload("pack.zip", data)
    assert res["installed"] == 2 and len(engine.store.ids()) == 2
    assert sum(1 for r in res["results"] if r["status"] == "overgeslagen") == 3


@pytest.mark.asyncio
async def test_upload_async_matches_the_sync_path():
    mgr, engine = make_manager()
    res = await mgr.upload_async("a.script", SIMPLE.format(name="Async").encode())
    assert res["installed"] == 1 and engine.store.ids()


# ---- export ------------------------------------------------------------------------------------------------------------
def test_export_then_upload_into_a_fresh_app_round_trips_and_stays_off():
    mgr, engine = make_manager()
    for sid in ("motor-te-warm", "accu-logboek", "ijsgevaar"):
        mgr.install(sid)
    first = engine.list_scripts()[0]["id"]
    engine.enable(first)                                      # one script is ON in the source app
    data = mgr.export_zip()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert len([n for n in zf.namelist() if n.endswith(".script")]) == 3 and "manifest.json" in zf.namelist()
    mgr2, engine2 = make_manager()
    res = mgr2.upload("export.zip", data)
    assert res["installed"] == 3 and all(not s.enabled for s in engine2.store.all())
    assert sorted(i["name"] for i in engine2.list_scripts()) == sorted(i["name"] for i in engine.list_scripts())


def test_export_of_nothing_is_still_a_zip():
    mgr, _ = make_manager()
    with zipfile.ZipFile(io.BytesIO(mgr.export_zip())) as zf:
        assert zf.namelist() == ["manifest.json"]


# ---- check -------------------------------------------------------------------------------------------------------------
def test_check_text_valid_invalid_and_wrong_type():
    mgr, _ = make_manager(full_context())
    ok = mgr.check_text(LIB.get("motor-te-warm").text)
    assert ok["valid"] and ok["compatible"] == "ja" and ok["needs_signals"] == ["koelvloeistof"]
    assert ok["header"]["category"] == "motor_beschermen"
    bad = mgr.check_text('als x >\n')
    assert bad["valid"] is False and bad["errors"]
    with pytest.raises(BadRequest):
        mgr.check_text(None)
    assert mgr.check_text("")["valid"] is False


def test_a_broken_evidence_source_never_breaks_the_library():
    def boom():
        raise RuntimeError("kapot")
    mgr = LibraryManager(make_engine(), boom)
    out = mgr.listing()
    assert len(out["items"]) >= 40 and out["counts"]["ja"] == 0


# ---- evidence from a session -------------------------------------------------------------------------------------------
class _Learned:
    def list(self):
        return [{"kind": "actie", "slug": "spiegels_omlaag", "tested": True}, {"kind": "actie", "slug": "airco_aan", "tested": False},
                {"kind": "signaal", "slug": "x"}]


def test_context_from_session_reads_bus_pids_actions_profile_and_connection():
    bus = SignalBus()
    bus.publish("rpm", 900, t=1000.0)
    bus.publish("coolant_temp", 88, t=1000.0)
    bus.publish("old", 1, t=10.0)                              # far too old to be evidence
    bus.publish("empty", None, t=1000.0)
    session = SimpleNamespace(bus=bus, learned=_Learned(),
                              vehicle={"ecus": [{"supported_pids": [0x0C, 0x05, 0x0D]}, {"supported_pids": [0x2F]}]},
                              vehicle_profile=lambda: {"make": "Fiat", "engine": "1.3 diesel"},
                              conn=SimpleNamespace(connected_adapter=lambda: object()))
    ctx = context_from_session(session, now=1010.0)
    assert ctx.seen == {"rpm", "coolant_temp"}
    assert ctx.supported == {"rpm", "coolant_temp", "speed", "fuel_level"}
    assert ctx.actions == {"spiegels_omlaag": "klaar", "airco_aan": "niet_getest"}
    assert ctx.profile["make"] == "Fiat" and ctx.connected is True


def test_context_from_a_bare_session_is_all_unknown_not_an_error():
    ctx = context_from_session(SimpleNamespace(), now=1.0)
    assert ctx == Context(frozenset(), None, {}, None, False)
    ctx2 = context_from_session(SimpleNamespace(bus=SimpleNamespace(snapshot=lambda: 1 / 0), learned=SimpleNamespace(list=lambda: 1 / 0)), now=1.0)
    assert ctx2.seen == frozenset() and ctx2.actions == {}


def test_profile_falls_back_to_the_vin_manufacturer():
    s = SimpleNamespace(vehicle={"vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2019}, "ecus": []})
    ctx = context_from_session(s, now=1.0)
    assert ctx.profile == {"make": "Alfa Romeo", "model": None, "year": 2019, "engine": None} and ctx.supported is None
