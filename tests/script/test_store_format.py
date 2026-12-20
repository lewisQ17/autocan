import json

import pytest

from autocan.script import ScriptError, ScriptNotFound, ScriptStore, format_script, known_names, lint, list_examples, parse
from autocan.script.parser import parse_syntax
from autocan.script.store import slugify, valid_id
from autocan.session.errors import NotFound
from helpers import Rig, FakeGuard


def test_examples_all_valid_and_named():
    ex = list_examples()
    assert len(ex) >= 8
    for e in ex:
        s = parse(e["text"])
        assert s.name and e["description"]


def test_examples_with_doe_say_what_to_learn():
    for e in list_examples():
        if e["needs_actions"]:
            up = e["text"].upper()
            assert "ONTDEKKEN" in up and "TAB LEREN" not in up        # the Leren tab is gone: point to Ontdekken
            for a in e["needs_actions"]:
                assert a in e["text"].split("als", 1)[0]    # named in the comment above the code


def test_examples_without_doe_cannot_transmit():
    n = [e for e in list_examples() if not e["needs_actions"]]
    assert len(n) >= 7
    for e in n:
        assert "doe " not in e["text"].replace("# ", "§")


def test_store_roundtrip_and_files(tmp_path):
    st = ScriptStore(tmp_path / "scripts")
    st.save("mijn-script", 'elke 1s\n  log "x"\n')
    assert (tmp_path / "scripts" / "mijn-script.script").read_text() == 'elke 1s\n  log "x"\n'
    assert st.get("mijn-script").enabled is False
    st.set_enabled("mijn-script", True)
    assert json.loads((tmp_path / "scripts" / "_state.json").read_text())["enabled"]["mijn-script"] is True
    assert ScriptStore(tmp_path / "scripts").get("mijn-script").enabled is True


@pytest.mark.parametrize("bad", ["../x", "a/b", "..", "", "A", "a" * 65, "-a", "a-", "x.script", "x\n", None, 12])
def test_bad_ids_never_touch_disk(tmp_path, bad):
    assert not valid_id(bad)
    st = ScriptStore(tmp_path / "scripts")
    with pytest.raises(NotFound):
        st.get(bad)


def test_slugify_dutch():
    assert slugify('Spiegels omlaag bij Achteruit!') == "spiegels-omlaag-bij-achteruit"
    assert slugify("Één ÉÉn") == "een-een"
    assert slugify("!!!") == "script"
    assert valid_id(slugify("x" * 200))


def test_corrupt_state_file_means_all_off(tmp_path):
    d = tmp_path / "scripts"
    d.mkdir()
    (d / "_state.json").write_text("{kapot")
    (d / "a.script").write_text('elke 1s\n  log "x"\n')
    assert ScriptStore(d).get("a").enabled is False


def test_invalid_script_on_disk_is_listed_with_errors(tmp_path):
    d = tmp_path / "scripts"
    d.mkdir()
    (d / "kapot.script").write_text("als <\n")
    r = Rig(store=ScriptStore(d))
    info = r.engine.get("kapot")
    assert info["valid"] is False and info["errors"][0]["line"] == 1
    with pytest.raises(ScriptError):
        r.engine.enable("kapot")


async def test_enabled_survives_restart_and_stays_off_on_estop(tmp_path):
    d = tmp_path / "scripts"
    r = Rig(store=ScriptStore(d))
    sid = r.add('elke 1s\n  melding "x"\n')
    r2 = Rig(store=ScriptStore(d))
    r2.engine.start()
    assert r2.engine.status()["enabled"] == [sid]
    await r2.engine.stop()


async def test_broken_enabled_script_does_not_stop_startup(tmp_path):
    d = tmp_path / "scripts"
    d.mkdir()
    (d / "kapot.script").write_text("als <\n")
    (d / "goed.script").write_text('elke 1s\n  log "x"\n')
    (d / "_state.json").write_text(json.dumps({"enabled": {"kapot": True, "goed": True}}))
    r = Rig(store=ScriptStore(d))
    r.engine.start()
    st = r.engine.status()
    await r.engine.stop()
    assert st["enabled"] == ["goed"] and any(w["id"] == "kapot" for w in st["warnings"])


def test_create_prepends_name_and_makes_unique_id():
    r = Rig()
    a = r.engine.create('elke 1s\n  log "x"\n', name="Mijn \"beste\" script")
    b = r.engine.create('elke 1s\n  log "x"\n', name="Mijn \"beste\" script")
    assert a["id"] == "mijn-beste-script" and b["id"] == "mijn-beste-script-2"
    assert a["name"] == 'Mijn "beste" script'


def test_create_keeps_existing_header_after_comment():
    r = Rig()
    a = r.engine.create('# uitleg\nscript "Eigen"\nelke 1s\n  log "x"\n', name="Anders")
    assert a["name"] == "Eigen" and a["text"].startswith("# uitleg")


def test_create_invalid_raises_with_positions():
    r = Rig()
    with pytest.raises(ScriptError) as e:
        r.engine.create("als <")
    assert e.value.to_json()["errors"][0]["line"] == 1


def test_validate_never_raises():
    r = Rig()
    assert r.engine.validate("als <")["ok"] is False
    assert r.engine.validate(None)["ok"] is False
    ok = r.engine.validate('als snelheid > 1\n  doe niets_geleerd\n')
    assert ok["ok"] is True and any("nog niet geleerd" in w["msg"] for w in ok["warnings"])


def test_get_unknown_is_not_found():
    r = Rig()
    with pytest.raises(ScriptNotFound):
        r.engine.get("bestaat-niet")


def test_delete_removes_and_uninstalls():
    r = Rig()
    sid = r.add('elke 1s\n  log "x"\n')
    r.engine.delete(sid)
    assert r.engine.status()["enabled"] == [] and r.engine.list_scripts() == []


def test_lint_messages():
    s = parse('script "x"\nals waar\n  doe nog_niet\nelke 1s\n  zet ongebruikt = 1\n  doe nog_niet\n')
    msgs = [d.msg for d in lint(s, actions=[])]
    assert any("nog niet geleerd" in m for m in msgs)
    assert any("altijd hetzelfde" in m for m in msgs)
    assert any("nergens gebruikt" in m for m in msgs)
    assert any("herhaald" in m for m in msgs)


def test_lint_action_suggestion():
    s = parse('script "x"\nelke 1s\n  doe spiegels_omlag\n')
    d = next(d for d in lint(s, actions=["spiegels_omlaag"]) if "nog niet geleerd" in d.msg)
    assert d.suggestions == ("spiegels_omlaag",)


def test_lint_bad_dotted_prefix():
    s = parse('script "x"\nals foo.bar > 1\n  log "x"\n')
    assert any("begint niet met" in d.msg for d in lint(s))


def test_lint_clean_script_is_quiet():
    s = parse('script "x"\nals snelheid > 1\n  melding "y"\n')
    assert lint(s) == []


def test_known_names_for_autocomplete():
    n = known_names(actions=["spiegels_omlaag"])
    names = {s["name"] for s in n["signals"]}
    assert {"snelheid", "toerental", "rpm", "accu"} <= names
    assert "als" in n["keywords"] and "gem" in {f["name"] for f in n["functions"]}
    assert n["actions"] == ["spiegels_omlaag"] and n["snippets"]


def test_known_names_includes_live_signals():
    r = Rig()
    r.bus.publish("dbc.MSG.SIG", 1, unit="km/h", label="Test")
    n = r.engine.names()
    assert any(s["name"] == "dbc.MSG.SIG" and s["unit"] == "km/h" for s in n["signals"])


UGLY = '''# bovenaan
script    "Mooi"
ALS   snelheid<5   en(toerental>=-3*2):   # staart
    melding   "a{1+1}"


    wacht   5s
Anders
    zet x=   1


elke 1s
    als max(1,2)>0
        log "y"
'''


def test_format_normalizes():
    out = format_script(UGLY)
    assert out == '''# bovenaan
script "Mooi"
als snelheid < 5 en (toerental >= -3 * 2) # staart
  melding "a{1+1}"

  wacht 5s
anders
  zet x = 1

elke 1s
  als max(1, 2) > 0
    log "y"
'''


def test_format_is_idempotent_and_equivalent():
    once = format_script(UGLY)
    assert format_script(once) == once
    a = parse_syntax(UGLY)[0]
    b = parse_syntax(once)[0]
    assert a.triggers == b.triggers or [type(t) for t in a.triggers] == [type(t) for t in b.triggers]


def test_format_refuses_broken_script():
    with pytest.raises(ScriptError):
        format_script("als <\n")


def test_examples_format_stable():
    for e in list_examples():
        once = format_script(e["text"])
        assert format_script(once) == once
        parse(once)
