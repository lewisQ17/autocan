"""Pure editing operations (autocan/tune/pro/editor.py). Synthetic numbers only; nothing about a real ECU."""
import pytest

from autocan.tune.pro import editor as ed


def m34():
    return [[float(r * 10 + c) for c in range(4)] for r in range(3)]


def test_rect_validation():
    m = m34()
    assert ed.make_rect(m, None) == ed.Rect(0, 0, 2, 3)
    assert ed.make_rect(m, {"r0": 2, "c0": 3, "r1": 0, "c1": 1}) == ed.Rect(0, 1, 2, 3)
    for bad in ({"r0": 0}, {"r0": 0, "c0": 0, "r1": 3, "c1": 0}, {"r0": -1, "c0": 0, "r1": 0, "c1": 0},
                {"r0": 0.5, "c0": 0, "r1": 0, "c1": 0}):
        with pytest.raises(ed.EditorError):
            ed.make_rect(m, bad)


def test_set_add_multiply_pct_only_in_selection():
    m = m34()
    sel = {"r0": 1, "c0": 1, "r1": 2, "c1": 2}
    assert ed.run_op(m, "set", sel, {"value": 5})[1][1:3] == [5.0, 5.0]
    assert ed.run_op(m, "add", sel, {"value": 1.5})[2][2] == 23.5
    assert ed.run_op(m, "multiply", sel, {"value": 2})[1][1] == 22.0
    out = ed.run_op(m, "add_pct", sel, {"value": 10})
    assert out[1][1] == pytest.approx(12.1) and out[0][0] == 0.0 and out[1][0] == 10.0
    assert m == m34()                                   # input never mutated
    with pytest.raises(ed.EditorError):
        ed.run_op(m, "add_pct", None, {"value": -100})
    with pytest.raises(ed.EditorError):
        ed.run_op(m, "set", None, {"value": "x"})
    with pytest.raises(ed.EditorError):
        ed.run_op(m, "set", None, {"value": float("nan")})
    with pytest.raises(ed.EditorError):
        ed.run_op(m, "nope", None, {})


def test_fill_directions():
    m = m34()
    assert ed.run_op(m, "fill", None, {"direction": "down"})[2] == m[0]
    assert ed.run_op(m, "fill", None, {"direction": "up"})[0] == m[2]
    assert [r[3] for r in ed.run_op(m, "fill", None, {"direction": "right"})] == [0.0, 10.0, 20.0]
    with pytest.raises(ed.EditorError):
        ed.run_op(m, "fill", None, {"direction": "sideways"})


def test_interpolate_rows_cols_bilinear():
    m = [[0.0, 99.0, 99.0, 30.0], [10.0, 99.0, 99.0, 70.0], [5.0, 99.0, 99.0, 5.0]]
    r = ed.run_op(m, "interp_rows", None, {})
    assert r[0] == [0.0, 10.0, 20.0, 30.0] and r[1] == pytest.approx([10.0, 30.0, 50.0, 70.0])
    c = ed.run_op([[0.0, 1.0], [99.0, 99.0], [100.0, 5.0]], "interp_cols", None, {})
    assert [row[0] for row in c] == [0.0, 50.0, 100.0]
    bil = [[0.0, 0, 0, 10.0], [0, 0, 0, 0], [0, 0, 0, 0], [20.0, 0, 0, 30.0]]
    out = ed.run_op(bil, "interp_bilinear", None, {})
    assert out[0][0] == 0 and out[0][3] == 10 and out[3][0] == 20 and out[3][3] == 30
    assert out[1][1] == pytest.approx(0 * (4 / 9) + 10 * (2 / 9) + 20 * (2 / 9) + 30 * (1 / 9))
    with pytest.raises(ed.EditorError):
        ed.run_op(m, "interp_rows", {"r0": 0, "c0": 0, "r1": 0, "c1": 1}, {})


def test_interpolation_uses_axis_values_when_asked_and_monotonic():
    m = [[0.0, 0.0, 0.0, 100.0]]
    x = [0.0, 1.0, 2.0, 10.0]
    out = ed.run_op(m, "interp_rows", None, {"use_axis": True}, x=x)
    assert out[0] == pytest.approx([0.0, 10.0, 20.0, 100.0])
    flat = ed.run_op(m, "interp_rows", None, {"use_axis": True}, x=[0, 5, 5, 9])   # not monotonic -> index spacing
    assert flat[0] == pytest.approx([0.0, 100 / 3, 200 / 3, 100.0])


def test_smooth_changes_only_selection_and_reduces_spike():
    m = [[10.0] * 5 for _ in range(5)]
    m[2][2] = 100.0
    out = ed.run_op(m, "smooth", {"r0": 1, "c0": 1, "r1": 3, "c1": 3}, {"kernel": "binomial3"})
    assert out[2][2] < 100.0 and out[0][0] == 10.0 and out[4][4] == 10.0
    # [1,2,1] x [1,2,1] kernel: centre weight 4/16 of spike plus the rest of 10 s
    assert out[2][2] == pytest.approx(10 + 90 * 4 / 16)
    assert ed.run_op(m, "smooth", None, {"strength": 0})[2][2] == 100.0
    for bad in ({"kernel": "x"}, {"iterations": 0}, {"iterations": 21}, {"strength": 2}):
        with pytest.raises(ed.EditorError):
            ed.run_op(m, "smooth", None, bad)


def test_smooth_constant_stays_constant_at_edges():
    m = [[7.0] * 3 for _ in range(3)]
    assert ed.run_op(m, "smooth", None, {"kernel": "binomial5", "iterations": 3}) == m


def test_tsv_roundtrip_and_excel_variants():
    m = m34()
    rect = ed.make_rect(m, {"r0": 0, "c0": 1, "r1": 1, "c1": 2})
    assert ed.to_tsv(m, rect) == "1\t2\n11\t12"
    assert ed.parse_tsv("1,5\t2,25 \r\n3\t4%\r\n") == [[1.5, 2.25], [3.0, 4.0]]
    out = ed.run_op(m, "paste", {"r0": 1, "c0": 2, "r1": 1, "c1": 2}, {"text": "100\t200\n300\t400"})
    assert out[1][2:] == [100.0, 200.0] and out[2][2:] == [300.0, 400.0]
    for bad in ("", "a\tb", "1\t2\n3", "1\t\t3"):
        with pytest.raises(ed.EditorError):
            ed.parse_tsv(bad)
    with pytest.raises(ed.EditorError):
        ed.run_op(m, "paste", None, {"row": 2, "col": 3, "text": "1\t2"})      # does not fit


def test_session_undo_redo_pack_and_editset():
    a, b = m34(), [[1.0, 2.0], [3.0, 4.0]]
    s = ed.EditorSession(id="x", image="i", def_id="d", tables={
        "A": ed.TableState("A", a, ed.deep(a)), "B": ed.TableState("B", b, ed.deep(b)),
        "RO": ed.TableState("RO", b, ed.deep(b), editable=False, reason="Alleen lezen")})
    assert s.apply_op("A", "add", {"r0": 0, "c0": 0, "r1": 0, "c1": 1}, {"value": 1}) == [("A", 0, 0), ("A", 0, 1)]
    assert s.apply_op("A", "add", None, {"value": 0}) == []            # no-op: no history entry
    assert len(s.undo) == 1
    ch = s.apply_pack_op(["A", "B"], "multiply", None, {"value": 2})
    assert {t for t, _, _ in ch} == {"A", "B"} and len(s.undo) == 2
    with pytest.raises(ed.EditorError):
        s.apply_pack_op(["A", "RO"], "multiply", None, {"value": 2})   # all or nothing
    assert s.tables["B"].values[0][0] == 2.0 and s.tables["A"].values[0][0] == pytest.approx(2.0)
    with pytest.raises(ed.EditorError):
        s.apply_op("RO", "set", None, {"value": 1})
    assert s.do_undo() and s.tables["B"].values == b
    assert s.do_redo() and s.tables["B"].values[0][0] == 2.0
    assert s.do_undo() and s.do_undo() and not s.do_undo() and s.tables["A"].values == a
    es = s.to_editset(note="n")
    assert es.edits == [] and es.author == "mens"
    s.apply_op("A", "set", {"r0": 2, "c0": 3, "r1": 2, "c1": 3}, {"value": 99})
    es = s.to_editset(reason="r")
    assert [(e.table, e.row, e.col, e.value, e.reason) for e in es.edits] == [("A", 2, 3, 99.0, "r")]
    assert s.do_undo() is True and s.do_redo() is True
    s.reset()
    assert s.to_editset().edits == [] and s.do_undo()                   # reset is itself undoable


def test_history_is_capped():
    s = ed.EditorSession(id="x", image="i", def_id="d", tables={"A": ed.TableState("A", [[0.0]], [[0.0]])})
    for i in range(ed.MAX_HISTORY + 20):
        s.apply_op("A", "add", None, {"value": 1})
    assert len(s.undo) == ed.MAX_HISTORY


def test_compare_delta_pct_and_zero_reference():
    res = ed.compare_matrices([("stock", [[100.0, 0.0]]), ("s1", [[110.0, 5.0]]), ("s2", [[90.0, 0.0]])])
    assert res["items"][1]["delta_pct"] == [[pytest.approx(10.0), None]]
    assert res["items"][1]["delta_abs"][0][1] == 5.0 and res["items"][1]["changed_cells"] == 2
    assert res["items"][2]["min_pct"] == pytest.approx(-10.0) and res["items"][0]["changed_cells"] == 0
    assert ed.compare_matrices([("a", [[1.0]]), ("b", [[2.0]])], ref=1)["items"][0]["delta_pct"] == [[-50.0]]
    with pytest.raises(ed.EditorError):
        ed.compare_matrices([("a", [[1.0]]), ("b", [[1.0, 2.0]])])
    with pytest.raises(ed.EditorError):
        ed.compare_matrices([])


def test_axis_editability_follows_the_definition_and_validation():
    from autocan.tune.model import Axis, DataType, TableDef
    t = TableDef("T", 0, 1, 2, x_axis=Axis("rpm", address=0x10, count=2, dtype=DataType.U16),
                 y_axis=Axis("last", values=[1.0]))
    ok, why = ed.axis_edit_allowed(t, "x")
    assert ok is False and "omkeerbaar" in why                         # not marked editable by a definition loader
    t.x_axis.editable = True
    assert ed.axis_edit_allowed(t, "x") == (True, "")
    ok, why = ed.axis_edit_allowed(t, "y")
    assert ok is False and "vaste waarden" in why
    assert ed.axis_edit_allowed(TableDef("U", 0, 1, 2), "y")[0] is False
    assert ed.validate_axis([1, 2, 3]) == [] and ed.validate_axis([1, 3, 2]) and ed.validate_axis([1])
