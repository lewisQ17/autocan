"""v4.1 AI loop: CSV import from other loggers (auto mapping, units, override, caps), query and compare.
All CSV texts are written here; they imitate no particular product's file format."""
from __future__ import annotations

import pytest

from autocan.tune.datalog import DatalogError, Log, compare_logs, load_log, parse_where, query_log
from autocan.tune.logimport import MAX_IMPORT_BYTES, parse_csv, save_import


def rep(res, header):
    return next(r for r in res.report if r["header"] == header)


def test_auto_mapping_with_units_and_conversions():
    text = ("Time (s),Engine RPM (rpm),Boost [psi],Intake Air Temperature (°F),Vehicle Speed (mph),Lambda,Pedal (%),Foo Bar\n"
            "0.0,3000,10,86,60,0.85,95,1\n"
            "0.1,3100,10.5,86,61,0.84,96,2\n"
            "0.2,3200,11,87.8,62,0.84,97,3\n")
    res = parse_csv(text)
    assert res.time_column == "Time (s)" and res.t == [0.0, 0.1, 0.2]
    assert res.cols["rpm"] == [3000, 3100, 3200]
    assert res.cols["boost"][0] == pytest.approx(68.9476, abs=1e-3)       # psi -> kPa
    assert res.cols["iat"][0] == pytest.approx(30.0) and res.cols["iat"][2] == pytest.approx(31.0)
    assert res.cols["speed"][0] == pytest.approx(96.5606, abs=1e-3)
    assert res.cols["lambda_meas"] == [0.85, 0.84, 0.84] and res.cols["pedal"][2] == 97
    assert rep(res, "Foo Bar")["column"] == "foo_bar" and "extra" in rep(res, "Foo Bar")["note"]
    assert res.units["boost"] == "kPa" and rep(res, "Boost [psi]")["unit_from"] == "psi"


def test_unit_missing_or_unknown_is_not_guessed():
    text = "tijd;Toerental;Inlaattemperatuur;Turbodruk (furlong)\n0;1000;20;1\n0,5;1100;21;1\n1;1200;22;1\n"
    res = parse_csv(text)
    assert res.cols["rpm"] == [1000, 1100, 1200] and res.t == [0.0, 0.5, 1.0]   # decimal comma with ';'
    assert "iat" not in res.cols and "geen eenheid" in rep(res, "Inlaattemperatuur")["note"]
    assert "boost" not in res.cols and "onbekend" in rep(res, "Turbodruk (furlong)")["note"]
    res2 = parse_csv(text, units={"Inlaattemperatuur": "C"})
    assert res2.cols["iat"] == [20, 21, 22]


def test_afr_is_never_turned_into_lambda():
    res = parse_csv("time,Lambda (AFR)\n0,14.7\n1,12.5\n2,12.0\n")
    assert "lambda_meas" not in res.cols and "stoichiometrie" in rep(res, "Lambda (AFR)")["note"]


def test_manual_mapping_override_and_ignore():
    text = "Time,Kanaal 7,RPM,Rommel\n0,1.0,1000,x\n1,2.0,1100,y\n2,3.0,1200,z\n"
    res = parse_csv(text, mapping={"Kanaal 7": "lambda_cmd", "Rommel": ""})
    assert res.cols["lambda_cmd"] == [1.0, 2.0, 3.0] and rep(res, "Kanaal 7")["note"] == "door jou gekozen"
    assert "rommel" not in res.cols and rep(res, "Rommel")["column"] is None
    with pytest.raises(DatalogError):
        parse_csv(text, mapping={"RPM": "../etc"})


def test_time_in_ms_clock_and_hz_fallback():
    assert parse_csv("time (ms),rpm\n1000,1\n1500,2\n2000,3\n").t == [0.0, 0.5, 1.0]
    assert parse_csv("Time,rpm\n12:00:00.0,1\n12:00:00.5,2\n12:00:01,3\n").t == [0.0, 0.5, 1.0]
    with pytest.raises(DatalogError, match="tijdkolom"):
        parse_csv("rpm,boost (kPa)\n1,2\n3,4\n5,6\n")
    res = parse_csv("rpm,boost (kPa)\n1,2\n3,4\n5,6\n", hz=10)
    assert res.t == [0.0, 0.1, 0.2] and any("Hz" in w for w in res.warnings)


def test_non_increasing_time_rows_are_dropped_and_reported():
    res = parse_csv("t,rpm\n0,1\n1,2\n1,3\n0.5,4\n2,5\n")
    assert res.t == [0.0, 1.0, 2.0] and res.dropped_rows == 2 and any("overgeslagen" in w for w in res.warnings)


def test_size_and_shape_caps():
    with pytest.raises(DatalogError, match="te groot"):
        parse_csv(b"t,rpm\n" + b"0,1\n" * (MAX_IMPORT_BYTES // 4 + 10))
    with pytest.raises(DatalogError):
        parse_csv("t,rpm\n0,1\n")
    with pytest.raises(DatalogError, match="kolommen"):
        parse_csv(",".join(f"c{i}" for i in range(70)) + "\n" + (",".join("1" * 70) + "\n") * 3)


def test_saved_import_loads_as_a_normal_log(tmp_path):
    res = parse_csv("Time (s),RPM,Throttle (%)\n0,2000,95\n0.1,2100,96\n0.2,2200,97\n")
    meta = save_import(res, name="andere logger", home=tmp_path, filename="pull.csv", author="agent:x")
    assert meta["source"] == "import" and meta["import"]["by"] == "agent:x" and meta["rows"] == 3
    lg = load_log(meta["id"], tmp_path)
    assert lg.cols["rpm"] == [2000, 2100, 2200] and lg.cols["throttle"] == [95, 96, 97]
    assert "Niet getest op een echte auto." in meta["notes_nl"]


# ---- query / compare ----
def _log(name, boost_add=0.0):
    t, rpm, pedal, boost = [], [], [], []
    for i in range(100):                            # 10 s at 10 Hz; full throttle 2-8 s
        tt = i / 10
        t.append(tt)
        on = 2.0 <= tt <= 8.0
        pedal.append(100.0 if on else 10.0)
        rpm.append(2000 + (tt - 2) * 500 if on else 1500.0)
        boost.append((80.0 + boost_add) if on else 10.0)
    return Log.from_columns(t, {"rpm": rpm, "pedal": pedal, "boost": boost, "iat": [None] * 100}, name=name, log_id=name)


def test_where_parser_only_accepts_simple_conditions():
    assert parse_where("pedal>90 and rpm>=3000") == [("pedal", ">", 90.0), ("rpm", ">=", 3000.0)]
    assert parse_where("boost<1,5") == parse_where("boost < 1.5") == [("boost", "<", 1.5)]
    assert parse_where("rpm>1 && pedal>=2") == [("rpm", ">", 1.0), ("pedal", ">=", 2.0)]
    for bad in ("__import__('os')", "pedal > rpm", "rpm>>3", "x" * 400):
        with pytest.raises(DatalogError):
            parse_where(bad)


def test_query_filters_time_and_downsamples():
    lg = _log("a")
    q = query_log(lg, ["rpm", "boost"], where="pedal>90", max_points=10)
    assert q["matched"] == 61 and q["returned"] <= 10 and q["step"] == 7
    assert q["stats"]["boost"] == {"n": 61, "min": 80.0, "max": 80.0, "mean": 80.0}
    q2 = query_log(lg, ["rpm"], t_from=0, t_to=1)
    assert q2["matched"] == 11 and q2["rows"][0] == [0.0, 1500.0]
    assert query_log(lg)["columns"] == ["rpm", "pedal", "boost"]        # empty iat left out by default
    with pytest.raises(DatalogError):
        query_log(lg, ["nope"])
    with pytest.raises(DatalogError):
        query_log(lg, ["rpm"], where="nope>1")


def test_compare_per_wot_window_and_rpm_bin():
    c = compare_logs(_log("a"), _log("b", boost_add=5.0))
    assert len(c["a"]["wot"]) == 1 and c["a"]["wot"][0]["stats"]["boost"]["mean"] == 80.0
    deltas = {b["delta"] for b in c["bins"] if b["column"] == "boost"}
    assert deltas == {5.0}
    no_wot = Log.from_columns([0, 1, 2], {"rpm": [800, 800, 800], "pedal": [0, 0, 0]}, name="idle", log_id="idle")
    c2 = compare_logs(_log("a"), no_wot)
    assert c2["bins"] == [] and any("vol-gas" in n for n in c2["notes_nl"])
