"""Simulator v2 scenarios: reverse, driving styles, knock, PID A4 + torque PIDs, comfort-bus buttons, rolling-counter
message, drive-mode knob, Security Gateway modes and the BCM Proxi block. Simulation only; nothing here says anything
about a real car."""
from __future__ import annotations

import asyncio
import statistics

import pytest

from autocan import dbc
from autocan.core.model import CanFrame
from autocan.sim import VirtualCar
from autocan.sim.__main__ import car_options, parse_args, serve
from autocan.sim.body import (DIR_DOWN, DIR_UP, SEL_LEFT, SEL_RIGHT, SEAT_HEAT_ID, mirror_switch_frame)
from autocan.sim.broadcast import Broadcast, giorgio_checksum
from autocan.sim.car import ALL_FEATURES
from autocan.sim.drive import GEAR_RATIOS, REVERSE_RATIO, DriveCycle
from sim_helpers import Tester

BCM = 0x18DA40F1          # request id of the BCM (29-bit)
TCM_11 = 0x7E1


def lap(d: DriveCycle, seconds: float, dt: float = 0.05) -> list:
    out = []
    for _ in range(int(seconds / dt)):
        d.step(dt)
        out.append(d.state.snapshot())
    return out


# ---- drive cycle: reverse, styles, knock, knob ------------------------------------------------------
def test_default_cycle_has_no_reverse_and_standard_style():
    states = lap(DriveCycle(seed=1), 200)
    assert not any(s.reverse for s in states) and all(s.gear >= 0 for s in states)
    assert {s.style for s in states} == {"standaard"}
    assert {s.drive_mode for s in states} == {1}
    assert all(s.timing_retard_deg == 0 for s in states)


def test_reverse_phase_selector_speed_and_steering():
    states = lap(DriveCycle(seed=1, reverse=True), 200)
    rev = [s for s in states if s.reverse]
    assert len(rev) > 100                                     # a few seconds per lap
    assert all(s.phase == "reverse" and s.gear == -1 for s in rev)
    assert 3.0 < max(s.speed_kmh for s in rev) <= 6.5          # creeping, magnitude only
    assert max(abs(s.steering_deg) for s in rev) > 60          # parking: big steering
    assert all(s.rpm < 1800 for s in rev if s.engine_running)
    # the cycle goes on afterwards: forward gears appear again after a reverse phase
    last_rev = max(i for i, s in enumerate(states) if s.reverse)
    assert any(s.gear > 0 for s in states[last_rev:])
    # standstill before and after: the car never changes direction while rolling
    for a, b in zip(states, states[1:]):
        if a.reverse != b.reverse:
            assert min(a.speed_kmh, b.speed_kmh) < 0.5


def test_styles_hard_eco_differ_clearly():
    res = {}
    for style in ("standaard", "eco", "hard"):
        st = lap(DriveCycle(seed=1, style=style), 180)
        running = [s for s in st if s.engine_running]
        res[style] = {"rpm": max(s.rpm for s in running), "speed": max(s.speed_kmh for s in running),
                      "load": max(s.load_pct for s in running), "pedal": max(s.pedal_pct for s in running),
                      "brake": max(s.brake_bar for s in running), "mode": {s.drive_mode for s in running}}
    assert res["eco"]["rpm"] < 2100 < res["hard"]["rpm"]
    assert res["eco"]["speed"] < res["standaard"]["speed"] < res["hard"]["speed"]
    assert res["eco"]["load"] < res["standaard"]["load"] < res["hard"]["load"]
    assert res["hard"]["pedal"] > 85 and res["eco"]["pedal"] < 35
    assert res["hard"]["brake"] > res["standaard"]["brake"] > res["eco"]["brake"]
    assert res["hard"]["rpm"] < 6500                                     # never past the red line
    assert (res["eco"]["mode"], res["standaard"]["mode"], res["hard"]["mode"]) == ({0}, {1}, {2})


def test_mix_runs_every_style_in_turn_and_keeps_the_default_lap_first():
    st = lap(DriveCycle(seed=1, style="mix"), 260)
    seen = []
    for s in st:
        if not seen or seen[-1] != s.style:
            seen.append(s.style)
    assert seen[:3] == ["standaard", "eco", "hard"]
    assert {s.drive_mode for s in st} == {0, 1, 2}


def test_unknown_style_and_bad_mode_are_refused():
    with pytest.raises(ValueError, match="rijstijl"):
        DriveCycle(style="sportief")
    with pytest.raises(ValueError, match="rijstijl"):
        VirtualCar(style="sportief")
    d = DriveCycle()
    with pytest.raises(ValueError):
        d.set_drive_mode(7)


def test_drive_mode_knob_overrides_and_releases():
    d = DriveCycle(seed=1, style="eco")
    lap(d, 5)
    assert d.state.drive_mode == 0
    d.set_drive_mode(2)
    lap(d, 70)                                  # even across a lap boundary
    assert d.state.drive_mode == 2
    d.set_drive_mode(None)
    assert d.state.drive_mode == 0


def test_knock_episodes_pull_timing_back_only_when_enabled():
    plain = lap(DriveCycle(seed=1, style="hard"), 120)
    assert max(s.timing_retard_deg for s in plain) == 0
    knock = lap(DriveCycle(seed=1, style="hard", knock=True), 120)
    assert max(s.timing_retard_deg for s in knock) >= 3.0
    loaded = [s for s in knock if s.load_pct > 60 and s.run_time_s > 10]
    med = statistics.median(s.timing_deg for s in loaded)
    assert min(s.timing_deg for s in loaded) <= med - 3.0                # a dip the indirect indicator can see
    # episodes are short and only under load
    assert all(s.load_pct > 40 for s in knock if s.timing_retard_deg > 0.5)
    eco = lap(DriveCycle(seed=1, style="eco", knock=True), 120)
    assert max(s.timing_retard_deg for s in eco) == 0                    # relaxed driving never knocks
    # a different seed gives different moments
    other = lap(DriveCycle(seed=5, style="hard", knock=True), 120)
    assert [round(s.timing_retard_deg, 2) for s in knock] != [round(s.timing_retard_deg, 2) for s in other]


def test_new_options_do_not_change_the_default_cycle():
    a = lap(DriveCycle(seed=3), 90)
    b = lap(DriveCycle(seed=3, reverse=False, style="standaard", knock=False), 90)
    assert [(s.speed_kmh, s.rpm, s.timing_deg, s.gear) for s in a] == [(s.speed_kmh, s.rpm, s.timing_deg, s.gear)
                                                                      for s in b]


# ---- PIDs ---------------------------------------------------------------------------------------
def test_pid_a4_only_with_the_option_and_ratio_per_gear():
    plain = VirtualCar(broadcast=False)
    assert plain.ecu("TCM").pid_data(0xA4) is None
    car = VirtualCar(broadcast=False, gear_pid=True)
    tcm = car.ecu("TCM")
    st = car.state
    st.engine_running = True
    for gear in range(1, 9):
        st.gear = gear
        data = tcm.pid_data(0xA4)
        assert len(data) == 4 and data[0] & 0x03 == 0x03
        assert int.from_bytes(data[2:], "big") == round(GEAR_RATIOS[gear - 1] * 1000)
    st.gear = -1
    assert int.from_bytes(tcm.pid_data(0xA4)[2:], "big") == round(REVERSE_RATIO * 1000)
    st.gear = 0
    assert tcm.pid_data(0xA4)[2:] == b"\x00\x00"
    st.engine_running = False
    st.gear = 4
    assert tcm.pid_data(0xA4)[2:] == b"\x00\x00"
    assert 0xA4 not in car.ecu("ECM").spec.mode01


async def test_pid_a4_on_the_bus_from_the_tcm_only():
    car = VirtualCar(broadcast=False, gear_pid=True)
    await car.start()
    try:
        t = Tester(car)
        out = await t.request(0x7DF, b"\x01\xa4")
        assert set(out) == {0x7E9}
        assert out[0x7E9][0][:2] == b"\x41\xa4" and len(out[0x7E9][0]) == 6
        out = await t.request(0x7DF, b"\x01\xa0")           # support bitmap of 0xA1..0xC0 lists A4 (bit for 0xA4)
        bits = int.from_bytes(out[0x7E9][0][2:], "big")
        assert bits & (1 << (32 - 4))
    finally:
        await car.stop()


def test_torque_pids_option():
    plain = VirtualCar(broadcast=False)
    ecm = plain.ecu("ECM")
    assert {0x61, 0x62, 0x63} <= ecm.spec.mode01 and ecm.pid_data(0x64) is None and ecm.pid_data(0x8E) is None
    car = VirtualCar(broadcast=False, torque_pids=True)
    ecm = car.ecu("ECM")
    car.state.engine_running = True
    car.state.rpm = 3000
    data = ecm.pid_data(0x64)
    assert len(data) == 5 and all(-125 <= b - 125 <= 130 for b in data)
    friction = ecm.pid_data(0x8E)[0] - 125
    assert 5 <= friction <= 35
    car.state.engine_running = False
    assert ecm.pid_data(0x8E)[0] - 125 == 0


# ---- comfort bus: broadcast frames carry the new state ------------------------------------------
def _snapshot(car: VirtualCar) -> dict[tuple[int, int], CanFrame]:
    return {(f.bus, f.arb_id): f for f in Broadcast(car).snapshot()}


def test_reverse_shows_on_the_bus_messages():
    car = VirtualCar(broadcast=False, reverse=True)
    giorgio, body = dbc.load("fca_giorgio"), dbc.load("autocan_giulia_body_sim")
    for rev in (False, True):
        car.state.reverse = rev
        car.state.speed_kmh = 5.0
        frames = _snapshot(car)
        eng = giorgio.get_message_by_name("ENGINE_1")
        assert giorgio.decode_message(eng.frame_id, frames[(0, eng.frame_id)].data)["REVERSE"] == int(rev)
        abs5 = giorgio.get_message_by_name("ABS_5")
        d = giorgio.decode_message(abs5.frame_id, frames[(0, abs5.frame_id)].data)
        assert (d["REVERSE_1"], d["FORWARD_1"]) == ((1, 0) if rev else (0, 1))
        assert body.decode_message(737, frames[(1, 737)].data)["REVERSE_LIGHT"] == int(rev)


def test_drive_mode_signal_follows_the_knob():
    car = VirtualCar(broadcast=False)
    body = dbc.load("autocan_giulia_body_sim")
    for mode in (0, 1, 2):
        car.set_drive_mode(mode)
        d = body.decode_message(1088, _snapshot(car)[(1, 1088)].data, decode_choices=False)
        assert d["DNA_MODE"] == mode
    car.set_drive_mode(None)


def test_dbc_and_body_helpers_agree():
    body = dbc.load("autocan_giulia_body_sim")
    msg = body.get_message_by_name("MIRROR_SWITCH_SIM")
    for sel, direction, fold in ((SEL_LEFT, DIR_DOWN, False), (SEL_RIGHT, DIR_UP, False), (0, 0, True)):
        data = msg.encode({"SW_SELECT": sel, "SW_DIR": direction, "SW_FOLD": int(fold), "SW_BACKLIGHT": 0x40})
        assert mirror_switch_frame(sel, direction, fold).data == data


# ---- comfort bus: frames sent to the car ------------------------------------------------------------
async def test_action_frame_really_moves_the_simulated_mirror():
    car = VirtualCar(broadcast=True)
    await car.start()
    try:
        t = Tester(car, bus=1)
        body = dbc.load("autocan_giulia_body_sim")
        state = body.get_message_by_name("MIRROR_STATE_SIM")
        await asyncio.sleep(0.3)
        rest = [state.decode(f.data) for _, f in t.log if f.arb_id == 961]
        assert rest and rest[-1]["L_VERT"] == pytest.approx(0.0, abs=0.06)
        # a replay of the "left mirror down" switch frame, 10 frames like a learned action
        for _ in range(10):
            car.receive(mirror_switch_frame(SEL_LEFT, DIR_DOWN))
        assert car.body.accepted == 10
        await asyncio.sleep(1.3)
        after = [state.decode(f.data) for _, f in t.log if f.arb_id == 961][-1]
        assert after["L_VERT"] == pytest.approx(-5.0, abs=0.2)
        assert after["R_VERT"] == pytest.approx(0.0, abs=0.06)           # only the left one
        assert after["MOVING"] == 0
        # the switch at rest on the bus: no action bits
        sw = [body.get_message_by_name("MIRROR_SWITCH_SIM").decode(f.data, decode_choices=False)
              for _, f in t.log if f.arb_id == 960]
        assert sw and all(s["SW_DIR"] == 0 and s["SW_SELECT"] == 0 for s in sw)
    finally:
        await car.stop()


async def test_physical_press_shows_action_bits_and_moves_mirror():
    car = VirtualCar(broadcast=True)
    await car.start()
    try:
        t = Tester(car, bus=1)
        msg = dbc.load("autocan_giulia_body_sim").get_message_by_name("MIRROR_SWITCH_SIM")
        await asyncio.sleep(0.2)
        car.body.press_mirror("rechts", "omhoog", hold_s=0.5)
        await asyncio.sleep(0.9)
        frames = [msg.decode(f.data, decode_choices=False) for _, f in t.log if f.arb_id == 960]
        pressed = [d for d in frames if d["SW_DIR"] == DIR_UP and d["SW_SELECT"] == SEL_RIGHT]
        rest = [d for d in frames if d["SW_DIR"] == 0]
        assert len(pressed) >= 3 and rest
        assert car.body.mirror_pos["R"][0] > 1.5 and car.body.mirror_pos["L"][0] == 0.0
        with pytest.raises(ValueError):
            car.body.press_mirror("boven", "omhoog")
    finally:
        await car.stop()


async def test_mirror_limits_fold_and_rest_frames():
    car = VirtualCar(broadcast=False)
    await car.start()
    try:
        for _ in range(60):                                         # far past the end stop
            car.receive(mirror_switch_frame(SEL_LEFT, DIR_UP, bus=1))
        assert car.body.mirror_target["L"][0] == pytest.approx(12.0)
        before = car.body.accepted
        car.receive(mirror_switch_frame(0, 0))                      # switch at rest: ignored quietly
        car.receive(CanFrame(arb_id=960, data=b"\x09", bus=1))      # too short: counted as rejected
        assert car.body.accepted == before and car.body.rejected_count == 1
        car.receive(mirror_switch_frame(0, 0, fold=True))
        car.receive(mirror_switch_frame(0, 0, fold=True))           # debounced: one toggle only
        assert car.body.fold_target is True
        car.receive(CanFrame(arb_id=960, data=b"\x09\x40\x00\x00", bus=0))   # wrong bus: not for the body module
        assert car.body.mirror_target["R"] == [0.0, 0.0]
    finally:
        await car.stop()


async def test_seat_message_has_counter_and_checksum_and_refuses_stale_copies():
    car = VirtualCar(broadcast=True)
    await car.start()
    try:
        t = Tester(car, bus=1)
        msg = dbc.load("autocan_giulia_body_sim").get_message_by_name("SEAT_HEAT_SWITCH_SIM")
        await asyncio.sleep(0.9)
        seen = [f for _, f in t.log if f.arb_id == SEAT_HEAT_ID]
        assert len(seen) >= 3
        counters = [msg.decode(f.data, decode_choices=False)["COUNTER"] for f in seen]
        assert all((b - a) % 16 == 1 for a, b in zip(counters, counters[1:]))      # rolls by one each time
        assert all(f.data[7] == giorgio_checksum(SEAT_HEAT_ID, bytes(f.data)) for f in seen)

        def frame(counter: int, level: int = 3, good_crc: bool = True) -> CanFrame:
            data = bytearray(msg.encode({"HEAT_DRV": level, "HEAT_PAS": 0, "HEAT_WHEEL": 0, "COUNTER": counter,
                                         "CHECKSUM": 0}))
            data[7] = giorgio_checksum(SEAT_HEAT_ID, bytes(data)) ^ (0 if good_crc else 0x55)
            return CanFrame(arb_id=SEAT_HEAT_ID, data=bytes(data), bus=1)

        sent = car.body.counter_sent["SEAT_HEAT_SWITCH_SIM"]
        # a recorded frame (old counter) is ignored, a wrong checksum too
        car.receive(frame((sent + 5) & 0xF))
        car.receive(frame((sent + 1) & 0xF, good_crc=False))
        assert car.body.seat_drv == 0 and car.body.rejected_count == 2
        assert "teller" in car.body.rejected[0] and "checksum" in car.body.rejected[1]
        # only a frame built with the next counter AND the right checksum works (no replay can know it)
        car.receive(frame((sent + 1) & 0xF))
        assert car.body.seat_drv == 3
    finally:
        await car.stop()


# ---- Security Gateway ---------------------------------------------------------------------------
async def test_sgw_present_hides_broadcast_allows_reads_refuses_writes():
    car = VirtualCar(extended=False, sgw="present", proxi=True)
    await car.start()
    try:
        t = Tester(car)
        await asyncio.sleep(0.6)
        assert t.log == [], "geen enkel frame mag naar de OBD-kant (ook bus 1 en 2 niet)"
        out = await t.request(BCM, b"\x22\xf1\x90", ext=True)
        assert out[0x18DAF140][0].startswith(b"\x62\xf1\x90")                  # UDS read passes
        out = await t.request(0x7E0, b"\x19\x02\xff")
        assert out[0x7E8][0][:2] == b"\x59\x02"
        out = await t.request(0x7DF, b"\x01\x0d")
        assert out[0x7E8][0][:2] == b"\x41\x0d"                                 # OBD read passes
        for payload, sid in ((b"\x14\xff\xff\xff", 0x14), (b"\x2e\x40\x01\x00", 0x2E), (b"\x31\x01\xff\x00", 0x31),
                             (b"\x2f\x40\x01\x03", 0x2F), (b"\x11\x01", 0x11), (b"\x27\x01", 0x27),
                             (b"\x10\x02", 0x10)):
            out = await t.request(BCM, payload, ext=True)
            assert out[0x18DAF140][0] == bytes([0x7F, sid, 0x33]), hex(sid)
        out = await t.request(0x7E0, b"\x04")                                   # clear DTCs (OBD mode 04)
        assert out[0x7E8][0] == b"\x7f\x04\x33"
        out = await t.request(BCM, b"\x10\x03", ext=True)                       # extended session is allowed
        assert out[0x18DAF140][0][:2] == b"\x50\x03"
        # a functional blocked request is answered once, by the engine ECU
        out = await t.request(0x7DF, b"\x04")
        assert out == {0x7E8: [b"\x7f\x04\x33"]}
        # frames to the comfort bus have no effect behind the gateway
        car.receive(mirror_switch_frame(SEL_LEFT, DIR_DOWN))
        assert car.body.accepted == 0 and car.body.mirror_target["L"] == [0.0, 0.0]
        # and the DTCs are still there (nothing was cleared)
        assert any(d.status & 0x08 for d in car.ecu("ECM").dtcs)
    finally:
        await car.stop()


async def test_sgw_present_silent_mode_and_live_switch():
    car = VirtualCar(sgw="present", sgw_block="stil")
    await car.start()
    try:
        t = Tester(car)
        out = await t.request(0x7E0, b"\x04", window=0.4)
        assert out == {}
        out = await t.request(BCM, b"\x2e\x40\x01\x00", ext=True, window=0.4)
        assert out == {}
        out = await t.request(0x7E0, b"\x01\x0d")
        assert out[0x7E8][0][:2] == b"\x41\x0d"
        car.set_sgw("bypass")                                                    # the user fits a bypass cable
        await asyncio.sleep(0.5)
        assert any(f.bus == 1 for _, f in t.log), "broadcast is back"
        out = await t.request(0x7E0, b"\x04")
        assert out[0x7E8][-1] == b"\x44"
        with pytest.raises(ValueError):
            car.set_sgw("misschien")
    finally:
        await car.stop()


@pytest.mark.parametrize("mode", ["absent", "bypass"])
async def test_sgw_absent_and_bypass_show_everything(mode):
    car = VirtualCar(sgw=mode)
    await car.start()
    try:
        t = Tester(car)
        await asyncio.sleep(0.8)                      # the bus-2 heartbeat starts after 0.5 s
        assert {f.bus for _, f in t.log} == {0, 1, 2}
        car.receive(mirror_switch_frame(SEL_LEFT, DIR_DOWN))
        assert car.body.accepted == 1
        out = await t.request(0x7E0, b"\x04")
        assert out[0x7E8][-1] == b"\x44"
    finally:
        await car.stop()


def test_sgw_aliases_and_validation():
    assert VirtualCar(sgw="aanwezig").sgw == "present"
    assert VirtualCar(sgw="omzeild").sgw == "bypass"
    assert VirtualCar(sgw="afwezig", sgw_block="stilte").sgw_block == "stil"
    assert VirtualCar().sgw == "absent" and VirtualCar().broadcast_visible
    with pytest.raises(ValueError):
        VirtualCar(sgw="half")
    with pytest.raises(ValueError):
        VirtualCar(sgw_block="soms")


# ---- BCM Proxi block --------------------------------------------------------------------------
async def read_proxi(t: Tester, car: VirtualCar) -> bytes:
    out = await t.request(BCM, b"\x22" + car.proxi_did.to_bytes(2, "big"), ext=True, window=0.5)
    resp = out[0x18DAF140][0]
    assert resp[:3] == b"\x62" + car.proxi_did.to_bytes(2, "big"), resp[:4].hex()
    return resp[3:]


async def test_proxi_block_is_readable_200_plus_bytes_with_known_offsets():
    car = VirtualCar(broadcast=False, proxi=True)
    assert car.proxi_len >= 203 and not 0xF100 <= car.proxi_did <= 0xF1FF
    await car.start()
    try:
        t = Tester(car)
        block = await read_proxi(t, car)
        assert len(block) == car.proxi_len and block == car.proxi_original
        assert (block[166], block[159], block[167], block[177], block[202], block[88], block[108], block[66]) == \
               (0x61, 0x01, 0x14, 0x02, 0x10, 0xAC, 0x10, 0x3C)
        assert block.count(0) > len(block) * 0.3                                # mostly flags, like a config block
    finally:
        await car.stop()


def test_proxi_location_comes_from_the_simulation_not_a_constant():
    layouts = {(VirtualCar(seed=s, broadcast=False).proxi_did, VirtualCar(seed=s, broadcast=False).proxi_len)
               for s in range(1, 9)}
    assert len({d for d, _ in layouts}) > 4 and len({n for _, n in layouts}) > 1
    assert all(n >= 203 for _, n in layouts)
    car = VirtualCar(broadcast=False, proxi=True, proxi_did=0x6ABC, proxi_len=230)
    assert (car.proxi_did, car.proxi_len, len(car.proxi)) == (0x6ABC, 230, 230)
    with pytest.raises(ValueError):
        VirtualCar(proxi_len=100)
    with pytest.raises(ValueError):
        VirtualCar(proxi_did=0x12)


async def test_proxi_absent_by_default():
    car = VirtualCar(broadcast=False)
    await car.start()
    try:
        t = Tester(car)
        out = await t.request(BCM, b"\x22" + car.proxi_did.to_bytes(2, "big"), ext=True)
        assert out[0x18DAF140][0] == b"\x7f\x22\x31"
        out = await t.request(BCM, b"\x2e" + car.proxi_did.to_bytes(2, "big") + bytes(car.proxi_len), ext=True)
        assert out[0x18DAF140][0][:2] == b"\x7f\x2e"                           # the old read-only behaviour
        assert car.proxi_writes == []
    finally:
        await car.stop()


async def test_proxi_write_needs_extended_session_standstill_and_right_length():
    car = VirtualCar(broadcast=False, proxi=True)
    await car.start()
    try:
        t = Tester(car)
        did = car.proxi_did.to_bytes(2, "big")
        block = bytearray(await read_proxi(t, car))
        block[166] |= 0x8C                                                      # the filepiloot bits of the notes
        write = b"\x2e" + did + bytes(block)

        out = await t.request(BCM, write, ext=True)                             # default session
        assert out[0x18DAF140][0] == b"\x7f\x2e\x7f"
        assert (await t.request(BCM, b"\x10\x03", ext=True))[0x18DAF140][0][:2] == b"\x50\x03"

        out = await t.request(BCM, b"\x2e\x12\x34" + bytes(block), ext=True)    # unknown DID
        assert out[0x18DAF140][0] == b"\x7f\x2e\x31"
        out = await t.request(BCM, b"\x2e" + did + bytes(block[:-3]), ext=True)  # too short
        assert out[0x18DAF140][0] == b"\x7f\x2e\x13"
        assert car.proxi_writes == []

        car.state.speed_kmh = 40.0                                              # moving: no coding
        out = await t.request(BCM, write, ext=True)
        assert out[0x18DAF140][0] == b"\x7f\x2e\x22"
        car.state.speed_kmh = 0.0
        await asyncio.sleep(0.1)

        out = await t.request(BCM, write, ext=True)
        assert out[0x18DAF140][-1] == b"\x6e" + did                             # (a 7F 2E 78 may come first)
        assert len(car.proxi_writes) == 1 and bytes(car.proxi) == bytes(block)
        assert (await read_proxi(t, car))[166] == 0x61 | 0x8C

        # restore path: writing the backup back works the same way
        out = await t.request(BCM, b"\x2e" + did + car.proxi_original, ext=True)
        assert out[0x18DAF140][-1] == b"\x6e" + did
        assert bytes(car.proxi) == car.proxi_original
    finally:
        await car.stop()


async def test_proxi_bcm_lock_and_sgw_present_and_bypass():
    car = VirtualCar(broadcast=False, proxi=True, bcm_lock=True)
    await car.start()
    try:
        t = Tester(car)
        did = car.proxi_did.to_bytes(2, "big")
        await t.request(BCM, b"\x10\x03", ext=True)
        out = await t.request(BCM, b"\x2e" + did + bytes(car.proxi), ext=True)
        assert out[0x18DAF140][0] == b"\x7f\x2e\x33"
        out = await t.request(BCM, b"\x27\x01", ext=True)
        assert out[0x18DAF140][0][:2] == b"\x67\x01" and len(out[0x18DAF140][0]) == 6
        for expected in (0x35, 0x35, 0x36):
            out = await t.request(BCM, b"\x27\x02\x00\x00\x00\x00", ext=True)
            assert out[0x18DAF140][0] == bytes([0x7F, 0x27, expected])
        assert car.proxi_writes == []
    finally:
        await car.stop()
    # behind the gateway: readable, never writable; with a bypass cable writable again
    car = VirtualCar(broadcast=False, proxi=True, sgw="present")
    await car.start()
    try:
        t = Tester(car)
        did = car.proxi_did.to_bytes(2, "big")
        assert len(await read_proxi(t, car)) == car.proxi_len
        await t.request(BCM, b"\x10\x03", ext=True)
        out = await t.request(BCM, b"\x2e" + did + bytes(car.proxi), ext=True)
        assert out[0x18DAF140][0] == b"\x7f\x2e\x33" and car.proxi_writes == []
        car.set_sgw("bypass")
        out = await t.request(BCM, b"\x2e" + did + bytes(car.proxi), ext=True)
        assert out[0x18DAF140][-1] == b"\x6e" + did and len(car.proxi_writes) == 1
    finally:
        await car.stop()


# ---- from_options, CLI -------------------------------------------------------------------------
def test_from_options_alles_and_unknown_keys():
    car = VirtualCar.from_options({"alles": True, "bestaat_niet": 1, "sgw": "present", "seed": "4"})
    assert (car.reverse_enabled, car.style, car.knock_enabled, car.gear_pid_enabled, car.torque_pids_enabled,
            car.proxi_enabled) == (True, "mix", True, True, True, True)
    assert car.sgw == "present" and car.seed == 4
    car = VirtualCar.from_options({"alles": True, "style": "hard", "proxi": False, "proxi_did": "0x6001"})
    assert car.style == "hard" and car.proxi_did == 0x6001 and car.proxi_enabled is False
    plain = VirtualCar.from_options(None)
    assert not (plain.reverse_enabled or plain.knock_enabled or plain.proxi_enabled) and plain.style == "standaard"
    assert set(ALL_FEATURES) == {"reverse", "style", "knock", "gear_pid", "torque_pids", "proxi"}


def test_cli_flags_map_to_car_options():
    a = parse_args([])
    o = car_options(a)
    assert o["sgw"] == "absent" and o["alles"] is False and "reverse" not in o and "style" not in o
    a = parse_args(["--reverse", "--style", "hard", "--knock", "--gear-pid", "--torque-pids", "--proxi",
                    "--bcm-lock", "--sgw", "aanwezig", "--sgw-block", "stil", "--proxi-did", "0x5123"])
    car = VirtualCar.from_options(car_options(a))
    assert (car.reverse_enabled, car.style, car.knock_enabled, car.gear_pid_enabled, car.torque_pids_enabled,
            car.proxi_enabled, car.bcm_lock, car.sgw, car.sgw_block, car.proxi_did) == \
           (True, "hard", True, True, True, True, True, "present", "stil", 0x5123)
    assert VirtualCar.from_options(car_options(parse_args(["--alles"]))).style == "mix"
    for bad in (["--sgw", "nee"], ["--style", "x"], ["--proxi-did", "12"], ["--proxi-did", "zz"]):
        with pytest.raises(SystemExit):
            parse_args(bad)


async def test_serve_with_scenario_flags_answers_pid_a4_over_elm():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    args = parse_args(["--elm-tcp", str(port), "--gvret-tcp", "0", "--alles", "--sgw", "present"])
    stop = asyncio.Event()
    task = asyncio.create_task(serve(args, stop))
    try:
        for _ in range(50):
            try:
                r, w = await asyncio.open_connection("127.0.0.1", port)
                break
            except OSError:
                await asyncio.sleep(0.05)
        w.write(b"ATE0\r0100\r01A4\r")
        await w.drain()
        data = b""
        while data.count(b">") < 3:
            data += await asyncio.wait_for(r.read(4096), 4.0)
        assert b"41 A4 03 00" in data
        w.close()
    finally:
        stop.set()
        assert await asyncio.wait_for(task, 5.0) == 0
