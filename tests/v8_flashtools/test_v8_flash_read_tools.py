"""Items 9 and 10: the memory viewer and the configuration back-up of all modules. Reading only; simulator only."""
import json

from autocan.core.model import AdapterError
from autocan.flashtools import modconfig as mc
from autocan.flashtools.memview import read_range
from autocan.protocols.uds import UdsNegative
from autocan.server.app import SESSION_KEY
from autocan.sim.tune_ecu import SIM_FLASH_BASE
from autocan.tune.routes import TUNE_KEY
from v8_flash_helpers import V8, connect, get, post, ui, wait


# ---- memory ----
async def test_memory_is_read_through_the_method_and_the_session_is_closed(client):
    ecu = await connect(client)
    await post(client, f"{V8}/memory", {"start": 0, "length": 1}, status=403)               # not identified yet
    await post(client, "/api/tune/ident")
    before = bytes(ecu.flash)
    r = await post(client, f"{V8}/memory", {"start": hex(SIM_FLASH_BASE + 0x100), "length": 1000}, status=403)
    assert "lader" in r["error"]
    r = await post(client, f"{V8}/memory", {"start": hex(SIM_FLASH_BASE + 0x100), "length": "1000", "charger_connected": True})
    assert bytes.fromhex(r["hex"]) == before[0x100:0x100 + 1000] and r["stopped"] is None
    assert ecu.session == 1 and bytes(ecu.flash) == before
    end = SIM_FLASH_BASE + 0x4000
    r = await post(client, f"{V8}/memory", {"start": end - 200, "length": 400, "charger_connected": True})
    assert r["length"] < 400 and "adres" in r["stopped"]                                    # the part that exists, and why it stopped
    r = await post(client, f"{V8}/memory", {"start": 0, "length": 16, "charger_connected": True}, status=422)
    assert "adres" in r["error"]
    for bad in ({"start": "abc", "length": 1}, {"start": 0, "length": 0}, {"start": 0, "length": 10**6}, {"start": 2**32, "length": 1}):
        await post(client, f"{V8}/memory", {**bad, "charger_connected": True}, status=400)


async def test_without_a_method_only_the_ordinary_session_is_used(client):
    ecu = await connect(client)
    await post(client, "/api/tune/ident")
    mgr = client.server.app[TUNE_KEY]
    mgr._available_plugins = lambda: []
    mgr._job = None
    r = await post(client, f"{V8}/memory", {"start": SIM_FLASH_BASE, "length": 16}, status=403)
    assert "Zenden staat uit" in r["error"]
    await (await client.put("/api/settings", json={"allow_send": True}, headers=ui(client))).json()
    r = await post(client, f"{V8}/memory", {"start": SIM_FLASH_BASE, "length": 16}, status=422)
    assert "niet toe in deze sessie" in r["error"] and ecu.session == 1 and not ecu.unlocked


async def test_a_module_that_is_not_an_engine_or_gearbox_is_never_read(client):
    await connect(client)
    await post(client, "/api/tune/ident")
    mgr = client.server.app[TUNE_KEY]
    mgr.ident.family, mgr.ident.dids["F197"] = None, "RF HUB"
    mgr._job = None
    r = await post(client, f"{V8}/memory", {"start": SIM_FLASH_BASE, "length": 16, "charger_connected": True}, status=403)
    assert "sleutel" in r["error"]


async def test_chunks_shrink_and_address_forms_are_tried_only_at_the_start():
    mem, seen = bytes(range(256)) * 4, []

    class Car:
        async def request(self, p, timeout=1.0):
            seen.append(p[1])
            if p[1] != 0x24:
                raise UdsNegative(0x23, 0x13)
            a, n = int.from_bytes(p[2:6], "big"), int.from_bytes(p[6:8], "big")
            if n > 32:
                raise UdsNegative(0x23, 0x14)
            if a >= 512:
                raise UdsNegative(0x23, 0x31)
            return b"\x63" + mem[a:a + n]
    data, why = await read_range(Car(), 0, 600)
    assert data == mem[:512] and "adres" in why and seen[0] == 0x44 and set(seen[1:]) == {0x24}

    class Odd:
        async def request(self, p, timeout=1.0):
            return b"\x63\x01"
    assert (await read_range(Odd(), 0, 16))[0] == b""


# ---- configuration of all modules ----
async def _scan(client):
    r = await post(client, "/api/scan", {})
    job = await wait(client, f"/api/jobs/{r['id']}", lambda s: s, 60)
    assert job["state"] == "done", job


async def test_all_modules_in_one_file_and_what_changed(client, home):
    from autocan.server.app import SESSION_KEY as K
    await post(client, f"{V8}/configs", status=409)                                         # no car
    ecu = await connect(client)
    sess = client.server.app[K]
    await post(client, f"{V8}/configs", status=404)                                         # nothing found yet
    others = [e for e in sess.conn.adapter.car.ecus if e.key != "TUNE"][:2]
    sess.vehicle = {"vin": "ZARTEST0000000001", "ecus": [
        {"key": e.key, "name": e.name, "tx_id": e.rx_id, "rx_id": e.tx_id, "extended": e.extended, "bus": 0} for e in (ecu, *others)]}
    sent = []
    real = type(ecu).handle_uds

    async def spy(p, functional):
        sent.append(p[0])
        return await real(ecu, p, functional)
    ecu.handle_uds = spy

    async def once():
        r = await post(client, f"{V8}/configs")
        job = await wait(client, f"/api/jobs/{r['id']}", lambda s: s, 60)
        assert job["state"] == "done", job
        return job["result"]
    a = await once()
    assert a["modules"] == 3 and a["values"] > 5 and set(sent) == {0x22}                    # reading only
    ecu.spec.dids[0xF188] = b"SIMTUNE-SW-02"
    del ecu.spec.dids[0xF195]
    b = await once()
    items = (await get(client, f"{V8}/configs"))["items"]
    assert {i["id"] for i in items} == {a["id"], b["id"]} and all(i["ok"] for i in items)
    r = await post(client, f"{V8}/configs/compare", {"a": a["id"], "b": b["id"]})
    rows = {x["did"]: x for x in r["rows"]}
    assert rows["F188"]["a"] == "SIMTUNE-SW-01" and rows["F188"]["b"] == "SIMTUNE-SW-02" and rows["F188"]["kind"] == "changed"
    assert rows["F195"]["kind"] == "only_a" and rows["F195"]["b"] is None and len(rows) == 2 and r["same"] > 5

    # a file from disk compares the same way; a changed one is refused
    resp = await client.get(f"{V8}/configs/{a['id']}", headers=ui(client))
    doc = json.loads(await resp.text())
    assert (await post(client, f"{V8}/configs/compare", {"a": doc, "b": b["id"]}))["rows"] == r["rows"]
    doc["modules"][0]["dids"]["F188"] = "00"
    await post(client, f"{V8}/configs/compare", {"a": doc, "b": b["id"]}, status=400)
    await post(client, f"{V8}/configs/compare", {"a": "../../settings", "b": b["id"]}, status=404)


async def test_a_silent_module_and_a_write_stop_the_reading():
    class Silent:
        n = 0

        async def read_did(self, did, timeout=1.0):
            self.n += 1
            raise AdapterError("niets")
    u = Silent()
    got, _r, why = await mc.read_module(u, list(mc.STANDARD), lambda: None)
    assert got == {} and u.n == mc.SILENT_STOP and "antwoordt niet" in why
    got, _r, why = await mc.read_module(u, list(mc.STANDARD), lambda: "schrijfactie")
    assert u.n == mc.SILENT_STOP and why == "schrijfactie"


async def test_no_configuration_reading_during_a_write(client):
    await connect(client)
    sess = client.server.app[SESSION_KEY]
    async with sess.coding.write_lock:
        assert (await post(client, f"{V8}/configs", status=409))["code"] == "busy"
