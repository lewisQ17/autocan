"""v3 fixer: plain-Dutch labels are whole-word and never claim 'snelheid'/'stuurkracht' for something else."""
import pytest

from autocan.decode.texts import label_nl


@pytest.mark.parametrize("name", ["BRAKE_TORQUE", "LAT_TORQUE_REQUEST", "ACC_SET_SPEED_KMH", "ACC_SPEED_CONFIG_KPH", "REL_SPEED",
                                  "BRAKE_LIGHTS", "DI_torqueActual", "ESP_Torque_Front_Max", "DAS_wiperSpeed", "SET_TEMP"])
def test_look_alike_names_get_no_label(name):
    assert label_nl(name) is None


@pytest.mark.parametrize("name,label", [("VEHICLE_SPEED", "snelheid"), ("SPEED", "snelheid"), ("ENGINE_RPM", "toerental"),
                                        ("WHEEL_SPEED_FL", "wielsnelheid"), ("STEERING_ANGLE_SENSOR", "stuurhoek"),
                                        ("STEER_TORQUE_SENSOR", "stuurkracht"), ("LOW_BEAM", "verlichting"),
                                        ("DOOR_FL", "deur"), ("COOLANT_TEMP", "koelvloeistof"), ("CABIN_TEMP", "temperatuur"), ("FAN_SPEED", "ventilator")])
def test_real_names_keep_their_label(name, label):
    assert label_nl(name) == label


def test_every_label_in_the_bundled_chrysler_dbc_is_defensible():
    import re
    from autocan.vehicles.dbcs import DATA
    import gzip
    text = gzip.open(DATA / "chrysler_cusw.dbc.gz", "rt", errors="ignore").read()
    names = set(re.findall(r"^\s*SG_\s+(\S+)", text, re.M))
    labelled = {n: label_nl(n) for n in names if label_nl(n)}
    assert labelled.get("ACC_SET_SPEED_KMH") is None and labelled.get("BRAKE_TORQUE") is None
    assert not [n for n, lab in labelled.items() if lab in ("snelheid", "stuurkracht") and re.search(r"ACC|REL|BRAKE|LAT_", n)]


# ---- 'Herkend' only when we can say in plain words what it holds -----------------------------------------------------
async def test_summary_and_messages_do_not_call_a_bare_dbc_name_understood(tmp_path):
    from test_manager import make
    m = make(tmp_path, monitor_on=lambda: True)
    m._results[(0, 1, False)] = {"bus": 0, "id": 1, "x": False, "category": "bekend", "fields": [
        {"name": "VEHICLE_SPEED", "value": 3.0, "kind": "waarde", "matched_signal": None, "meaning_nl": None}]}
    m._results[(0, 2, False)] = {"bus": 0, "id": 2, "x": False, "category": "bekend", "fields": [
        {"name": "NEW_SIGNAL_1", "value": 3.0, "kind": "waarde", "matched_signal": None, "meaning_nl": None}]}
    m._results[(0, 3, False)] = {"bus": 0, "id": 3, "x": False, "category": "bekend", "fields": [
        {"name": "ABS_1", "value": 1.0, "kind": "waarde", "matched_signal": None, "meaning_nl": None}]}
    s = m.summary()
    assert s["known"] == 1 and s["unknown"] == 2 and s["named_only"] == 2
    assert s["text"].startswith("1 van 3 berichten herkend")
    items = {i["id"]: i for i in m.messages()["items"]}
    assert items[1]["understood"] is True and items[1]["label_nl"] == "snelheid"
    assert items[2]["understood"] is False and items[2]["label_nl"] is None
    assert items[3]["understood"] is False
    await m.close()
