"""The bundled library: every script parses with the real parser and meets the content rules of docs/V3.md."""
import re

import pytest

from autocan.script import format_script, lint, parse
from autocan.script.library import CATEGORIES, Library, marker_id, with_marker
from autocan.script.library.header import DIFFICULTIES, parse_header
from autocan.script.names import canonical, signal_names
from autocan.script import limits as L

LIB = Library()
ITEMS = LIB.all()
ACTIONS = ["spiegels_omlaag", "spiegels_terug", "spiegels_inklappen", "spiegels_uitklappen", "stoelverwarming_aan",
           "achterruitverwarming_aan", "stuurverwarming_aan", "airco_aan"]


def test_at_least_forty_scripts_and_none_dropped():
    assert len(ITEMS) >= 40
    assert LIB.skipped == {}


def test_every_category_has_scripts():
    counts = {c: sum(1 for s in ITEMS if s.category == c) for c, _ in CATEGORIES}
    assert all(n >= 4 for n in counts.values()), counts
    assert not any(s.category == "overig" for s in ITEMS)


@pytest.mark.parametrize("s", ITEMS, ids=lambda s: s.id)
def test_script_parses_strictly_and_formats_stably(s):
    script = parse(s.text)                                   # strict: unknown names are errors
    assert script.name and script.has_header
    assert format_script(s.text).strip() == s.text.strip()


@pytest.mark.parametrize("s", ITEMS, ids=lambda s: s.id)
def test_script_has_complete_header(s):
    h = s.header
    assert 20 <= len(h.beschrijving) <= 400, "beschrijving ontbreekt of is te lang"
    assert h.moeilijkheid in DIFFICULTIES
    assert h.let_op, "elk script heeft minstens een eerlijke let-op"
    assert h.bron, "elk getal of elke bewering heeft een bron of 'eigen keuze'"
    assert not h.problems
    assert s.text.endswith("\n")
    assert len(s.text) < L.MAX_SOURCE_CHARS // 8


@pytest.mark.parametrize("s", ITEMS, ids=lambda s: s.id)
def test_no_lint_warnings_except_unlearned_actions(s):
    script = parse(s.text)
    warnings = [d for d in lint(script, actions=ACTIONS) if d.level != "info"]
    assert warnings == []


def test_ids_and_names_unique_and_ascii_ids():
    assert len({s.id for s in ITEMS}) == len(ITEMS)
    assert len({s.name.lower() for s in ITEMS}) == len(ITEMS)
    assert all(re.fullmatch(r"[a-z0-9-]+", s.id) for s in ITEMS)


def test_scripts_with_actions_are_honest_about_it():
    with_actions = [s for s in ITEMS if s.needs.actions]
    assert len(with_actions) >= 6
    for s in with_actions:
        joined = " ".join(s.header.let_op)
        assert "EERLIJK" in joined, s.id
        assert "Niet getest op een echte auto" in joined, s.id
        assert any(r.kind == "actie" for r in s.header.vereist), s.id


def test_nothing_claims_to_work_on_a_real_car():
    forbidden = ("getest en werkt", "werkt gegarandeerd", "werkt altijd", "100% veilig", "bewezen")
    for s in ITEMS:
        blob = (s.text).lower()
        assert not any(f in blob for f in forbidden), s.id


def test_mirror_in_reverse_is_there_with_the_honest_giulia_note():
    s = LIB.get("spiegels-omlaag-bij-achteruit")
    assert s is not None
    note = " ".join(s.header.let_op)
    assert "Giulia" in note and "forums" in note and "onbevestigd" in note
    assert any("giuliaforums.com" in b for b in s.header.bron)
    assert set(s.needs.actions) == {"spiegels_omlaag", "spiegels_terug"}


def test_signals_used_are_real_names():
    known = signal_names()
    for s in ITEMS:
        for name in (*s.needs.signals, *s.needs.optional):
            assert name in known or "." in name or name.lower() in known, (s.id, name)


def test_thresholds_are_labelled_as_examples():
    """A script with a number in a condition must say that the number is an example or cite where it comes from."""
    bad = []
    for s in ITEMS:
        if re.search(r"[<>]=?\s*-?\d", s.text):
            blob = " ".join(s.header.let_op + s.header.bron).lower()
            if not any(w in blob for w in ("voorbeeld", "eigen keuze", "kennisbank", "kb/", "aan te passen", "pas ")):
                bad.append(s.id)
    assert bad == []


def test_marker_round_trip():
    text = ITEMS[0].text
    marked = with_marker(text, "abc-1")
    assert marker_id(marked) == "abc-1"
    assert marker_id(text) is None
    assert marker_id(with_marker(marked, "xyz")) == "xyz" and marked.count("bibliotheek") == 1
    parse(marked)                                            # the marker is only a comment
    assert parse_header(marked).beschrijving == parse_header(text).beschrijving
