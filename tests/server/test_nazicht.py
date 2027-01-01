"""Regression tests for the full check of 2026-12-21: nothing may disturb a write, a refusal is never shown as a success, and the numbers
on the screen match the standards."""
import asyncio
import tomllib
from pathlib import Path

import pytest

from autocan.core import discovery
from autocan.core.model import AdapterError, Blocked, Busy
from autocan.kb import pids, vin
from autocan.kb.obd_info import MODE6_MIDS
from autocan.session.dbcman import DbcManager
from srv_helpers import connect_sim, sess, ui_headers

ROOT = Path(__file__).resolve().parents[2]
ECU = {"tx_id": 0x7E0, "data": "1001"}


# ---- nothing else on the bus during a write -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("how", ["flash", "coding"])
async def test_no_request_or_disconnect_during_a_write(client, how):
    await connect_sim(client)
    s = sess(client)
    if how == "flash":
        s.flash_busy = lambda: True
    else:
        await s.coding.write_lock.acquire()
    for path, body in (("/api/uds", ECU), ("/api/uds", {"tx_id": 0x7E0, "data": "22F190"}), ("/api/disconnect", {}), ("/api/scan", {}),
                       ("/api/connect", {"kind": "simulator", "transport": "virtual", "address": "giulia"})):
        r = await client.post(path, json=body, headers=ui_headers(client))
        assert r.status == 409, (path, r.status, await r.text())
    assert s.conn.connected_adapter() is not None
    if how == "flash":
        s.flash_busy = lambda: False
    else:
        s.coding.write_lock.release()
    assert (await client.post("/api/disconnect", json={}, headers=ui_headers(client))).status == 200


async def test_a_running_service_function_does_not_block_disconnect_but_keeps_its_session(client):
    await connect_sim(client)
    s = sess(client)
    s.v6.engine._active = type("R", (), {"job": {}, "task": None})()
    async with s.coding.write_lock:
        assert s._writing_to_car() is False
        with pytest.raises(Busy):
            await s.uds(ECU)
    s.v6.engine._active = None


async def test_flash_counts_as_busy_through_the_real_wiring(client):
    s = sess(client)
    from autocan.tune.routes import TUNE_KEY
    mgr = client.server.app[TUNE_KEY]
    assert s.flash_busy() is False
    mgr._task = asyncio.create_task(asyncio.sleep(5))
    assert s.flash_busy() is True
    mgr._task.cancel()
    mgr._task = None
    mgr.ownread._task = asyncio.create_task(asyncio.sleep(5))
    assert s.flash_busy() is True
    mgr.ownread._task.cancel()


async def test_clear_codes_refuses_while_something_writes(client):
    await connect_sim(client)
    s = sess(client)
    async with s.coding.write_lock:
        with pytest.raises(Busy):
            await s.dtc_clear({"confirm": True})


async def test_estop_during_a_flash_says_that_writing_goes_on(client):
    s = sess(client)
    said = []
    s.toast = lambda level, msg: said.append(msg)
    s.flash_busy = lambda: True
    s.script_estop()
    assert "loopt door" in said[-1] and "contact niet uit" in said[-1]


# ---- numbers ------------------------------------------------------------------------------------------------------------------------
def test_exhaust_pressure_and_pm_scale():
    assert "101,32 kPa" in str(pids.decode(0x73, bytes.fromhex("0127940000")))
    assert "1,00 mg/m³" in str(pids.decode(0x86, bytes.fromhex("0100500000")))


def test_vin_built_in_north_america():
    eu = vin.decode("3VWZZZ16ZCM000001")            # for Europe, built in Mexico: no US rules
    assert eu["model_year"] == 2012 and eu["check_digit_ok"] is None
    us = vin.decode("1HGCM82633A004352")
    assert us["model_year"] == 2003 and us["check_digit_ok"] is True
    tesla = vin.decode("7SAYGDEE5NF000001")
    assert (tesla["country"], tesla["region"]) == ("Verenigde Staten", "Noord-Amerika")
    assert vin.decode("7A5AA000000000001")["region"] == "Oceanië"


def test_mode6_monitor_groups():
    from autocan.extras.mode06 import group_of
    assert MODE6_MIDS[0x32].startswith("EGR") and MODE6_MIDS[0x35].startswith("VVT") and MODE6_MIDS[0x71].startswith("Secundaire")
    assert "EGR" in group_of(0x34)[0] and "VVT" in group_of(0x35)[0] and "Secundaire" in group_of(0x74)[0]


def test_dbc_unknown_multiplexer_value_keeps_the_plain_signals(home):
    from types import SimpleNamespace
    import cantools
    db = cantools.database.load_string('VERSION ""\nBU_: X\nBO_ 256 M: 8 X\n SG_ Mux M : 0|8@1+ (1,0) [0|0] "" X\n'
                                       ' SG_ Speed : 8|8@1+ (1,0) [0|0] "km/h" X\n SG_ X1 m1 : 16|8@1+ (1,0) [0|0] "" X\n', "dbc")
    mgr = DbcManager()
    mgr._loaded = [SimpleNamespace(db=db, name="t")]
    mgr._reindex()
    got = lambda d: {s["name"]: s["value"] for s in mgr.decode(256, False, bytes.fromhex(d))[1]}  # noqa: E731
    assert got("0132070000000000") == {"Mux": 1, "Speed": 50, "X1": 7}
    assert got("0232070000000000") == {"Mux": 2, "Speed": 50}


# ---- macOS Bluetooth ----------------------------------------------------------------------------------------------------------------
async def test_bluetooth_that_macos_forbids_gives_a_message_not_a_crash(monkeypatch):
    from autocan.core.transport import BleTransport
    monkeypatch.setattr(discovery, "mac_ble_allowed", lambda: False)   # as on a Mac that refuses, also when run on Linux
    notes = {}
    assert await discovery._scan_ble(0.1, notes) == [] and discovery.BLE_BLOCKED_NL in str(notes)
    with pytest.raises(AdapterError, match="Bluetooth"):
        await BleTransport("AA:BB").open()


# ---- one version everywhere ---------------------------------------------------------------------------------------------------------
def test_version_is_the_same_everywhere():
    v = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert "AppVersion={#AppVersion}" in (ROOT / "packaging" / "autocan.iss").read_text(encoding="utf-8")
    assert f"v{v}" in (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert v in (ROOT / "autocan" / "web" / "mock_v7_community.js").read_text(encoding="utf-8")
