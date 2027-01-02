"""Selectable simulated cars (golf, corolla, focus, ev, oude, x29) next to the default Giulia. Simulation only: nothing here says
anything about a real car. Each car must differ from the others in what a tool can see: VIN, supported PIDs, codes, modules,
addressing, drive behaviour, and (where the repository bundles the opendbc file) the broadcast frames."""
from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

import pytest

from autocan.core.model import CanFrame
from autocan.kb import vin as kbvin
from autocan.sim import ElmEmulator, SimBus, VirtualCar
from autocan.sim import carsignals
from autocan.sim.__main__ import car_options, parse_args
from autocan.sim.broadcast import Broadcast
from autocan.sim.drive import DriveCycle
from autocan.sim.ecus import VIN, mode01_value
from autocan.sim.registry import CAR_REGISTRY, DEFAULT_CAR, PROFILES, names, profile
from autocan.vehicles import dbcs
from sim_helpers import Tester, vin_check
from test_sim_elm import Client

ROOT = Path(__file__).resolve().parents[2]
OTHER = [n for n in names() if n != DEFAULT_CAR]
EXPECTED_WMI = {"giulia": "ZAR", "golf": "WVW", "corolla": "SB1", "focus": "WF0", "ev": "LC0", "oude": "W0L", "x29": "2C4"}
EXPECTED_MAKE = {"giulia": "Alfa", "golf": "Volkswagen", "corolla": "Toyota", "focus": "Ford", "ev": "BYD", "oude": "Opel",
                 "x29": "Chrysler"}


class AnyTester(Tester):
    """Tester that keeps every frame on bus 0 (the cars here use response ids all over 0x700-0x7FF, not only 7E8-7EF)."""

    def _on(self, f: CanFrame) -> None:
        self.log.append((time.monotonic(), f))
        if f.bus == 0:
            self.q.put_nowait(f)


def advance(car: VirtualCar, seconds: float) -> None:
    for _ in range(int(seconds / 0.05)):
        car.drive.step(0.05)


def freeze(car: VirtualCar) -> None:
    car.drive.step = lambda dt: None          # type: ignore[method-assign]


async def started(name: str, **kw) -> VirtualCar:
    car = VirtualCar(car=name, broadcast=kw.pop("broadcast", False), **kw)
    await car.start()
    return car


def supported_from(answer: bytes) -> set[int]:
    bits = int.from_bytes(answer[2:6], "big")
    return {i for i in range(1, 33) if bits & (1 << (32 - i))}


# ---- registry -------------------------------------------------------------------------------------
def test_registry_lists_every_car_with_the_agreed_fields():
    assert [c["name"] for c in CAR_REGISTRY] == ["giulia", "golf", "corolla", "focus", "ev", "oude", "x29"]
    assert names() == [c["name"] for c in CAR_REGISTRY] and DEFAULT_CAR == "giulia"
    for c in CAR_REGISTRY:
        assert {"name", "label", "make", "model", "fuel", "vin"} <= set(c)
        assert all(c[k] for k in ("name", "label", "make", "model", "fuel", "vin"))
    assert len({c["vin"] for c in CAR_REGISTRY}) == len(CAR_REGISTRY)
    assert len({c["label"] for c in CAR_REGISTRY}) == len(CAR_REGISTRY)
    assert {c["fuel"] for c in CAR_REGISTRY} >= {"benzine", "diesel", "elektrisch"}
    assert any(c["fuel"].startswith("hybride") for c in CAR_REGISTRY)


@pytest.mark.parametrize("name", names())
def test_each_vin_has_a_real_manufacturer_code_a_valid_check_digit_and_a_fictional_serial(name):
    p = profile(name)
    vin = p.vin
    assert len(vin) == 17 and re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin)
    assert vin[:3] == EXPECTED_WMI[name]
    assert vin_check(vin) and kbvin.check_digit(vin) == vin[8]
    d = kbvin.decode(vin)
    assert d["manufacturer"] and EXPECTED_MAKE[name] in d["manufacturer"], d["manufacturer"]
    assert d["model_year"] == p.year, (d["model_year"], p.year)
    if name != "giulia":
        assert vin.endswith("TE5T0" + vin[-1]) and "TE5T" in vin        # clearly fictional
    assert VirtualCar(car=name, broadcast=False).vin == vin


def test_the_giulia_stays_the_default_and_nothing_about_it_changed():
    assert VirtualCar(broadcast=False).vin == VIN == profile("giulia").vin == VirtualCar(car="giulia", broadcast=False).vin
    c = VirtualCar(broadcast=False)
    assert c.name == "Alfa Romeo Giulia 2.0 (simulatie)" and c.profile.name == "giulia"
    assert [e.key for e in c.ecus] == ["ECM", "TCM", "ABS", "EPS", "BCM", "IPC", "RADAR", "CAMERA"]
    assert VirtualCar.from_options({}).profile.name == "giulia"
    assert VirtualCar.from_options({"extended": True, "buses": 2}).extended and VirtualCar.from_options({"buses": 2}).buses == 2


def test_an_unknown_car_is_refused_in_plain_dutch():
    with pytest.raises(ValueError, match="onbekende auto"):
        VirtualCar(car="trabant")
    with pytest.raises(ValueError, match="kies uit"):
        VirtualCar.from_options({"car": "trabant"})
    assert VirtualCar.from_options({"car": " GOLF "}).profile.name == "golf"
    assert VirtualCar.from_options({"auto": "ev"}).profile.name == "ev"


def test_options_that_describe_the_alfa_do_not_leak_into_other_cars():
    c = VirtualCar.from_options({"car": "golf", "alles": True, "v3": True, "extended": True, "buses": 3})
    assert not c.extended and c.buses == 1                      # the golf has 11-bit addressing and one bus
    assert not (c.proxi_enabled or c.obdb_enabled or c.variety_enabled or c.bcm_lock)
    assert c.diesel and c.fuel_code == 0x04
    assert VirtualCar.from_options({"car": "x29", "extended": False}).extended
    assert not VirtualCar.from_options({"car": "oude"}).broadcast_enabled
    assert VirtualCar(diesel=True, broadcast=False).fuel_code == 0x04 and VirtualCar(broadcast=False).fuel_code == 0x01


# ---- one profile per car: modules, addressing, PIDs -------------------------------------------------
def test_each_car_has_its_own_module_list_and_addressing():
    mods = {n: [e.key for e in VirtualCar(car=n, broadcast=False).ecus] for n in names()}
    assert len({tuple(v) for v in mods.values()}) == len(mods)                    # no two cars share a list
    assert mods["oude"] == ["ECM"]
    assert "TCM" not in mods["focus"] and "TCM" in mods["golf"] and "HV" in mods["corolla"] and "BMS" in mods["ev"]
    golf = VirtualCar(car="golf", broadcast=False)
    ids = {e.key: (e.rx_id, e.tx_id, e.extended) for e in golf.ecus}
    assert ids["ECM"] == (0x7E0, 0x7E8, False) and ids["TCM"] == (0x7E1, 0x7E9, False)
    assert ids["ABS"] == (0x713, 0x77D, False) and ids["EPS"] == (0x712, 0x77C, False)     # VW-style: answer at request + 0x6A
    assert not any(e.extended for e in golf.ecus)
    x29 = VirtualCar(car="x29", broadcast=False)
    assert x29.extended and all(e.extended for e in x29.ecus)
    assert {e.key: e.rx_id for e in x29.ecus}["ECM"] == 0x18DA10F1 and {e.key: e.rx_id for e in x29.ecus}["TCM"] == 0x18DA18F1
    assert {e.key: e.tx_id for e in x29.ecus}["ECM"] == 0x18DAF110
    ford = {e.key: (e.rx_id, e.tx_id) for e in VirtualCar(car="focus", broadcast=False).ecus}
    assert ford["BCM"] == (0x726, 0x72E) and ford["ABS"] == (0x760, 0x768)
    toyota = {e.key: (e.rx_id, e.tx_id) for e in VirtualCar(car="corolla", broadcast=False).ecus}
    assert toyota["HV"] == (0x7E2, 0x7EA) and toyota["ABS"] == (0x7B0, 0x7B8)


def test_every_pid_a_car_claims_has_a_value_and_the_others_do_not():
    for n in names():
        car = VirtualCar(car=n, broadcast=False)
        advance(car, 5.0)
        for ecu in car.ecus:
            for pid in ecu.spec.mode01:
                assert ecu.pid_data(pid) is not None, (n, ecu.key, hex(pid))
            assert ecu.pid_data(0xFE) is None


def test_the_cars_support_different_sets_of_pids():
    sets = {n: frozenset(VirtualCar(car=n, broadcast=False).ecu("ECM").spec.mode01) for n in names()}
    assert len(set(sets.values())) == len(sets)
    assert len(sets["oude"]) == 12 and max(sets["oude"]) < 0x20
    assert 0x0C in sets["golf"] and 0x7C in sets["golf"] and not (sets["golf"] & {0x03, 0x06, 0x07, 0x13, 0x15, 0x34, 0x44})
    assert 0x7C not in sets["focus"] and {0x06, 0x07, 0x44} <= sets["focus"]
    assert sets["ev"] == {0x01, 0x0D, 0x1C, 0x42, 0x46, 0x5B, 0xA6, 0xB2}
    assert not (sets["ev"] & {0x04, 0x05, 0x0B, 0x0C, 0x0F, 0x10, 0x11, 0x2F, 0x51, 0x5C, 0x06, 0x07})   # no engine, no coolant, no fuel, no exhaust
    assert 0x5B in VirtualCar(car="corolla", broadcast=False).ecu("HV").spec.mode01


def test_each_car_has_its_own_trouble_codes():
    codes = {}
    for n in names():
        car = VirtualCar(car=n, broadcast=False)
        codes[n] = {(e.key, d.code) for e in car.ecus for d in e.dtcs}
    assert ("ECM", "P0420") in codes["giulia"] and ("ECM", "P2002") in codes["golf"] and ("ECM", "P0A94") not in codes["golf"]
    assert ("HV", "P0A94") in codes["corolla"] and ("BCM", "B1318") in codes["focus"] and ("ECM", "P0AFA") in codes["ev"]
    assert ("ECM", "P0420") in codes["oude"] and ("ECM", "P0456") in codes["x29"]
    assert len({frozenset(v) for v in codes.values()}) == len(codes)


@pytest.mark.parametrize("name,fuel", [("giulia", 0x01), ("golf", 0x04), ("corolla", 0x11), ("focus", 0x01), ("ev", 0x08),
                                       ("x29", 0x01)])
def test_fuel_type_pid_follows_the_car(name, fuel):
    car = VirtualCar(car=name, broadcast=False)
    ecm = car.ecu("ECM")
    assert mode01_value(0x51, ecm) == bytes([fuel])
    if name in ("ev",):
        assert 0x51 not in ecm.spec.mode01


def test_readiness_bits_follow_diesel_petrol_and_electric():
    def pid01(name):
        car = VirtualCar(car=name, broadcast=False)
        return mode01_value(0x01, car.ecu("ECM"))
    golf, focus, ev = pid01("golf"), pid01("focus"), pid01("ev")
    assert golf[1] & 0x08 and not focus[1] & 0x08                 # byte B bit 3: compression ignition
    assert golf[2] == 0xEB and focus[2] == 0x65                   # byte C: diesel monitors (NMHC, NOx, boost, exhaust sensor, PM, EGR) vs petrol (cat, evap, O2, heater)
    assert golf[3] == 0x00 and focus[3] == 0x04                   # nothing "not yet complete" on a diesel; a petrol car never completes the evap test (as the giulia)
    assert ev[1:] == b"\x00\x00\x00"                              # an electric car has no emission monitors
    assert golf[0] & 0x80 and not pid01("corolla")[0] & 0x80     # P2002 lights the lamp of the golf, the corolla's code is only pending


# ---- over the wire --------------------------------------------------------------------------------------
async def test_golf_answers_on_11_bit_ids_with_its_vin_and_vw_style_modules():
    car = await started("golf")
    try:
        t = AnyTester(car)
        out = await t.request(0x7DF, b"\x01\x00")
        assert set(out) == {0x7E8, 0x7E9}
        assert supported_from(out[0x7E8][0]) >= {0x01, 0x04, 0x05, 0x0C, 0x0D, 0x0F, 0x10, 0x1C, 0x1F}
        assert 0x03 not in supported_from(out[0x7E8][0])
        vin = (await t.request(0x7E0, b"\x09\x02"))[0x7E8][0][3:].decode()
        assert vin == profile("golf").vin
        # a UDS module on its VW-style ids answers the VIN DID, and the Giulia's 29-bit ids get nothing
        assert (await t.request(0x713, b"\x22\xf1\x90", fc_ids={0x77D: 0x713}))[0x77D][0] == b"\x62\xf1\x90" + vin.encode()
        assert (await t.request(0x712, b"\x22\xf1\x90", fc_ids={0x77C: 0x712}))[0x77C][0][3:] == vin.encode()
        assert await t.request(0x18DA28F1, b"\x22\xf1\x90", ext=True, window=0.1) == {}
        assert (await t.request(0x7E0, b"\x01\x51"))[0x7E8][0] == b"\x41\x51\x04"
        dpf = (await t.request(0x7E0, b"\x01\x7c"))[0x7E8][0]
        assert dpf[:3] == b"\x41\x7c\x03"
        assert (await t.request(0x7E0, b"\x01\x44"))[0x7E8][0] == b"\x7f\x01\x31"          # a diesel has no lambda PID
    finally:
        await car.stop()


async def test_x29_uses_29_bit_ids_for_everything_and_ignores_11_bit_requests():
    car = await started("x29")
    try:
        t = AnyTester(car)
        out = await t.request(0x18DB33F1, b"\x01\x00", ext=True)
        assert set(out) == {0x18DAF110, 0x18DAF118}
        assert await t.request(0x7DF, b"\x01\x00", window=0.1) == {}
        assert await t.request(0x7E0, b"\x01\x00", window=0.1) == {}
        vin = (await t.request(0x18DA10F1, b"\x09\x02", ext=True))[0x18DAF110][0][3:].decode()
        assert vin == profile("x29").vin
        assert (await t.request(0x18DA28F1, b"\x22\xf1\x90", ext=True))[0x18DAF128][0][3:] == vin.encode()
    finally:
        await car.stop()


async def test_oude_answers_slowly_with_twelve_pids_only_obd_and_only_the_engine_computer():
    car = await started("oude")
    golf = await started("golf")
    try:
        t = AnyTester(car)
        t0 = time.monotonic()
        out = await t.request(0x7DF, b"\x01\x00", window=0.4)
        slow = time.monotonic() - t0
        assert set(out) == {0x7E8} and len(supported_from(out[0x7E8][0])) == 12
        # latency of the first answer frame (not the collection window): measured on the log
        t.drain()
        t.log.clear()
        t.send(0x7E0, b"\x02\x01\x0d")
        sent = time.monotonic()
        f = await t.frame(1.0)
        old_latency = time.monotonic() - sent
        assert f is not None and f.data[1:3] == b"\x41\x0d"
        tg = AnyTester(golf)
        tg.send(0x7E0, b"\x02\x01\x0d")
        sent = time.monotonic()
        assert await tg.frame(1.0) is not None
        golf_latency = time.monotonic() - sent
        assert old_latency >= 0.06 and golf_latency < old_latency
        assert slow >= 0.06
        # no UDS at all: the VIN comes by OBD mode 09 only
        assert (await t.request(0x7E0, b"\x22\xf1\x90"))[0x7E8][0] == b"\x7f\x22\x11"
        assert (await t.request(0x7E0, b"\x19\x02\xff"))[0x7E8][0] == b"\x7f\x19\x11"
        assert (await t.request(0x7E0, b"\x09\x02"))[0x7E8][0][3:].decode() == profile("oude").vin
        assert (await t.request(0x7E0, b"\x0a"))[0x7E8][0] == b"\x7f\x0a\x11"             # no permanent codes on this old car
        # nobody else is home
        for rid in (0x7E1, 0x713, 0x7E2):
            assert await t.request(rid, b"\x01\x00", window=0.1) == {}
        assert await t.request(0x18DB33F1, b"\x01\x00", ext=True, window=0.1) == {}
    finally:
        await car.stop()
        await golf.stop()


async def test_oude_sends_no_broadcast_traffic_and_a_golf_does():
    quiet = VirtualCar(car="oude", broadcast=True)
    noisy = VirtualCar(car="golf", broadcast=True)
    seen_q: list[CanFrame] = []
    seen_n: list[CanFrame] = []
    quiet.attach(seen_q.append)
    noisy.attach(seen_n.append)
    await quiet.start()
    await noisy.start()
    try:
        await asyncio.sleep(0.8)
    finally:
        await quiet.stop()
        await noisy.stop()
    assert not quiet.broadcast_enabled and seen_q == []
    assert len(seen_n) > 100 and {f.bus for f in seen_n} == {0}


async def test_focus_has_no_gearbox_computer_and_ev_has_no_engine_pids_on_the_wire():
    focus = await started("focus")
    ev = await started("ev")
    try:
        t = AnyTester(focus)
        out = await t.request(0x7DF, b"\x01\x00")
        assert set(out) == {0x7E8}                                  # a manual gearbox: only the engine computer
        assert await t.request(0x7E1, b"\x01\x00", window=0.1) == {}
        assert (await t.request(0x760, b"\x22\xf1\x90", fc_ids={0x768: 0x760}))[0x768][0][3:].decode() == profile("focus").vin
        te = AnyTester(ev)
        out = await te.request(0x7DF, b"\x01\x00")
        assert set(out) == {0x7E8} and supported_from(out[0x7E8][0]) == {0x01, 0x0D, 0x1C, 0x20}
        for pid in (0x0C, 0x05, 0x2F, 0x51, 0x04):
            assert (await te.request(0x7E0, bytes([0x01, pid])))[0x7E8][0] == bytes([0x7F, 0x01, 0x31]), hex(pid)
        assert (await te.request(0x7E0, b"\x01\x0d"))[0x7E8][0][:2] == b"\x41\x0d"
        assert (await te.request(0x7E3, b"\x22\x50\x01", fc_ids={0x7EB: 0x7E3}))[0x7EB][0][:3] == b"\x62\x50\x01"      # the battery module answers its own DID
    finally:
        await focus.stop()
        await ev.stop()


async def test_corolla_battery_module_and_hybrid_ecu_answer_with_their_own_ids():
    car = await started("corolla")
    try:
        t = AnyTester(car)
        out = await t.request(0x7DF, b"\x01\x00")
        assert set(out) == {0x7E8, 0x7EA}
        assert supported_from(out[0x7EA][0]) == {0x01, 0x20}
        soc = (await t.request(0x7DF, b"\x01\x5b"))
        assert set(soc) == {0x7EA} and soc[0x7EA][0][:2] == b"\x41\x5b"
        assert abs(soc[0x7EA][0][2] * 100 / 255 - 58.0) < 1.0
        assert (await t.request(0x7E0, b"\x01\x51"))[0x7E8][0] == b"\x41\x51\x11"
    finally:
        await car.stop()


async def test_every_car_answers_obd_dtc_and_clear_codes():
    for n in names():
        car = await started(n, extended=False)
        try:
            t = AnyTester(car)
            tx, ext = (0x18DB33F1, True) if car.extended else (0x7DF, False)
            codes = await t.request(tx, b"\x03", ext=ext)
            assert codes, n
            assert any(len(v[0]) > 2 and v[0][0] == 0x43 and v[0][1] > 0 for v in codes.values()), (n, codes)
            await t.request(tx, b"\x04", ext=ext, window=0.6)
            after = await t.request(tx, b"\x03", ext=ext)
            assert all(v[0][1] == 0 for v in after.values()), (n, after)
        finally:
            await car.stop()


# ---- drive behaviour -------------------------------------------------------------------------------------
def test_corolla_has_no_rpm_while_driving_slowly_on_the_battery():
    car = VirtualCar(car="corolla", broadcast=False)
    low_rpm0 = fast_on = engine_starts = 0
    seen_engine = False
    for _ in range(int(500 / 0.05)):
        car.drive.step(0.05)
        st = car.state
        if st.ready and 5 < st.speed_kmh < 30 and not st.engine_running:
            assert st.rpm == 0.0 and mode01_value(0x0C, car.ecu("ECM")) == b"\x00\x00"
            assert st.fuel_rate_lh == 0.0 and st.load_pct == 0.0
            low_rpm0 += 1
        if st.speed_kmh > 70:
            assert st.engine_running and st.rpm > 900
            fast_on += 1
        if st.engine_running and not seen_engine:
            engine_starts += 1
        seen_engine = st.engine_running
    assert low_rpm0 > 200 and fast_on > 200 and engine_starts >= 2    # the engine joins and leaves again, lap after lap
    assert car.state.gear == 0 and 20.0 <= car.state.soc_pct <= 80.0


def test_ev_never_has_an_engine_and_the_battery_drains():
    car = VirtualCar(car="ev", broadcast=False)
    soc0 = car.state.soc_pct
    top = 0.0
    for _ in range(int(400 / 0.05)):
        car.drive.step(0.05)
        st = car.state
        assert st.rpm == 0.0 and not st.engine_running and st.fuel_rate_lh == 0.0 and st.maf_gs == 0.0
        top = max(top, st.speed_kmh)
    assert top > 60 and car.state.soc_pct < soc0 - 0.2 and car.state.odometer_km > 14870.2
    assert car.state.power_kw != 0.0 and 12.0 < car.state.battery_v < 15.0


def test_a_diesel_shifts_lower_and_the_old_car_is_slower_than_the_giulia():
    def run(name):
        car = VirtualCar(car=name, broadcast=False)
        top = rpm = 0.0
        for _ in range(int(400 / 0.05)):
            car.drive.step(0.05)
            top = max(top, car.state.speed_kmh)
            rpm = max(rpm, car.state.rpm)
        return top, rpm, car
    g_top, g_rpm, _ = run("giulia")
    d_top, d_rpm, golf = run("golf")
    o_top, o_rpm, old = run("oude")
    assert d_rpm < 4600 and g_rpm > d_rpm + 200            # a diesel never revs like the turbo petrol of the giulia
    assert o_top < g_top - 10 and o_top < 105              # the 2006 car does not go as fast
    assert golf.state.odometer_km != old.state.odometer_km != VirtualCar(broadcast=False).state.odometer_km
    assert golf.state.coolant_c <= 90.0 and golf.state.fuel_level_pct < 71.0


def test_default_drive_tune_is_the_giulia_and_a_tuned_cycle_differs():
    a, b = DriveCycle(seed=1), DriveCycle(seed=1, tune=profile("golf").tune)
    for _ in range(3000):
        a.step(0.05)
        b.step(0.05)
    assert (a.state.rpm, a.state.gear) != (b.state.rpm, b.state.gear)
    assert a.tune.powertrain == "ice" and a.tune.gear_ratios[0] == 4.71


# ---- broadcast follows the bundled opendbc file --------------------------------------------------------------
def snapshot(name: str, **state):
    car = VirtualCar(car=name, broadcast=True)
    advance(car, 120.0)
    st = car.state
    for k, v in state.items():
        setattr(st, k, v)
    freeze(car)
    b = Broadcast(car)
    db = carsignals.load_dbc(car.profile.dbc)
    return car, b, db, {db.get_message_by_frame_id(f.arb_id).name: (f, db.get_message_by_frame_id(f.arb_id)) for f in b.snapshot()}


DBC_CASES = {
    "golf": ("vw_mqb", {"speed_kmh": 62.4, "rpm": 2100.0, "steering_deg": -33.3, "pedal_pct": 40.0, "coolant_c": 88.0},
             [("ESP_21", "ESP_v_Signal", 62.4, 0.02), ("Motor_12", "MO_Drehzahl_01", 2100.0, 0.5),
              ("LWI_01", "LWI_Lenkradwinkel", 33.3, 0.06), ("LWI_01", "LWI_VZ_Lenkradwinkel", 1, 0),
              ("Motor_20", "MO_Fahrpedalrohwert_01", 40.0, 0.3), ("Motor_07", "MO_Kuehlmittel_Temp", 88.0, 0.8),
              ("Motor_04", "MO_Anzeigedrehz", 2100.0, 3.0)]),
    "corolla": ("toyota_prius_2010_pt", {"speed_kmh": 62.4, "rpm": 2100.0, "steering_deg": 12.0, "pedal_pct": 40.0},
                [("SPEED", "SPEED", 62.4 * 0.621371, 0.01), ("POWERTRAIN", "ENGINE_RPM", 2100.0, 0.5),
                 ("GAS_PEDAL", "GAS_PEDAL", 0.40, 0.003)]),
    "focus": ("ford_cgea1_2_ptcan_2011", {"speed_kmh": 62.4, "rpm": 2100.0, "steering_deg": 12.0, "pedal_pct": 40.0,
                                          "coolant_c": 90.0},
              [("EngVehicleSpThrottle_CG1", "Veh_V_ActlEng", 62.4, 0.01), ("EngVehicleSpThrottle_CG1", "EngAout_N_Actl", 2100.0, 2.0),
               ("EngVehicleSpThrottle_CG1", "ApedPos_Pc_ActlArb", 40.0, 0.1), ("BrakeSnData_2_CG1", "SteWhlComp_An_Est", 12.0, 0.1),
               ("Engine_Data_6", "EngClnt_Te_Actl", 90.0, 0.5)]),
    "ev": ("byd_atto3", {"speed_kmh": 62.4, "steering_deg": 12.0, "pedal_pct": 40.0},
           [("WHEELSPEED_CLEAN", "WHEELSPEED_CLEAN", 62.4, 0.1), ("STEER_MODULE_2", "STEER_ANGLE_2", 12.0, 0.1),
            ("PEDAL", "GAS_PEDAL", 0.40, 0.01)]),
}


@pytest.mark.parametrize("name", list(DBC_CASES))
def test_broadcast_frames_decode_with_the_bundled_dbc_and_carry_the_simulated_values(name):
    dbc_name, state, checks = DBC_CASES[name]
    car, b, db, frames = snapshot(name, **state)
    assert car.profile.dbc == dbc_name and len(frames) == len(db.messages) > 5
    for msg, sig, expected, tol in checks:
        f, m = frames[msg]
        got = m.decode(f.data, decode_choices=False, scaling=True)[sig]
        assert abs(got - expected) <= tol, (name, msg, sig, got, expected)
        assert f.bus == 0 and f.extended == m.is_extended_frame and len(f.data) == m.length


@pytest.mark.parametrize("name", [n for n in OTHER if PROFILES[n].dbc])
def test_a_dbc_fingerprint_finds_the_file_the_car_follows(name):
    car, b, db, frames = snapshot(name)
    ids = [f.arb_id for f, _ in frames.values()]
    best = dbcs.fingerprint(ids, top=3)
    assert best and best[0]["name"] == f"{car.profile.dbc}.dbc", best
    assert best[0]["match"] > 0.9


def test_unmapped_signals_move_slowly_counters_roll_and_checksums_are_a_plain_xor():
    car = VirtualCar(car="golf", broadcast=True)
    advance(car, 60.0)
    b = Broadcast(car)
    item = next(i for i in b.items if i.message.name == "ESP_21")
    counters = []
    for _ in range(20):
        f = b.encode(item, car.state.t)
        d = item.message.decode(f.data, decode_choices=False, scaling=False)
        counters.append(d["COUNTER"])
        x = 0
        for byte in f.data[1:]:
            x ^= byte
        assert d["CHECKSUM"] == x                          # byte 0 is the checksum: the XOR of the others (not the maker's algorithm)
    assert counters == [(counters[0] + k) % 16 for k in range(20)]
    # a multiplexed message of the file is encodable too (all levels of the tree)
    assert all(b.encode(i, 0.0) is not None for i in b.items)


async def test_the_broadcast_period_follows_the_table_and_runs_on_bus_zero():
    car = VirtualCar(car="focus", broadcast=True)
    frames: list[CanFrame] = []
    car.attach(frames.append)
    await car.start()
    try:
        await asyncio.sleep(1.2)
    finally:
        await car.stop()
    fast = [f for f in frames if f.arb_id == 0x201]              # EngVehicleSpThrottle_CG1, 20 ms
    slow = [f for f in frames if f.arb_id == 0x156]              # Engine_Data_6, 100 ms
    assert len(fast) >= 25 and 4 <= len(slow) <= 16 and len(fast) > 2 * len(slow)
    assert {f.bus for f in frames} == {0}


# ---- ELM327 emulator in front of a car ---------------------------------------------------------------------
async def elm_for(name: str):
    car = VirtualCar(car=name, broadcast=False)
    bus = SimBus(car)
    await car.start()
    emu = ElmEmulator(bus, port=0, reset_delay=0.01)
    port = await emu.start()
    r, w = await asyncio.open_connection("127.0.0.1", port)
    c = Client(r, w)
    for cmd in ("ATZ", "ATE0", "ATL0", "ATS0", "ATH0"):
        await c.cmd(cmd)
    return car, emu, c


@pytest.mark.parametrize("name", OTHER)
async def test_an_elm327_in_front_of_each_car_finds_the_protocol_and_reads_the_vin(name):
    car, emu, c = await elm_for(name)
    try:
        assert await c.lines("ATSP0") == ["OK"]
        first = await c.lines("0100")
        assert first[0] == "SEARCHING..." and first[1].startswith("4100")
        assert any(":" in ln for ln in await c.lines("0902"))
        await c.lines("ATH1")                                        # two computers may answer through each other: the header tells them apart
        lines, n = await c.lines("0902"), 8 if car.extended else 3
        who = lines[0][:n]
        data = [bytes.fromhex(ln[n:]) for ln in lines if ln.startswith(who)][:3]
        assert (data[0][2:] + data[1][1:] + data[2][1:])[3:20].decode("latin-1") == car.vin, lines
        head = (await c.lines("0100"))[0]
        assert head.startswith("18DAF1") if car.extended else head.startswith("7E8"), head
    finally:
        await c.close()
        await emu.stop()
        await car.stop()


# ---- command lines, adapter, connect screen ---------------------------------------------------------------------
def test_sim_command_line_takes_a_car():
    assert car_options(parse_args([]))["seed"] == 1 and "car" not in car_options(parse_args([]))
    assert car_options(parse_args(["--auto", "golf"]))["car"] == "golf"
    assert VirtualCar.from_options(car_options(parse_args(["--auto", "x29"]))).extended
    with pytest.raises(SystemExit):
        parse_args(["--auto", "trabant"])


def test_the_app_flag_sim_auto_picks_a_car_and_implies_the_simulator():
    from autocan.__main__ import parse_args as app_args, sim_connect_body
    a = app_args(["--sim-auto", "Golf"])
    assert a.sim_auto == "golf" and not a.sim
    body = sim_connect_body(a)
    assert body["kind"] == "simulator" and body["options"]["car"] == "golf" and body["options"]["alles"]
    assert VirtualCar.from_options(body["options"]).profile.name == "golf"
    assert app_args([]).sim_auto is None and "car" not in sim_connect_body(app_args(["--sim"]))["options"]
    assert sim_connect_body(app_args(["--sim"]))["address"] == "giulia"
    with pytest.raises(SystemExit):
        app_args(["--sim-auto", "trabant"])


async def test_the_simulator_adapter_opens_the_chosen_car_with_its_own_name_and_buses():
    from autocan.adapters.simulator import SimulatorAdapter
    for name in ("oude", "golf", "giulia"):
        a = SimulatorAdapter(f"sim-{name}", {"car": name})
        info = await a.connect()
        try:
            assert info.extra["car"] == name
            assert (profile(name).label in info.name) or name == "giulia"
            assert len(info.buses) == (3 if name == "giulia" else 1)
        finally:
            await a.close()


def test_connect_screen_lists_the_same_cars_as_the_registry():
    src = (ROOT / "autocan" / "web" / "js" / "screens" / "connect.js").read_text(encoding="utf-8")
    block = src[src.index("export const SIM_CARS"):src.index("function hex4")]
    entries = re.findall(r"name: '([a-z0-9]+)', label: t\('([^']+)'\), hint: t\('([^']+)'\)", block)
    assert [e[0] for e in entries] == OTHER
    for name, label, hint in entries:
        assert label == profile(name).label
        assert not re.search(r"11-bit|29-bit|CAN|UDS|OBD|PID|DBC|ISO", hint)        # plain Dutch for people who know no cars
    assert "options: { car: c.name }" in src and "!(p.options && p.options.car)" in src
    assert not re.search(r"https?://", block)
