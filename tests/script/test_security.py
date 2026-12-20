"""A script is hostile input: it must only ever produce ScriptError at parse time, and bounded, Python-free behaviour at run time."""
import ast
import pathlib
import random
import time

import pytest

import autocan.script
from autocan.script import ScriptError, dry_run, format_script, lint, list_examples, parse
from autocan.script import limits as L
from autocan.script.parser import parse_syntax

PKG = pathlib.Path(autocan.script.__file__).parent
ALPHABET = list('abzAZ019_. \t\n"\'{}()<>=!+-*/%,:#|&\\“”\x00\x7f€é') + [
    "als ", "anders", "zolang ", "elke ", "bij ", "foutcode ", "start ", "einde ", "rit", "doe ", "melding ", "log ",
    "zet ", "wacht ", "tot ", "max ", "gem(", "tijd_sinds(", "niet ", " en ", " of ", "5s", "10m", "2u", "0x1F",
    "snelheid", "\n  ", "\n    ", "script ", "cooldown ", "gedurende ",
]


def only_script_error(text):
    try:
        parse(text)
    except ScriptError as e:
        assert e.errors and all(d.line >= 1 and d.col >= 1 and d.msg for d in e.errors)


@pytest.mark.parametrize("seed", range(30))
def test_fuzz_token_soup(seed):
    rng = random.Random(seed)
    for _ in range(300):
        only_script_error("".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 80))))


@pytest.mark.parametrize("seed", range(10))
def test_fuzz_random_unicode(seed):
    rng = random.Random(1000 + seed)
    for _ in range(200):
        chars = [rng.randint(1, 0x10FFFF) for _ in range(rng.randint(0, 60))]
        only_script_error("".join(chr(c) for c in chars if not 0xD800 <= c <= 0xDFFF))


@pytest.mark.parametrize("seed", range(10))
def test_fuzz_mutated_examples(seed):
    rng = random.Random(2000 + seed)
    texts = [e["text"] for e in list_examples()]
    for _ in range(200):
        s = list(rng.choice(texts))
        for _ in range(rng.randint(1, 8)):
            i = rng.randrange(len(s))
            action = rng.randint(0, 2)
            if action == 0:
                s[i] = rng.choice(ALPHABET)
            elif action == 1:
                del s[i]
            else:
                s.insert(i, rng.choice(ALPHABET))
        text = "".join(s)
        only_script_error(text)
        script, errs = parse_syntax(text)
        if script is not None and not errs:
            # anything that parses must also format and survive a dry run
            assert parse_syntax(format_script(text))[1] == []
            lint(script)
            dry_run(script, [{"t": float(i), "key": "snelheid", "value": i} for i in range(3)])


def test_not_a_string():
    with pytest.raises(ScriptError):
        parse(None)


@pytest.mark.parametrize("text", [
    "als " + "(" * 5000 + "1" + ")" * 5000 + "\n  log \"x\"\n",
    "als " + "niet " * 5000 + "1\n  log \"x\"\n",
    "als " + "-" * 5000 + "1\n  log \"x\"\n",
    "als " + "gem(" * 3000 + "\n  log \"x\"\n",
    "als " + "1 + " * 5000 + "1\n  log \"x\"\n",
    "als " + " en ".join(["1"] * 3000) + "\n  log \"x\"\n",
    "elke 1s\n  log \"" + "{" + "(" * 3000 + "\"\n",
])
def test_deep_input_gets_error_not_crash(text):
    t0 = time.time()
    with pytest.raises(ScriptError):
        parse(text)
    assert time.time() - t0 < 2


def test_huge_source_rejected_quickly():
    t0 = time.time()
    with pytest.raises(ScriptError) as e:
        parse("x" * (10 * 1024 * 1024))
    assert "te groot" in str(e.value) and time.time() - t0 < 0.5


def test_too_many_lines():
    with pytest.raises(ScriptError):
        parse('elke 1s\n  log "x"\n' + "\n" * (L.MAX_LINES + 5))


def test_blocks_too_deep():
    text = "elke 1s\n" + "".join("  " * i + "als 1 > 0\n" for i in range(1, 12)) + "  " * 12 + 'log "x"\n'
    with pytest.raises(ScriptError) as e:
        parse(text)
    assert "blokken" in str(e.value)


def test_huge_numbers_refused():
    with pytest.raises(ScriptError):
        parse(f'als {"9" * 50} > 1\n  log "x"\n')
    with pytest.raises(ScriptError):
        parse(f'als {"9" * 30}e > 1\n  log "x"\n')


def test_number_overflow_at_runtime_is_unknown():
    big = "9" * 30
    s = parse(f'als {big} * {big} * {big} * {big} * {big} * {big} * {big} * {big} * {big} * {big} * {big} > 1\n  log "x"\n')
    rep = dry_run(s, [{"t": 0.0, "key": "a", "value": 1}, {"t": 1.0, "key": "a", "value": 1}])
    assert rep["ok"] and not [e for e in rep["entries"] if e["kind"] == "log"]


@pytest.mark.parametrize("attempt", [
    '__import__("os").system("x")',
    '"".__class__',
    'snelheid.__class__.__mro__',
    '().__class__',
    'exec("1")',
    'eval("1")',
    'open("/etc/passwd")',
    'getattr(snelheid, "x")',
    'lambda x: x',
    '[x for x in 1]',
    'snelheid[0]',
    'f"{snelheid}"',
])
def test_python_expressions_do_not_work(attempt):
    only_script_error(f"als {attempt}\n  melding \"x\"\n")
    try:
        script = parse(f"als {attempt}\n  melding \"x\"\n", strict=False)
    except ScriptError:
        return
    rep = dry_run(script, [{"t": 0.0, "key": "snelheid", "value": 1}, {"t": 1.0, "key": "snelheid", "value": 1}])
    assert not [e for e in rep["entries"] if e["kind"] == "melding"]


def test_dunder_names_read_nothing():
    script = parse('als __class__ > 1 en dbc.__class__.__dict__ > 1\n  melding "x"\n', strict=False)
    rep = dry_run(script, [{"t": 0.0, "key": "x", "value": 1}, {"t": 1.0, "key": "x", "value": 1}])
    assert not [e for e in rep["entries"] if e["kind"] == "melding"]


def test_text_interpolation_cannot_reach_python():
    script = parse('bij start rit\n  melding "{__import__}"\n', strict=False)
    rep = dry_run(script, [{"t": 0.0, "event": "start_rit"}, {"t": 1.0, "key": "a", "value": 1}])
    assert [e["text"] for e in rep["entries"] if e["kind"] == "melding"] == ["onbekend"]


def test_no_dynamic_python_in_the_package():
    banned_calls = {"eval", "exec", "compile", "getattr", "setattr", "delattr", "__import__", "globals", "locals", "vars"}
    banned_modules = {"subprocess", "pickle", "marshal", "ctypes", "importlib"}
    for path in PKG.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in banned_calls, f"{path.name}: {node.func.id}"
            if isinstance(node, ast.Import):
                assert not {a.name.split(".")[0] for a in node.names} & banned_modules, path.name
            if isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in banned_modules, path.name


def test_worst_case_script_is_bounded():
    """As much work as the size limits allow, repeated: must finish quickly, no hang."""
    expr = " + ".join(["gem(snelheid, 10m)"] * 60)
    lines = ['max per minuut 60']
    for i in range(L.MAX_TRIGGERS):
        lines.append(f'zolang {expr} > 0 elke 1s')
        lines.append('  melding "x"')
    try:
        script = parse("\n".join(lines) + "\n", strict=False)
    except ScriptError as e:
        assert "te groot" in str(e).lower() or "te veel" in str(e).lower()      # a size cap hit first: also a bound
        script = parse(f'zolang {expr} > 0 elke 1s\n  melding "x"\n', strict=False)
    pts = [{"t": i * 0.5, "key": "snelheid", "value": 5} for i in range(240)]
    t0 = time.time()
    rep = dry_run(script, pts)
    assert time.time() - t0 < 20
    assert len(rep["entries"]) <= L.DRY_MAX_ENTRIES


def test_step_budget_faults_script(monkeypatch):
    monkeypatch.setattr(L, "STEP_BUDGET_TICK", 5)
    script = parse('zolang snelheid + 1 + 1 + 1 + 1 + 1 + 1 > 0 elke 1s\n  melding "x"\n')
    rep = dry_run(script, [{"t": 0.0, "key": "snelheid", "value": 1}, {"t": 1.0, "key": "snelheid", "value": 1}])
    assert rep["ok"] is False and "te veel" in rep["fault"]


def test_scripts_have_no_loop_keyword():
    """No while/for statement exists: 'zolang' is a trigger, not a loop in a run."""
    with pytest.raises(ScriptError):
        parse('elke 1s\n  zolang 1 > 0 elke 1s\n    log "x"\n')
