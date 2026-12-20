import json

import pytest

from autocan.service.owner_store import OwnerRecipeStore
from autocan.service.taplearn import TapLearner, redact

from .conftest import sf


def exchange(s, tx, rx, req: bytes, resp: bytes, t=1000.0):
    s.push(tx, sf(req), ts=t)
    s.push(rx, sf(resp), ts=t + 0.01)


async def make(session, home):
    owner = OwnerRecipeStore(home)
    tl = TapLearner(session, home, owner)
    await tl.start(0, "AlfaOBD", "test")
    return tl, owner


async def test_tap_never_sends_and_reassembles_multiframe(session, home):
    tl, _ = await make(session, home)
    # 22 F190 -> multi-frame answer: 62 F1 90 + 14 bytes (17 total)
    s = session
    s.push(0x7E0, sf(b"\x22\xF1\x90"), ts=1.0)
    payload = b"\x62\xF1\x90" + b"ZARFAEBN7J7123"
    s.push(0x7E8, bytes([0x10, len(payload)]) + payload[:6], ts=1.01)
    s.push(0x7E0, bytes([0x30, 0, 0, 0, 0, 0, 0, 0]), ts=1.02)           # flow control van de tester: genegeerd
    s.push(0x7E8, bytes([0x21]) + payload[6:13], ts=1.03)
    s.push(0x7E8, bytes([0x22]) + payload[13:] + b"\x00" * 6, ts=1.04)
    out = await tl.stop()
    tr = tl.trace(out["trace_id"])
    assert len(tr["transactions"]) == 1
    t = tr["transactions"][0]
    assert t["req_hex"] == "22 F1 90" and t["resp_hex"].startswith("62 F1 90 5A 41") and t["rx_id"] == 0x7E8
    assert session.adapter.sends == 0
    assert session.agg.observers == []              # losgekoppeld na stop


async def test_extended_ids_and_non_diag_ignored(session, home):
    tl, _ = await make(session, home)
    session.push(0x18DA10F1, sf(b"\x10\x03"), ext=True, ts=2.0)
    session.push(0x18DAF110, sf(b"\x50\x03\x00\x32\x01\xF4"[:6]), ext=True, ts=2.01)
    session.push(0x123, sf(b"\x22\xF1\x90"), ts=2.0)       # geen diagnose-id
    tr = tl.trace((await tl.stop())["trace_id"])
    assert [t["req_hex"] for t in tr["transactions"]] == ["10 03"]
    assert tr["transactions"][0]["resp_hex"].startswith("50 03")


async def test_seed_and_key_never_stored(session, home):
    tl, _ = await make(session, home)
    exchange(session, 0x7E0, 0x7E8, b"\x27\x01", b"\x67\x01\xDE\xAD\xBE\xEF", 1.0)
    exchange(session, 0x7E0, 0x7E8, b"\x27\x02\x12\x34\x56\x78", b"\x67\x02", 2.0)
    out = await tl.stop()
    raw = (home / "service" / "traces" / f"{out['trace_id']}.json").read_text()
    for secret in ("DEADBEEF", "DE AD", "12 34 56", "12345678", "deadbeef"):
        assert secret not in raw
    tr = json.loads(raw)
    assert tr["transactions"][0]["resp_hex"] == "67 01 xx xx xx xx"
    assert tr["transactions"][1]["req_hex"] == "27 02 xx xx xx xx"
    assert redact(b"\x27\x01") == "27 01"


async def test_marks_pending_nrc_and_blocked_reason(session, home):
    tl, _ = await make(session, home)
    tl.mark("Voor")
    session.push(0x7E0, sf(b"\x31\x01\xAA\xBB"), ts=1.0)
    session.push(0x7E8, sf(b"\x7F\x31\x78"), ts=1.1)      # responsePending
    session.push(0x7E8, sf(b"\x71\x01\xAA\xBB"), ts=2.0)
    exchange(session, 0x7E0, 0x7E8, b"\x34\x00\x44\x00", b"\x74\x20\x01\x00", 3.0)
    tr = tl.trace((await tl.stop())["trace_id"])
    assert tr["marks"][0]["label_nl"] == "Voor"
    a, b = tr["transactions"]
    assert a["kind"] == "routine" and a["resp_hex"].startswith("71 01")
    assert b["blocked_reason_nl"]


async def test_max_traces(session, home):
    for i in range(22):
        tl, _ = await make(session, home)
        assert (await tl.stop())["trace_id"]
    assert len(tl.traces()) == 20


async def test_start_twice_refused(session, home):
    tl, _ = await make(session, home)
    with pytest.raises(Exception):
        await tl.start(0, "x", "y")
