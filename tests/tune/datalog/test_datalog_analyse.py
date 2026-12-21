"""WOT detection and analyse(): relative findings, absolute let_op only, honest 'onbekend'."""
from __future__ import annotations

import pytest
from datalog_helpers import Style, make_log

from autocan.tune.datalog import (ABS_LAMBDA_WOT_MAX, BASIS_ABS, BASIS_REL, Log, Thresholds, analyse, detect_wot,
                                  health_json, wot_json)

STOCK = Style()


def _base() -> Log:
    return make_log("stock", role="stock", style=STOCK)


def _by_signal(h, signal):
    return [f for f in h.findings if f.signal == signal]


# ---------------- WOT detection ----------------
def test_two_pulls_are_two_windows():
    log = make_log("a", pulls=2)
    w = detect_wot(log)
    assert len(w) == 2
    assert all(abs(x.duration - 5.9) < 0.2 for x in w)
    assert w[0].source == "pedal" and w[0].gear == 3
    assert w[0].t_from == pytest.approx(6.0, abs=0.11)
    assert analyse(log).wot_windows == 2


def test_short_pull_is_not_wot():
    log = make_log("short", pulls=1, pull_s=1.2)
    assert detect_wot(log) == []


def test_low_rpm_is_not_wot():
    log = make_log("lowrpm", style=Style(start_rpm=1000.0, end_rpm=1500.0))
    assert detect_wot(log) == []


def test_gap_inside_pull_is_bridged_but_long_gap_splits():
    log = make_log("gap", pulls=1, pull_s=8.0)
    idx = [i for i, t in enumerate(log.t) if 8.0 <= t < 8.4]          # 0.4 s hole (< 0.6 s)
    for i in idx:
        log.cols["pedal"][i] = None
    assert len(detect_wot(log)) == 1
    log2 = make_log("gap2", pulls=1, pull_s=8.0)
    for i, t in enumerate(log2.t):
        if 9.0 <= t < 10.0:                                           # 1.0 s hole splits into two windows
            log2.cols["pedal"][i] = 10.0
    assert len(detect_wot(log2)) == 2


def test_pedal_below_threshold_is_not_wot():
    log = make_log("part")
    full = list(log.cols["pedal"])
    log.cols["pedal"] = [60.0 if v == 100.0 else v for v in full]
    assert detect_wot(log) == []
    log.cols["pedal"] = [80.0 if v == 100.0 else v for v in full]      # some pedals top out near 80 %: the open throttle confirms it
    assert len(detect_wot(log)) == 2
    log.cols["throttle"] = log.cols["load"] = [50.0] * len(log)
    assert detect_wot(log) == []


def test_falls_back_to_throttle_then_load():
    log = make_log("nopedal", style=Style(with_pedal=False))
    w = detect_wot(log)
    assert len(w) == 2 and w[0].source == "gasklep"
    log.cols["throttle"] = [None] * len(log)
    w = detect_wot(log)
    assert len(w) == 2 and w[0].source == "belasting"


def test_no_demand_or_no_rpm_gives_no_windows():
    log = make_log("x")
    for c in ("pedal", "throttle", "load"):
        log.cols[c] = [None] * len(log)
    assert detect_wot(log) == []
    log2 = make_log("y")
    log2.cols["rpm"] = [None] * len(log2)
    assert detect_wot(log2) == []
    assert detect_wot(Log.from_columns([0.0, 1.0], {"rpm": [3000.0, 3000.0]})) == []


def test_wot_json():
    out = wot_json(make_log("j"))
    assert len(out) == 2 and set(out[0]) == {"t_from", "t_to", "source", "gear", "duration"}


# ---------------- no baseline ----------------
def test_without_baseline_stock_like_log_is_onbekend_not_goed():
    h = analyse(make_log("alleen", style=Style(lam=0.78)))        # 0.86 would now be let_op (> 0.80)
    assert h.verdict == "onbekend"
    assert h.findings == []
    assert "stock-log" in h.summary_nl and "Niet getest" in h.summary_nl
    assert "turbodruk" in h.summary_nl             # measurements are listed without judgement


def test_absolute_lambda_is_only_let_op_and_labelled_forum_source():
    h = analyse(make_log("arm", style=Style(lam=0.96)))
    assert h.verdict == "let_op"
    f = h.findings[0]
    assert f.level == "let_op" and f.basis == BASIS_ABS and f.signal == "lambda_meas"
    assert "forum" in f.text.lower() and "fabrieksgrens" in f.text
    assert f.t_from is not None and f.t_to >= f.t_from


def test_absolute_lambda_never_stops_even_when_very_lean():
    h = analyse(make_log("heel arm", style=Style(lam=1.15)))
    assert h.verdict == "let_op" and all(f.level != "stop" for f in h.findings)


def test_absolute_lambda_at_limit_is_ok():
    h = analyse(make_log("grens", style=Style(lam=ABS_LAMBDA_WOT_MAX)))
    assert h.findings == [] and h.verdict == "onbekend"


def test_commanded_lambda_is_not_judged_as_measured():
    h = analyse(make_log("cmd", style=Style(lam=1.1, lam_cmd_only=True)))
    assert h.findings == []
    assert "geen gemeten lambda" in h.summary_nl


def test_too_short_log_is_onbekend():
    h = analyse(Log.from_columns([0.0, 0.1], {"rpm": [1.0, 2.0]}))
    assert h.verdict == "onbekend" and "Te weinig" in h.summary_nl


def test_no_wot_says_how_to_record():
    h = analyse(make_log("rustig", pulls=0, cruise_s=20.0))
    assert h.wot_windows == 0 and "vol-gas" in h.summary_nl


# ---------------- relative to baseline ----------------
def test_identical_behaviour_is_goed():
    h = analyse(make_log("nieuw", style=STOCK), _base())
    assert h.verdict == "goed", [f.text for f in h.findings]
    assert all(f.level == "goed" for f in h.findings)
    assert h.findings and all(f.basis == BASIS_REL for f in h.findings)
    assert "Vergeleken met log 'stock'" in h.summary_nl and "vuistregels" in h.summary_nl
    assert h.wot_windows == 2


def test_lambda_lean_let_op_and_stop_with_evidence_window():
    h = analyse(make_log("n", style=Style(lam=0.90)), _base())            # +0.04: let_op
    assert h.verdict == "let_op"
    f = _by_signal(h, "lambda_meas")[0]
    assert f.level == "let_op" and f.basis == BASIS_REL and "0.04" in f.text
    assert f.t_to - f.t_from < 6.0                                        # one pull, not both
    assert any(w.t_from - 0.2 <= f.t_from and f.t_to <= w.t_to + 0.2 for w in detect_wot(make_log("n")))
    h = analyse(make_log("n", style=Style(lam=0.96)), _base())            # +0.10: stop
    assert h.verdict == "stop"
    assert [f for f in _by_signal(h, "lambda_meas") if f.basis == BASIS_REL][0].level == "stop"
    assert any(f.basis == BASIS_ABS and f.level == "let_op" for f in h.findings)   # absolute stays let_op


def test_rich_lambda_is_information_not_a_warning():
    h = analyse(make_log("rijk", style=Style(lam=0.78)), _base())
    f = _by_signal(h, "lambda_meas")[0]
    assert f.level == "goed" and "rijker" in f.text and h.verdict == "goed"


def test_knock_retard_relative():
    base = _base()
    assert analyse(make_log("n", style=Style(retard=1.5)), base).verdict == "goed"        # +1.0
    h = analyse(make_log("n", style=Style(retard=4.0)), base)                              # +3.5
    f = _by_signal(h, "retard")[0]
    assert f.level == "let_op" and "Indirect" in f.text and h.verdict == "let_op"
    h = analyse(make_log("n", style=Style(retard=9.0)), base)
    assert h.verdict == "stop" and _by_signal(h, "retard")[0].level == "stop"


def test_knock_text_mentions_earlier_advance():
    h = analyse(make_log("n", style=Style(retard=4.0, advance=21.0)), _base())
    assert "vroeger" in _by_signal(h, "retard")[0].text


def test_knock_falls_back_to_indicator_when_no_retard():
    def with_klop(style):
        lg = make_log("k" + str(style.retard), style=style, role="stock")
        lg.cols["klop"] = [0.0 if (r or 0) == 0 else min(1.0, (r or 0) / 6.0) for r in lg.cols["retard"]]
        lg.cols["retard"] = [None] * len(lg)
        return lg
    h = analyse(with_klop(Style(retard=6.0)), with_klop(STOCK))
    assert _by_signal(h, "klop") and _by_signal(h, "klop")[0].level in ("let_op", "stop")


def test_iat_let_op_and_ambient_correction():
    base = _base()
    h = analyse(make_log("n", style=Style(iat_rise=25.0)), base)
    f = _by_signal(h, "iat")[0]
    assert f.level == "let_op" and "intercooler" in f.text
    # a hotter day: ambient +20 and IAT +20 with the same rise is not a finding (ambient is logged in both)
    warm = make_log("warm", style=Style(ambient=35.0))
    f2 = _by_signal(analyse(warm, base), "iat")[0]
    assert f2.level == "goed" and "gecorrigeerd" in f2.text
    # without ambient the same warm log cannot be corrected
    no_amb_warm = make_log("warm2", style=Style(ambient=35.0))
    no_amb_warm.cols["ambient"] = [None] * len(no_amb_warm)
    f3 = _by_signal(analyse(no_amb_warm, base), "iat")[0]
    assert f3.level == "let_op" and "niet gelogd" in f3.text


def test_more_boost_is_let_op():
    h = analyse(make_log("n", style=Style(boost=115.0)), _base())
    f = _by_signal(h, "boost")[0]
    assert f.level == "let_op" and "bedoeld" in f.text and h.verdict == "let_op"


def test_more_boost_at_low_rpm_mentions_lspi():
    def low(boost):
        return make_log(f"l{boost}", style=Style(boost=boost, start_rpm=2000.0, end_rpm=2400.0), pull_s=8.0, role="stock")
    h = analyse(low(120.0), low(80.0))
    f = _by_signal(h, "boost")[0]
    assert f.level == "let_op" and "LSPI" in f.text


def test_less_boost_is_just_a_note():
    h = analyse(make_log("n", style=Style(boost=70.0)), _base())
    f = _by_signal(h, "boost")[0]
    assert f.level == "goed" and "lager" in f.text


def test_torque_gain_is_information_but_low_rpm_gain_flags_lspi():
    h = analyse(make_log("n", style=Style(torque=108.0)), _base())
    f = _by_signal(h, "torque")[0]
    assert f.level in ("goed", "let_op")
    def low(tq):
        return make_log(f"l{tq}", style=Style(torque=tq, start_rpm=2000.0, end_rpm=2400.0), pull_s=8.0, role="stock")
    f = _by_signal(analyse(low(120.0), low(100.0)), "torque")[0]
    assert f.level == "let_op" and "LSPI" in f.text


def test_ltft_shift_and_temps():
    base = _base()
    h = analyse(make_log("n", style=Style(ltft=6.0)), base)
    assert _by_signal(h, "ltft")[0].level == "let_op"
    h = analyse(make_log("n", style=Style(coolant=105.0, oil=112.0)), base)
    assert _by_signal(h, "coolant")[0].level == "let_op" and _by_signal(h, "oil")[0].level == "let_op"
    assert all(f.level != "stop" for f in h.findings)


def test_verdict_is_the_worst_finding():
    h = analyse(make_log("n", style=Style(lam=0.96, iat_rise=30.0)), _base())
    assert h.verdict == "stop"
    assert {f.level for f in h.findings} >= {"stop", "let_op"}


def test_baseline_without_overlapping_rpm_is_not_compared():
    base = make_log("b", role="stock", style=Style(start_rpm=2000.0, end_rpm=3000.0))
    cand = make_log("c", style=Style(start_rpm=4500.0, end_rpm=6000.0, lam=1.0))
    h = analyse(cand, base)
    assert not _by_signal(h, "lambda_meas") or _by_signal(h, "lambda_meas")[0].basis == BASIS_ABS
    assert "geen gedeeld toerenbereik" in h.summary_nl


def test_baseline_without_wot_is_reported():
    base = make_log("b", pulls=0, cruise_s=20.0, role="stock")
    h = analyse(make_log("c"), base)
    assert "stock-log" in h.summary_nl and "vol-gas-stukken" in h.summary_nl


def test_missing_signals_listed_not_judged():
    base, cand = _base(), make_log("c")
    for lg in (base, cand):
        lg.cols["lambda_meas"] = [None] * len(lg)
        lg.cols["retard"] = [None] * len(lg)
    h = analyse(cand, base)
    assert not _by_signal(h, "lambda_meas") and not _by_signal(h, "retard")
    assert "gemeten lambda ontbreekt" in h.summary_nl


def test_baseline_not_marked_stock_is_flagged():
    base = make_log("b", role="", style=STOCK)
    h = analyse(make_log("c"), base)
    assert "niet als stock gemarkeerd" in h.summary_nl


def test_log_compared_with_itself_is_refused():
    lg = make_log("zelf", log_id="abc")
    assert analyse(lg, lg).verdict == "onbekend"
    assert analyse(make_log("x", log_id="abc"), make_log("y", log_id="abc")).verdict == "onbekend"


def test_custom_thresholds():
    strict = Thresholds(lambda_lean_let_op=0.01)
    h = analyse(make_log("n", style=Style(lam=0.875)), _base(), strict)
    assert _by_signal(h, "lambda_meas")[0].level == "let_op"
    assert analyse(make_log("n", style=Style(lam=0.875)), _base()).verdict == "goed"


def test_health_is_json_safe():
    import json
    h = analyse(make_log("n", style=Style(lam=0.96)), _base())
    d = health_json(h)
    json.dumps(d)
    assert d["verdict"] == "stop" and d["findings"][0]["basis"]


def test_findings_use_only_contract_values():
    for st in (Style(), Style(lam=0.96, retard=9.0, iat_rise=30.0, boost=130.0, ltft=8.0, coolant=110.0)):
        h = analyse(make_log("n", style=st), _base())
        assert h.verdict in ("goed", "let_op", "stop", "onbekend")
        for f in h.findings:
            assert f.level in ("goed", "let_op", "stop")
            assert f.basis in (BASIS_REL, BASIS_ABS, "gemeten")
            if f.basis == BASIS_ABS:
                assert f.level == "let_op"
            assert f.text and f.text[0].isupper()


def test_identical_logs_give_no_zero_delta_finding_and_a_plain_baseline_is_not_called_stock():
    """Audit 2026-12-16: an identical baseline said 'Turbodruk ... 0 kPa lager dan in de stock-log'."""
    same = analyse(make_log("c", log_id="c1"), make_log("b", role="stock", log_id="b1"))
    assert not any(" 0 kPa" in f.text for f in same.findings)
    plain = analyse(make_log("c", log_id="c2", style=Style(lam=0.96)), make_log("b", role="", log_id="b2"))
    texts = " ".join([plain.summary_nl] + [f.text + f.basis for f in plain.findings])
    assert "stock-log" not in texts and "vergelijkingslog" in texts
    marked = analyse(make_log("c", log_id="c3", style=Style(lam=0.96)), make_log("b", role="stock", log_id="b3"))
    assert any("stock-log" in f.text for f in marked.findings)
