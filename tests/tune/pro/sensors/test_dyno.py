"""Pro virtual dyno: synthetic pulls generated from known physics (SIMULATED, no car), corrections, sheet import, overlay."""
import math

import pytest

from autocan.session.errors import BadRequest
from autocan.tune.datalog import Log
from autocan.tune.pro import dyno as dy

M, ROT, CDA, CRR, LOSS = 1400.0, 0.04, 0.65, 0.012, 0.15
RPM_PER_KMH = 45.0
TRUE_KW = 35.0 / (1 - LOSS)


def pull_log(pw_wheel_kw=35.0, grade=0.0, hz=10.0, v0=40.0, v1=135.0) -> Log:
    """Constant wheel power pull in one gear, integrated with the same physics the analysis inverts."""
    v, t, ts, sp, rp, pd = v0 / 3.6, 0.0, [], [], [], []
    m_eff = M * (1 + ROT)
    sl = math.sin(math.atan(grade / 100))
    while v * 3.6 < v1 and len(ts) < 1500:
        ts.append(t); sp.append(v * 3.6); rp.append(v * 3.6 * RPM_PER_KMH); pd.append(100.0)
        f = pw_wheel_kw * 1000 / v - 0.5 * 1.2 * CDA * v * v - CRR * M * 9.80665 * math.cos(math.atan(grade / 100)) - M * 9.80665 * sl
        v += f / m_eff / hz
        t += 1 / hz
    return Log.from_columns(ts, {"speed": sp, "rpm": rp, "pedal": pd}, name="pull", log_id="pull")


PARAMS = {"weight_kg": M, "cda_m2": CDA, "crr": CRR, "drivetrain_loss": LOSS, "rot": ROT}


def test_pull_recovers_known_power():
    res = dy.analyze_log(dy.Log.from_columns(*[(pull_log().t, {k: pull_log().cols[k] for k in ("speed", "rpm", "pedal")})][0]),
                         dy.clean_params(PARAMS))
    kw_engine = res["peak"]["kw_engine_corr"]
    assert kw_engine == pytest.approx(TRUE_KW, rel=0.04)
    assert res["label_nl"] == "Schatting, geen meting" and res["quality"] in ("matig", "redelijk") and res["quality"] != "hoog"
    assert res["correction"]["cf"] == 1.0
    assert res["gear"] is None or res["gears_seen"][0]["rpm_per_kmh"] == pytest.approx(RPM_PER_KMH, rel=0.05)


def test_grade_term_removes_hill_bias():
    lg = pull_log(pw_wheel_kw=50.0, grade=3.0, v1=110.0)
    flat = dy.analyze_log(lg, dy.clean_params(PARAMS))["peak"]["kw_engine"]
    hill = dy.analyze_log(lg, dy.clean_params({**PARAMS, "grade_pct": 3.0}))["peak"]["kw_engine"]
    assert abs(hill - (50.0 / (1 - LOSS))) < abs(flat - (50.0 / (1 - LOSS)))
    assert hill == pytest.approx((50.0 / (1 - LOSS)), rel=0.05)


def test_average_runs_cancels_opposite_slopes():
    a = dy.analyze_log(pull_log(pw_wheel_kw=50.0, grade=2.0, v1=110.0), dy.clean_params(PARAMS))
    b = dy.analyze_log(pull_log(pw_wheel_kw=50.0, grade=-2.0, v1=110.0), dy.clean_params(PARAMS))
    avg = dy.average_runs(a, b)
    assert avg["peak"]["kw_engine_corr"] == pytest.approx((50.0 / (1 - LOSS)), rel=0.05)
    assert avg["spread"] > 0


def test_correction_factors_and_validation():
    assert dy.correction_factor("none", 20, 101.3)["cf"] == 1.0
    c = dy.correction_factor("din70020", 20, 101.3)               # reference conditions: factor ~1
    assert c["cf"] == pytest.approx(1.0, abs=0.002)
    hot = dy.correction_factor("din70020", 35, 98.0)
    assert hot["cf"] > 1.0
    j = dy.correction_factor("j1349", 25, 99.0, 0.0)              # dry reference: 1.18*1*1-0.18 = 1
    assert j["cf"] == pytest.approx(1.0, abs=1e-6)
    assert dy.correction_factor("j1349", 25, 99.0, 60.0)["cf"] > 1.0     # humid air has less dry pressure -> larger factor
    with pytest.raises(BadRequest):
        dy.correction_factor("x", 20, 100)
    with pytest.raises(BadRequest):
        dy.correction_factor("j1349", 99, 100)
    assert dy.vapor_pressure_kpa(20, 100) == pytest.approx(2.34, abs=0.03)    # saturation at 20 C ~ 2.339 kPa


def test_correction_applied_to_curve_and_requires_env():
    lg = pull_log()
    res = dy.analyze_log(lg, dy.clean_params(PARAMS), {"t_c": 35.0, "p_kpa": 98.0, "rh_pct": 40.0}, "din70020")
    assert res["peak"]["kw_engine_corr"] > res["peak"]["kw_engine"]
    with pytest.raises(BadRequest):
        dy.analyze_log(lg, dy.clean_params(PARAMS), None, "j1349")


def test_coastdown_fit_recovers_road_load():
    ts, sp, pd = [], [], []
    v, t = 140 / 3.6, 0.0
    m_eff = M * (1 + ROT)
    while v * 3.6 > 30:
        ts.append(t); sp.append(v * 3.6); pd.append(0.0)
        v -= (CRR * M * 9.80665 + 0.5 * 1.2 * CDA * v * v) / m_eff * 0.1
        t += 0.1
    fit = dy.fit_road_load(dy.samples_from_log(Log.from_columns(ts, {"speed": sp, "pedal": pd})), M, ROT)
    assert fit["crr"] == pytest.approx(CRR, rel=0.1) and fit["cda_m2"] == pytest.approx(CDA, rel=0.1)
    with pytest.raises(BadRequest):
        dy.fit_road_load([(i * 0.1, 80.0, None, 0.0) for i in range(50)], M)       # constant speed: nothing to fit


def test_no_speed_is_refused():
    with pytest.raises(BadRequest):
        dy.analyze_log(Log.from_columns([0, 1, 2], {"rpm": [1, 2, 3]}), dy.clean_params(PARAMS))


CSV_EU = ("Toerental;Vermogen (kW);Koppel (Nm);AFR\n" + "\n".join(
    f"{r};{(80 + (r - 2500) * 0.03):.1f};{((80 + (r - 2500) * 0.03) * 1000 / (2 * math.pi * r / 60)):.1f};12,{r % 10}".replace(".", ",")
    for r in range(2000, 6001, 250)))


def test_sheet_import_eu_csv_with_decimal_comma():
    s = dy.parse_sheet(CSV_EU.encode("latin-1"), "blad.csv")
    assert s["points"] == 17 and s["rpm"][0] == 2000 and s["power_kw"][0] == pytest.approx(65.0)
    assert s["columns"]["rpm"] == "Toerental" and s["afr"] is not None and s["basis"] == "onbekend"
    assert "niet openbaar" in s["vendor_nl"]


def test_sheet_units_pk_hp_and_refusal_without_unit():
    csv = "rpm,power (hp),torque (lb-ft)\n" + "\n".join(f"{r},{100 + r / 100},{200 + r / 100}" for r in range(2000, 5100, 500))
    s = dy.parse_sheet(csv.encode(), "x.csv")
    assert s["power_kw"][0] == pytest.approx(120 * 0.745699872, rel=1e-6) and s["torque_nm"][0] == pytest.approx(220 * dy.LBFT_NM)
    with pytest.raises(BadRequest):
        dy.parse_sheet("rpm,power\n2000,100\n2500,110\n3000,120\n3500,130\n4000,140\n".encode(), "x.csv")
    ok = dy.parse_sheet("rpm,power\n2000,100\n2500,110\n3000,120\n3500,130\n4000,140\n".encode(), "x.csv", units={"power": "PS"})
    assert ok["power_kw"][0] == pytest.approx(100 * 0.73549875)
    with pytest.raises(BadRequest):
        dy.parse_sheet(b"hello\nworld\n", "x.csv")


def test_sheet_with_two_pulls_uses_longest_and_derives_torque():
    rows = [f"{r},{r / 100}" for r in range(2000, 3000, 250)] + [f"{r},{r / 100}" for r in range(2000, 6001, 250)]
    s = dy.parse_sheet(("rpm,power (kW)\n" + "\n".join(rows)).encode(), "x.csv")
    assert s["points"] == 17 and any("Koppel is berekend" in n for n in s["notes_nl"])


def test_overlay_requires_basis_and_reports_delta():
    run = dy.analyze_log(pull_log(), dy.clean_params(PARAMS))
    sheet = {"rpm": [2000, 3000, 4000, 5000, 6000], "power_kw": [40, 60, 80, 70, 60], "torque_nm": [None] * 5, "std": "onbekend"}
    with pytest.raises(BadRequest):
        dy.overlay(sheet, run)
    ov = dy.overlay(sheet, run, "motor", corrected=False)
    assert ov["rows"] and ov["label_nl"] == "Schatting naast een meting"
    assert not any("correctienorm" in w for w in ov["warnings_nl"])
    assert any("correctienorm" in w for w in dy.overlay(sheet, run, "motor", corrected=True)["warnings_nl"])
    with pytest.raises(BadRequest):
        dy.overlay({**sheet, "rpm": [9000, 9500, 9800, 9900, 10000]}, run, "wiel")


def test_store_roundtrip(tmp_path):
    st = dy.ProDynoStore(tmp_path)
    sh = st.add_sheet(dy.parse_sheet(CSV_EU.encode("latin-1"), "b.csv"), "Rollenbank A", "wiel", "din70020")
    assert st.sheets()[0]["basis"] == "wiel" and "rpm" not in st.sheets()[0]
    run = st.add_run(dy.analyze_log(pull_log(), dy.clean_params(PARAMS)), "run 1")
    st2 = dy.ProDynoStore(tmp_path)
    assert st2.sheet(sh["id"])["std"] == "din70020" and st2.runs()[0]["name"] == "run 1" and st2.run(run["id"])["curve"]
    st2.delete_sheet(sh["id"])
    with pytest.raises(Exception):
        st2.sheet(sh["id"])


@pytest.mark.parametrize("sep,dec", [(",", "."), (";", ","), ("\t", ".")])
def test_sheet_delimiters_comma_semicolon_and_tab_all_import(sep, dec):
    """Audit 2026-12-16: comma, semicolon and tab separated dyno sheets import alike (decimal comma only with ';')."""
    rows = [sep.join(["RPM", "Power (kW)", "Torque (Nm)"])]
    for r in range(2000, 6001, 500):
        kw = 60 + (r - 2000) * 0.02
        rows.append(sep.join([str(r), f"{kw:.1f}".replace(".", dec), f"{kw * 1000 / (2 * math.pi * r / 60):.1f}".replace(".", dec)]))
    s = dy.parse_sheet("\n".join(rows).encode(), "blad.csv")
    assert s["points"] == 9 and s["rpm"][0] == 2000 and s["power_kw"][0] == pytest.approx(60.0)
    assert s["power_kw"][-1] == pytest.approx(140.0)


def test_average_runs_warns_on_large_spread_and_mixed_standards():
    """Audit 2026-12-16: the > 8 % 'Dat is veel' warning and the mixed-standard warning had no test."""
    env = {"t_c": 30.0, "p_kpa": 98.0, "rh_pct": 40.0}
    a = dy.analyze_log(pull_log(pw_wheel_kw=50.0, v1=110.0), dy.clean_params(PARAMS))
    b = dy.analyze_log(pull_log(pw_wheel_kw=60.0, v1=110.0), dy.clean_params(PARAMS), env, "din70020")
    avg = dy.average_runs(a, b)
    assert avg["spread"] > 0.08
    assert any("Dat is veel" in w for w in avg["warnings_nl"])
    assert any("verschillende correctienorm" in w for w in avg["warnings_nl"])
    same = dy.average_runs(a, dy.analyze_log(pull_log(pw_wheel_kw=51.0, v1=110.0), dy.clean_params(PARAMS)))
    assert not any("Dat is veel" in w or "correctienorm" in w for w in same["warnings_nl"])
