"""Compatibility verdicts found wrong or too hopeful when the library was audited against every simulated car (v3.2)."""
from autocan.script.library.compat import Context, check, check_text, requirement_state
from autocan.script.library.header import Requirement, parse_header

PETROL = {"make": "Opel", "model": "Astra", "year": 2006, "engine": "1.6 benzine"}
EV = {"make": "BYD", "model": "Atto 3", "year": 2023, "engine": "elektrisch"}


def verdict(text, ctx):
    _needs, v = check_text(text, parse_header(text), ctx)
    return v


def test_a_signal_named_in_vereist_is_required_even_when_the_code_only_logs_it():
    text = '# vereist: hybride_accu\nscript "Log"\nbij start rit\n  log "Accu {hybride_accu}"\n'
    no = verdict(text, Context(seen=frozenset({"speed"}), supported=frozenset({"speed", "rpm"}), connected=True))
    assert no.compatible == "nee" and "niet door" in no.why
    yes = verdict(text, Context(seen=frozenset({"hybrid_batt_life"}), supported=frozenset({"hybrid_batt_life"}), connected=True))
    assert yes.compatible == "ja"
    unknown = verdict(text, Context(seen=frozenset({"speed"}), supported=None, connected=True))
    assert unknown.compatible == "deels"                                 # no list from the car: unknown stays unknown, never "nee"


def test_an_electric_car_is_told_in_plain_words_that_a_diesel_or_petrol_script_is_not_for_it():
    for kind in ("diesel", "benzine", "turbo"):
        state, why = requirement_state(Requirement("motor", kind), Context(profile=EV))
        assert state == "nee" and "elektrisch" in why, kind
    # a hybrid with a petrol engine is still a petrol engine
    state, _ = requirement_state(Requirement("motor", "benzine"), Context(profile={"make": "Toyota", "engine": "hybride (benzine)"}))
    assert state == "ja"
    assert requirement_state(Requirement("motor", "diesel"), Context(profile=PETROL))[0] == "nee"
    assert requirement_state(Requirement("motor", "diesel"), Context(profile=None))[0] == "onbekend"


def test_make_names_are_compared_without_accents_and_with_alternatives():
    req = Requirement("merk", "volkswagen|audi|seat|cupra|skoda")
    assert requirement_state(req, Context(profile={"make": "Škoda"}))[0] == "ja"
    assert requirement_state(req, Context(profile={"make": "SEAT"}))[0] == "ja"
    state, why = requirement_state(req, Context(profile={"make": "Ford"}))
    assert state == "nee" and "bedoeld voor" in why
    assert requirement_state(req, Context(profile=None))[0] == "onbekend"


# ---- the kind of drive comes from what the scan found (PID 51), the same source as /api/car -------------------------------
def _scanned(fuel_text, make="Volkswagen"):
    return {"vin_info": {"manufacturer": make, "model_year": 2019}, "values": [{"key": "fuel_type", "text": fuel_text}, {"key": "speed", "text": "0"}]}


def test_a_scanned_diesel_is_known_as_a_diesel_by_the_script_library():
    from types import SimpleNamespace
    from autocan.script.library.manager import context_from_session
    from autocan.script.library.catalog import Library
    ctx = context_from_session(SimpleNamespace(bus=SimpleNamespace(snapshot=lambda: {}), vehicle=_scanned("Diesel"), vehicles=None, learned=SimpleNamespace(list=lambda: [])))
    assert ctx.profile["engine"] == "diesel" and ctx.profile["make"] == "Volkswagen"
    lib = Library()
    diesel = next(s for s in lib.all() if s.name == "Schakellicht met geluid (diesel)")
    petrol = next(s for s in lib.all() if s.name == "Schakellicht met geluid (benzine)")
    assert requirement_state(diesel.header.vereist[0], ctx)[0] == "ja"
    assert [r.value for r in petrol.header.vereist if r.kind == "motor"] == ["benzine"], "the petrol shift light says it is for petrol"
    state, why = requirement_state(next(r for r in petrol.header.vereist if r.kind == "motor"), ctx)
    assert state == "nee" and "dieselmotor" in why


def test_a_scanned_electric_car_and_a_hybrid_are_told_apart():
    from types import SimpleNamespace
    from autocan.script.library.manager import context_from_session
    mk = lambda v: context_from_session(SimpleNamespace(bus=SimpleNamespace(snapshot=lambda: {}), vehicle=v, vehicles=None, learned=SimpleNamespace(list=lambda: [])))
    assert requirement_state(Requirement("motor", "benzine"), mk(_scanned("Elektrisch", "BYD")))[0] == "nee"
    assert requirement_state(Requirement("motor", "benzine"), mk(_scanned("Hybride benzine", "Toyota")))[0] == "ja"
    unknown = mk({"vin_info": {"manufacturer": "Ford"}, "values": []})
    assert requirement_state(Requirement("motor", "diesel"), unknown)[0] == "onbekend", "no fuel answer: unknown stays unknown"
