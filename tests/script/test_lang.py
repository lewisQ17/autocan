import pytest

from autocan.script import ScriptError, parse
from autocan.script.nodes import Do, OnDtc, OnTrip, When, While
from autocan.script.parser import parse_syntax


def errs(text, **kw):
    with pytest.raises(ScriptError) as e:
        parse(text, **kw)
    return e.value.errors


CONTRACT = '''script "Spiegels omlaag bij achteruit"
als achteruit en snelheid < 15
  doe spiegels_omlaag
  melding "Spiegels omlaag"
anders
  doe spiegels_terug
'''


def test_contract_example_parses():
    s = parse(CONTRACT)
    assert s.name == "Spiegels omlaag bij achteruit"
    t = s.triggers[0]
    assert isinstance(t, When) and len(t.body) == 2 and len(t.orelse) == 1
    assert isinstance(t.body[0], Do) and t.body[0].action == "spiegels_omlaag"


def test_trigger_forms():
    s = parse('''zolang toerental > 3000 elke 2s gedurende 3s cooldown 10s
  log "x"
elke 5m
  log "y"
bij foutcode P0420, c1234
  log "z"
bij foutcode nieuw
  log "{foutcode}"
bij start rit
  log "a"
bij einde rit
  log "b"
''')
    assert isinstance(s.triggers[0], While) and s.triggers[0].every == 2 and s.triggers[0].hold == 3
    assert isinstance(s.triggers[2], OnDtc) and s.triggers[2].codes == ("P0420", "C1234")
    assert s.triggers[3].new is True
    assert isinstance(s.triggers[4], OnTrip) and s.triggers[5].which == "einde"


def test_foutcode_pipe_form_from_contract():
    t = parse('bij foutcode P0420|nieuw\n  log "x"\n').triggers[0]
    assert t.codes == ("P0420",) and t.new is True


def test_keywords_case_and_python_colon_tolerated():
    s = parse('ALS snelheid < 3:\n  Melding "x"\n')
    assert isinstance(s.triggers[0], When)


def test_curly_quotes_accepted():
    s = parse('als snelheid < 3\n  melding “Hallo”\n')
    assert s.triggers[0].body[0].text.parts == ("Hallo",)


def test_error_has_line_and_column():
    e = errs('als snelheid <\n  melding "x"\n')[0]
    assert e.line == 1 and e.col > 1 and "waarde" in e.msg


def test_unknown_statement_suggestion():
    e = errs('als snelheid < 3\n  meldin "x"\n')[0]
    assert e.line == 2 and "melding" in e.suggestions


def test_unknown_signal_suggestion():
    e = errs('als snelhied < 3\n  melding "x"\n')[0]
    assert e.line == 1 and e.col == 5 and "snelheid" in e.suggestions and "Bedoelde je" in e.msg


def test_unknown_function_suggestion():
    e = errs('als gemm(snelheid, 10s) < 3\n  melding "x"\n')[0]
    assert "gem" in e.suggestions


def test_unknown_top_level_word():
    e = errs('asl snelheid < 3\n  melding "x"\n')[0]
    assert "als" in e.suggestions


def test_reports_several_errors():
    d = errs('als <\n  melding "x"\nelke 1x\n  log "a"\nzolang 1\n  log "b"\n')
    assert len(d) >= 3
    assert sorted({x.line for x in d})[:2] == [1, 3]


def test_comparison_chain_refused():
    assert "a < b en b < c" in errs('als 1 < snelheid < 5\n  log "x"\n')[0].msg


def test_indent_mistake():
    e = errs('als snelheid < 3\n    log "a"\n  log "b"\n')[0]
    assert e.line == 3


def test_empty_block():
    errs('als snelheid < 3\nelke 1s\n  log "x"\n')


def test_empty_script():
    assert "doet niets" in errs('# alleen een opmerking\n')[0].msg


def test_header_must_be_first():
    errs('elke 1s\n  log "x"\nscript "laat"\n')


def test_doe_takes_only_a_name():
    errs('elke 1s\n  doe 0x123\n')
    errs('elke 1s\n  doe spiegels 0x10 0x20\n')
    errs('elke 1s\n  doe a.b\n')
    assert parse('elke 1s\n  doe "spiegels omlaag"\n').triggers[0].body[0].action == "spiegels omlaag"


def test_cooldown_bounds():
    errs('als snelheid > 1 cooldown 100ms\n  log "x"\n')
    errs('cooldown 2u\nelke 1s\n  log "x"\n')


def test_interval_floor():
    errs('elke 100ms\n  log "x"\n')
    errs('zolang snelheid > 1 elke 500ms\n  log "x"\n')


def test_wacht_cap():
    errs('elke 1s\n  wacht 2u\n')


def test_window_cap_and_shape():
    errs('als gem(snelheid, 20m) > 1\n  log "x"\n')
    errs('als gem(1 + 1, 10s) > 1\n  log "x"\n')
    errs('als gem(snelheid) > 1\n  log "x"\n')
    parse('als max(snelheid, 10s) > min(1, 2, 3)\n  log "x"\n')


def test_durations_as_numbers():
    s = parse('als tijd_sinds(achteruit) > 1m\n  log "x"\n')
    assert s.triggers[0].cond.right.value == 60


def test_variable_cannot_shadow_signal():
    assert "al een signaal" in errs('elke 1s\n  zet snelheid = 3\n')[0].msg


def test_variable_usable():
    parse('elke 1s\n  zet teller = 1\n  zet teller op teller + 1\n  log "{teller}"\n')


def test_keyword_is_no_variable():
    errs('elke 1s\n  zet of = 3\n')


def test_foutcode_scope():
    errs('elke 1s\n  log "{foutcode}"\n')
    parse('bij foutcode nieuw\n  log "{foutcode}"\n')


def test_event_names_only_in_tijd_sinds():
    errs('als start_rit\n  log "x"\n')
    parse('als tijd_sinds(start_rit) > 1m\n  log "x"\n')


def test_dotted_names_are_not_checked_for_typos():
    parse('als dbc.MSG.SIG > 1 en geleerd.x > 2 en afgeleid.y > 3\n  log "a"\n')


def test_lees_targets():
    parse('elke 1m\n  lees 0x0C\n  vraag toerental\n')
    errs('elke 1m\n  lees 0x1FF\n')
    assert "geen OBD-PID" in errs('elke 1m\n  lees bananen\n')[0].msg


def test_interpolation_errors_have_position():
    e = errs('elke 1s\n  log "abc {snelhied}"\n')[0]
    assert e.line == 2 and e.col > 8 and "snelheid" in e.suggestions
    errs('elke 1s\n  log "abc {snelheid"\n')
    parse('elke 1s\n  log "letterlijk {{ en }}"\n')


def test_syntax_only_mode_skips_names():
    s, e = parse_syntax('als bestaatniet > 1\n  log "x"\n')
    assert s is not None and not e
