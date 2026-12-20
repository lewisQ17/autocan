import pytest

from autocan.tune.pro import discover as D
from autocan.tune.pro import dyno, firsttest
from autocan.tune.pro.checksum_vwflash_ecm3 import *  # noqa: F401,F403
from autocan.tune.pro import checksum_vwflash_ecm3 as ecm3


def test_fmt_num_plain_notation():
    for v in (1.234e-05, 2.5e7, 0.5, -3.0):
        s = D._fmt_num(v)
        assert "e" not in s.lower()
        assert abs(float(s) - v) <= abs(v) * 1e-5 + 1e-12


def test_ecm3_junk_rows_dropped():
    for name in dir(ecm3):
        t = getattr(ecm3, name)
        if isinstance(t, dict) and t and all(isinstance(v, tuple) and len(v) == 3 for v in t.values()):
            assert all(0 <= v[0] <= v[1] for v in t.values())


def test_agent_gate_blocks_critical_and_budget():
    dm = D.DiscoverManager.__new__(D.DiscoverManager)
    with pytest.raises(D.Blocked):
        dm._agent_gate({"key": "x"}, True, "agent", 1)
    dm._agent_gate({"key": "x"}, True, "mens", 64)
    for _ in range(4):
        dm._agent_gate({"key": "y"}, False, "agent", 64)
    with pytest.raises(D.Blocked):
        dm._agent_gate({"key": "y"}, False, "agent", 1)


def test_dyno_decimal_comma_semicolon_csv():
    csv = "RPM;Power (kW);Torque (Nm)\n" + "\n".join(f"{3000 + i * 100},5;{100 + i},5;{300 - i},5" for i in range(12))
    out = dyno.parse_sheet(csv.encode())
    assert out
