"""Profiles: deltas, honest texts, proposals obey T2/T3 and are reproducible."""
from __future__ import annotations

import re

import pytest

from autocan.tune import profiles
from autocan.tune.image import apply_editset
from autocan.tune.model import ROLES, EditSet
from autocan.tune.policy import Limits, blocking, check_editset, lspi_cells
from autocan.tune.profiles import PROFILES, propose
from autocan.tune.tables import read_table

from cal_helpers import STOCK_VALUES, caldef, image

D = caldef()
STOCK = image()
TABLES = {t.name: t for t in D.tables}


def test_profile_set():
    assert set(PROFILES) == {"zuinig", "koppel", "levensduur", "standaard"}


@pytest.mark.parametrize("key", list(PROFILES))
def test_profile_texts_are_honest(key):
    p = PROFILES[key]
    assert p.summary_nl and p.does_nl and p.not_promised_nl
    text = " ".join((p.summary_nl, *p.does_nl, *p.not_promised_nl, *p.advice_nl))
    assert "gegarandeerd" not in text.lower()
    # Any percentage mentioned must be a limit, never a promised saving/power figure.
    for m in re.finditer(r"(\d+) ?%", text):
        ctx = text[max(0, m.start() - 80):m.end() + 40].lower()
        assert any(w in ctx for w in ("tot", "max", "grens", "lager", "zachter", "voorstel", "neemt", "verdwijnen",
                                      "onderkant", "+")), ctx
    d = p.to_dict()
    assert "niet getest op een echte auto" in d["design_note"].lower()


@pytest.mark.parametrize("key", list(PROFILES))
def test_deltas_only_known_roles_and_sane(key):
    for role, (lo, hi) in PROFILES[key].deltas.items():
        assert role in ROLES
        assert -0.25 <= lo <= 0 <= hi <= 0.10, (key, role)


def test_never_leaner_never_more_advance_never_higher_limiters():
    for p in PROFILES.values():
        for role in ("lambda_wot", "ignition_base", "ignition_knock", "rev_limit", "speed_limit"):
            assert p.deltas.get(role, (0.0, 0.0))[1] == 0.0, (p.key, role)


def test_only_koppel_raises_anything():
    for p in PROFILES.values():
        if p.key != "koppel":
            assert all(hi == 0.0 for _, hi in p.deltas.values()), p.key
            assert all(v <= 0 for v in p.proposal.values()), p.key


def test_proposals_within_deltas():
    for p in PROFILES.values():
        for role, rel in p.proposal.items():
            lo, hi = p.deltas[role]
            assert lo <= rel <= hi, (p.key, role)


def test_zuinig_text_promises_no_percentage_and_gives_method():
    p = PROFILES["zuinig"]
    assert any("A-B-A" in s for s in p.not_promised_nl)
    assert any("Geen beloofd" in s for s in p.not_promised_nl)


def test_koppel_mentions_oil_and_ceiling():
    p = PROFILES["koppel"]
    assert any("API SP" in a for a in p.advice_nl)
    assert "koppelplafond" in p.summary_nl


def test_standaard_proposes_nothing():
    es = propose("standaard", D, STOCK, Limits(500.0, "standaard"))
    assert es.edits == [] and "fabriekskalibratie" in es.note


def test_unknown_profile():
    es = propose("race", D, STOCK, Limits(500.0))
    assert es.edits == [] and "Onbekend" in es.note


def test_no_stock_no_proposal():
    assert propose("koppel", D, None, Limits(500.0)).edits == []
    assert propose("koppel", D, image(stock=False), Limits(500.0)).edits == []


def test_no_roles_gives_explanation():
    d = caldef([t for t in D.tables if t.role is None])
    es = propose("koppel", d, STOCK, Limits(500.0))
    assert es.edits == [] and "geen tabellen met een bekende rol" in es.note


@pytest.mark.parametrize("key", ["zuinig", "koppel", "levensduur"])
@pytest.mark.parametrize("ceiling", [None, 380.0, 420.0, 500.0])
def test_proposal_passes_policy_and_applies(key, ceiling):
    lim = Limits(ceiling, key)
    es = propose(key, D, STOCK, lim)
    assert es.profile == key and es.author == "profiel"
    issues = check_editset(D, STOCK, es, lim)
    assert not blocking(issues), [i.message for i in issues if i.severity == "blok"]
    for e in es.edits:
        assert e.reason and "t.o.v. stock" in e.reason
        assert TABLES[e.table].role in PROFILES[key].proposal
    if es.edits:
        new = apply_editset(STOCK, D, es)
        img = image(new)
        for e in es.edits:
            assert read_table(img, TABLES[e.table]).values[e.row][e.col] == pytest.approx(e.value)


def test_koppel_without_ceiling_raises_nothing():
    es = propose("koppel", D, STOCK, Limits(None, "koppel"))
    assert es.edits == []
    assert "koppelplafond" in es.note


def test_koppel_proposal_details():
    es = propose("koppel", D, STOCK, Limits(500.0, "koppel"))
    by = {(e.table, e.row, e.col): e.value for e in es.edits}
    # torque limit: LSPI cols 0-2 untouched, col 5: 400 -> 440
    assert ("Torque limit", 0, 0) not in by and ("Torque limit", 0, 2) not in by
    assert by[("Torque limit", 0, 5)] == pytest.approx(440.0)
    # tables that fail closed are not proposed
    assert not any(t in ("Torque cap scalar", "Torque limit per gear", "Torque limit pct") for t, _, _ in by)
    # zero stock cells are skipped
    assert ("Torque request", 0, 3) not in by
    # boost +5 %
    assert by[("Boost target", 1, 3)] == pytest.approx(147.0)
    # nothing in the LSPI zone is raised
    for t, r, c in by:
        tv = read_table(STOCK, TABLES[t])
        assert (r, c) not in lspi_cells(TABLES[t], tv.x, tv.y)
    # never touches lambda, ignition, limiters
    assert not any(t in ("Lambda WOT target", "Ignition base", "Rev limiter") for t, _, _ in by)


def test_koppel_proposal_capped_by_ceiling():
    es = propose("koppel", D, STOCK, Limits(420.0, "koppel"))
    vals = {(e.table, e.row, e.col): e for e in es.edits}
    e = vals[("Torque limit", 0, 5)]
    assert e.value == pytest.approx(420.0) and "plafond" in e.reason
    assert all(v.value <= 420.0 + 1e-9 for (t, _, _), v in vals.items() if t in ("Torque limit", "Torque request"))


def test_koppel_ceiling_below_stock_raises_no_torque():
    es = propose("koppel", D, STOCK, Limits(300.0, "koppel"))
    assert not any(e.table == "Torque limit" for e in es.edits)              # every stock cell >= 300 Nm
    for e in es.edits:
        if e.table == "Torque request":
            assert e.value <= 300.0 and STOCK_VALUES[e.table][e.row][e.col] < 300.0


def test_levensduur_only_touches_lspi_zone_and_lowers():
    es = propose("levensduur", D, STOCK, Limits(None, "levensduur"))
    assert es.edits
    for e in es.edits:
        t = TABLES[e.table]
        tv = read_table(STOCK, t)
        assert (e.row, e.col) in lspi_cells(t, tv.x, tv.y)
        assert e.value < STOCK_VALUES[e.table][e.row][e.col]
        assert "LSPI" in e.reason


def test_zuinig_only_lowers_request_and_response():
    es = propose("zuinig", D, STOCK, Limits(None, "zuinig"))
    assert es.edits
    assert {e.table for e in es.edits} <= {"Throttle response", "Torque request"}
    for e in es.edits:
        assert e.value < STOCK_VALUES[e.table][e.row][e.col]


def test_forbidden_table_with_role_is_never_proposed():
    from autocan.tune.model import TableDef
    t = TableDef("EGR torque limit", 0x000, 1, 8, scale="X*0.1", unit="Nm", role="torque_limit",
                 x_axis=D.tables[0].x_axis)
    es = propose("koppel", caldef([t]), STOCK, Limits(500.0, "koppel"))
    assert es.edits == [] and "verboden" in es.note


def test_quantize_never_overshoots():
    t = TABLES["Lambda WOT target"]
    q = profiles._quantize(t, 0.9, 0.9 * 0.97 + 0.00004)
    assert q is not None and 0.9 * 0.97 <= q + 1e-12 and q < 0.9
    assert profiles._quantize(t, 0.9, 0.9) is None


def test_describe():
    assert {d["key"] for d in profiles.describe()} == set(PROFILES)


def test_editset_is_never_applied_by_propose():
    before = bytes(STOCK.data)
    propose("koppel", D, STOCK, Limits(500.0, "koppel"))
    assert STOCK.data == before
    assert isinstance(propose("koppel", D, STOCK, Limits(500.0, "koppel")), EditSet)
