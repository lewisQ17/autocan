"""Virtual dyno: recover a known synthetic power curve from a simulated pull. All numbers are fabricated physics."""
import asyncio
import math

import pytest

from autocan.extras import dyno as dy
from autocan.session.errors import BadRequest
from autocan.session.signals import SignalBus

M = 1400.0
PARAMS = dy.clean_params({"weight_kg": M})
RATIO = 2100.0 / 60.0            # rpm per km/h in the simulated gear


def sim_pull(hz=10.0, p_engine_kw=lambda rpm: 110.0, t0=0.0, v0=25.0, seconds=8.0, rpm_known=True, pedal=100.0, pedal_known=True):
    """Integrate the car with the SAME model the analysis inverts (so a perfect analysis recovers p_engine_kw)."""
    m_eff = M * (1 + PARAMS["rot"])
    dt = 0.002
    v = v0 / 3.6
    t = 0.0
    out, nxt = [], 0.0
    while t <= seconds:
        if t >= nxt - 1e-9:
            kmh = round(v * 3.6)                               # the OBD speed is a whole number
            rpm = v * 3.6 * RATIO
            out.append((t0 + t, float(kmh), round(rpm) if rpm_known else None, pedal if pedal_known else None))
            nxt += 1.0 / hz
        rpm = v * 3.6 * RATIO
        pw = p_engine_kw(rpm) * 1000 * (1 - PARAMS["drivetrain_loss"])
        force = pw / v - 0.5 * dy.RHO * PARAMS["cda_m2"] * v * v - PARAMS["crr"] * M * dy.G
        v += force / m_eff * dt
        t += dt
    return out


def test_params_need_a_weight():
    with pytest.raises(BadRequest, match="gewicht"):
        dy.clean_params({})
    with pytest.raises(BadRequest):
        dy.clean_params({"weight_kg": 50})
    with pytest.raises(BadRequest):
        dy.clean_params({"weight_kg": "1400"})
    p = dy.clean_params({"weight_kg": 1400, "cda_m2": 0.7})
    assert p["assumed"] == ["crr", "drivetrain_loss", "rot"] and p["cda_m2"] == 0.7


def test_recovers_constant_power_within_tolerance():
    res = dy.analyze(sim_pull(), PARAMS)
    assert res["peak"]["kw"] == pytest.approx(110.0, rel=0.08)
    assert res["label_nl"] == "Schatting, geen meting" and res["quality"] in ("matig", "redelijk")
    assert res["peak"]["pk"] == pytest.approx(110.0 / dy.KW_PER_PK, rel=0.08)
    # torque follows P/omega
    c = res["curve"][len(res["curve"]) // 2]
    assert c["nm"] == pytest.approx(c["kw_engine"] * 1000 / (2 * math.pi * c["rpm"] / 60), rel=0.01)
    assert any("schatting" in a.lower() or "aannames" in a.lower() for a in res["assumptions_nl"]) or res["assumed"]


def test_recovers_a_peaked_curve_and_its_rpm():
    curve = lambda rpm: 40 + 70 * math.exp(-((rpm - 3000) / 800) ** 2)         # peak 110 kW at 3000 rpm
    res = dy.analyze(sim_pull(p_engine_kw=curve, v0=30, seconds=10), PARAMS)
    assert res["peak"]["rpm"] == pytest.approx(3000, abs=500)
    assert res["peak"]["kw"] == pytest.approx(110.0, rel=0.10)


def test_weight_error_scales_the_result():
    base = dy.analyze(sim_pull(), PARAMS)["peak"]["kw"]
    heavy = dy.analyze(sim_pull(), dy.clean_params({"weight_kg": M + 140}))["peak"]["kw"]
    assert heavy > base * 1.05                                                   # a wrong weight moves the answer: the UI says so


def test_slow_sampling_and_missing_signals_are_labelled():
    low = dy.analyze(sim_pull(hz=3.0, seconds=12), PARAMS)
    assert low["quality"] == "laag" and any("metingen per seconde" in w for w in low["warnings_nl"])
    nopedal = dy.analyze(sim_pull(pedal_known=False), PARAMS)
    assert any("gaspedaalstand was niet bekend" in w for w in nopedal["warnings_nl"]) and nopedal["quality"] != "redelijk"
    norpm = dy.analyze(sim_pull(rpm_known=False), PARAMS)
    assert norpm["peak"]["rpm"] is None and norpm["peak"]["nm"] is None and norpm["curve"] == []
    assert any("toerental" in w for w in norpm["warnings_nl"])


def test_half_throttle_is_not_a_run():
    with pytest.raises(BadRequest, match="Geen bruikbare optrekrun"):
        dy.analyze(sim_pull(pedal=40.0), PARAMS)
    with pytest.raises(BadRequest, match="Te weinig"):
        dy.analyze([(0, 50.0, 2000, 100)] * 3, PARAMS)


def test_a_gear_change_splits_the_run_and_the_longer_part_is_used():
    first = sim_pull(seconds=6, v0=25)
    last_t = first[-1][0]
    # shift: rpm/speed ratio drops by 25 % for the second part
    second = [(t + last_t + 0.5, v, round(n * 0.75), p) for (t, v, n, p) in sim_pull(seconds=3.6, v0=first[-1][1])]
    res = dy.analyze(first + second, PARAMS)
    assert res["duration_s"] <= 6.5 and any("optrekstukken" in w for w in res["warnings_nl"])


def test_pull_detector_finds_the_run_and_ignores_cruising():
    det = dy.PullDetector()
    out = None
    t = 0.0
    for _ in range(60):                                   # cruising at 50 km/h
        t += 0.1
        assert det.push(t, 50.0, 2000, 10.0) is None
    for s in sim_pull(hz=10, seconds=6, v0=50):           # pull
        out = det.push(100 + s[0], s[1], s[2], 100.0) or out
    for k in range(20):                                   # lift off
        t2 = 107 + k * 0.1
        r = det.push(t2, 120.0, 3000, 5.0)
        out = r or out
    assert out is not None and out[-1][0] - out[0][0] >= dy.MIN_RUN_S
    assert dy.analyze(out, PARAMS)["peak"]["kw"] > 50


async def test_live_run_waits_cancels_cleanly_and_times_out():
    bus = SignalBus()
    live = dy.LiveDyno(bus)
    task = asyncio.create_task(live.run(PARAMS, max_wait_s=30))
    await asyncio.sleep(0.05)
    assert live.phase == "wacht" and len(bus._subs) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bus._subs == [] and live.phase == "uit"          # no leaked subscription


async def test_live_run_end_to_end_from_the_bus():
    bus = SignalBus()
    live = dy.LiveDyno(bus)
    task = asyncio.create_task(live.run(PARAMS, max_wait_s=60))
    await asyncio.sleep(0.05)
    for t, v, n, p in sim_pull(hz=10, seconds=7, v0=40):
        bus.publish("rpm", n, "tpm", "obd", t=1000 + t)
        bus.publish("pedal_d", p, "%", "obd", t=1000 + t)
        bus.publish("speed", v, "km/u", "obd", t=1000 + t)
    for k in range(12):
        bus.publish("pedal_d", 0.0, "%", "obd", t=1008 + k * 0.1)
        bus.publish("speed", 100.0, "km/u", "obd", t=1008 + k * 0.1)
    res = await asyncio.wait_for(task, 5)
    assert res["source"] == "live" and res["peak"]["kw"] > 60 and bus._subs == []


def test_store_keeps_results_per_car(tmp_path):
    st = dy.DynoStore(tmp_path)
    r = st.add(dy.analyze(sim_pull(), PARAMS), "auto1")
    st.add(dy.analyze(sim_pull(), PARAMS), "auto2")
    assert len(st.list("auto1")) == 1 and len(st.list()) == 2
    assert dy.DynoStore(tmp_path).list("auto1")[0]["id"] == r["id"]
    st.delete(r["id"])
    assert st.list("auto1") == []


# ---- cars whose pedal never reads 100 %, and the bursty readings of a poller that also reads slow values (found on the simulator) --------
def test_a_pedal_that_tops_out_at_80_percent_still_counts_as_full_gas_and_says_so():
    res = dy.analyze(sim_pull(pedal=79.0), PARAMS)
    assert res["peak"]["kw"] == pytest.approx(110.0, rel=0.08)
    assert any("hoogstens 79 %" in w for w in res["warnings_nl"])
    with pytest.raises(BadRequest):
        dy.analyze(sim_pull(pedal=60.0), PARAMS)                       # that is not full gas on any car
    det = dy.PullDetector()
    got = [r for r in (det.push(t, v, n, p) for t, v, n, p in sim_pull(hz=10, pedal=79.0, v0=40)) if r]
    got += [r for r in (det.push(9 + k * 0.1, 100.0, 4000, 0.0) for k in range(12)) if r]
    assert got                                                         # the live detector starts on 79 % too


def bursty(samples, hole_s=1.2, burst_s=2.0, rpm_every=3):
    """The readings of a poller that reads speed many times, then spends a second on slow values: bursts with holes between them,
    and an rpm that is only read in some of the rounds."""
    out, k = [], 0
    for t, v, n, p in samples:
        phase = (t % (burst_s + hole_s))
        if phase >= burst_s:
            continue
        k += 1
        out.append((t, v, n if k % rpm_every else None, p if k % rpm_every else None))
    return out


def test_holes_of_a_second_between_bursts_do_not_end_the_run():
    res = dy.analyze(bursty(sim_pull(hz=20, seconds=12, v0=30)), PARAMS)
    assert res["peak"]["kw"] == pytest.approx(110.0, rel=0.15)
    assert res["curve"] and res["peak"]["rpm"] is not None             # rpm missing in some rounds does not remove the curve
    assert any("tussen twee metingen" in w for w in res["warnings_nl"])
    assert res["duration_s"] > 6


def test_a_really_long_hole_still_ends_a_run():
    s = sim_pull(hz=10, seconds=14, v0=30)
    cut = [x for x in s if not 4.0 < x[0] < 6.0]                        # two seconds without any reading
    res = dy.analyze(cut, PARAMS)
    assert res["duration_s"] < 8.5                                      # the longest piece, not the two pieces glued together
