"""Item 1 and 2 of flashtools, over HTTP on the simulator: back-up, file, dry run, checklist, write, read back, and putting back."""
import pytest

from autocan.sim.tune_ecu import SIM_FLASH_BASE, sim_checksum_fix
from autocan.tune.pro.formats import export_ihex
from v8_flash_helpers import NODE, SERIAL, V8, backup, connect, flash, get, post, start_blockers, ui, upload, wait

DEF = {"format": "autocan-caldef", "version": 1, "name": "sim-v8", "family": "sim", "image_size": 0x4000,
       "tables": [{"name": "Koppelbegrenzer", "address": "0x340", "rows": 1, "cols": 4, "dtype": "u16", "scale": "X*0.1", "unit": "Nm",
                   "category": "koppel", "role": "torque_limit",
                   "x_axis": {"name": "Toerental", "unit": "rpm", "values": [1000, 2000, 3000, 4000]}}]}


async def _def(c) -> str:
    import json

    import aiohttp
    f = aiohttp.FormData()
    f.add_field("file", json.dumps(DEF).encode(), filename="d.json", content_type="application/json")
    r = await c.post("/api/tune/defs", data=f, headers=ui(c))
    return (await r.json())["id"]


async def test_the_whole_chain_as_a_person_does_it(client):
    ecu = await connect(client)
    ecu.flash[0x340:0x348] = b"".join(v.to_bytes(2, "big") for v in (3000, 3200, 3400, 3300))
    ecu.flash[:] = sim_checksum_fix(bytes(ecu.flash))
    stock = bytes(ecu.flash)
    await post(client, "/api/tune/ident")

    # without a back-up nothing can be written, and a back-up needs the charger confirmation
    assert (await get(client, f"{V8}/backups"))["items"] == []
    r = await post(client, f"{V8}/backups", {}, status=403)
    assert "lader" in r["error"]
    b = await backup(client)
    assert b["backup"]["size"] == len(stock) and b["image"]["stock"] is True and b["checksum"]["ok"] is True

    # a file for this computer: only the changed table, as HEX with processor addresses; the rest comes from the back-up
    new = bytearray(stock)
    new[0x340:0x348] = b"".join(v.to_bytes(2, "big") for v in (2980, 3180, 3380, 3280))
    new = sim_checksum_fix(bytes(new))
    part = export_ihex(new[0x300:0x400], SIM_FLASH_BASE + 0x300).replace(b":00000001FF\r\n", b"")
    part += export_ihex(new[0x3F00:], SIM_FLASH_BASE + 0x3F00)
    up = await upload(client, part, "tabel.hex")
    assert up["from_backup"] == 0x4000 - 0x200 and up["checksum"]["ok"] is True and len(up["blocks_changed"]) == 1
    image, d = up["image"]["id"], await _def(client)
    r = await client.put("/api/tune/limits", json={"drivetrain_limit_nm": 500, "profile": "koppel", "confirm": True}, headers=ui(client))
    assert r.status == 200, await r.text()

    body = {"image": image, "def": d, "charger_connected": True, "serial": SERIAL}
    st = await flash(client, {**body, "dry_run": True})
    assert st["state"] == "done" and st["dry_run_done_for"] == image and bytes(ecu.flash) == stock, st["message"]
    pre = await post(client, "/api/tune/flash/preflight", body)
    assert pre["ok"] is True, pre["problems"]
    assert [c["id"] for c in pre["checks"] if c["ok"] is not True] == []      # the screen starts only when every line is green
    if NODE:
        assert start_blockers({"checks": pre["checks"], "image": image, "serialTyped": SERIAL, "serial": SERIAL, "charger": True,
                               "running": False}) == []

    st = await flash(client, body)
    assert st["state"] == "done" and st["verify"]["ok"] is True, st
    assert bytes(ecu.flash) == new
    assert st["battery"]["low"] is False and st["log"]

    # putting the back-up back runs the same dry run and checklist
    items = (await get(client, f"{V8}/backups"))["items"]
    assert len(items) == 1 and items[0]["ok"] is True and items[0]["this"] is True and "mac" not in items[0]
    back = await post(client, f"{V8}/backups/{items[0]['id']}/restore")
    body = {"image": back["image"]["id"], "charger_connected": True, "serial": SERIAL}
    r = await post(client, "/api/tune/flash/start", body, status=403)
    assert "proefrun" in r["error"]
    await flash(client, {**body, "dry_run": True})
    st = await flash(client, body)
    assert st["state"] == "done" and bytes(ecu.flash) == stock


async def test_the_serial_line_of_the_checklist_follows_what_is_typed(client):
    await connect(client)
    await post(client, "/api/tune/ident")
    b = await backup(client)
    for typed, want in ((None, None), ("FOUT", False), (f" {SERIAL} ", True)):
        body = {"image": b["image"]["id"], "charger_connected": True, **({"serial": typed} if typed else {})}
        pre = await post(client, "/api/tune/flash/preflight", body)
        assert next(c for c in pre["checks"] if c["id"] == "serial")["ok"] is want


async def test_a_damaged_backup_is_shown_as_such_and_never_used(client, home):
    await connect(client)
    await post(client, "/api/tune/ident")
    bid = (await backup(client))["backup"]["id"]
    r = await client.get(f"{V8}/backups/{bid}", headers=ui(client))
    assert r.status == 200 and len(await r.read()) == 0x4000 and "attachment" in r.headers["Content-Disposition"]
    f = home / "tune" / "backups" / f"{bid}.bin"
    raw = f.read_bytes()
    f.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    item = (await get(client, f"{V8}/backups"))["items"][0]
    assert item["ok"] is False and "beschadigd" in item["why"]
    assert (await client.get(f"{V8}/backups/{bid}", headers=ui(client))).status == 403
    await post(client, f"{V8}/backups/{bid}/restore", status=403)
    assert (await client.get(f"{V8}/backups/..%2f..%2fbackups.key", headers=ui(client))).status == 404


async def test_a_backup_read_can_be_stopped_and_started_again(client):
    ecu = await connect(client)
    await post(client, "/api/tune/ident")
    await post(client, f"{V8}/backups", {"charger_connected": True})
    r = await post(client, f"{V8}/backups", {"charger_connected": True}, status=409)       # one at a time
    assert r["code"] == "busy"
    await post(client, "/api/tune/flash/abort")
    st = await wait(client, f"{V8}/status", lambda s: s["backup_job"])
    assert st["state"] == "aborted" and ecu.session == 1                                   # back in the ordinary session
    assert (await get(client, f"{V8}/backups"))["items"] == []
    assert (await backup(client))["state"] == "done"


async def test_every_route_is_for_the_person_at_the_screen(client):
    from autocan.server.app import UI_TOKEN_KEY
    routes = [r for r in client.server.app.router.routes() if r.resource and r.resource.canonical.startswith(V8) and r.method != "HEAD"]
    assert len(routes) >= 14
    for r in routes:
        path = r.resource.canonical.replace("{id}", "x")
        for h in ({}, {"Authorization": "Bearer agent", "X-AutoCAN-UI": client.server.app[UI_TOKEN_KEY]}):
            assert (await client.request(r.method, path, headers=h, json={} if r.method == "POST" else None)).status == 403, (r.method, path)


@pytest.mark.parametrize("make,needle", [
    (lambda s: s[:100], "verwacht"),
    (lambda s: export_ihex(s[:64], 0x80000000), "buiten het geheugen"),
    (lambda s: export_ihex(s[:64], SIM_FLASH_BASE).replace(b":00000001FF\r\n", b""), "afgekapt"),
])
async def test_a_file_that_does_not_fit_is_refused(client, make, needle):
    ecu = await connect(client)
    await post(client, "/api/tune/ident")
    r = await upload(client, b"x" * 0x4000, "x.bin", status=403)
    assert "back-up" in r["error"]
    await backup(client)
    r = await upload(client, make(bytes(ecu.flash)), "x.hex", status=400)
    assert needle in r["error"], r
