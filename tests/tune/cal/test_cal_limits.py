"""T3: relative deltas per profile/role, torque ceiling, LSPI rule, plus input validation of check_editset."""
from __future__ import annotations

import math

import pytest

from autocan.tune import policy
from autocan.tune.model import Axis, Edit, EditSet, TableDef
from autocan.tune.policy import Limits, check_editset, lspi_cells

from cal_helpers import caldef, image

D = caldef()
STOCK = image()


def run(edits, profile="koppel", ceiling=500.0, stock=STOCK, es_profile=None):
    es = EditSet(edits=[Edit(*e) if isinstance(e, tuple) else e for e in edits], profile=es_profile)
    return check_editset(D, stock, es, Limits(drivetrain_limit_nm=ceiling, profile=profile))


def rules(issues, severity="blok"):
    return {i.rule for i in issues if i.severity == severity}


def blocked(issues):
    return policy.blocking(issues)


# ---- validation ------------------------------------------------------------------------------------------------------
def test_empty_editset_has_no_issues():
    assert run([]) == []


def test_unknown_profile_blocks():
    assert rules(run([("Torque limit", 0, 5, 410.0)], profile="race")) == {"profiel"}


def test_es_profile_wins_over_limits_profile():
    iss = run([("Torque limit", 0, 5, 420.0)], profile="koppel", es_profile="standaard")
    assert "T3-delta" in rules(iss)


def test_missing_stock_blocks():
    assert rules(run([("Torque limit", 0, 5, 410.0)], stock=None)) == {"T3-stock"}


def test_unmarked_stock_blocks():
    assert rules(run([("Torque limit", 0, 5, 410.0)], stock=image(stock=False))) == {"T3-stock"}


def test_unknown_table_blocks():
    assert rules(run([("Nope", 0, 0, 1.0)])) == {"def"}


@pytest.mark.parametrize("row,col", [(1, 0), (0, 8), (-1, 0), (0, -1)])
def test_cell_out_of_range_blocks(row, col):
    assert rules(run([("Torque limit", row, col, 300.0)])) == {"range"}


@pytest.mark.parametrize("val", [math.nan, math.inf, -math.inf, True, "400"])
def test_invalid_value_blocks(val):
    assert rules(run([("Torque limit", 0, 5, val)])) == {"range"}


def test_duplicate_cell_blocks():
    assert "dubbel" in rules(run([("Torque limit", 0, 5, 410.0), ("Torque limit", 0, 5, 405.0)]))


def test_phys_max_from_definition_blocks():
    assert rules(run([("Throttle response", 0, 3, 103.0)])) == {"range"}


def test_unreadable_stock_blocks():
    bad = TableDef("Torque limit far", 10_000, 1, 1, role="torque_limit", unit="Nm")
    d = caldef([bad])
    iss = check_editset(d, STOCK, EditSet([Edit("Torque limit far", 0, 0, 1.0)]), Limits(500.0, "koppel"))
    assert rules(iss) == {"T3-stock"}


# ---- T2 inside check_editset -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("table", ["Lambda sensor monitor enable", "EGR duty base"])
@pytest.mark.parametrize("profile", ["standaard", "zuinig", "koppel", "levensduur"])
def test_forbidden_tables_always_block(table, profile):
    iss = run([(table, 0, 0, 0.0)], profile=profile)
    assert rules(iss) == {"T2"}
    assert "alleen-lezen" in [i for i in iss if i.rule == "T2"][0].message


# ---- back to stock / role ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("profile", ["standaard", "zuinig", "koppel", "levensduur"])
def test_value_equal_to_stock_is_always_fine(profile):
    assert run([("Torque limit", 0, 0, 300.0), ("Mystery table", 0, 0, 5.0)], profile=profile, ceiling=None) == []


def test_table_without_role_blocks_any_change():
    assert rules(run([("Mystery table", 0, 0, 5.1)])) == {"T3-rol"}


def test_zero_stock_value_blocks_change():
    assert rules(run([("Zero table", 0, 0, 1.0)])) == {"T3-delta"}


# ---- deltas per profile ------------------------------------------------------------------------------------------------
def test_standaard_blocks_every_change():
    assert rules(run([("Torque limit", 0, 5, 399.0)], profile="standaard")) == {"T3-delta"}
    assert rules(run([("Rev limiter", 0, 0, 6400.0)], profile="standaard")) == {"T3-delta"}


def test_koppel_allows_ten_percent_torque_above_lspi_zone():
    iss = run([("Torque limit", 0, 5, 440.0)])
    assert not blocked(iss)
    assert any(i.severity == "let_op" and "API SP" in i.message for i in iss)


def test_koppel_blocks_more_than_ten_percent():
    assert rules(run([("Torque limit", 0, 5, 440.1)])) == {"T3-delta"}


def test_zuinig_and_levensduur_block_torque_increase():
    for p in ("zuinig", "levensduur"):
        assert rules(run([("Torque limit", 0, 5, 401.0)], profile=p)) == {"T3-delta"}, p


def test_zuinig_allows_ten_percent_softer_request():
    assert not blocked(run([("Torque request", 3, 3, 360.0)], profile="zuinig"))
    assert rules(run([("Torque request", 3, 3, 359.0)], profile="zuinig")) == {"T3-delta"}


def test_boost_delta_five_percent():
    ok = run([("Boost target", 1, 3, 147.0)])
    assert not blocked(ok)
    assert any(i.severity == "let_op" and i.rule == "T3-torque" for i in ok)   # ceiling not directly checkable
    assert rules(run([("Boost target", 1, 3, 147.1)])) == {"T3-delta"}


def test_lambda_wot_never_leaner_but_richer_allowed():
    assert rules(run([("Lambda WOT target", 0, 3, 0.83)])) == {"T3-delta"}
    assert not blocked(run([("Lambda WOT target", 0, 3, 0.80)]))           # -2.4 % under koppel (max -5 %)
    assert rules(run([("Lambda WOT target", 0, 3, 0.83)], profile="zuinig")) == {"T3-delta"}
    assert rules(run([("Lambda WOT target", 0, 3, 0.80)], profile="zuinig")) == {"T3-delta"}


def test_ignition_never_more_advance():
    for p in ("zuinig", "koppel", "levensduur"):
        assert rules(run([("Ignition base", 0, 0, 10.5)], profile=p)) == {"T3-delta"}, p


def test_ignition_less_advance_under_koppel_gives_let_op():
    iss = run([("Ignition base", 0, 0, 9.5), ("Ignition base", 1, 0, -2.0)])
    assert not blocked(iss)
    assert any(i.severity == "let_op" and "uitlaattemperatuur" in i.message for i in iss)


def test_rev_limit_never_higher_lower_ok():
    for p in ("zuinig", "koppel", "levensduur"):
        assert rules(run([("Rev limiter", 0, 0, 6600.0)], profile=p)) == {"T3-delta"}, p
        assert not blocked(run([("Rev limiter", 0, 0, 6000.0)], profile=p)), p


# ---- torque ceiling ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ceiling", [None, 0, -5, math.nan, math.inf, True, "500"])
def test_torque_increase_without_confirmed_ceiling_blocks(ceiling):
    iss = run([("Torque limit", 0, 5, 420.0)], ceiling=ceiling)
    assert rules(iss) == {"T3-torque"}
    assert "drivetrain_limit_nm" in iss[0].message


def test_boost_increase_without_ceiling_blocks():
    assert rules(run([("Boost target", 1, 3, 145.0)], ceiling=None)) == {"T3-torque"}


def test_throttle_response_increase_without_ceiling_blocks():
    assert rules(run([("Throttle response", 0, 3, 99.0)], ceiling=None)) == {"T3-torque"}


def test_torque_decrease_needs_no_ceiling():
    assert not blocked(run([("Torque limit", 0, 5, 380.0)], ceiling=None))


def test_above_ceiling_blocks():
    iss = run([("Torque limit", 0, 5, 430.0)], ceiling=420.0)
    assert rules(iss) == {"T3-torque"}
    assert "420 Nm" in iss[0].message


def test_at_ceiling_is_fine():
    assert not blocked(run([("Torque limit", 0, 5, 420.0)], ceiling=420.0))


def test_torque_limit_not_in_nm_cannot_be_raised():
    iss = run([("Torque limit pct", 0, 2, 105.0)])
    assert rules(iss) == {"T3-torque"}
    assert "Nm" in iss[0].message


def test_torque_request_ceiling_checked_in_nm():
    assert rules(run([("Torque request", 1, 3, 140.0)], ceiling=135.0)) == {"T3-torque"}


# ---- LSPI ---------------------------------------------------------------------------------------------------------------
def test_lspi_low_rpm_on_1d_rpm_table_blocks_increase():
    for col, val in ((0, 309.0), (1, 329.0), (2, 360.0)):   # 1000, 1500, 2000 rpm; no load axis = all loads
        assert rules(run([("Torque limit", 0, col, val)])) == {"T3-lspi"}, col
    assert not blocked(run([("Torque limit", 0, 3, 400.0)]))   # 2500 rpm is not < 2500


def test_lspi_allows_decrease_in_zone():
    assert not blocked(run([("Torque limit", 0, 0, 290.0)]))


def test_lspi_rpm_and_load_axes():
    # Torque request: x rpm [1000,2000,3000,4000], y pedal [0,30,60,100] -> zone rows 2,3 cols 0,1
    assert rules(run([("Torque request", 2, 0, 210.0)])) == {"T3-lspi"}
    assert rules(run([("Torque request", 3, 1, 400.0)])) == {"T3-lspi"}
    assert not blocked(run([("Torque request", 1, 0, 105.0)]))      # pedal 30 % < 60 %
    assert not blocked(run([("Torque request", 3, 2, 420.0)]))      # 3000 rpm


def test_lspi_boost_load_axis_60_percent_of_axis_max():
    # load axis [20,40,60,80], max 80 -> 48 threshold; rows 2,3 in zone at rpm < 2500
    assert rules(run([("Boost target", 2, 1, 165.0)])) == {"T3-lspi"}
    assert not blocked(run([("Boost target", 1, 1, 135.0)]))


def test_lspi_table_without_axes_fails_closed():
    iss = run([("Torque cap scalar", 0, 0, 420.0)])
    assert rules(iss) == {"T3-lspi"}


def test_lspi_unrecognised_axis_fails_closed():
    assert rules(run([("Torque limit per gear", 0, 3, 420.0)])) == {"T3-lspi"}


def test_lspi_cells_helper():
    rpm = Axis("Drehzahl", "1/min", values=[1500.0, 2499.0, 2500.0], count=3)
    load = Axis("Last", "", values=[0.0, 59.0, 60.0, 100.0], count=4)
    t = TableDef("x", 0, rows=4, cols=3, x_axis=rpm, y_axis=load)
    zone = lspi_cells(t, rpm.values, load.values)
    assert zone == {(2, 0), (2, 1), (3, 0), (3, 1)}
    # axis lengths that do not match -> everything
    # rpm axis values that do not match the table -> rpm unknown -> high load at every rpm
    assert lspi_cells(t, [1.0], load.values) == {(r, c) for r in (2, 3) for c in range(3)}
    # no axes -> all cells
    assert lspi_cells(TableDef("y", 0, rows=2, cols=2), None, None) == {(0, 0), (0, 1), (1, 0), (1, 1)}


def test_lspi_load_axis_only_zones_high_load_at_every_rpm():
    load = Axis("Engine load", "%", values=[10.0, 50.0, 70.0, 100.0], count=4)
    t = TableDef("x", 0, rows=1, cols=4, x_axis=load)
    assert lspi_cells(t, load.values, None) == {(0, 2), (0, 3)}


def test_rpm_axis_recognised_in_all_languages():
    for name, unit in (("Toerental", ""), ("Drehzahl", ""), ("Giri motore", ""), ("Engine speed", ""), ("n", "rpm"),
                       ("n", "1/min"), ("n", "U/min")):
        ax = Axis(name, unit, values=[1000.0, 3000.0], count=2)
        assert policy._axis_kind(ax, ax.values) == "rpm", (name, unit)


def test_oil_advice_only_when_torque_raise_passes():
    assert not any("API SP" in i.message for i in run([("Torque limit", 0, 5, 380.0)]))
    assert not any("API SP" in i.message for i in run([("Torque limit", 0, 5, 420.0)], ceiling=None))
