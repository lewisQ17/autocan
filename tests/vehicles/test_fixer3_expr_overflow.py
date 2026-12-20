"""v3 fixer: a formula that overflows is an ExprError (400 / 'onbekend'), never a 500 or a dead poller."""
import pytest

from autocan.vehicles.commands import Command, Signal
from autocan.vehicles.expr import ExprError, compile_expr

HUGE = "0x" + "f" * 280
INF_INT = "int(" + "*".join(["0x" + "f" * 65] * 4) + ")"


def test_a_hex_literal_beyond_float_range_is_refused_at_compile_time():
    with pytest.raises(ExprError):
        compile_expr(HUGE)


@pytest.mark.parametrize("text", [INF_INT, "signed16(" + "*".join(["0x" + "f" * 65] * 4) + ")",
                                  "round(A, " + "*".join(["0x" + "f" * 65] * 4) + ")"])
def test_overflow_during_evaluation_is_an_exprerror(text):
    c = compile_expr(text)
    with pytest.raises(ExprError):
        c.evaluate(bytes([5]))


def test_poller_publish_survives_a_signal_that_raises(monkeypatch):
    import logging
    from autocan.vehicles import poller as pl

    class Boom:
        key = "mfr.boom"
        unit = ""
        label_nl = "x"
        name = "x"

        def decode(self, *_a):
            raise OverflowError("cannot convert float infinity to integer")

    published = []

    class Good(Boom):
        key = "mfr.good"

        def decode(self, *_a):
            return type("D", (), {"ok": True, "value": 1.0, "unit": ""})()

    class Cmd:
        signals = [Boom(), Good()]

        def response_data(self, payload):
            return payload

    bus = type("Bus", (), {"publish": lambda self, *a: published.append(a[0])})()
    p = pl.MfrPoller.__new__(pl.MfrPoller)
    p._bus = bus
    p._publish(Cmd(), b"\x01")
    assert published == ["mfr.good"]


@pytest.mark.parametrize("n", [5, 8, 20, 40])
def test_nesting_up_to_the_documented_depth_compiles(n):
    c = compile_expr("(" * n + "A+B" + ")" * n)
    assert c.evaluate(bytes([3, 4])) == 7.0


def test_a_real_torque_style_formula_with_many_parentheses():
    c = compile_expr("(((((A+B)*2)+C)*3)+D)")
    assert c.evaluate(bytes([1, 2, 3, 4])) == ((((1 + 2) * 2) + 3) * 3) + 4


def test_nesting_beyond_the_limit_and_hostile_depth_are_still_refused():
    with pytest.raises(ExprError):
        compile_expr("(" * 41 + "A" + ")" * 41)
    with pytest.raises(ExprError):
        compile_expr("-" * 100 + "A")
