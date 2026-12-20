"""Addressing (OBDb shorthand, Torque headers) and the hand-written expression language."""
import pytest

from autocan.vehicles.addressing import AddressError, resolve_obdb, resolve_text
from autocan.vehicles.expr import ExprError, compile_expr


def test_11bit_default_reply_is_request_plus_8():
    a = resolve_obdb("7E0")
    assert (a.tx_id, a.rx_id, a.extended) == (0x7E0, 0x7E8, False)


def test_11bit_explicit_reply():
    a = resolve_obdb("6B4", "694")        # OBDb Alfa-Romeo HVBAT SOC (22 D410)
    assert (a.tx_id, a.rx_id) == (0x6B4, 0x694)


def test_29bit_shorthand_da18_is_18da18f1_with_reply_18daf118():
    """docs/research/datasources.md: `DA18` + `rax 18` = 18DA18F1 / 18DAF118 (OBDb Alfa-Romeo, ECU 18)."""
    a = resolve_obdb("DA18", "18")
    assert a.extended and a.tx_id == 0x18DA18F1 and a.rx_id == 0x18DAF118 and not a.functional


def test_29bit_shorthand_without_rax_derives_the_reply():
    assert resolve_obdb("DA10").rx_id == 0x18DAF110


def test_db33_is_functional():
    a = resolve_obdb("DB33")
    assert a.tx_id == 0x18DB33F1 and a.rx_id is None and a.functional


def test_29bit_priority_and_tester_overrides():
    a = resolve_obdb("DA10", "10", pri="1C", tst="F2")
    assert a.tx_id == 0x1CDA10F2 and a.rx_id == 0x1CDAF210


def test_29bit_long_reply_forms():
    assert resolve_obdb("DA10", "DAF110").rx_id == 0x18DAF110          # up to six digits: low part under the priority
    assert resolve_obdb("DA10", "1CDAF110").rx_id == 0x1CDAF110        # eight digits: the whole id


def test_eax_is_refused_not_guessed():
    with pytest.raises(AddressError):
        resolve_obdb("7E0", eax="12")


@pytest.mark.parametrize("bad", ["", "ZZZ", "12", "123456789"])
def test_bad_headers_raise_dutch(bad):
    with pytest.raises(AddressError) as e:
        resolve_obdb(bad)
    assert str(e.value)


def test_torque_headers():
    assert resolve_text("7E0").tx_id == 0x7E0
    a = resolve_text("DA10F1")                                         # Car Scanner / Torque write 29-bit as six digits
    assert a.tx_id == 0x18DA10F1 and a.rx_id == 0x18DAF110
    with pytest.raises(AddressError) as e:
        resolve_text("TCM")
    assert "naam" in str(e.value)


# ---- expressions -------------------------------------------------------------------------------
def ev(text, data=b"", answer=None):
    return compile_expr(text).evaluate(data, answer)


def test_rpm_formula():
    assert ev("(A*256+B)/4", bytes([0x0F, 0x20])) == 968.0             # OBDb test case: 41 0C 0F 20 -> 968 rpm


def test_atf_formula_from_forum_pid():
    assert ev("A-40", bytes([0x5A])) == 50.0                           # 22 04FE: A-40 degrees C (giuliaforums, same as OBDb)


def test_dpf_formula_from_car_scanner_list():
    assert ev("((A*256)+B)*1000/65535", bytes([0xFF, 0xFF])) == pytest.approx(1000.0)


def test_byte_ranges_letters_and_answer_indexes():
    assert ev("[A:B]/512", bytes([0x80, 0x00])) == 64.0
    # WiCAN-style [B4:B5]: answer bytes counted from the service byte (B0 = 0x62), so B3 is the same byte as A for a 2-byte DID
    assert ev("[B4:B5]/512", b"", bytes([0x62, 0xD4, 0x10, 0x00, 0x80, 0x00])) == 64.0
    assert ev("[B3]", b"", bytes([0x62, 0xD4, 0x10, 0x07])) == 7.0


def test_operators_precedence_and_unary():
    assert ev("2+3*4") == 14 and ev("(2+3)*4") == 20 and ev("-A", bytes([5])) == -5
    assert ev("A&0x0F", bytes([0xAB])) == 11 and ev("(A>>4)&1", bytes([0x10])) == 1 and ev("A|B", bytes([1, 2])) == 3
    assert ev("max(A,B)", bytes([3, 9])) == 9 and ev("abs(A-10)", bytes([4])) == 6 and ev("round(A/3,1)", bytes([10])) == 3.3
    assert ev("signed8(A)", bytes([0xFF])) == -1 and ev("signed16([A:B])", bytes([0xFF, 0xFE])) == -2


@pytest.mark.parametrize("text", [
    "__import__('os')", "A.real", "open('x')", "A if B else C", "lambda: 1", "A; B", "x", "eval(A)", "A[0]", "{A:7}", "LOOKUP(A)",
    "[220011]", "A**2", "1e9999", "", "   ", "(" * 100 + "A" + ")" * 100, "A+" * 300 + "A",
])
def test_refused_at_compile_time(text):
    with pytest.raises(ExprError) as e:
        compile_expr(text)
    assert str(e.value)


def test_runtime_errors_are_exprerror():
    with pytest.raises(ExprError):
        ev("A/0", bytes([1]))
    with pytest.raises(ExprError):
        ev("C", bytes([1]))                                            # byte missing in a short answer
    with pytest.raises(ExprError):
        ev("A&0.5", bytes([1]))
    with pytest.raises(ExprError):
        ev("[B9]", b"", b"\x62")


def test_no_python_attribute_access_possible():
    for evil in ("A.__class__", "().__class__", "A.b", "[A:B].x"):
        with pytest.raises(ExprError):
            compile_expr(evil)
