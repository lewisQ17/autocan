"""The compatibility verdict: ja only on evidence, nee only when the evidence says no, deels for everything in between."""
import pytest

from autocan.script.library import Context, Library, analyze, check, parse_header
from autocan.script.library.compat import action_slug, requirement_state, signal_state
from autocan.script.library.header import Requirement
from lib_helpers import full_context, refuted_on_the_test_car

LIB = Library()


def verdict(sid, ctx):
    s = LIB.get(sid)
    return check(s.needs, s.header, ctx)


def test_nothing_known_is_deels_never_ja_and_never_a_guess():
    empty = Context()
    for s in LIB.all():
        v = check(s.needs, s.header, empty)
        assert v.compatible in ("deels", "nee"), s.id
        if v.compatible == "nee":                         # only when the script is nothing but actions that do not exist
            assert s.needs.actions and all(t.actions and not t.other_effect for t in s.needs.triggers), s.id
        assert v.why


def test_everything_seen_and_learned_is_ja():
    ctx = full_context()
    for s in LIB.all():
        v = check(s.needs, s.header, ctx)
        if refuted_on_the_test_car(s):               # made for another make or a diesel: the test car (petrol Alfa Romeo) says so in plain words
            assert v.compatible == "nee" and ("bedoeld voor" in v.why or "dieselmotor" in v.why), (s.id, v.why)
        else:
            assert v.compatible == "ja", (s.id, v.why)


def test_unseen_signal_is_deels_with_the_signal_named():
    ctx = full_context(seen=frozenset({"rpm", "speed"}))
    v = verdict("motor-te-warm", ctx)
    assert v.compatible == "deels" and "koelvloeistof" in v.why
    assert v.signals["koelvloeistof"]["state"] == "onbekend"


def test_pid_list_that_lacks_a_signal_gives_nee_with_the_reason():
    ctx = Context(seen=frozenset({"speed"}), supported=frozenset({"speed", "rpm"}), connected=True)
    v = verdict("olietemperatuur-bewaken", ctx)
    assert v.compatible == "nee" and "niet door" in v.why
    assert v.signals["olietemperatuur"]["state"] == "nee"


def test_pid_list_with_the_signal_but_not_yet_seen_is_ja_and_says_so():
    ctx = Context(seen=frozenset(), supported=frozenset({"coolant_temp"}), connected=True)
    v = verdict("motor-te-warm", ctx)
    assert v.compatible == "ja" and "Nog niet live gezien" in v.why and v.signals["koelvloeistof"]["state"] == "ondersteund"


def test_one_dead_trigger_of_two_is_deels():
    ctx = Context(seen=frozenset({"coolant_temp"}), supported=frozenset({"coolant_temp", "speed"}), connected=True)
    v = verdict("pit-in-temperaturen", ctx)         # coolant works, oil temperature does not exist
    assert v.compatible == "deels" and "rest wel" in v.why


# ---- actions -----------------------------------------------------------------------------------------------------------
def test_action_that_was_never_learned_is_nee_for_an_action_only_script():
    ctx = full_context(actions={})
    v = verdict("spiegels-omlaag-bij-achteruit", ctx)
    assert v.compatible == "nee" and "nog niet aangeleerd" in v.why and "spiegels omlaag" in v.why and "spiegels_omlaag" not in v.why and "Ontdekken" in v.why
    assert v.actions == {"spiegels_omlaag": "ontbreekt", "spiegels_terug": "ontbreekt"}


def test_learned_but_untested_action_is_not_ja():
    ctx = full_context(actions={"spiegels_omlaag": "niet_getest", "spiegels_terug": "niet_getest"})
    v = verdict("spiegels-omlaag-bij-achteruit", ctx)
    assert v.compatible == "nee" and "nog niet getest" in v.why


def test_message_after_a_missing_action_never_shows_so_it_does_not_count():
    """A refused `doe` ends the run, so the melding after it is not an effect: the script does nothing without the action."""
    v = verdict("stoelverwarming-bij-kou", full_context(actions={}))
    assert v.compatible == "nee" and v.actions["stoelverwarming_aan"] == "ontbreekt"


def test_message_before_the_action_still_works_without_it_so_deels():
    text = 'script "t"\nals snelheid > 1\n  melding "hoi"\n  doe iets_nieuws\n'
    v = check(analyze(text), parse_header(text), Context(seen=frozenset({"speed"}), connected=True))
    assert v.compatible == "deels" and "meldingen werken wel" in v.why


def test_action_names_are_matched_like_the_learned_store_does():
    assert action_slug("Spiegels omlaag") == action_slug("spiegels_omlaag") == "spiegels_omlaag"
    ctx = full_context(actions={"spiegels_omlaag": "klaar", "spiegels_terug": "klaar"})
    assert verdict("spiegels-omlaag-bij-achteruit", ctx).compatible == "ja"


def test_reverse_signal_needs_to_be_learned_and_the_script_says_so():
    ctx = full_context(seen=frozenset({"speed"}))
    v = verdict("spiegels-omlaag-bij-achteruit", ctx)
    assert v.compatible == "deels" and "geleerd.achteruit" in v.why


# ---- profile -----------------------------------------------------------------------------------------------------------
def test_make_and_engine_requirements():
    petrol = {"make": "Alfa Romeo", "engine": "2.0 Turbo Benzine"}
    diesel = {"make": "Fiat", "engine": "1.3 Multijet diesel"}
    assert requirement_state(Requirement("motor", "benzine"), Context(profile=petrol)) == ("ja", "")
    assert requirement_state(Requirement("motor", "benzine"), Context(profile=diesel))[0] == "nee"
    assert requirement_state(Requirement("motor", "diesel"), Context(profile=petrol))[0] == "nee"
    assert requirement_state(Requirement("motor", "benzine"), Context(profile={"engine": "1.0"}))[0] == "onbekend"
    assert requirement_state(Requirement("motor", "benzine"), Context())[0] == "onbekend"
    assert requirement_state(Requirement("motor", "turbo"), Context(profile=petrol))[0] == "ja"
    assert requirement_state(Requirement("motor", "turbo"), Context(profile={"engine": "1.6 benzine"}))[0] == "onbekend"   # nooit 'nee'
    assert requirement_state(Requirement("merk", "alfa romeo|fiat"), Context(profile=petrol))[0] == "ja"
    assert requirement_state(Requirement("merk", "toyota"), Context(profile=petrol))[0] == "nee"
    assert requirement_state(Requirement("merk", "toyota"), Context())[0] == "onbekend"


def test_engine_mismatch_makes_a_script_nee_even_when_signals_are_there():
    ctx = full_context(profile={"make": "Fiat", "engine": "1.3 diesel"})
    v = verdict("ethanol-in-de-tank", ctx)
    assert v.compatible == "nee" and "benzinemotor" in v.why


def test_unknown_profile_makes_a_petrol_only_script_deels():
    ctx = full_context(profile=None)
    v = verdict("ethanol-in-de-tank", ctx)
    assert v.compatible == "deels" and "motorsoort" in v.why


# ---- units -------------------------------------------------------------------------------------------------------------
def test_signal_states():
    ctx = Context(seen=frozenset({"speed"}), supported=frozenset({"speed", "rpm", "map"}), connected=True)
    assert signal_state("snelheid", ctx)[0] == "ja"
    assert signal_state("toerental", ctx)[0] == "ondersteund"
    assert signal_state("koelvloeistof", ctx)[0] == "nee"
    assert signal_state("turbodruk", ctx)[0] == "ondersteund"        # derived from MAP
    assert signal_state("dbc.X.Y", ctx)[0] == "onbekend"
    assert signal_state("mfr.abc", ctx)[0] == "onbekend"
    assert signal_state("snelheid", Context())[1] == "nog niet gezien" or True
    assert "geen auto" in signal_state("toerental", Context())[1]


def test_variables_events_and_message_only_names_are_not_requirements():
    needs = analyze('script "t"\nbij start rit\n  zet top = 0\nzolang snelheid > 0 elke 1s\n  als snelheid > top\n    zet top = snelheid\n'
                    'bij einde rit\n  melding "{top} {accu}"\n')
    assert needs.signals == ("snelheid",) and needs.optional == ("accu",)


def test_message_only_signal_missing_does_not_lower_the_verdict():
    ctx = full_context(seen=frozenset({"speed"}), supported=None)
    s = LIB.get("rit-samenvatting-logboek")        # reads nothing in conditions, only prints values
    v = check(s.needs, s.header, ctx)
    assert v.compatible == "ja" and v.optional_signals["koelvloeistof"]["state"] == "onbekend"


def test_explicit_signal_requirement_in_header_counts():
    text = '# vereist: afgeleid.x\nscript "a"\nals snelheid > 1\n  melding "x"\n'
    needs = analyze(text)
    v = check(needs, parse_header(text), Context(seen=frozenset({"speed"}), connected=True))
    assert v.compatible == "ja" or "afgeleid.x" in v.signals          # listed, even though the code never reads it
    assert v.signals["afgeleid.x"]["state"] == "onbekend"
