"""Review fixes: a verdict "goed" needs a full-throttle comparison; the absolute lambda text names the quoted range."""
import pytest
from autocan.tune.datalog import ABS_LAMBDA_WOT_MAX, BASIS_ABS, abs_lambda_limit, analyse
from datalog_helpers import Style, make_log


def test_trims_and_temperatures_alone_are_not_a_good_verdict():
    base = make_log("stock", role="stock", pulls=0, cruise_s=30.0)          # no full-throttle stretch in either log
    new = make_log("nieuw", pulls=0, cruise_s=30.0)
    h = analyse(new, base)
    assert h.wot_windows == 0
    assert h.verdict == "onbekend"                                           # was "goed" on trims and temperatures alone
    assert "vol gas" in h.summary_nl and "onbeoordeeld" in h.summary_nl
    assert all(f.signal not in ("lambda_meas", "klop", "retard", "boost") for f in h.findings)


def test_a_pull_in_only_one_log_is_still_no_verdict():
    base = make_log("stock", role="stock", pulls=0, cruise_s=30.0)
    h = analyse(make_log("nieuw", style=Style(lam=0.78)), base)
    assert h.wot_windows == 2 and h.verdict == "onbekend"


def test_with_full_throttle_in_both_the_verdict_stays_goed():
    h = analyse(make_log("nieuw"), make_log("stock", role="stock"))
    assert h.verdict == "goed" and h.wot_windows == 2


def test_a_warning_from_trims_is_still_reported_without_full_throttle():
    base = make_log("stock", role="stock", pulls=0, cruise_s=30.0)
    h = analyse(make_log("nieuw", style=Style(ltft=9.0), pulls=0, cruise_s=30.0), base)
    assert h.verdict == "let_op"                                             # a finding is never hidden by the fix


def test_absolute_lambda_text_names_the_quoted_range_and_target():
    h = analyse(make_log("arm", style=Style(lam=0.96)))
    text = h.findings[0].text
    assert "0,80-0,90" in text and "0,80" in text and "forumbron" in text
    assert ABS_LAMBDA_WOT_MAX == 0.80


# ---- absolute WOT lambda: max(stock + 0.03, 0.80), label indicatief ----
def test_abs_lambda_limit_function():
    assert abs_lambda_limit(None) == 0.80
    assert abs_lambda_limit(0.70) == 0.80                  # floor wins on a rich stock value
    assert abs_lambda_limit(0.86) == pytest.approx(0.89)   # relative margin wins on a lean stock value


def test_no_baseline_flags_only_leaner_than_080():
    assert analyse(make_log("a", style=Style(lam=0.80))).findings == []
    assert analyse(make_log("b", style=Style(lam=0.85))).verdict == "let_op"        # 0.85 > 0.80 (was fine under 0.90)
    f = analyse(make_log("c", style=Style(lam=0.85))).findings[0]
    assert f.level == "let_op" and f.basis == BASIS_ABS and "indicatie" in f.text


def test_lean_stock_raises_the_absolute_line_but_relative_check_stays_primary():
    base = make_log("stock", role="stock", style=Style(lam=0.86))
    h = analyse(make_log("n", style=Style(lam=0.88)), base)                         # 0.88 <= 0.89: no absolute finding
    assert not [f for f in h.findings if f.basis == BASIS_ABS]
    h = analyse(make_log("n", style=Style(lam=0.90)), base)                         # 0.90 > 0.89
    assert [f for f in h.findings if f.basis == BASIS_ABS and f.level == "let_op"]


def test_rich_stock_keeps_the_floor_at_080():
    base = make_log("stock", role="stock", style=Style(lam=0.74))
    h = analyse(make_log("n", style=Style(lam=0.79)), base)                         # leaner than stock+0.03? 0.79 < 0.80 floor
    assert not [f for f in h.findings if f.basis == BASIS_ABS]
    h = analyse(make_log("n", style=Style(lam=0.82)), base)
    assert [f for f in h.findings if f.basis == BASIS_ABS]
