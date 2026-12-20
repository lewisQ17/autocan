"""v3.1 fixer: routes that were missing or unreachable in the real app (kb/understanding, coding backup download, export of backups)."""
from __future__ import annotations

import io
import json
import zipfile

from autocan.server.app import SESSION_KEY


async def test_kb_understanding_is_wired_in(client):
    r = await client.get("/api/kb/understanding")
    assert r.status == 200
    d = await r.json()
    assert d["ranges"] and d["constants"]["engine_running_rpm"] > 0 and d["not_meaning"]


def _make_backup(sess, block=bytes(range(210)), did=0x2023):
    ecu = {"key": "740", "tx_id": 0x740, "rx_id": 0x748, "extended": False, "bus": 0, "name": "Bodycomputer"}
    return sess.coding._backup(ecu, did, block, reason="lezen")["id"]


async def test_a_coding_backup_can_be_downloaded_and_exported(client):
    sess = client.server.app[SESSION_KEY]
    bid = _make_backup(sess)
    r = await client.get(f"/api/coding/backups/{bid}/download")
    assert r.status == 200 and "attachment" in r.headers["Content-Disposition"]
    rec = json.loads(await r.text())
    assert rec["hex"] == bytes(range(210)).hex() and rec["did_hex"] == "2023" and rec["length"] == 210
    assert "mac" not in rec and "2E" in rec["restore_hint_nl"]                  # the local MAC key never leaves; the hint names the UDS service
    r = await client.get(f"/api/coding/backups/{bid}/download?format=hex")
    assert r.status == 200 and bytes(range(210)).hex() in await r.text()
    assert (await client.get(f"/api/coding/backups/{bid}/download?format=pdf")).status == 400
    assert (await client.get("/api/coding/backups/nope__nope/download")).status == 404

    cat = await (await client.get("/api/export/catalog")).json()
    item = next(i for i in cat["items"] if i["id"] == "coding_backups")
    assert item["available"] is True and item["count"] == 1
    r = await client.post("/api/export", json={"what": ["coding_backups"], "format": "json"})
    assert r.status == 200, await r.text()
    meta = await r.json()
    z = zipfile.ZipFile(io.BytesIO(await (await client.get(meta["download"])).read()))
    names = z.namelist()
    assert any(n.startswith("coding-backups/") and n.endswith(".json") for n in names) and "LEESMIJ.txt" in names
    readme = z.read("LEESMIJ.txt").decode()
    assert "OBDb" in readme and "CC-BY-SA-4.0" in readme and "chassisnummer" in readme   # attribution and the privacy note travel with the zip


async def test_export_without_backups_says_so(client):
    cat = await (await client.get("/api/export/catalog")).json()
    assert next(i for i in cat["items"] if i["id"] == "coding_backups")["available"] is False
