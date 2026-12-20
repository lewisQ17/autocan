"""PID formulas and robustness (autocan.kb.pids)."""
import random

import pytest

from autocan.kb import pids


def one(pid, hexdata):
    vals = pids.decode(pid, bytes.fromhex(hexdata))
    assert len(vals) == 1, vals
    return vals[0]


def test_rpm_known_value():
    v = one(0x0C, "1AF8")
    assert v.value == 1726 and v.text == "1726 tpm" and v.unit == "tpm" and v.ok and v.pid == 0x0C


def test_rpm_quarter_resolution():
    assert one(0x0C, "0001").value == 0.25


def test_coolant_temp():
    v = one(0x05, "7B")
    assert v.value == 83 and v.text == "83 °C"


def test_simple_formulas():
    assert one(0x0D, "78").value == 120
    assert one(0x0B, "65").value == 101
    assert one(0x0F, "3C").value == 20
    assert one(0x11, "FF").value == 100
    assert one(0x1F, "0100").value == 256
    assert one(0x21, "0064").value == 100
    assert one(0x10, "0102").value == 2.58 and one(0x10, "0102").text == "2,58 g/s"
    assert one(0x42, "3420").value == 13.344
    assert one(0x0A, "64").value == 300
    assert one(0x0E, "80").value == 0
    assert one(0x5C, "7B").value == 83
    assert one(0x46, "41").value == 25


def test_load_and_fuel_trim():
    assert one(0x04, "80").text == "50,2 %"
    assert one(0x06, "80").value == 0
    assert one(0x07, "00").value == -100
    assert one(0x08, "FF").value == pytest.approx(99.2, abs=0.05)


def test_signed_and_big_values():
    assert one(0x32, "FFFC").value == -1.0
    assert one(0x23, "0064").value == 1000
    assert one(0xA6, "000186A0").value == 10000.0
    assert one(0x5E, "0032").value == 2.5
    assert one(0x5D, "6900").value == pytest.approx(0.0)  # 0x6900/128 - 210 = 0


def test_o2_voltage_and_trim():
    vals = pids.decode(0x14, bytes.fromhex("5A80"))
    d = {v.key: v for v in vals}
    assert d["o2_s1_voltage"].value == pytest.approx(0.45)
    assert d["o2_s1_trim"].value == 0
    assert pids.get(0x14).multi
    # B = 0xFF means the sensor is not used in the trim calculation
    d2 = {v.key: v for v in pids.decode(0x15, bytes.fromhex("5AFF"))}
    assert d2["o2_s2_trim"].value is None and d2["o2_s2_trim"].ok


def test_lambda_voltage_and_current():
    d = {v.key: v for v in pids.decode(0x24, bytes.fromhex("80008000"))}
    assert d["lambda_s1"].value == pytest.approx(1.0)
    assert d["lambda_s1_voltage"].value == pytest.approx(4.0)
    d = {v.key: v for v in pids.decode(0x35, bytes.fromhex("80008000"))}
    assert d["lambda_s2"].value == pytest.approx(1.0)
    assert d["lambda_s2_current"].value == pytest.approx(0.0)
    d = {v.key: v for v in pids.decode(0x34, bytes.fromhex("8000FF00"))}
    assert d["lambda_s1_current"].value == pytest.approx(127.0)


def test_secondary_trim_pair():
    vals = pids.decode(0x55, bytes.fromhex("8000"))
    assert [v.value for v in vals] == [0, -100]


def test_monitor_status_pid01():
    vals = {v.key: v for v in pids.decode(0x01, bytes.fromhex("8207E5A5"))}
    assert vals["mil"].value is True and vals["dtc_count"].value == 2
    assert vals["engine_type"].value == "benzine"
    from autocan.kb import obd_info
    rd = {m["name_nl"]: m for m in obd_info.readiness(bytes.fromhex("8207E5A5"))}
    assert rd["Katalysator"]["available"] and not rd["Katalysator"]["complete"]
    assert rd["Zuurstofsensor-verwarming"]["complete"] is True
    assert rd["Verwarmde katalysator"]["available"] is False
    assert rd["Misfire" if "Misfire" in rd else "Verbrandingsmislukkingen (misfire)"]["complete"] is True


def test_fuel_system_status_text():
    vals = pids.decode(0x03, bytes.fromhex("0200"))
    assert len(vals) == 1 and "Gesloten lus" in vals[0].text
    vals = pids.decode(0x03, bytes.fromhex("0204"))
    assert len(vals) == 2 and "Open lus" in vals[1].text


def test_enumerations():
    assert "EOBD" in one(0x1C, "06").text
    assert one(0x51, "04").value == "Diesel"
    assert one(0x51, "01").value == "Benzine"
    assert "Stroomopwaarts" in one(0x12, "01").text


def test_freeze_frame_dtc():
    assert one(0x02, "0301").value == "P0301"
    assert one(0x02, "0000").value is None


def test_oxygen_present_and_aux():
    assert one(0x13, "03").value == "Bank 1 sensor 1, Bank 1 sensor 2"
    assert one(0x1D, "0F").value.startswith("Bank 1 sensor 1, Bank 1 sensor 2")


def test_multi_sensor_pids():
    # EGT bank 1: sensors 1 and 2 present, 400.0 degC and 360.0 degC
    vals = pids.decode(0x78, bytes.fromhex("03" "0000" "0000" "0000" "0000")[:9])
    assert vals == [] or all(v.ok for v in vals)
    data = bytes([0x03]) + (4400).to_bytes(2, "big") + (4000).to_bytes(2, "big") + bytes(4)
    vals = pids.decode(0x78, data)
    assert [v.value for v in vals] == [400.0, 360.0]
    # maf A/B
    vals = pids.decode(0x66, bytes([0x01]) + (3200).to_bytes(2, "big") + bytes(2))
    assert vals[0].value == 100.0 and len(vals) == 1
    vals = pids.decode(0x67, bytes([0x03, 0x7B, 0x50]))
    assert [v.value for v in vals] == [83, 40]
    vals = pids.decode(0x74, bytes([0x01]) + (1000).to_bytes(2, "big") + bytes(2))
    assert vals[0].value == 10000
    vals = pids.decode(0x7F, bytes([7]) + (3600).to_bytes(4, "big") + (60).to_bytes(4, "big") + bytes(4))
    assert [v.value for v in vals] == [3600, 60, 0]
    vals = pids.decode(0x9D, (500).to_bytes(2, "big") + (250).to_bytes(2, "big"))
    assert [v.value for v in vals] == [10.0, 5.0]


def test_raw_pids_do_not_invent():
    d = pids.get(0x69)
    assert d is not None and d.length_certain is False and d.bytes == 7
    vals = pids.decode(0x69, bytes(range(7)))
    assert vals[0].key.endswith("_raw") and vals[0].value == bytes(range(7)).hex()


def test_bitmap():
    assert pids.bitmap_to_pids(0x00, bytes.fromhex("BE1FA813")) == {
        0x01, 0x03, 0x04, 0x05, 0x06, 0x07, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x13, 0x15, 0x1C, 0x1F, 0x20}
    assert pids.bitmap_to_pids(0x20, bytes.fromhex("80000001")) == {0x21, 0x40}
    assert pids.bitmap_to_pids(0x00, b"") == set()
    # decode of the bitmap PIDs returns the list
    v = pids.decode(0x00, bytes.fromhex("BE1FA813"))[0]
    assert "0C" in v.value.split(", ")


def test_bad_length_and_unknown_pid():
    v = pids.decode(0x0C, b"\x1a")[0]
    assert not v.ok and "Te weinig" in v.text
    v = pids.decode(0xEE, b"\x01")[0]
    assert not v.ok
    assert pids.decode(0x0C, None)[0].ok is False


def test_decode_never_raises_fuzz():
    rnd = random.Random(7)
    for pid in list(range(0, 0x100)) + [-1, 300]:
        for n in (0, 1, 2, 3, 4, 5, 7, 9, 13, 20, 41):
            data = bytes(rnd.randrange(256) for _ in range(n))
            vals = pids.decode(pid, data)
            assert isinstance(vals, list) and vals
            for v in vals:
                assert isinstance(v.text, str) and v.label_nl
    assert pids.decode("x", b"\x00")[0].ok is False


def test_definitions_complete():
    allp = pids.all()
    got = {p.pid for p in allp}
    must = set(range(0x00, 0x5F + 1)) | set(range(0x60, 0x7F + 1)) | set(range(0x80, 0x95)) | {0x98, 0x99, 0x9A, 0x9B, 0x9C, 0x9D,
                                                                                         0x9E, 0x9F, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7, 0xA8, 0xA9,
                                                                                         0xC0, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7, 0xC8}
    assert must <= got, sorted(hex(x) for x in must - got)
    assert got == {p.pid for p in allp} and all(0 <= p <= 0xC8 for p in got)
    for p in allp:
        assert p.name_nl and p.name_en and p.explain_nl and p.normal_nl, hex(p.pid)
        assert p.category in ("motor", "brandstof", "lucht", "temperatuur", "uitlaat/emissie", "elektrisch",
                              "snelheid/afstand", "status", "hybride/EV", "diesel"), hex(p.pid)
        assert p.bytes >= 1
        assert pids.get(p.pid) is p
        json_form = p.as_dict()
        assert json_form["pid"] == p.pid
    assert pids.get(0x0C).key == "rpm" and pids.get(0x0C).bytes == 2
    assert pids.get(0x24).bytes == 4 and pids.get(0x24).multi
    assert pids.get(0xFF) is None


def test_value_json():
    d = one(0x0C, "1AF8").to_json()
    assert d == {"pid": 12, "key": "rpm", "label_nl": "Motortoerental", "value": 1726, "unit": "tpm", "text": "1726 tpm", "ok": True}
