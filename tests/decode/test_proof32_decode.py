"""v3.2 proof tests for the decoder (simulator only).

D13: the automatic decoder is READ/TANG-style bit-flip segmentation plus a correlation against OBD/known signals. It is NOT the
CAN-D method (patent US 11780389, docs/research/datasources.md and features-level notes: implement READ/TANG, do not copy the CAN-D
pipeline). The checks below pin the properties that separate the two: meaning only ever comes from a live OBD/known signal (never
from a learned model or from the data alone), unknown stays unknown, and no machine-learning/CAN-D code is used.
D10: the plain-Dutch note when a Security Gateway hides the traffic never says the car is silent."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from sim_capture import capture

from autocan.decode import correlate, texts
from autocan.decode.engine import Engine
from autocan.decode.fingerprint import DbcCatalog
from autocan.kb import pids
from autocan.session import derived

DECODE_DIR = Path(correlate.__file__).parent


def test_d13_every_reference_is_an_obd_pid_or_a_derived_known_signal():
    obd_keys = {p.key for p in pids.all()}
    derived_src = Path(derived.__file__).read_text()
    for key, ref in correlate.REFERENCES.items():
        if key.startswith("afgeleid."):
            assert f'_pub("{key.split(".", 1)[1]}"' in derived_src, f"{key} is not a signal that session/derived.py publishes"
        else:
            assert key in obd_keys, f"{key} is not a standard OBD PID (kb/pids.py)"
        assert ref.unit and ref.label_nl


def test_d13_unknown_reference_keys_are_ignored_not_used():
    series = [(float(t), float(t % 7)) for t in range(60)]
    assert correlate.reference_bins({"madeup": series, "dbc.EPS_1.STEERING_ANGLE": series}) == {}
    assert correlate.best_match(series, {"madeup": series}) is None


def test_d13_a_clean_physical_looking_field_that_follows_no_obd_value_stays_unnamed():
    import math
    t = [float(i) for i in range(80)]
    field = [(x, 1000.0 + 300.0 * math.sin(x / 3.7)) for x in t]            # a perfectly clean signal ...
    speed = [(x, 60.0 + 40.0 * math.sin(x / 11.0 + 1.3)) for x in t]        # ... that has nothing to do with these OBD values
    rpm = [(x, 2000.0 + 900.0 * math.cos(x / 5.3)) for x in t]
    assert correlate.best_match(field, {"speed": speed, "rpm": rpm}) is None
    # the same field, scaled copy of speed: now it IS named, with the fitted scale/offset
    follow = [(x, v * 12.5 + 7.0) for x, v in speed]
    m = correlate.best_match(follow, {"speed": speed, "rpm": rpm})
    assert m is not None and m.key == "speed" and m.scale == pytest.approx(1 / 12.5, rel=1e-3)


@pytest.fixture(scope="module")
def blind_engine_without_refs() -> Engine:
    e = Engine(DbcCatalog([]))
    for frames, _refs in capture(45.0):
        e.process(frames, None, None)               # no OBD values at all
    for st in e.ids.values():
        st.next_analyse = 0.0
    e.process([], None, None)
    return e


def test_d13_without_obd_values_the_decoder_segments_but_names_nothing(blind_engine_without_refs):
    results = [r for st in blind_engine_without_refs.ids.values() for r in [blind_engine_without_refs._render(st)]]
    found = [r for r in results if r["category"] == "gevonden"]
    assert len(found) >= 5, "segmentation (READ/TANG style) still finds fields without any reference"
    for r in found:
        for f in r["fields"]:
            assert f["matched_signal"] is None, (r["id"], f)
            assert f["unit"] in (None, ""), (r["id"], f)               # no unit, no scale invented from the data alone
            assert f["scale"] == 1.0 and f["offset"] == 0.0, (r["id"], f)


def test_d13_with_obd_values_only_obd_signals_are_ever_named():
    e = Engine(DbcCatalog([]))
    for frames, refs in capture(60.0):
        e.process(frames, refs, None)
    names = {f["matched_signal"] for st in e.ids.values() for f in e._render(st)["fields"] if f["matched_signal"]}
    assert names, "the simulator drives, so some fields follow an OBD value"
    assert names <= set(correlate.REFERENCES), names


def test_d13_no_machine_learning_and_no_can_d_pipeline_in_the_decoder():
    banned = re.compile(r"^\s*(?:import|from)\s+(numpy|scipy|sklearn|torch|tensorflow|pandas|keras|xgboost|can_d|cand)\b", re.M)
    for path in sorted(DECODE_DIR.glob("*.py")):
        assert not banned.search(path.read_text()), f"{path.name} imports a learning library"
    seg = (DECODE_DIR / "segment.py").read_text()
    assert "READ" in seg and "TANG" in seg and "CAN-D pipeline is deliberately not used" in seg and "11780389" in seg
    # the segmentation works from bit-flip statistics, not from a trained model: no fitted weights, no model files
    assert not list(DECODE_DIR.glob("*.pkl")) and not list(DECODE_DIR.glob("*.onnx")) and not list(DECODE_DIR.glob("*.pt"))


def test_d10_gateway_notes_explain_plainly_and_never_call_the_car_silent():
    unknown = texts.gateway_note(0, 30.0, "onbekend", True)
    likely = texts.gateway_note(0, 30.0, "waarschijnlijk", True)
    present = texts.gateway_note(0, 30.0, "aanwezig", True)
    for note in (unknown, likely, present):
        assert "Security Gateway" in note and "Foutcodes en standaardwaarden blijven gewoon werken" in note
        assert "Dat wil niet zeggen dat de auto zelf stil is" in note or "niet zeggen dat de auto zelf stil is" in note
        stripped = note.replace("Dat wil niet zeggen dat de auto zelf stil is", "")
        assert not re.search(r"auto is stil|auto is dood|geen verkeer in de auto", stripped, re.I)
    assert "waarschijnlijk" in likely and "waarschijnlijk" in present
    assert texts.gateway_note(120, 30.0, "aanwezig", True) is None            # traffic is coming in: no note
    assert "monitor staat uit" in texts.gateway_note(0, 30.0, "aanwezig", False)
