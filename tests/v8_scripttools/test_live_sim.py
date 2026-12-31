"""v8: one script on the real app with the built-in simulator: the whole wiring, nothing faked."""
from __future__ import annotations

import asyncio

from autocan.script.state import text_hash
from autocan.server.app import SESSION_KEY, make_app

TEXT = '''script "Live"
onthoud keren = 0

bij toets "g"
  lees obd koelvloeistof als temp
  lees uds 0x7E0 "22 F1 90" als vin
  lees foutcodes als codes
  log "temp {temp} vin {vin[0]} codes {lengte(codes)}"
  zet keren = keren + 1
  stuur bericht 0x5A0 [1]

bij bericht 0x0EE
  log "bericht gezien"

bij verbroken
  log "weg"

bij motor start
  log "motor"
'''


async def until(check, seconds=8.0):
    for _ in range(int(seconds / 0.1)):
        if check():
            return True
        await asyncio.sleep(0.1)
    return False


async def test_live_on_the_simulator(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path))
    (tmp_path / "settings.json").write_text('{"auto_trip": false}', encoding="utf-8")
    from aiohttp.test_utils import TestClient, TestServer
    app = make_app()
    async with TestClient(TestServer(app, host="127.0.0.1")):
        s = app[SESSION_KEY]
        s.dev_tools = True
        await s.connect({"kind": "simulator", "transport": "virtual", "address": "giulia", "options": {"alles": True, "v3": True}})
        await s.monitor_start({})
        for _ in range(50):
            if s.agg.table():
                break
            await asyncio.sleep(0.1)
        seen = s.agg.table()[0]["id"]                          # an id this car really sends
        text = TEXT.replace("0x0EE", hex(seen))
        sid = s.scripts.create(text)["id"]
        await s.script_enable(sid)

        def logs(kind="log"):
            return [e["text"] for e in s.scripts.log_entries(500) if e["kind"] == kind]

        assert await until(lambda: "bericht gezien" in logs()), "the monitor observer reaches the script"
        s.scripts.key("g")
        assert await until(lambda: any(x.startswith("temp ") for x in logs())), s.scripts.log_entries(50)
        line = next(x for x in logs() if x.startswith("temp "))
        assert "onbekend" not in line and " vin 98 " in line, line        # 0x62, the positive answer
        assert await until(lambda: logs("geweigerd"))                     # not approved and sending off
        assert "goedgekeurd" in logs("geweigerd")[0]
        s.scripts.approve(sid, text_hash(text))
        s.settings.update({"allow_send": True})
        s.scripts.key("g")
        assert await until(lambda: any(x.startswith("stuur 5A0") for x in logs("stuur")), 12), s.scripts.log_entries(50)
        assert s.scripts.values_of(sid)["kept"]["keren"] == "2"
        await s.disconnect()
        assert await until(lambda: "weg" in logs())
