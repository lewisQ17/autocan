"""Item 3: AutoCAN stops half-way, is started again, and the person goes on or puts the back-up back. Simulator only."""
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from autocan.server.app import make_app
from autocan.sim.tune_ecu import sim_checksum_fix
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
