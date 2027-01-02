"""Simulator v3: OBDb-style answers, ELM clone behaviours, Proxi ASCII block, broadcast variety with its truth table and
the mirror-button change feed. Simulation only; nothing here says anything about a real car."""
from __future__ import annotations

import asyncio
import gzip
import json
import random
import re
import time
from pathlib import Path

import pytest

from autocan import dbc
from autocan.core.model import CanFrame
from autocan.sim import ElmEmulator, SimBus, VirtualCar
from autocan.sim import elm_clones, obdb_alfa, variety
from autocan.sim.__main__ import car_options, main, parse_args
from autocan.sim.body import PROXI_ASCII, SEAT_HEAT_ID, make_proxi, mirror_switch_frame
from autocan.sim.broadcast import Broadcast, giorgio_checksum
from autocan.sim.feed import ChangeFeed
from sim_helpers import Tester

ROOT = Path(__file__).resolve().parents[2]
ECU_TX = {"TCM": (0x7E1, False), "TCM29": (0x18DA18F1, True), "EPS": (0x18DA30F1, True), "RFHUB": (0x18DAC7F1, True)}


def freeze(car: VirtualCar) -> None:
    """Keep the drive state still while a test compares answers with the truth (the loop calls drive.step)."""
    car.drive.step = lambda dt: None          # type: ignore[method-assign]


def prepare(car: VirtualCar, seconds: float = 100.0) -> None:
    """Advance the drive cycle without waiting, then put the car in a known corner."""
    for _ in range(int(seconds / 0.05)):
        car.drive.step(0.05)
    st = car.drive.state
    st.speed_kmh, st.steering_deg, st.yaw_rate, st.lat_accel, st.accel_ms2 = 62.4, -33.3, 0.15, 2.2, 1.1
    st.atf_c = 71.0


async def started(**kw) -> VirtualCar:
    car = VirtualCar(broadcast=kw.pop("broadcast", False), **kw)
    prepare(car)
    await car.start()
    freeze(car)
    return car


def ecu_ids(car: VirtualCar, key: str) -> tuple[int, bool]:
    if key == "TCM":
        return (0x18DA18F1, True) if car.extended else (0x7E1, False)
    return ECU_TX[key]


async def read_did(t: Tester, car: VirtualCar, key: str, did: int) -> bytes | int:
    """Data bytes after `62 DID`, or the NRC as an int."""
    tx, ext = ecu_ids(car, key)
    out = await t.request(tx, bytes([0x22, did >> 8, did & 0xFF]), ext=ext, window=0.3)
    assert out, f"geen antwoord van {key} op {did:04X}"
    payload = next(iter(out.values()))[0]
    if payload[0] == 0x7F:
        return payload[2]
    assert payload[:3] == bytes([0x62, did >> 8, did & 0xFF]), payload.hex()
    return payload[3:]


# ---- OBDb answers -----------------------------------------------------------------------------------
def bundled_alfa_commands() -> dict[tuple[str, str], dict]:
    path = ROOT / "autocan/vehicles/data/obdb/makes/alfaromeo.json.gz"
    if not path.exists():
        pytest.skip("de meegeleverde OBDb-data bestaat (nog) niet")
    data = json.loads(gzip.open(path).read())
    return {(c["hdr"], c["cmd"]["22"]): c for c in data["fallback"]["sets"]["default"]["commands"] if "22" in c["cmd"]}


def layout(fmt: dict) -> dict:
    return {k: v for k, v in fmt.items() if k in ("bix", "len", "mul", "div", "add", "sign")}


def test_obdb_table_matches_the_bundled_obdb_alfa_romeo_signalset():
    """Every command, header and bit layout in obdb_alfa.py is one that OBDb publishes (guards against typos)."""
    bundled = bundled_alfa_commands()
    assert len(obdb_alfa.COMMANDS) == 18
    for cmd in obdb_alfa.COMMANDS:
        ref = bundled.get((cmd.hdr, f"{cmd.did:04X}"))
        assert ref is not None, f"{cmd.hdr} {cmd.cmd} staat niet in OBDb Alfa-Romeo"
        assert ref["rax"] == cmd.rax
        for sig in cmd.signals:                       # by layout: OBDb gives a signal another id when its list grows
            assert layout(sig.fmt) in [layout(s["fmt"]) for s in ref["signals"]], (cmd.cmd, sig.id)


async def test_the_sim_answers_every_obdb_command_and_the_values_match_the_truth():
    for extended in (False, True):
        car = await started(obdb=True, extended=extended)
        t = Tester(car)
        try:
            for cmd in obdb_alfa.COMMANDS:
                data = await read_did(t, car, "TCM" if cmd.ecu == "TCM29" and extended else cmd.ecu, cmd.did)
                assert isinstance(data, bytes), f"{cmd.cmd} gaf NRC {data!r} (extended={extended})"
                assert len(data) == cmd.length
                got = obdb_alfa.decode(cmd, data)
                for sig in cmd.signals:
                    want = sig.fn(car)
                    if sig.raw:
                        assert got[sig.id] == int(want), (cmd.cmd, sig.id)
                    else:
                        step = abs(sig.fmt.get("mul", 1) / sig.fmt.get("div", 1))
                        assert abs(got[sig.id] - want) <= step / 2 + 1e-9, (cmd.cmd, sig.id, got[sig.id], want)
        finally:
            await car.stop()


async def test_obdb_answers_are_read_the_same_way_by_the_vehicles_decoder():
    """Independent check of the bit numbering: autocan.vehicles.fmtdecode (other owner) reads the same raw numbers."""
    fmtdecode = pytest.importorskip("autocan.vehicles.fmtdecode")
    car = await started(obdb=True)
    t = Tester(car)
    try:
        for cmd in obdb_alfa.COMMANDS:
            data = await read_did(t, car, cmd.ecu, cmd.did)
            assert isinstance(data, bytes)
            for sig in cmd.signals:
                dec = fmtdecode.decode_fmt(sig.fmt, data)
                assert dec.raw == obdb_alfa.get_bits(data, sig.fmt.get("bix", 0), sig.fmt["len"]), sig.id
        # spot checks in the units a human knows
        atf = fmtdecode.decode_fmt(obdb_alfa.BY_DID[("TCM", 0x04FE)].signals[0].fmt,
                                   await read_did(t, car, "TCM", 0x04FE))
        assert atf.ok and abs(atf.value - 71.0) < 0.6                 # fahrenheit converted to degC
        steer = obdb_alfa.BY_DID[("EPS", 0x0885)].signals[0].fmt
        assert abs(fmtdecode.decode_fmt(steer, await read_did(t, car, "EPS", 0x0885)).value + 33.3) < 0.06
    finally:
        await car.stop()


async def test_unknown_dids_answer_nrc_31_and_plain_cars_stay_as_they_were():
    car = await started(obdb=True)
    t = Tester(car)
    try:
        for key in ("TCM", "EPS", "RFHUB"):
            assert await read_did(t, car, key, 0x7777) == 0x31          # not in the table: requestOutOfRange
        assert await read_did(t, car, "RFHUB", 0x04FE) == 0x31          # a DID of another ECU
    finally:
        await car.stop()
    plain = await started()
    t2 = Tester(plain)
    try:
        assert await read_did(t2, plain, "TCM", 0x04FE) == 0x31         # without obdb nothing new is answered
        assert not any(e["key"] in ("RFHUB", "TCM29") for e in plain.describe())
    finally:
        await plain.stop()


async def test_obdb_ecu_roster_in_both_addressing_modes():
    for extended in (False, True):
        car = VirtualCar(obdb=True, extended=extended, broadcast=False)
        keys = [e["key"] for e in car.describe()]
        assert "RFHUB" in keys
        assert ("TCM29" in keys) is (not extended)           # in 29-bit mode the TCM itself lives at 18DA18F1
        ids = {(e["tx_id"], e["extended"]) for e in car.describe()}
        assert (0x18DAC7F1, True) in ids and (0x18DA18F1, True) in ids and (0x18DA30F1, True) in ids


async def test_gear_values_follow_obdb_maps():
    fm = pytest.importorskip("autocan.vehicles.fmtdecode")
    car = await started(obdb=True)
    t = Tester(car)
    st = car.drive.state
    c5503, c051a = obdb_alfa.BY_DID[("TCM", 0x5503)], obdb_alfa.BY_DID[("TCM29", 0x051A)]
    try:
        # (gear, speed, reverse) -> OBDb gear map value of 5503/5504, and the one byte of 051A
        cases = [(3, 62.0, False, "3", 0x33, None), (-1, 4.0, True, "REAR", 0xEE, "REVERSE"),
                 (0, 0.0, False, "PARK", 0xDD, "PARK"), (0, 30.0, False, "NEUTRAL", 0x00, "NEUTRAL")]
        for gear, speed, rev, name, byte, shift in cases:
            st.gear, st.speed_kmh, st.reverse = gear, speed, rev
            for did in (0x5503, 0x5504):
                dec = fm.decode_fmt(obdb_alfa.BY_DID[("TCM", did)].signals[0].fmt, await read_did(t, car, "TCM", did))
                assert dec.ok and dec.value == name, (did, dec)
            data = obdb_alfa.encode(c051a, car)
            assert data == bytes([byte]) and len(data) == 1
            sig = {s_.id: fm.decode_fmt(s_.fmt, data) for s_ in c051a.signals}
            assert sig["ALFAROMEO_GEAR_SHFT"].value == shift                 # forward gears: no map entry -> unknown
            if shift is None:
                assert sig["ALFAROMEO_GEAR_SHFT"].state == "onbekend"
                assert sig["ALFAROMEO_GEAR_CURRENT"].value == 3 and sig["ALFAROMEO_GEAR_DESIRED"].value == 3
            elif shift != "NEUTRAL":
                assert sig["ALFAROMEO_GEAR_CURRENT"].value is None        # nibble 13/14 is "no value" for these signals
        assert c5503.signals[0].fmt["map"]["11"]["value"] == "REAR" and obdb_alfa.GEAR_MAP["13"]["value"] == "PARK"
    finally:
        await car.stop()


async def test_wheel_speeds_corner_and_match_the_broadcast_abs_message():
    car = await started(obdb=True, broadcast=True)
    try:
        ws = obdb_alfa.wheel_speeds_kmh(car)
        assert ws["FR"] > ws["FL"] and ws["RR"] > ws["RL"]          # yaw_rate > 0: the right side is the outer side
        assert abs((ws["FL"] + ws["FR"]) / 2 - 62.4) < 0.5
        b = Broadcast(car, seed=car.seed)
        abs1 = next(i for i in b.items if i.message.name == "ABS_1")
        frame = b.encode(abs1, car.state.t)
        sig = {k: v for k, v in abs1.message.decode(frame.data, scaling=True).items()
               if k.startswith("WHEEL_SPEED")}
        for w in ("FL", "FR", "RL", "RR"):
            assert abs(sig[f"WHEEL_SPEED_{w}"] - ws[w]) < 0.8, w         # same truth on the OBD side and the broadcast
    finally:
        await car.stop()


async def test_doors_tyres_and_the_feed_agree_everywhere():
    car = await started(obdb=True, broadcast=True)
    t = Tester(car)
    try:
        car.body.set_door("FL", True)
        car.body.set_door("trunk", True)
        d = await read_did(t, car, "RFHUB", 0x0302)
        got = obdb_alfa.decode(obdb_alfa.BY_DID[("RFHUB", 0x0302)], d)
        assert got["ALFAROMEO_DRIVER_DOOR_OPEN"] == 1 and got["ALFAROMEO_TRUNK_OPEN"] == 1
        assert got["ALFAROMEO_PASSENGER_DOOR_OPEN"] == 0 and got["ALFAROMEO_RLD_OPEN"] == 0
        bcm = await t.request(0x18DA40F1, b"\x22\x40\x01", ext=True, window=0.3)
        assert next(iter(bcm.values()))[0] == bytes([0x62, 0x40, 0x01, 0x40 | 0x01 | 0x10])   # existing DID, extended
        b = Broadcast(car, seed=car.seed)
        doors = next(i for i in b.items if i.message.name == "BODY_DOORS_SIM")
        vals = doors.message.decode(b.encode(doors, car.state.t).data, scaling=True)
        assert vals["DOOR_FL"] == 1 and vals["TRUNK"] == 1 and vals["DOOR_FR"] == 0
        assert [(e["field"], e["from"], e["to"]) for e in car.changes.all()] == [("DOOR_FL", 0, 1), ("TRUNK", 0, 1)]
        assert all(e["bus"] == 1 and e["id"] == 949 for e in car.changes.all())
        with pytest.raises(ValueError):
            car.body.set_door("dak", True)
    finally:
        await car.stop()


async def test_tyre_pressure_follows_temperature_and_a_flat_tyre_is_flagged():
    car = await started(obdb=True)
    t = Tester(car)
    st = car.drive.state
    try:
        st.run_time_s, st.ambient_c, st.speed_kmh = 0.0, 16.0, 0.0
        cold_bar, cold_t = car.body.tire("FL")
        assert abs(cold_bar - 2.4) < 1e-9 and abs(cold_t - 19.0) < 1e-9
        st.run_time_s, st.speed_kmh = 1200.0, 90.0
        warm_bar, warm_t = car.body.tire("FL")
        assert warm_t > cold_t + 15 and 0.1 < warm_bar - cold_bar < 0.3     # ~ +0.2 bar for +20 K (ideal gas)
        d = await read_did(t, car, "RFHUB", 0x013C)
        got = obdb_alfa.decode(obdb_alfa.BY_DID[("RFHUB", 0x013C)], d)
        assert abs(got["ALFAROMEO_TP_FL"] - warm_bar) < 0.001 and abs(got["ALFAROMEO_TT_FL"] - round(warm_t)) <= 0.5
        flags = obdb_alfa.decode(obdb_alfa.BY_DID[("RFHUB", 0x012F)], await read_did(t, car, "RFHUB", 0x012F))
        assert not any(flags.values())
        car.body.set_tire_pressure("RR", 0.0)
        flags = obdb_alfa.decode(obdb_alfa.BY_DID[("RFHUB", 0x012F)], await read_did(t, car, "RFHUB", 0x012F))
        assert flags["ALFAROMEO_TP_RR_INVALID"] == 1 and flags["ALFAROMEO_TP_FL_INVALID"] == 0
        with pytest.raises(ValueError):
            car.body.set_tire_pressure("XX", 1.0)
        ids = {w: obdb_alfa.decode(obdb_alfa.BY_DID[("RFHUB", did)], await read_did(t, car, "RFHUB", did))
               for w, did in (("FL", 0x0123), ("FR", 0x0124), ("RL", 0x0125), ("RR", 0x0127))}
        assert len({next(iter(v.values())) for v in ids.values()}) == 4        # four different sensor ids
    finally:
        await car.stop()


def test_bit_helpers_round_trip_and_obdb_main_options():
    buf = bytearray(4)
    obdb_alfa.put_bits(buf, 4, 12, 0xABC)
    assert bytes(buf) == bytes([0x0A, 0xBC, 0, 0]) and obdb_alfa.get_bits(bytes(buf), 4, 12) == 0xABC
    fmt = {"len": 16, "add": -720, "div": 10}
    assert obdb_alfa.physical_to_raw(fmt, 0.0) == 7200 and obdb_alfa.raw_to_physical(fmt, 7200) == 0.0
    assert obdb_alfa.physical_to_raw({"len": 8, "mul": 1.8, "add": -40}, 1e6) == 255       # clamps
    o = car_options(parse_args(["--v3", "--obdb", "--variety"]))
    assert o["v3"] and o["obdb"] and o["variety"]
    car = VirtualCar.from_options({"v3": True})
    assert car.obdb_enabled and car.variety_enabled
    car = VirtualCar.from_options({"alles": True})
    assert not car.obdb_enabled and not car.variety_enabled          # "alles" is unchanged by v3
    assert VirtualCar.from_options({"obdb": 1}).obdb_enabled and not VirtualCar.from_options({}).obdb_enabled


# ---- Proxi ASCII block ------------------------------------------------------------------------------
def test_proxi_bytes_12_to_21_are_static_ascii_output_sit():
    assert PROXI_ASCII == (12, b"OUTPUT-SIT") and len(PROXI_ASCII[1]) == 10
    for seed in range(1, 9):
        car = VirtualCar(seed=seed, proxi=True, broadcast=False)
        assert bytes(car.proxi[12:22]) == b"OUTPUT-SIT", seed
        for off, val in ((66, 0x3C), (88, 0xAC), (108, 0x10), (166, 0x61)):
            assert car.proxi[off] == val                             # the coding-catalog bytes are untouched
        assert len(car.proxi) == car.proxi_len and make_proxi(seed, car.proxi_len) == car.proxi
    with pytest.raises(ValueError):
        make_proxi(1, 100)


async def test_proxi_ascii_is_read_back_over_uds_and_survives_a_write():
    car = VirtualCar(seed=3, proxi=True, broadcast=False)
    await car.start()
    t = Tester(car)
    try:
        did = car.proxi_did
        out = await t.request(0x18DA40F1, bytes([0x22, did >> 8, did & 0xFF]), ext=True, window=0.5)
        payload = next(iter(out.values()))[0]
        assert payload[:3] == bytes([0x62, did >> 8, did & 0xFF]) and payload[3 + 12:3 + 22] == b"OUTPUT-SIT"
        await t.request(0x18DA40F1, b"\x10\x03", ext=True)
        new = bytearray(car.proxi)
        new[108] ^= 0x01
        out = await t.request(0x18DA40F1, bytes([0x2E, did >> 8, did & 0xFF]) + bytes(new), ext=True, window=1.0)
        assert next(iter(out.values()))[-1][0] == 0x6E and bytes(car.proxi[12:22]) == b"OUTPUT-SIT"
        assert len(car.proxi_writes) == 1
    finally:
        await car.stop()


# ---- bit packer, checked against cantools -----------------------------------------------------------
def test_packer_matches_cantools_for_both_byte_orders():
    from cantools.database.can import Message, Signal
    rng = random.Random(5)
    cases = 0
    while cases < 120:
        order = rng.choice(("little", "big"))
        length = rng.choice((1, 3, 4, 8, 11, 12, 16, 20, 24, 32))
        dlc = 8
        start = rng.randrange(dlc * 8)
        try:
            pos = variety.positions(start, length, order)
        except ValueError:
            continue
        if any(b >= dlc for b, _ in pos):
            continue
        signed = rng.random() < 0.4 and length > 1
        raw = rng.randrange(1 << length)
        sig = Signal("X", start, length, "little_endian" if order == "little" else "big_endian", signed)
        msg = Message(0x100, "M", dlc, [sig])
        value = raw - (1 << length) if signed and raw >> (length - 1) else raw
        want = msg.encode({"X": value}, scaling=False, padding=False, strict=False)
        buf = bytearray(dlc)
        variety.put_raw(buf, start, length, order, raw)
        assert bytes(buf) == want[:dlc].ljust(dlc, b"\0"), (order, start, length, signed, raw)
        assert variety.get_raw(bytes(buf), start, length, order) == raw
        cases += 1


def test_scaling_helpers_clamp_and_keep_the_sign():
    assert variety.to_raw(-3.3, 0.1, 0, 16, True) == (1 << 16) - 33 and variety.from_raw((1 << 16) - 33, 0.1, 0, 16, True) == pytest.approx(-3.3)
    assert variety.to_raw(1e9, 0.01, 0, 16, False) == 0xFFFF and variety.to_raw(-5, 1, 0, 8, False) == 0
    assert variety.to_raw(25.0, 1, -40, 8, False) == 65
    # SAE J1850 CRC-8 check value for "123456789" is 0x4B (init FF, poly 1D, xorout FF)
    assert variety.crc8_j1850(b"123456789") == 0x4B and variety.xor8(b"\x01\x02\x04") == 7


# ---- variety messages and the truth table -----------------------------------------------------------
def test_definitions_are_consistent_and_do_not_collide_with_the_dbc_ids():
    assert variety.validate() == []
    ids = {(m.bus, m.id) for m in variety.MESSAGES}
    assert len(ids) == len(variety.MESSAGES) >= 12
    taken = {(0, m.frame_id) for m in dbc.load("fca_giorgio").messages} | \
            {(1, m.frame_id) for m in dbc.load("autocan_giulia_body_sim").messages}
    assert not ids & taken
    assert all(not (0x700 <= m.id <= 0x7FF) for m in variety.MESSAGES if not m.extended)   # never in the diagnostic range
    kinds = {f.kind for m in variety.MESSAGES for f in m.fields}
    assert kinds == set(variety.KINDS)
    orders = {f.order for m in variety.MESSAGES for f in m.fields}
    assert orders == {"little", "big"}
    assert any(f.signed for m in variety.MESSAGES for f in m.fields) and any(m.extended for m in variety.MESSAGES)


def test_truth_table_shape_levels_and_export():
    rows = variety.truth_table()
    exact = [r for r in rows if r["truth"] == "exact"]
    from_dbc = [r for r in rows if r["truth"] == "dbc"]
    assert len(exact) == len(variety.MESSAGES) and len(from_dbc) == 45 + 9
    for r in rows:
        assert {"bus", "id", "extended", "name", "dlc", "period_ms", "truth", "source", "fields"} <= set(r)
        assert r["fields"], r["name"]
        for f in r["fields"]:
            assert f["kind"] in variety.KINDS and f["order"] in ("little", "big")
            assert {"name", "start", "len", "signed", "scale", "offset", "unit"} <= set(f)
            assert 0 <= f["start"] < r["dlc"] * 8 and f["len"] >= 1
            assert f["kind"] != "constant" or "raw" in f or "value" in f
    car = VirtualCar(seed=2, variety=True)
    assert car.truth_table(include_dbc=False) == [r for r in variety.truth_table(car, False)]
    speed = next(f for r in exact if r["name"] == "SYN_SPEED_RPM" for f in r["fields"] if f["name"] == "RPM")
    assert (speed["start"], speed["len"], speed["order"], speed["scale"], speed["obd_pid"]) == (23, 16, "big", 0.25, 0x0C)
    exact[0]["fields"].clear()                                       # a copy: the module data is unharmed
    assert variety.truth_table(include_dbc=False)[0]["fields"]
    assert any(f["kind"] == "teller" for r in from_dbc for f in r["fields"])       # counters named in the DBC
    assert any(f["kind"] == "checksum" for r in from_dbc for f in r["fields"])


def test_truth_markdown_and_command_line_print():
    text = variety.truth_markdown()
    for name in ("SYN_SPEED_RPM", "SYN_MUX", "ABS_1", "MIRROR_SWITCH_SIM", "little", "big"):
        assert name in text
    assert re.search(r"\| RPM \| 23 \| 16 \| big \|", text)


def test_cli_truth_prints_the_table_and_stops(capsys):
    assert main(["--truth"]) == 0
    out = capsys.readouterr().out
    assert "waarheidstabel" in out and "SYN_J1939_PROP" in out


def encode_all(car: VirtualCar) -> dict[int, tuple[variety.Msg, bytes]]:
    traffic = variety.VarietyTraffic(car, seed=car.seed)
    return {i: (m, traffic.encode(i).data) for i, m in enumerate(traffic.messages)}


def test_every_syn_field_decodes_back_to_the_value_the_car_had():
    car = VirtualCar(seed=1, variety=True, broadcast=False)
    prepare(car, 100.0)
    st = car.drive.state
    st.gear, st.cruise_active, st.turn_left, st.brake_pct = 4, True, True, 30.0
    car.body.set_door("FR", True)
    rows = {r["name"]: r for r in variety.truth_table(car, include_dbc=False)}
    traffic = variety.VarietyTraffic(car, seed=1)
    checked = 0
    for i, m in enumerate(traffic.messages):
        frame = traffic.encode(i)
        assert (frame.bus, frame.arb_id, frame.extended, len(frame.data)) == (m.bus, m.id, m.extended, m.dlc)
        got = variety.decode_frame(rows[m.name], frame.data)
        ctx = variety.Ctx(car, car.state.t, 0, random.Random(0))
        for f in m.fields:
            if f.name not in got or f.kind in ("teller", "checksum"):
                continue
            if f.kind == "constant":
                assert got[f.name] == f.const * f.scale + f.offset, f.name
            elif f.fn is not None:
                tol = abs(f.scale) / 2 + 1e-9 + 6 * f.noise_lsb * abs(f.scale)
                assert abs(got[f.name] - f.fn(ctx)) <= tol, (m.name, f.name, got[f.name], f.fn(ctx))
            checked += 1
    assert checked > 60


def test_counters_checksums_constants_and_multiplex_behave_as_documented():
    car = VirtualCar(seed=1, variety=True, broadcast=False)
    prepare(car, 100.0)
    rows = {r["name"]: r for r in variety.truth_table(car, include_dbc=False)}
    traffic = variety.VarietyTraffic(car, seed=1)
    index = {m.name: i for i, m in enumerate(traffic.messages)}
    # counter: +1 per frame, wraps at its modulo; checksum valid over the other bytes
    frames = [traffic.encode(index["SYN_SPEED_RPM"]).data for _ in range(40)]
    counters = [variety.decode_frame(rows["SYN_SPEED_RPM"], d)["COUNTER"] for d in frames]
    assert counters == [i % 16 for i in range(40)]
    assert all(d[7] == variety.crc8_j1850(d[:7]) for d in frames)
    eight = [traffic.encode(index["SYN_DOORS"]).data for _ in range(300)]
    assert [d[3] for d in eight] == [i % 256 for i in range(300)]
    xs = [traffic.encode(index["SYN_STEER"]).data for _ in range(5)]
    assert all(d[7] == variety.xor8(d[:7]) for d in xs)
    # constants never change, whatever the car does
    texts = {traffic.encode(index["SYN_ID_TEXT"]).data for _ in range(5)}
    assert texts == {b"GIULIA24"}
    assert {d[2] for d in eight} == {0xA5}
    # multiplex: the selector walks 0..3 and the pressure/temperature fields follow the selected wheel
    car.body.set_tire_pressure("RL", 2.0)
    seen = {}
    for _ in range(8):
        d = traffic.encode(index["SYN_MUX"]).data
        got = variety.decode_frame(rows["SYN_MUX"], d)
        sel = int(got["MUX"])
        w = ("FL", "FR", "RL", "RR")[sel]
        assert f"PRESSURE_{w}" in got and sum(k.startswith("PRESSURE_") for k in got) == 1
        assert abs(got[f"PRESSURE_{w}"] - car.body.tire(w)[0]) < 0.001
        seen[sel] = got[f"PRESSURE_{w}"]
    assert set(seen) == {0, 1, 2, 3} and seen[2] < seen[0] - 0.3
    # every non-counter field has exactly the bits the table says: flipping one field leaves the others alone
    for m in traffic.messages:
        base = bytearray(traffic.encode(index[m.name]).data)
        for f in m.fields:
            if f.mux is not None:
                continue
            other = bytearray(base)
            variety.put_raw(other, f.start, f.length, f.order, (variety.get_raw(bytes(base), f.start, f.length, f.order) ^ ((1 << f.length) - 1)))
            changed = {k for k in range(m.dlc) if other[k] != base[k]}
            allowed = {b for b, _ in variety.positions(f.start, f.length, f.order)}
            assert changed == allowed, (m.name, f.name)


def test_event_and_slow_fields_change_when_the_docs_say_they_do():
    car = VirtualCar(seed=1, variety=True, broadcast=False)
    traffic = variety.VarietyTraffic(car, seed=1)
    index = {m.name: i for i, m in enumerate(traffic.messages)}
    rows = {r["name"]: r for r in variety.truth_table(car, include_dbc=False)}
    wipers = []
    for t in (0.0, 19.9, 20.1, 41.0, 61.0):
        car.drive.state.t = t
        wipers.append(variety.decode_frame(rows["SYN_EVENT"], traffic.encode(index["SYN_EVENT"]).data)["WIPER"])
    assert wipers == [0, 0, 1, 2, 0]
    car.drive.state.t = 3.0
    up1 = variety.decode_frame(rows["SYN_UPTIME"], traffic.encode(index["SYN_UPTIME"]).data)["UPTIME"]
    car.drive.state.t = 4.0
    up2 = variety.decode_frame(rows["SYN_UPTIME"], traffic.encode(index["SYN_UPTIME"]).data)["UPTIME"]
    assert (up1, up2) == (3, 4)
    # noise: the IMU frames differ from each other although the car stands still
    still = {traffic.encode(index["SYN_IMU"]).data[:6] for _ in range(30)}
    assert len(still) > 5


async def test_variety_traffic_on_the_bus_only_when_asked_and_not_behind_the_gateway():
    async def collect(car: VirtualCar, seconds: float) -> list[CanFrame]:
        frames: list[CanFrame] = []
        car.attach(frames.append)
        await car.start()
        await asyncio.sleep(seconds)
        await car.stop()
        return frames

    on = await collect(VirtualCar(variety=True), 1.2)
    seen = {(f.bus, f.arb_id, f.extended) for f in on}
    for m in variety.MESSAGES:
        assert (m.bus, m.id, m.extended) in seen, m.name
    for f in on:
        key = (f.bus, f.arb_id, f.extended)
        if key in variety.BY_ID:
            assert len(f.data) == variety.BY_ID[key].dlc
    off = await collect(VirtualCar(), 0.6)
    assert not {(f.bus, f.arb_id, f.extended) for f in off} & set(variety.BY_ID)
    gated = await collect(VirtualCar(variety=True, sgw="present"), 0.6)
    assert not {(f.bus, f.arb_id, f.extended) for f in gated} & set(variety.BY_ID)
    # rate: the 20 ms messages come about 50 times a second (scaled down a bit by the scheduler, never absurd)
    n = sum(1 for f in on if f.arb_id == 0x302 and f.bus == 0)
    assert 15 < n < 80


def test_decoder_view_of_a_broadcast_snapshot_matches_the_truth_table():
    car = VirtualCar(variety=True, seed=4)
    prepare(car, 80.0)
    b = Broadcast(car, seed=4)
    assert b.synth is not None
    frames = b.snapshot()
    rows = {(r["bus"], r["id"], r["extended"]): r for r in variety.truth_table(car)}
    dbc_checked = 0
    for fr in frames:
        row = rows[(fr.bus, fr.arb_id, fr.extended)]
        got = variety.decode_frame(row, fr.data)
        assert set(got) <= {f["name"] for f in row["fields"]}
        if row["truth"] == "dbc" and row["name"] in ("ABS_1", "EPS_1"):
            ref = next(i for i in b.items if i.message.name == row["name"]).message.decode(fr.data, scaling=True)
            for k, v in ref.items():
                assert got[k] == pytest.approx(v, abs=1e-6), (row["name"], k)
            dbc_checked += 1
    assert dbc_checked == 2 and len(frames) >= len(variety.MESSAGES) + 30


# ---- change feed ------------------------------------------------------------------------------------
def test_change_feed_is_bounded_and_shaped_like_the_decode_feed():
    feed = ChangeFeed(maxlen=3)
    got = []
    off = feed.subscribe(got.append)
    assert feed.record(1, 960, "SW_SELECT", 0, 0, "niets") is None          # no change, no event
    t0 = time.time()
    for i in range(5):
        feed.record(1, 960, "SW_DIR", i, i + 1, f"stap {i}")
    assert len(feed) == 3 and feed.total == 5 and len(got) == 5
    ev = feed.last(1)[0]
    assert set(ev) == {"t", "sim_t", "bus", "id", "field", "from", "to", "desc"} and ev["t"] >= t0
    assert feed.since(time.time() + 10) == [] and len(feed.since(0)) == 3
    off()
    feed.record(1, 960, "SW_DIR", 9, 10, "later")
    assert len(got) == 5
    feed.subscribe(lambda e: 1 / 0)
    feed.record(1, 960, "SW_DIR", 10, 11, "luisteraar faalt")               # a broken listener is ignored
    feed.clear()
    assert len(feed) == 0


async def test_mirror_button_changes_appear_in_the_feed_and_on_the_bus():
    car = VirtualCar(seed=1, broadcast=True)
    frames: list[CanFrame] = []
    car.attach(frames.append)
    await car.start()
    try:
        await asyncio.sleep(0.3)
        t_before = time.time()
        car.body.press_mirror("rechts", "omhoog", hold_s=0.6)
        await asyncio.sleep(1.4)
        t_after = time.time()
        feed = car.changes.since(t_before - 0.01)
        sw = [(e["field"], e["from"], e["to"]) for e in feed if e["id"] == 960]
        assert sw == [("SW_SELECT", 0, 2), ("SW_DIR", 0, 1), ("SW_SELECT", 2, 0), ("SW_DIR", 1, 0)]
        assert all(e["bus"] == 1 and t_before - 0.01 <= e["t"] <= t_after for e in feed)
        assert any("Spiegelknop" in e["desc"] and "rechter" in e["desc"] for e in feed)
        assert car.body.mirror_pos["R"][0] > 2.0                              # the held switch really moved the mirror
        # the broadcast says the same: SW_SELECT on the wire goes 0 -> 2 -> 0 inside the feed's time window
        msg = dbc.load("autocan_giulia_body_sim").get_message_by_name("MIRROR_SWITCH_SIM")
        wire = [msg.decode(f.data, decode_choices=False)["SW_SELECT"] for f in frames if f.bus == 1 and f.arb_id == 960]
        assert 2 in wire and wire[0] == 0 and wire[-1] == 0
        first_on = next(f.ts for f in frames if f.bus == 1 and f.arb_id == 960 and msg.decode(f.data, decode_choices=False)["SW_SELECT"] == 2)
        ev_on = next(e["t"] for e in feed if e["field"] == "SW_SELECT" and e["to"] == 2)
        assert abs(first_on - ev_on) < 0.4                               # same moment, within one broadcast period
        # fold button
        car.changes.clear()
        car.body.press_fold(0.3)
        await asyncio.sleep(2.2)
        names = [(e["field"], e["to"]) for e in car.changes.all()]
        assert ("SW_FOLD", 1) in names and ("SW_FOLD", 0) in names and ("FOLDED", 2) in names
    finally:
        await car.stop()


async def test_replayed_frames_and_other_buttons_are_told_apart_in_the_feed():
    car = VirtualCar(seed=1, broadcast=True)
    await car.start()
    try:
        car.changes.clear()
        car.receive(mirror_switch_frame(1, 1))             # somebody else puts a frame on the bus: not a button press
        await asyncio.sleep(0.2)
        assert not [e for e in car.changes.all() if e["id"] == 960]
        assert [e for e in car.changes.all() if e["field"] == "MOVING"]        # but the mirror did move
        car.body.turn_knob(2)
        await asyncio.sleep(0.4)
        assert any(e["field"] == "DNA_MODE" and e["to"] == 2 and "dynamisch" in e["desc"] for e in car.changes.all())
        with pytest.raises(ValueError):
            car.body.press_mirror("midden", "omhoog")
    finally:
        await car.stop()


async def test_seat_heating_event_needs_the_right_counter_and_is_reported():
    car = VirtualCar(seed=1, broadcast=True)
    frames: list[CanFrame] = []
    car.attach(frames.append)
    await car.start()
    try:
        await asyncio.sleep(0.4)
        last = max((f for f in frames if f.bus == 1 and f.arb_id == SEAT_HEAT_ID), key=lambda f: f.ts)
        counter = last.data[6] & 0x0F
        data = bytearray(8)
        data[0] = 0x02                                                   # driver seat heating stage 2
        data[6] = (counter + 1) & 0x0F
        data[7] = giorgio_checksum(SEAT_HEAT_ID, bytes(data))
        car.changes.clear()
        car.receive(CanFrame(arb_id=SEAT_HEAT_ID, data=bytes(data), bus=1))
        ev = car.changes.all()
        assert [(e["field"], e["from"], e["to"]) for e in ev] == [("HEAT_DRV", 0, 2)] and ev[0]["id"] == SEAT_HEAT_ID
        car.changes.clear()
        await asyncio.sleep(0.35)                                          # the car's own counter moves on
        car.receive(CanFrame(arb_id=SEAT_HEAT_ID, data=bytes(data), bus=1))      # the same frame again: stale counter
        assert car.changes.all() == [] and car.body.rejected_count >= 1
    finally:
        await car.stop()


# ---- ELM clone behaviours ---------------------------------------------------------------------------
class Client:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer

    async def cmd(self, text: str, timeout: float = 3.0) -> str:
        self.w.write(text.encode() + b"\r")
        await self.w.drain()
        return (await asyncio.wait_for(self.r.readuntil(b">"), timeout)).decode()

    async def lines(self, text: str, timeout: float = 3.0) -> list[str]:
        out = await self.cmd(text, timeout)
        return [ln for ln in out.replace("\n", "").split("\r") if ln and ln != ">"]

    async def close(self) -> None:
        self.w.close()
        try:
            await asyncio.wait_for(self.w.wait_closed(), 1.0)
        except (ConnectionError, asyncio.TimeoutError):
            pass


async def elm_with(clone):
    car = VirtualCar(broadcast=False)
    bus = SimBus(car)
    await car.start()
    emu = ElmEmulator(bus, port=0, reset_delay=0.01, clone=clone)
    port = await emu.start()
    r, w = await asyncio.open_connection("127.0.0.1", port)
    return car, emu, Client(r, w)


async def stop_all(car, emu, client):
    await client.close()
    await emu.stop()
    await car.stop()


def test_clone_profiles_are_described_and_resolved():
    assert elm_clones.get(None) is elm_clones.GENUINE and elm_clones.get("echt").genuine
    assert elm_clones.get("Kloon-TDA99").key == "kloon_tda99"
    with pytest.raises(ValueError, match="onbekend kloon-profiel"):
        elm_clones.get("nep")
    keys = [d["key"] for d in elm_clones.describe()]
    assert keys == ["echt", "echt_v23", "kloon_halve_set", "kloon_tda99", "kloon_bevriest", "kloon_kapt_af", "kloon_valt_weg"]
    half = elm_clones.get("kloon_halve_set")
    assert half.is_missing("CAF0") and half.is_missing("FCSH7E0") and half.is_missing("CRA7E8")
    assert not half.is_missing("E0") and not half.is_missing("SH7E0") and not half.is_missing("SP6")
    assert not half.genuine and elm_clones.get("kloon_bevriest").freeze_total_bytes == 20
    with pytest.raises(SystemExit):
        parse_args(["--elm-clone", "nep"])
    assert parse_args(["--elm-clone", "kloon_tda99"]).elm_clone == "kloon_tda99"


async def test_genuine_profile_changes_nothing():
    car, emu, c = await elm_with("echt")
    try:
        assert await c.cmd("ATZ") == "ATZ\r\r\rELM327 v2.1\r\r>"
        assert await c.cmd("ATE0") == "ATE0\rOK\r\r>"
        for at in ("CAF0", "CAF1", "FCSH7E0", "CRA7E8", "ST64", "AT1", "CP18"):
            assert await c.lines(f"AT{at}") == ["OK"], at
        assert await c.lines("AT@1") == ["OBDII to RS232 Interpreter"]
    finally:
        await stop_all(car, emu, c)


async def test_half_set_clone_answers_question_mark_to_missing_commands_only():
    car, emu, c = await elm_with("kloon_halve_set")
    try:
        assert await c.cmd("ATZ") == "ATZ\r\r\rELM327 v2.1\r\r>"       # claims to be a normal v2.1
        assert await c.cmd("ATE0") == "ATE0\rOK\r\r>"                   # E0 is in the half the clone has
        assert await c.lines("ATI") == ["ELM327 v2.1"]
        for at in ("CAF0", "CFC0", "FCSH7E0", "FCSD300000", "FCSM1", "CRA7E8", "CF7E8", "CM7FF", "ST64", "AT1", "CP18",
                   "MA", "@1"):
            assert await c.lines(f"AT{at}") == ["?"], at
        for at in ("SH7E0", "SP6", "S1", "H0", "L0", "DPN", "RV", "E0"):
            out = await c.lines(f"AT{at}")
            assert out and out != ["?"], at
        # the car still answers normal requests: a half-set clone is limited, not dead
        assert (await c.lines("010C"))[-1].startswith("41 0C")
    finally:
        await stop_all(car, emu, c)


async def test_tda99_clone_shows_its_firmware_and_is_slow():
    car, emu, c = await elm_with("kloon_tda99")
    try:
        await c.cmd("ATE0")
        assert await c.lines("ATI") == ["ELM327 v2.1"]                    # still claims v2.1
        assert await c.lines("AT@1") == ["TDA99 V0.34.0628C"]
        assert await c.lines("ATCAF0") == ["?"]                           # and is incomplete
        t0 = time.monotonic()
        await c.cmd("ATH0")
        assert time.monotonic() - t0 >= 0.11
    finally:
        await stop_all(car, emu, c)


async def test_freezing_clone_goes_silent_after_a_big_multiframe_answer_but_small_ones_work():
    car, emu, c = await elm_with("kloon_bevriest")
    try:
        await c.cmd("ATE0")
        await c.lines("ATSP6")
        assert (await c.lines("010C"))[-1].startswith("41 0C")            # a small answer is fine
        c.w.write(b"0902\r")                                               # VIN: 20-byte multi-frame answer
        await c.w.drain()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(c.r.readuntil(b">"), 1.0)             # no answer, no prompt: frozen
        c.w.write(b"ATI\r")
        await c.w.drain()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(c.r.readuntil(b">"), 0.6)             # and it stays frozen
    finally:
        await stop_all(car, emu, c)
    # a new connection is a power cycle: it works again
    car, emu, c = await elm_with("kloon_bevriest")
    try:
        await c.cmd("ATE0")
        assert await c.lines("ATI") == ["ELM327 v2.1"]
    finally:
        await stop_all(car, emu, c)


async def test_truncating_clone_cuts_a_big_answer_after_the_first_frame_but_keeps_answering():
    car, emu, c = await elm_with("kloon_kapt_af")
    try:
        await c.cmd("ATE0")
        await c.lines("ATSP6")
        assert (await c.lines("010C"))[-1].startswith("41 0C")            # a small answer is fine
        lines = await c.lines("0902")                                      # VIN: 20-byte multi-frame answer
        assert lines[0] == "014" and not any("49 02 05" in ln for ln in lines), lines   # only the first frame arrives
        assert not any(ln.startswith("3:") for ln in lines)
        assert await c.lines("ATI") == ["ELM327 v2.1"]                     # unlike the freezing clone it still answers
    finally:
        await stop_all(car, emu, c)


async def test_genuine_elm_answers_ign_and_amc_but_every_clone_profile_says_question_mark_to_ign():
    car, emu, c = await elm_with("echt_v23")
    try:
        await c.cmd("ATE0")
        assert await c.lines("ATI") == ["ELM327 v2.3"]
        assert await c.lines("ATIGN") == ["ON"] and await c.lines("ATAMC") == ["00"]
    finally:
        await stop_all(car, emu, c)
    for key in ("kloon_halve_set", "kloon_tda99", "kloon_bevriest", "kloon_kapt_af", "kloon_valt_weg"):
        car, emu, c = await elm_with(key)
        try:
            await c.cmd("ATE0")
            assert await c.lines("ATIGN") == ["?"], key
        finally:
            await stop_all(car, emu, c)


async def test_a_genuine_elm_does_not_freeze_on_the_same_vin_request():
    car, emu, c = await elm_with("echt")
    try:
        await c.cmd("ATE0")
        await c.lines("ATSP6")
        lines = await c.lines("0902")
        assert lines[0] == "014" and any("49 02 01" in ln for ln in lines)
    finally:
        await stop_all(car, emu, c)


async def test_dropping_clone_closes_the_connection_after_its_command_budget():
    profile = elm_clones.CloneProfile("klein", "t", "t", drop_after_commands=5)
    car, emu, c = await elm_with(profile)
    try:
        for _ in range(5):
            assert (await c.cmd("ATI")).endswith("ELM327 v2.1\r\r>")
        c.w.write(b"ATI\r")
        await c.w.drain()
        rest = await asyncio.wait_for(c.r.read(), 2.0)                    # read() returns at EOF: the adapter went away
        assert b">" not in rest and b"ELM327" not in rest                 # at most the echo, never an answer
    finally:
        await stop_all(car, emu, c)
    # the ready-made profile has a budget of 30; the emulator keeps serving new clients
    car, emu, c = await elm_with("kloon_valt_weg")
    try:
        await c.cmd("ATE0")
        for _ in range(28):
            assert await c.lines("ATH0") == ["OK"]
        assert (await c.cmd("ATH0")).endswith("OK\r\r>")                 # command 30: still there
        c.w.write(b"ATH0\r")
        await c.w.drain()
        rest = await asyncio.wait_for(c.r.read(), 2.0)                    # command 31: gone (EOF)
        assert b">" not in rest
    finally:
        await stop_all(car, emu, c)


# ---- diesel option (v3.2): fuel type 04 and DPF temperatures (PID 7C), only when asked for --------------------------
async def test_diesel_car_reports_diesel_and_dpf_temperatures_and_a_petrol_car_neither():
    from autocan.kb import pids
    from autocan.sim.ecus import build_specs
    for diesel in (True, False):
        car = VirtualCar(broadcast=False, diesel=diesel)
        ecm = next(e for e in car.ecus if e.key == "ECM")
        assert ecm.spec.name.startswith("Motorregeling 2.2 diesel" if diesel else "Motorregeling 2.0 turbo")
        assert (0x7C in ecm.spec.mode01) is diesel
        from autocan.sim.ecus import mode01_value
        assert mode01_value(0x51, ecm) == (b"\x04" if diesel else b"\x01")
        raw = mode01_value(0x7C, ecm)
        assert (raw is not None) is diesel
        if diesel:
            car.state.engine_running, car.state.rpm, car.state.load_pct, car.state.coolant_c = True, 2000.0, 40.0, 90.0
            values = pids.decode(0x7C, mode01_value(0x7C, ecm))
            by_key = {v.key: v.value for v in values}
            assert set(by_key) == {"dpf_temp_1", "dpf_temp_2"}              # bank 1 inlet and outlet only (A = 0x03)
            assert 150 <= by_key["dpf_temp_1"] <= 400 and by_key["dpf_temp_2"] < by_key["dpf_temp_1"]
    assert VirtualCar.from_options({"diesel": True, "alles": True}).diesel and not VirtualCar.from_options({"alles": True}).diesel
    assert parse_args(["--diesel"]).diesel is True and car_options(parse_args(["--diesel"]))["diesel"] is True
