"""Names of the open signal lists -> what they are about. The names below are real names of those lists."""
import pytest

from autocan.v9.health import read
from autocan.v9.health.read import role_of

EV = [("HV battery module 001 voltage", "volts", None, ("cell", "1")), ("HV battery module 15 cell 3 voltage", "volts", None, ("cell", "15.3")),
      ("HV battery cell voltage, #37", "volts", None, ("cell", "37")), ("Cell 49 voltage", "volts", None, ("cell", "49")),
      ("Individual cell voltage A33", "millivolts", None, ("cell", "A33")), ("Hybrid battery block 5 average voltage", "volts", None, ("cell", "5")),
      ("Battery cell voltage no. 74", "volts", None, ("cell", "74")), ("Maximum cell voltage", "volts", None, ("cell_max", "")),
      ("HV battery cell voltage, minimum", "volts", None, ("cell_min", "")), ("Lowest voltage cell value", "volts", None, ("cell_min", "")),
      ("HV battery current", "amps", "tractionBatteryCurrent", ("pack_a", "")), ("HV battery health", "percent", "stateOfHealth", ("soh", "")),
      ("HV battery charge", "percent", "stateOfCharge", ("soc", "")), ("HV battery temperature, module 2", "celsius", None, ("temp", "2")),
      ("Battery module temperature sensor 3", "celsius", None, ("temp", "3")), ("HV battery minimum temperature", "celsius", None, ("temp_min", ""))]
NOT_EV = [("Aux battery state of health", "percent", "stateOfHealth"), ("12V battery cell 1", "volts", None), ("48V battery cell 05 voltage", "millivolts", None),
          ("Pack 3 lowest voltage cell value", "volts", None), ("Cell voltage sum", "volts", None), ("Cell 32 state of health flag", "scalar", None),
          ("Control module voltage", "volts", None), ("HV battery cell voltage min, ID", "scalar", None), ("Battery inlet temperature", "celsius", None),
          ("Lithium-ion starter battery voltage cell 3", "volts", None), ("Pack 10 highest temperature cell number", "scalar", None)]


@pytest.mark.parametrize("name,unit,metric,want", EV)
def test_battery_names(name, unit, metric, want):
    f = role_of("ev", name, unit, metric)
    assert f and (f.role, f.no) == want


@pytest.mark.parametrize("name,unit,metric", NOT_EV)
def test_names_that_are_not_about_the_drive_battery(name, unit, metric):
    assert role_of("ev", name, unit, metric) is None


@pytest.mark.parametrize("name,unit,want", [
    ("Diesel particulate filter soot mass, measured", "unknown", "soot_mass"), ("Soot mass calculated", "unknown", "soot_calc"), ("Diesel particulate filter soot filling", "percent", "soot_pct"),
    ("Diesel particulate filter charge limit for service regeneration", "unknown", "soot_limit"), ("Distance since last DPF regeneration", "kilometers", "since_km"),
    ("Distance since last complete regeneration", "miles", "since_km"), ("Average mileage for the last 10 regenerations", "kilometers", "avg_km"),
    ("Diesel particulate filter regen active", "offon", "active"), ("Diesel particulate filter regeneration state", "offon", "active"),
    ("Diesel particulate filter statistics number of interrupted regenerations", "scalar", "interrupted"), ("Diesel exhaust fluid level", "percent", "adblue_pct"),
    ("Vehicle mileage remaining before filling the tank with urea solution", "kilometers", "adblue_km"), ("Diesel particulate filter differential pressure", "kilopascal", "dp_kpa"),
    ("Diesel particulate filter regeneration status", "scalar", None), ("Service regeneration status", "scalar", None), ("Motor regenerative brake torque, requested", "kilowatts", None),
    ("Gasoline particulate filter soot load calculated", "percent", None), ("Particulate matter sensor soot accumulation", "percent", None),
    ("Odometer at last DPF regeneration", "kilometers", None), ("Fuel consumption since last DPF regeneration", "liters", None)])
def test_filter_names(name, unit, want):
    f = role_of("dpf", name, unit)
    assert (f.role if f else None) == want


def test_the_filter_of_a_petrol_car_uses_its_own_names():
    assert role_of("dpf", "Gasoline particulate filter soot load calculated", "percent", gas=True).role == "soot_pct"


@pytest.mark.parametrize("name,unit,want", [
    ("Misfires, cylinder 4", "scalar", ("misfire", "4")), ("Misfires per 1000 revolutions, cylinder 3", "scalar", ("misfire", "3")), ("Cylinder 2 misfire count", "scalar", ("misfire", "2")),
    ("Injection quantity deviation cylinder 2", "unknown", ("correction", "2")), ("Balance rate, cylinder 6", "scalar", ("correction", "6")),
    ("Cylinder 1 fuel balance correction", "scalar", ("correction", "1")), ("Injector correction factor 3", "scalar", ("correction", "3")),
    ("Ignition correction, cylinder 1", "degrees", None), ("Misfire acceleration, cylinder 1", "scalar", None), ("Misfire monitor status", "offon", None),
    ("Cylinder head temperature, sensor 2", "celsius", None)])
def test_cylinder_names(name, unit, want):
    f = role_of("cyl", name, unit)
    assert ((f.role, f.no) if f else None) == want


def test_lists_that_contradict_each_other_give_no_number():
    def val(x, sure=False):
        return read.Value(read.Found("cell", "1"), x, "V", 0.001, "n", sure)
    assert read.numbered([val(3.70), val(3.71)], "cell", 0.06)["1"].value == 3.70
    assert read.numbered([val(3.70), val(4.10)], "cell", 0.06) == {}
    assert read.numbered([val(3.70), val(4.10, True)], "cell", 0.06)["1"].value == 4.10        # the list made for this model wins


def test_standard_composed_values():
    # 8B: status, trigger and distance are there; burning now, trigger 0x80, 412 km between two burns
    assert read.decode_standard(0x8B, bytes([0x51, 0x01, 0x80, 0, 0, 0x01, 0x9C])) == {"active": 1, "soot_pct": 50.2, "avg_km": 412}
    assert read.decode_standard(0x8B, bytes([0x00, 0x01, 0x80, 0, 0, 1, 0x9C])) == {}               # nothing of it is there on this car
    assert read.decode_standard(0x9A, bytes([0x06, 0, 0x58, 0x00, 0xFF, 0x9C])) == {"pack_v": 352.0, "pack_a": -10.0}
    assert read.decode_standard(0x7A, bytes([0x01, 0x01, 0xF4, 0, 0, 0, 0])) == {"dp_kpa": 5.0}
    assert read.decode_standard(0x83, bytes([0x03, 0, 200, 0, 12, 0, 0, 0, 0])) == {"nox_1": 200, "nox_2": 12}
    assert read.decode_standard(0x83, bytes([0x23, 0, 200, 0, 12, 0, 0, 0, 0])) == {"nox_1": 200}      # the second sensor says it has no result
