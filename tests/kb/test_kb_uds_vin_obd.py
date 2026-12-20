"""UDS info, VIN and OBD reference texts."""
from autocan.kb import obd_info, uds_info, vin


def test_nrc():
    assert "wachten" in uds_info.nrc_text(0x78)
    assert "Voorwaarden" in uds_info.nrc_text(0x22)
    assert "Toegang" in uds_info.nrc_text(0x33)
    assert uds_info.nrc_text(0xF5) == "Fabrikantspecifieke weigering"
    assert "Onbekende" in uds_info.nrc_text(0x01)
    assert uds_info.nrc_name(0x31) == "requestOutOfRange"
    for nrc in (0x10, 0x11, 0x12, 0x13, 0x14, 0x21, 0x22, 0x24, 0x25, 0x26, 0x31, 0x33, 0x35, 0x36, 0x37, 0x70, 0x71, 0x72, 0x73,
                0x78, 0x7E, 0x7F, 0x92, 0x93):
        assert uds_info.nrc_text(nrc) and "Onbekende" not in uds_info.nrc_text(nrc), hex(nrc)


def test_services():
    assert uds_info.service_name(0x22) == "Gegevens lezen (DID)"
    assert "Positief antwoord" in uds_info.service_name(0x62)
    assert uds_info.service_name(0x7F) == "Negatief antwoord"
    assert uds_info.service_name(0x3E).startswith("Tester")
    assert "Onbekende" in uds_info.service_name(0x55)
    assert uds_info.service_info(0x27)["name_en"] == "SecurityAccess"


def test_dids():
    d = uds_info.did(0xF190)
    assert d is not None and "Chassisnummer" in d.name_nl
    assert uds_info.did(0x0001) is None and uds_info.did(0xF1B0) is not None
    assert uds_info.decode_did(0xF190, b"ZAR95200000123456") == "ZAR95200000123456"
    assert uds_info.decode_did(0xF18C, b"SN123\x00\x00\xff") == "SN123"
    assert uds_info.decode_did(0xF18B, bytes.fromhex("20240315")) == "2024-03-15"
    assert uds_info.decode_did(0xF19D, bytes.fromhex("240315")) == "2024-03-15"
    assert uds_info.decode_did(0xF186, b"\x03") == "Uitgebreide sessie"
    assert uds_info.decode_did(0xF187, b"\x01\x02\xff\xfe") == "01 02 FF FE"
    assert uds_info.decode_did(0x1234, b"") == "–"
    assert uds_info.decode_did(0x1234, b"HELLO") == "48 45 4C 4C 4F (HELLO)"
    assert uds_info.decode_did(0xF18B, bytes.fromhex("99999999")) == "99 99 99 99"
    for did in range(0xF180, 0xF1A1):
        if did in (0xF18F,) or 0xF19F < did:
            continue
        assert uds_info.did(did) is not None, hex(did)


def test_vin_check_digit_na():
    r = vin.decode("1M8GDM9AXKP042788")
    assert r["valid_format"] and r["check_digit_ok"] is True and r["check_digit_expected"] == "X"
    assert r["manufacturer"] == "Motor Coach Industries" and r["country"] == "Verenigde Staten"
    assert r["model_year"] == 1989  # pos 7 numeric -> 1980-2009 cycle
    assert r["serial"] == "042788" and r["wmi"] == "1M8" and r["plant_code"] == "P"
    bad = vin.decode("1M8GDM9A1KP042788")
    assert bad["check_digit_ok"] is False and any("Controlecijfer" in n for n in bad["notes_nl"])


def test_vin_year_ambiguity_na_rule():
    # same VIN with an alphabetic position 7 => 2019 (K) instead of 1989
    v = "1M8GDMAAXKP042788"
    assert vin.decode(v)["model_year"] == 2019
    assert vin.decode(v)["model_year_candidates"] == [1989, 2019]


def test_vin_europe_is_not_called_invalid():
    r = vin.decode("ZAR95200000123456")
    assert r["manufacturer"] == "Alfa Romeo" and r["country"] == "Italië" and r["region"] == "Europa"
    assert r["check_digit_ok"] in (True, None) and r["check_digit_mandatory"] is False
    r = vin.decode("WVWZZZ1KZAW123456")
    assert r["manufacturer"] == "Volkswagen" and r["check_digit_ok"] is None
    assert any("niet verplicht" in n for n in r["notes_nl"]) and r["model_year"] == 2010
    assert vin.decode("ZFA31200000123456")["manufacturer"] == "Fiat"
    assert vin.decode("YV1MS382482123456")["manufacturer"] == "Volvo"


def test_vin_bad_input():
    assert vin.decode("")["valid_format"] is False
    assert vin.decode("ABC")["notes_nl"]
    r = vin.decode("1M8GDM9AXKP04278I")
    assert r["valid_format"] is False and any("I" in n for n in r["notes_nl"])
    assert vin.decode(None)["valid_format"] is False  # type: ignore[arg-type]
    r = vin.decode(" zar 95200000123456 ")
    assert r["valid_format"] and r["vin"] == "ZAR95200000123456"


def test_vin_wmi_table():
    for wmi, make in (("ZAR", "Alfa Romeo"), ("ZFA", "Fiat"), ("WBA", "BMW"), ("WDB", "Mercedes-Benz"), ("WAU", "Audi"),
                      ("VF1", "Renault"), ("VF3", "Peugeot"), ("VF7", "Citroën"), ("JTD", "Toyota"), ("KNA", "Kia"),
                      ("KMH", "Hyundai"), ("SAJ", "Jaguar"), ("TMB", "Škoda"), ("W0L", "Opel"), ("1FA", "Ford"),
                      ("5YJ", "Tesla"), ("JN1", "Nissan"), ("JHM", "Honda"), ("JMZ", "Mazda"), ("VSS", "SEAT")):
        assert vin.WMI[wmi].startswith(make), wmi
    assert len(vin.WMI) > 300


def test_protocols():
    assert obd_info.protocol_text(6) == "ISO 15765-4 CAN (11 bit, 500 kbit/s)"
    assert obd_info.protocol_text("A6").endswith("(automatisch gekozen)")
    assert obd_info.protocol_text("C").startswith("Gebruikergedefinieerde")
    assert obd_info.protocol_text(None) == "Onbekend protocol"
    assert "Onbekend" in obd_info.protocol_text(99)
    assert set(obd_info.PROTOCOLS) == set(range(13))


def test_readiness_diesel():
    data = bytes([0x00, 0x0F, 0xE3, 0x03])  # compression ignition, B3 set
    mons = obd_info.readiness(data)
    names = [m["name_nl"] for m in mons]
    assert "Roetfilter (DPF)" in names and "Katalysator" not in names
    assert obd_info.is_diesel(data) is True
    assert obd_info.readiness(b"\x00") == []
    assert obd_info.mil_and_count(bytes([0x83, 0, 0, 0])) == (True, 3)
    assert "klaar" in obd_info.readiness_summary(bytes([0x00, 0x07, 0x00, 0x00]))


def test_mode9_mode6_fuel_texts():
    assert obd_info.mode9_name(0x02) == "Chassisnummer (VIN)"
    assert "CVN" in obd_info.mode9_name(0x06)
    assert obd_info.mode9_name(0x40) == "Ondersteunde infotypes 41-60"
    assert obd_info.mode9_name(0x7E) == "Infotype 0x7E"
    assert "Zuurstofsensor" in obd_info.mode6_text(0x01)
    assert obd_info.mode6_text(0x21).startswith("Katalysator")
    assert obd_info.mode6_text(0x01, 0x05).endswith("Schakeltijd rijk naar arm")
    assert "Fabrikantspecifieke" in obd_info.mode6_text(0x21, 0x85)
    assert obd_info.mode6_text(0xFE).startswith("Monitor")
    assert obd_info.fuel_type_text(1) == "Benzine" and obd_info.fuel_type_text(200) == "Gereserveerd"
    assert obd_info.obd_standard_text(6) == "EOBD (Europa)" and obd_info.obd_standard_text(100) == "Gereserveerd"
