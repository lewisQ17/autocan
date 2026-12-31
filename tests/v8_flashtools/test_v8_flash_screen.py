"""The screen side of flashtools without a browser: pure logic in node, and what the source must (not) contain."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
JS = HERE.parents[1] / "autocan" / "web" / "js" / "screens"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node niet gevonden")
def test_pure_logic():
    r = subprocess.run([NODE, "--no-warnings", str(HERE / "pure.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    res = json.loads(r.stdout.strip().splitlines()[-1])
    assert res["screen"] == "function"
    assert res["choice"] == [None, ["b"], None, None, None]
    assert res["dry"] == [True, False, True, False, False, False]
    assert res["serial"] == [True, False, False, False]
    assert [(x["addr"], x["ascii"]) for x in res["rows"]] == [("80000000", "AB" + "." * 14), ("80000010", ".")]
    assert res["rows"][0]["hex"].startswith("41 42 0A 00") and res["bytes"] == [0, 255, 16]
    assert res["count"] == [16, 16, 31, None, None, None, None, None, None]
    assert res["volt"][0] is None and res["volt"][1]["level"] == "warn" and res["volt"][2]["level"] == "ok" and res["volt"][3] is None


def test_the_write_screen_offers_every_part_and_the_rules_stay():
    write = (JS / "tune" / "write.js").read_text("utf-8")
    for part in ("BackupCard", "RecoverPanel", "MemoryCard", "ConfigCard", "LogsCard", "data-tune-blocks"):
        assert part in write
    assert "startBlockers({ checks, image, serialTyped, serial: ident && ident.serial, charger" in write
    assert "{ serial: serialTyped.trim() }" in write, "the checklist must see the typed serial number, or its last line never turns green"
    # one place for the charger confirmation: in the back-up card, or in the checklist when that card is not there
    assert "!(fs && fs.method) && html`<label class=\"check\">" in write


def test_the_flash_parts_only_talk_to_their_own_routes():
    src = "\n".join(p.read_text("utf-8") for p in sorted((JS / "flash").glob("*.js")))
    urls = re.findall(r"'(/api/[^']*)'", src)
    assert urls == ["/api/v8/flashtools"]
    assert "dangerouslySetInnerHTML" not in src and "flashStart" not in src.replace("T.flashStart ...", "")


CHARGER = "De auto hangt aan een acculader"


@pytest.mark.skipif(NODE is None, reason="node niet gevonden")
async def test_the_write_screen_from_empty_to_ready(client):
    """The real screen code on real answers of the server: from no back-up at all to a start button that works."""
    from v8_flash_helpers import SERIAL, V8, backup, connect, flash, get, post, record, render
    await connect(client)
    await post(client, "/api/tune/ident")
    res = await render(await record(client), [{"check": CHARGER}, {"click": "Back-up lezen"}])
    first, charged, _ = res["out"]
    assert first["buttons"]["Back-up lezen"] is True and "Bevestig eerst de acculader" in first["text"]
    assert charged["buttons"]["Back-up lezen"] is False
    assert [f"POST {V8}/backups", '{"charger_connected":true}'] in res["calls"]
    for part in ("Geheugen bekijken", "Configuratie van alle modules", "Logboeken"):
        assert part in first["text"]

    b = await backup(client)
    body = {"image": b["image"]["id"], "charger_connected": True, "serial": SERIAL}
    pre0 = await post(client, "/api/tune/flash/preflight", {**body, "serial": None})
    before = await record(client)
    await flash(client, {**body, "dry_run": True})
    pre1 = await post(client, "/api/tune/flash/preflight", body)
    assert pre1["ok"] is True, pre1["problems"]
    res = await render({**before, "POST /api/tune/flash/preflight": pre0, "POST /api/tune/flash/start": {}}, [
        {"check": CHARGER}, {"click": "Proefrun starten"},
        {"type": "Typ het serienummer", "value": SERIAL,
         "answers": {"GET /api/tune/flash/status": await get(client, "/api/tune/flash/status"), "POST /api/tune/flash/preflight": pre1}, "wait": 3600}])
    assert "Terugzetten" in res["out"][0]["buttons"] and "Klopt" in res["out"][0]["text"] and "Welk deel schrijven" in res["out"][0]["text"]
    assert res["out"][0]["buttons"]["Schrijven starten"] is True
    assert res["out"][-1]["buttons"]["Schrijven starten"] is False, res["out"][-1]["text"][-1500:]
    sent = [json.loads(b) for k, b in res["calls"] if k == "POST /api/tune/flash/preflight"][-1]
    assert sent["serial"] == SERIAL and sent["charger_connected"] is True and "blocks" not in sent


@pytest.mark.skipif(NODE is None, reason="node niet gevonden")
async def test_the_write_screen_after_an_interruption(client):
    from v8_flash_helpers import SERIAL, V8, backup, connect, flash, post, record, render
    ecu = await connect(client)
    await post(client, "/api/tune/ident")
    b = await backup(client)
    body = {"image": b["image"]["id"], "charger_connected": True, "serial": SERIAL}
    await flash(client, {**body, "dry_run": True})
    ecu.stall_after_blocks = ecu._blocks + 10
    assert (await flash(client, body))["state"] == "failed"
    answers = {**await record(client), "POST /api/tune/flash/preflight": {"checks": [], "problems": []},
               f"POST {V8}/recover": {"image": b["image"]["id"], "def": None, "blocks": None, "note": None}}
    res = await render(answers, [{"type": "Serienummer van die computer", "value": "FOUT"}, {"type": "Serienummer van die computer", "value": SERIAL},
                                 {"click": "Back-up terugzetten"}])
    out = res["out"]
    assert SERIAL in out[0]["text"] and "NIET uit" in out[0]["text"]
    assert [o["buttons"]["Verdergaan met dit beeld"] for o in out[:3]] == [True, True, False]
    assert [k for k, _ in res["calls"]].count(f"POST {V8}/recover") == 1
    assert [f"POST {V8}/recover", json.dumps({"action": "backup", "serial": SERIAL}, separators=(",", ":"))] in res["calls"]


@pytest.mark.skipif(NODE is None, reason="node niet gevonden")
async def test_a_silent_engine_computer_makes_the_screen_ask_the_person(client):
    """Only while finishing an interrupted write, only what the car no longer says, and the answers go along with every check."""
    from v8_flash_helpers import SERIAL, V8, backup, connect, flash, post, record, render
    ecu = await connect(client)
    await post(client, "/api/tune/ident")
    b = await backup(client)
    body = {"image": b["image"]["id"], "charger_connected": True, "serial": SERIAL}
    await flash(client, {**body, "dry_run": True})
    ecu.stall_after_blocks = ecu._blocks + 10
    assert (await flash(client, body))["state"] == "failed"
    ecu.stall_after_blocks = None
    await post(client, f"{V8}/recover", {"action": "backup", "serial": SERIAL})
    pre = {"checks": [], "problems": [], "ask": {"standstill": True, "battery": True}}
    base = await record(client)
    assert base["GET /api/tune/flash/status"]["recovering"] == "backup"
    steps = [{"answers": {"POST /api/tune/flash/preflight": pre}, "wait": 3500}, {"check": "Ik zie dat de auto stilstaat"},
             {"type": "Spanning van de accu", "value": "134"}, {"type": "Spanning van de accu", "value": "13,4", "wait": 3500}]
    answers = {**base, "POST /api/tune/flash/preflight": pre}
    res = await render(answers, steps)
    out = res["out"]
    assert "maar half beschreven" in out[1]["text"] and "tussen 9 en 16 volt" in out[3]["text"] and "tussen 9 en 16 volt" not in out[4]["text"]
    sent = [json.loads(x) for k, x in res["calls"] if k == "POST /api/tune/flash/preflight"]
    assert "standstill" not in sent[0] and sent[-1]["standstill"] is True and sent[-1]["battery_measured"] == 13.4
    assert all(x.get("battery_measured") in (None, 13.4) for x in sent)

    normal = await render({**answers, "GET /api/tune/flash/status": {**base["GET /api/tune/flash/status"], "recovering": None}}, [{"wait": 3500}])
    assert "maar half beschreven" not in normal["out"][1]["text"]


@pytest.mark.skipif(NODE is None, reason="node niet gevonden")
async def test_the_write_screen_without_a_method_offers_nothing_it_cannot_do():
    from v8_flash_helpers import V8, render
    res = await render({"GET /api/tune/status": {}, "GET /api/tune/images": {"items": []}, "GET /api/tune/defs": {"items": []},
                        "GET /api/tune/flash/status": {"state": "idle"}, f"GET {V8}/configs": {"items": []}, f"GET {V8}/logs": {"items": []},
                        f"GET {V8}/status": {"method": None, "blocks": [], "recovery": None}}, [])
    text, buttons = res["out"][0]["text"], res["out"][0]["buttons"]
    assert "Back-up lezen" not in buttons and "Schrijven starten" not in buttons and "Geheugen bekijken" not in text
    assert "Nog geen logboeken" in text and buttons["Alles uitlezen"] is False
