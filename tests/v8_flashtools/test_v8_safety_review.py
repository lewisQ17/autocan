"""Findings of the independent safety review of the write path (31 Dec 2026): each test fails without its fix. Simulator only."""
import time

import pytest

from autocan.flashtools.vbf import is_vbf
from autocan.tune.flash import FlashError, FlashJob
from v8_flash_helpers import SERIAL, V8, backup, connect, flash, get, post, wait


def test_a_small_file_with_many_comments_does_not_keep_the_app_busy():
    t0 = time.perf_counter()
    assert not is_vbf(b"/**/" * 1000 + b"x vbf_version=2;")
    assert is_vbf(b"/* a * b **/ // c\n vbf_version = 2.6;") and is_vbf(b"/**/" * 900 + b"vbf_version=2;")
    assert time.perf_counter() - t0 < 1.0


async def ready(client):
    ecu = await connect(client)
    await post(client, "/api/tune/ident")
    image = (await backup(client))["image"]["id"]
    body = {"image": image, "charger_connected": True, "serial": SERIAL}
    st = await flash(client, {**body, "dry_run": True})
    assert st["state"] == "done", st["message"]
    return ecu, body


@pytest.mark.parametrize("did", [0xF18C, 0xF191])
async def test_a_unit_swapped_after_the_confirmation_is_not_written(client, did):
    ecu, body = await ready(client)
    before = bytes(ecu.flash)
    ecu.spec.dids[did] = b"ANDERE-9999"                       # another computer on the same cable; the screen still shows the first one
    st = await flash(client, body)
    assert st["state"] == "failed" and "andere computer" in st["message"], st
    assert bytes(ecu.flash) == before
    assert (await get(client, "/api/tune/flash/status"))["journal_pending"] is None


async def test_a_backup_never_gets_the_serial_number_of_another_computer(client):
    ecu = await connect(client)
    await post(client, "/api/tune/ident")
    ecu.spec.dids[0xF18C] = b"ANDERE-9999"
    await post(client, f"{V8}/backups", {"charger_connected": True})
    st = await wait(client, f"{V8}/status", lambda s: s["backup_job"])
    assert st["state"] == "failed" and "andere computer" in st["message"]
    assert (await get(client, f"{V8}/backups"))["items"] == []


def test_a_battery_that_drops_before_the_first_erase_stops_the_write():
    job = FlashJob.__new__(FlashJob)
    job._abort, job._journal, job._erasing, job._clock, job.events, job._listeners = False, None, False, time.time, [], []
    job.battery = {"v": 9.5, "low": True}
    job._progress("beveiliging", 1.0, "nog niets gewist")
    with pytest.raises(FlashError, match="9,5 V"):
        job._progress("wissen", 0.0, "eerste gebied")
    job._erasing = True                                  # past the first erase only going on is safe
    job._progress("wissen", 0.5, "tweede gebied")
