import pytest

from autocan.service.roles import CRITICAL_ROLES, ROLES, is_critical_role, role_of


def ecu(name, tx=0x18DA40F1, ext=True, f197=None):
    e = {"key": f"{tx:X}", "tx_id": tx, "rx_id": None, "extended": ext, "bus": 0, "name": name, "identification": []}
    if f197:
        e["identification"].append({"did": 0xF197, "name": "n", "value": f197})
    return e


def test_constants():
    assert CRITICAL_ROLES == frozenset({"ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera"})
    assert set(CRITICAL_ROLES) <= set(ROLES) and "other" in ROLES


@pytest.mark.parametrize("name,role", [
    ("ABS ESC", "abs"), ("PARK BRAKE", "epb"), ("EPB", "epb"), ("STEERING ANGLE SENSOR", "sas"),
    ("POWER STEERING EPS", "eps"), ("AIRBAG ORC", "orc"), ("RADAR ACC", "radar"), ("FORWARD CAMERA", "camera"),
    ("BODY COMPUTER", "bcm"), ("INSTRUMENT CLUSTER", "ipc"), ("RF HUB", "rfhub"), ("SECURITY GATEWAY", "sgw"),
    ("IMMOBILIZER", "immo"), ("KEYLESS ENTRY", "keyless"), ("TPMS", "tpms"), ("HVAC", "hvac"), ("RADIO", "radio"),
    ("DOOR LEFT", "door"), ("SEAT DRIVER", "seat"), ("TRANSMISSION", "tcm"), ("ENGINE MM10JA", "ecm"),
])
def test_role_by_name(name, role):
    assert role_of(ecu(name, f197=name)) == role


def test_obd_addresses_default():
    assert role_of(ecu("Module 7E0", tx=0x7E0, ext=False)) == "ecm"
    assert role_of(ecu("Module 7E1", tx=0x7E1, ext=False)) == "tcm"
    assert role_of(ecu("TRANSMISSION", tx=0x7E0, ext=False)) == "tcm"     # name wins
    assert role_of(ecu("Module 18DA10F1", tx=0x18DA10F1)) == "ecm"


def test_unknown_is_none_and_fails_closed():
    assert role_of(ecu("Module 18DA77F1", tx=0x18DA77F1)) is None
    assert role_of(None) is None
    assert is_critical_role(None) is True
    assert is_critical_role("abs") is True and is_critical_role("bcm") is False
