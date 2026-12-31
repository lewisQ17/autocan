"""Item 3: AutoCAN stops half-way, is started again, and the person goes on or puts the back-up back. Simulator only."""
import asyncio
import json
import time
from dataclasses import replace
from functools import partial

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.adapters import raw_base
from autocan.core.model import BusError, NoData
from autocan.protocols import uds as uds_mod
from autocan.protocols.obd import Obd
from autocan.server.app import SESSION_KEY, make_app
from autocan.session import core as core_mod
from autocan.session import guard as guard_mod
from autocan.sim.tune_ecu import sim_checksum_fix
from autocan.tune import flash as flash_mod
from autocan.tune.flash import journal_path
from autocan.tune.routes import TUNE_KEY
from v8_flash_helpers import SERIAL, V8, backup, connect, flash, get, post, upload


async def interrupted(home, stop_after=20):
    """Writes the stock image with a change in the program block, and the computer stops answering during it.
    -> (content of the flash, stock, the new image, its id)"""
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ecu = await connect(c)
        stock = bytes(ecu.flash)
        await post(c, "/api/tune/ident")
        await backup(c)
        new = bytearray(stock)
        new[0x2000:0x2010] = bytes(range(16))
        new = sim_checksum_fix(bytes(new))
        image = (await upload(c, new, "nieuw.bin"))["image"]["id"]
        # the limits on what may change are tested elsewhere; here any image will do, before and after the restart
        c.server.app[TUNE_KEY]._edited_check = lambda img, d: (None, [], [])
        body = {"image": image, "charger_connected": True, "serial": SERIAL}
        await flash(c, {**body, "dry_run": True})
        ecu.stall_after_blocks = ecu._blocks + stop_after
        st = await flash(c, body)
        assert st["state"] == "failed" and bytes(ecu.flash) not in (stock, new)
        assert (await get(c, f"{V8}/status"))["recovery"]["options"] == ["continue", "backup"]
        return bytes(ecu.flash), stock, new, image


async def again(c, half: bytes, **opts):
    ecu = await connect(c, **opts)
    ecu.flash[:] = half
    ecu.app_valid = False                                   # as after switching the power off and on
    return ecu


@pytest.mark.parametrize("action", ["continue", "backup"])
async def test_after_a_restart_the_person_goes_on_or_puts_the_backup_back(home, action):
    half, stock, new, image = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ecu = await again(c, half)
        st = await get(c, f"{V8}/status")
        assert st["recovery"]["serial"] == SERIAL and st["recovery"]["active"] is None
        # a half-written computer no longer says what it is, so the ordinary way is closed
        ident = await post(c, "/api/tune/ident")
        assert ident["ident"]["family"] is None and ident["can_flash"] is False

        await post(c, f"{V8}/recover", {"action": action, "serial": "IETS ANDERS"}, status=403)
        r = await post(c, f"{V8}/recover", {"action": action, "serial": SERIAL})
        assert r["recovery"]["active"] == action
        assert r["image"] == image if action == "continue" else r["image"] != image
        if action == "continue":
            c.server.app[TUNE_KEY]._edited_check = lambda img, d: (None, [], [])
        body = {"image": r["image"], "charger_connected": True, "serial": SERIAL}
        r = await post(c, "/api/tune/flash/start", body, status=403)           # the checklist and dry run stay
        assert "proefrun" in r["error"]
        await flash(c, {**body, "dry_run": True})
        pre = await post(c, "/api/tune/flash/preflight", body)
        assert pre["ok"] is True, pre["problems"]
        before = ecu.downloads
        st = await flash(c, body)
        assert st["state"] == "done", st
        assert bytes(ecu.flash) == (new if action == "continue" else stock)
        assert st["journal_pending"] is None and (await get(c, f"{V8}/status"))["recovery"] is None
        assert ecu.downloads - before <= 3 and ecu.app_valid


async def test_regions_that_already_read_back_equal_are_skipped(home):
    half, stock, new, image = await interrupted(home)
    good = bytearray(new)
    good[0x1000:0x3F00] = half[0x1000:0x3F00]              # the first and last part are already right
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ecu = await again(c, bytes(good))
        await post(c, f"{V8}/recover", {"action": "continue", "serial": SERIAL})
        c.server.app[TUNE_KEY]._edited_check = lambda img, d: (None, [], [])
        body = {"image": image, "charger_connected": True, "serial": SERIAL}
        await flash(c, {**body, "dry_run": True})
        st = await flash(c, body)
        assert st["state"] == "done" and st["result"]["skipped"] == 2 and ecu.downloads == 1
        assert bytes(ecu.flash) == new


async def test_the_backup_goes_back_even_when_it_is_not_the_stock_image(home):
    """Undoing an unfinished write is not a change: the sealed back-up of this computer needs no comparison with stock. Outside a
    recovery the same image still does."""
    half, stock, _new, _image = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        mgr = c.server.app[TUNE_KEY]
        await again(c, half)
        r = await post(c, f"{V8}/recover", {"action": "backup", "serial": SERIAL})
        img = mgr._image(r["image"])
        img.stock = False
        mgr._stock = lambda i: None
        assert mgr._policy_problem(img, None) == (None, [])
        await post(c, "/api/tune/flash/dismiss")
        assert "stock" in mgr._policy_problem(img, None)[0]


async def test_another_computer_on_that_address_is_refused(home):
    half, *_ = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ecu = await again(c, half)
        ecu.spec.dids[0xF18C] = b"SIMTUNE99999"
        r = await post(c, f"{V8}/recover", {"action": "backup", "serial": SERIAL}, status=403)
        assert "andere computer" in r["error"] and c.server.app[TUNE_KEY].recovering() is None
        # a computer that only no longer knows its number is accepted on the person's word, and that is said
        ecu.spec.dids[0xF18C] = b"\xff" * 12
        r = await post(c, f"{V8}/recover", {"action": "backup", "serial": SERIAL})
        del ecu.spec.dids[0xF18C]
        r = await post(c, f"{V8}/recover", {"action": "backup", "serial": SERIAL})
        assert "serienummer" in r["note"]


async def test_a_changed_journal_or_a_missing_backup_offers_nothing(home):
    await interrupted(home)
    p = journal_path(home)
    raw = p.read_text()
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        p.write_text(json.dumps({**json.loads(raw), "backup_id": "123_x"}))
        rec = (await get(c, f"{V8}/status"))["recovery"]
        assert rec["trusted"] is False and rec["options"] == []
        await post(c, f"{V8}/recover", {"action": "backup", "serial": SERIAL}, status=403)
        p.write_text(raw)
        for f in (home / "tune" / "backups").glob("*.bin"):
            f.unlink()
        assert (await get(c, f"{V8}/status"))["recovery"]["options"] == ["continue"]


async def test_a_new_backup_and_dismissing_during_a_write_are_refused(home):
    half, *_ = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        await again(c, half)
        await post(c, f"{V8}/recover", {"action": "backup", "serial": SERIAL})
        r = await post(c, f"{V8}/backups", {"charger_connected": True}, status=403)
        assert "niet afgemaakt" in r["error"]
        mgr = c.server.app[TUNE_KEY]
        async with mgr._write_lock():
            assert (await post(c, "/api/tune/flash/dismiss", status=409))["code"] == "busy"
        assert journal_path(home).exists()


# ---- the half-written computer is the one that reports speed, engine speed and voltage -------------------------------------------
def fall_silent(c, pids=(0x0C, 0x0D, 0x42)):
    """What a real car does: with the engine computer half-written nobody answers for speed and engine speed any more."""
    sess = c.server.app[SESSION_KEY]
    for e in sess.conn.adapter.car.ecus:
        for pid in pids:
            e.spec.mode01.discard(pid)
            e.spec.dids.pop(0xF400 + pid, None)
    sess.bus.clear()
    return sess


async def silent_recovery(c, half, monkeypatch, *, voltage=None):
    """-> (computer, session, body). The minute of listening is shortened to three seconds, and nothing else asks the car."""
    monkeypatch.setattr(guard_mod, "QUIET_S", 3.0)
    monkeypatch.setattr(core_mod, "Obd", partial(Obd, timeout=0.1))
    ecu = await again(c, half)
    sess = fall_silent(c)
    await sess.live.stop()
    monkeypatch.setattr(raw_base, "P2_STAR", 0.3)                     # the simulated radar asks for patience and then says nothing
    sess._battery_v = lambda: voltage
    c.server.app[TUNE_KEY]._adapter_voltage = lambda ad: None         # an adapter that cannot measure
    r = await post(c, f"{V8}/recover", {"action": "backup", "serial": SERIAL})
    body = {"image": r["image"], "charger_connected": True, "serial": SERIAL}
    await flash(c, {**body, "dry_run": True})
    return ecu, sess, body


async def preflight(c, body):
    return await post(c, "/api/tune/flash/preflight", body)


async def listened(c, body):
    """As the screen does: ask again and again until AutoCAN has listened long enough (or says what is wrong)."""
    guard = c.server.app[SESSION_KEY].guard
    for _ in range(12):
        pre = await preflight(c, body)
        if guard._silent_since is not None and guard._silent_last - guard._silent_since >= 3.0:
            break
    return pre


SAID = {"standstill": True, "battery_measured": 13.4}


async def test_a_silent_car_can_be_recovered_after_the_person_looked(home, monkeypatch):
    half, stock, *_ = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ecu, sess, body = await silent_recovery(c, half, monkeypatch)
        pre = await preflight(c, {**body, **SAID})
        assert pre["ok"] is False and "luistert een minuut" in " ".join(pre["problems"])         # not yet: one silent moment proves nothing
        pre = await listened(c, body)
        assert pre["ask"]["standstill"] is True and pre["ask"]["battery"] is True and pre["ok"] is False
        assert {x["id"]: x["ok"] for x in pre["checks"] if x["id"] in ("speed", "rpm", "battery")} == dict.fromkeys(("speed", "rpm", "battery"))
        for part in ({}, {"standstill": True}, {"battery_measured": 13.4}, {"standstill": "ja", "battery_measured": 13.4},
                     {"standstill": True, "battery_measured": 12.1}, {"standstill": True, "battery_measured": 134}):
            await post(c, "/api/tune/flash/start", {**body, **part}, status=403)
        assert bytes(ecu.flash) == half
        pre = await preflight(c, {**body, **SAID})
        assert pre["ok"] is True, pre["problems"]
        st = await flash(c, {**body, **SAID})
        assert st["state"] == "done", st
        assert bytes(ecu.flash) == stock and st["journal_pending"] is None
        texts = "".join(p.read_text(errors="replace") for p in (home / "tune").rglob("*") if p.is_file() and p.suffix in (".log", ".txt"))
        assert "bevestigd door de gebruiker" in texts and "gemeten door de gebruiker" in texts


async def test_a_measurement_always_wins_from_what_the_person_says(home, monkeypatch):
    half, *_ = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ecu, sess, body = await silent_recovery(c, half, monkeypatch)
        full = {**body, **SAID}
        assert (await listened(c, full))["ok"] is True
        real, now = sess.ask_if_moving, time.time
        for key, value, unit, src, age, what in (("speed", 7, "km/u", "obd", 0, "rijdt nu 7"), ("rpm", 800, "tpm", "obd", 0, "motor uit"),
                                                 ("speed", 90, "km/u", "obd", 3, "niet nul"), ("rpm", 800, "tpm", "obd", 6, "niet nul"),
                                                 ("dbc.ABS_1.WHEEL_SPEED_FL", 3.0, "m/s", "dbc", 0.2, "beweegt"),
                                                 ("dbc.ABS_6.VEHICLE_SPEED", 3.9, "", "dbc", 0.2, "beweegt"),
                                                 ("dbc.ENGINE_1.ENGINE_RPM", 800, "", "dbc", 0.2, "motor draait"),
                                                 ("gps.snelheid", 9.0, "km/u", "gps", 0.2, "beweegt")):
            async def ask(k=key, v=value, u=unit, s=src, a=age):
                silent = await real()
                sess.bus.clear()
                sess.bus.publish(k, v, u, s, "", now() - a)
                return silent
            sess.ask_if_moving = ask
            sess.guard._linked_at = now() - 100
            pre = await preflight(c, full)
            assert what in " ".join(pre["problems"]), (key, pre["problems"])
            assert all(x["human"] is False for x in pre["checks"] if x["ok"] is False and x["id"] in ("speed", "rpm"))
            await post(c, "/api/tune/flash/start", full, status=403)
        sess.ask_if_moving = real
        sess.bus.clear()
        assert (await listened(c, full))["ok"] is True                                    # and without them it can
        assert bytes(ecu.flash) == half


async def test_a_bad_connection_is_not_silence(home, monkeypatch):
    """A slow or broken adapter also gives no speed. Only a car that was asked and did not answer counts, for a whole minute on end."""
    half, *_ = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ecu, sess, body = await silent_recovery(c, half, monkeypatch)
        full = {**body, **SAID}

        async def told(problem):
            pre = await listened(c, full)
            assert problem in " ".join(pre["problems"]), pre["problems"]
            await post(c, "/api/tune/flash/start", full, status=403)
        read = Obd.read_pid

        async def bus_error(self, pid):
            raise BusError("CAN ERROR")
        monkeypatch.setattr(Obd, "read_pid", bus_error)
        await told("niet goed bevragen")
        monkeypatch.setattr(core_mod, "MOTION_READ_TIMEOUT", 0.05)

        async def slow(self, pid):
            await asyncio.sleep(0.2)
        monkeypatch.setattr(Obd, "read_pid", slow)
        await told("niet goed bevragen")
        monkeypatch.setattr(core_mod, "MOTION_READ_TIMEOUT", 9.0)
        monkeypatch.setattr(Obd, "read_pid", read)
        assert (await listened(c, full))["ok"] is True
        sess.guard.new_link()                                              # plugged in again: maybe another car, listen anew
        assert "bevragen" in sess.guard.silence_problem()
        assert "luistert een minuut" in " ".join((await preflight(c, full))["problems"])

        async def gone(self, *a, **kw):
            raise NoData("stil")
        monkeypatch.setattr(uds_mod.Uds, "tester_present", gone)           # the half-written computer itself does not answer either
        await told("niet goed bevragen")
        assert bytes(ecu.flash) == half


async def test_an_answer_to_one_question_is_never_lost_with_another(home, monkeypatch):
    """The gearbox computer says 30 km/h; the questions the dead engine computer should have answered take all the time there is."""
    half, *_ = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        _ecu, sess, body = await silent_recovery(c, half, monkeypatch)
        monkeypatch.setattr(core_mod, "MOTION_READ_TIMEOUT", 0.3)
        read = Obd.read_pid

        async def gearbox_only(self, pid):
            if pid == 0x0D:
                return {0x18DAF118: bytes([30])}
            await asyncio.sleep(1)
        monkeypatch.setattr(Obd, "read_pid", gearbox_only)
        pre = await preflight(c, {**body, **SAID})
        monkeypatch.setattr(Obd, "read_pid", read)
        assert any("30 km/u" in p for p in pre["problems"]), pre["problems"]


async def test_a_measured_voltage_is_never_replaced_by_a_typed_one(home, monkeypatch):
    half, *_ = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        _ecu, sess, body = await silent_recovery(c, half, monkeypatch, voltage=12.0)
        full = {**body, **SAID}
        assert "12,0 V" in " ".join((await listened(c, full))["problems"])
        sess._battery_v = lambda: None
        sess.bus.publish("systeem.accu", 11.8, "V", "systeem")             # just now, and then the reading failed
        pre = await preflight(c, full)
        assert pre["ask"]["battery"] is False and "spanning van de accu is niet gekend" in " ".join(pre["problems"])
        await asyncio.sleep(3.1)
        c.server.app[TUNE_KEY]._adapter_voltage = lambda ad: object()      # this adapter can measure: then it has to
        assert (await preflight(c, full))["ask"]["battery"] is False


async def test_the_car_starts_to_move_before_the_first_erase(home, monkeypatch):
    half, *_ = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        ecu, sess, body = await silent_recovery(c, half, monkeypatch)
        assert (await listened(c, {**body, **SAID}))["ok"] is True
        same = c.server.app[TUNE_KEY]._same_check

        def then_it_rolls(job, recovering):
            async def check():
                await same(job, recovering)()
                sess.bus.publish("gps.snelheid", 12.0, "km/u", "gps")
                monkeypatch.setattr(guard_mod, "QUIET_S", 60.0)            # comparing what is already right takes seconds here too
            return check
        c.server.app[TUNE_KEY]._same_check = then_it_rolls
        st = await flash(c, {**body, **SAID})
        assert st["state"] == "failed" and "beweegt" in st["result"]["message"] and bytes(ecu.flash) == half


async def test_the_persons_word_counts_for_nothing_outside_that_recovery(home, monkeypatch):
    half, _stock, _new, new_id = await interrupted(home)
    async with TestClient(TestServer(make_app(), host="127.0.0.1")) as c:
        mgr = c.server.app[TUNE_KEY]
        ecu, _sess, body = await silent_recovery(c, half, monkeypatch)
        full = {**body, **SAID}
        assert (await listened(c, full))["ok"] is True

        async def refused(b=full):
            pre = await preflight(c, b)
            assert (pre["ask"]["standstill"], pre["ask"]["battery"]) == (False, False)
            assert any("snelheid is niet gekend" in p for p in pre["problems"]) and any("toerental is niet gekend" in p for p in pre["problems"])
            await post(c, "/api/tune/flash/start", b, status=403)
        await refused({**full, "image": new_id})                          # another image than the one this recovery is about
        fam = flash_mod.get_family("sim")
        with monkeypatch.context() as m:                                  # a gearbox computer: the engine computer still answers then
            m.setattr(flash_mod, "get_family", lambda k: replace(fam, kind="versnellingsbak"))
            await refused()
        job = mgr._job
        for wrong in ({"serial": "ANDERS"}, {"address": job.ident.address + 1}):
            with monkeypatch.context() as m:
                m.setattr(job, "ident", replace(job.ident, **wrong))
                assert job.engine_cut_off() is False
        p = journal_path(home)                                            # a journal somebody changed proves nothing
        raw = p.read_text()
        p.write_text(json.dumps({**json.loads(raw), "at": 1}))
        assert job.engine_cut_off() is False
        p.write_text(raw)
        mgr._recovery = None                                              # the write is unfinished, but the person did not start a recovery
        await refused()
        await post(c, "/api/tune/flash/dismiss")
        await refused()
        await post(c, f"{V8}/backups", full, status=403)                  # reading a back-up knows no exception
        assert bytes(ecu.flash) == half
