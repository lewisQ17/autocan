import math

import pytest

from autocan.tune.model import DataType
from autocan.tune.scaling import MAX_LEN, ScaleError, compile_scale


@pytest.mark.parametrize("expr,raw,expected", [
    ("X", 5, 5), ("x", 5, 5), ("X*0.1", 100, 10), ("X*.001", 2500, 2.5), ("(x-35)/2.56", 163, 50),
    ("X/4-48", 400, 52), ("-X", 3, -3), ("2**3", 0, 8), ("X^2", 3, 9), ("2^3^2", 0, 512), ("0x10+X", 1, 17),
    ("1e-3*X", 1000, 1), ("round(X/3, 2)", 10, 3.33), ("abs(X)", -4, 4), ("max(X, 10)", 3, 10), ("min(X,10)", 3, 3),
    ("sqrt(X)", 16, 4), ("pow(X,2)", 5, 25), ("ln(exp(X))", 2, 2), ("log10(X)", 1000, 3), ("floor(X/2)", 5, 2),
    ("ceil(X/2)", 5, 3), ("X % 7", 10, 3), ("2**-1", 0, 0.5), ("+X", 4, 4), ("--X", 4, 4),
])
def test_to_phys(expr, raw, expected):
    assert compile_scale(expr).to_phys(raw) == pytest.approx(expected)


def test_precedence_and_power_is_not_xor():
    s = compile_scale("1+2*3^2")
    assert s.to_phys(0) == 19
    assert compile_scale("-2**2").to_phys(0) == pytest.approx(-4)    # unary minus binds looser than power

@pytest.mark.parametrize("expr", [
    "", "   ", "X+", "(X", "X)", "foo", "X+Y", "__import__('os')", "X.real", "X[0]", "abs()", "abs(1,2)", "round(1,2,3)",
    "sin(X)", "log(X)", "X;1", "X if 1 else 2", "lambda: 1", "'a'", "X == 1", "X<<2", "X & 1", "1e999", "0xFFFFFFFFFFFFFFFFFFFF"
    * 40, "a" * (MAX_LEN + 1), "(" * 60 + "X" + ")" * 60, "+".join(["X"] * 500),
])
def test_refused(expr):
    with pytest.raises(ScaleError):
        compile_scale(expr)


def test_error_messages_are_dutch_sentences():
    with pytest.raises(ScaleError, match="onbekend"):
        compile_scale("Y+1")


def test_custom_variable():
    s = compile_scale("X1*2", variable="X1")
    assert s.to_phys(4) == 8
    with pytest.raises(ScaleError):
        compile_scale("X*2", variable="X1")


@pytest.mark.parametrize("expr,a,b", [
    ("X*0.1", 0.1, 0), ("(X-35)/2.56", 1 / 2.56, -35 / 2.56), ("X/4-48", 0.25, -48), ("2*(X+3)", 2, 6), ("5-X", -1, 5),
    ("X*2*3", 6, 0), ("-X+1", -1, 1), ("pow(2,3)*X", 8, 0), ("X+X", 2, 0),
])
def test_linear_detected_exactly(expr, a, b):
    s = compile_scale(expr)
    assert s.is_linear
    assert s.coefficients == pytest.approx((a, b))


@pytest.mark.parametrize("expr", ["X*X", "X^2", "sqrt(X)", "1/X", "abs(X)", "exp(X)", "X%5"])
def test_nonlinear_detected(expr):
    assert not compile_scale(expr).is_linear


def test_identity_flag():
    assert compile_scale("X").is_identity
    assert not compile_scale("X*2").is_identity


@pytest.mark.parametrize("expr,dtype", [
    ("X*0.1", DataType.U16), ("X/4-48", DataType.U8), ("(X-35)/2.56", DataType.U8), ("0.75*X-48", DataType.S16),
    ("X*0.0234375-48", DataType.U16), ("-X/10", DataType.S16),
])
def test_linear_roundtrip_every_raw_value(expr, dtype):
    from autocan.tune.scaling import raw_range
    lo, hi = raw_range(dtype)
    s = compile_scale(expr, dtype)
    for raw in range(int(lo), int(hi) + 1, 7 if hi > 300 else 1):
        assert s.to_raw(s.to_phys(raw)) == pytest.approx(raw, abs=1e-6)


def test_linear_zero_slope_not_invertible():
    s = compile_scale("X*0+5")
    with pytest.raises(ScaleError, match="omkeerbaar"):
        s.to_raw(5)


def test_constant_expression_not_invertible():
    with pytest.raises(ScaleError):
        compile_scale("5").to_raw(5)


@pytest.mark.parametrize("expr,dtype", [
    ("sqrt(X)", DataType.U16), ("X*X/1000", DataType.U16), ("1000/(X+1)", DataType.U16), ("exp(X/100)", DataType.U16),
    ("ln(X+1)*10", DataType.U16), ("X^3/1e6", DataType.S16),
])
def test_nonlinear_roundtrip(expr, dtype):
    s = compile_scale(expr, dtype)
    for raw in (1, 2, 17, 100, 255, 1000, 5000, 30000):
        if dtype is DataType.S16 and raw > 32767:
            continue
        try:
            phys = s.to_phys(raw)
        except ScaleError:
            continue
        got = s.to_raw(phys)
        assert got == pytest.approx(raw, rel=1e-6, abs=1e-6)


def test_nonmonotonic_refused():
    s = compile_scale("(X-100)^2", DataType.U16)
    with pytest.raises(ScaleError, match="eenduidig"):
        s.to_raw(4)


def test_abs_over_signed_range_refused():
    with pytest.raises(ScaleError):
        compile_scale("abs(X)", DataType.S16).to_raw(5)


def test_nonlinear_out_of_reach():
    s = compile_scale("sqrt(X)", DataType.U8)
    with pytest.raises(ScaleError, match="buiten"):
        s.to_raw(100)


def test_to_phys_domain_error_is_scale_error():
    with pytest.raises(ScaleError):
        compile_scale("sqrt(X)").to_phys(-1)
    with pytest.raises(ScaleError):
        compile_scale("1/X").to_phys(0)
    with pytest.raises(ScaleError):
        compile_scale("(-8)^0.5").to_phys(0)           # never a complex number
    with pytest.raises(ScaleError):
        compile_scale("10^1000").to_phys(0)


def test_to_raw_rejects_non_finite():
    s = compile_scale("X*2")
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(ScaleError):
            s.to_raw(bad)


def test_float_dtype_wide_range_inverse():
    s = compile_scale("X*X*X", DataType.F32)
    assert s.to_raw(27.0) == pytest.approx(3.0, rel=1e-9)
    assert s.to_raw(-8.0) == pytest.approx(-2.0, rel=1e-9)


def test_dtype_override_in_to_raw():
    s = compile_scale("sqrt(X)")
    assert s.to_raw(4, DataType.U8) == pytest.approx(16)


def test_compile_cache_returns_independent_scales():
    a = compile_scale("sqrt(X)", DataType.U8)
    b = compile_scale("sqrt(X)", DataType.U16)
    assert a.dtype is DataType.U8 and b.dtype is DataType.U16
