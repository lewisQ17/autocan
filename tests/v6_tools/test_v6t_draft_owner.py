import json

import pytest

from autocan.session.errors import BadRequest
from autocan.service.owner_store import OwnerRecipeStore
from autocan.service.taplearn import TapLearner

from .conftest import sf


def frames(p: bytes):
    if len(p) <= 7:
        return [sf(p)]
    out = [bytes([0x10 | (len(p) >> 8), len(p) & 0xFF]) + p[:6]]
    rest, n = p[6:], 1
    while rest:
        out.append((bytes([0x20 | (n & 0xF)]) + rest[:7]).ljust(8, b"\x00"))
        rest, n = rest[7:], n + 1
    return out


def ex(s, tx, rx, req: bytes, resp: bytes, t):
    for i, f in enumerate(frames(req)):
        s.push(tx, f, ts=t + i * 0.001)
    for i, f in enumerate(frames(resp)):
        s.push(rx, f, ts=t + 0.05 + i * 0.001)


async def record(session, home, tx, rx, steps):
    owner = OwnerRecipeStore(home)
    tl = TapLearner(session, home, owner)
    await tl.start(0, "AlfaOBD", "opname")
    t = 1000.0
    for req, resp in steps:
        ex(session, tx, rx, req, resp, t)
        t += 1
    tid = (await tl.stop())["trace_id"]
    return tl, owner, tid


async def test_valid_actuator_draft_confirm_and_mark_tested(session, home):
    steps = [(b"\x10\x03", b"\x50\x03\x00\x32\x01\xF4"), (b"\x2F\x09\x12\x03\x01", b"\x6F\x09\x12\x03\x01"),
             (b"\x2F\x09\x12\x00", b"\x6F\x09\x12\x00")]
    tl, owner, tid = await record(session, home, 0x740, 0x748, steps)       # BCM
    d = tl.draft(tid, 1, 3, "Test lamp", "actuator")
    assert d["problems_nl"] == []
    r = d["recipe"]
    assert r["confidence"] == "eigen" and r["status"] == "klaar" and r["module"]["role"] == "bcm" and r["critical"] is False
    assert [s["type"] for s in r["steps"]] == ["ask", "session", "io", "io"]
    assert r["steps"][2]["did"] == "0x0912" and r["steps"][2]["control"] == "short_term_adjust"
    assert r["max_seconds"] <= 60 and r["preconditions"]["speed_zero"] is True and r["learned"]["tool_nl"] == "AlfaOBD"
    with pytest.raises(BadRequest):
        tl.confirm(d["draft_id"], human=False)
    out = tl.confirm(d["draft_id"], human=True)
    assert out["source"] == "eigen"
    assert [x["id"] for x in owner.list_valid()] == [r["id"]]
    owner.mark_tested(r["id"], "run1")
    assert owner.get(r["id"])["tested_by_owner"] is True


async def test_refusals_are_shown(session, home):
    # sleutels programmeren op de RF-hub
    tl, _, tid = await record(session, home, 0x7A0, 0x7A8, [(b"\x31\x01\xAA\xBB", b"\x71\x01\xAA\xBB")])
    assert tl.draft(tid, 1, 1, "Sleutel aanleren", "service")["problems_nl"]
    # 0x2E op de motorcomputer: sinds v7 toegelaten als eigen recept (docs/V7.md §3); de run vraagt dan een mens,
    # een tweede bevestiging 'rijkritisch' en een back-up. Dat bewijzen tests/v7_policy.
    tl, _, tid = await record(session, home, 0x7E0, 0x7E8, [(b"\x2E\x01\x02\xAA", b"\x6E\x01\x02")])
    d = tl.draft(tid, 1, 1, "Schrijf motor", "service")
    assert d["problems_nl"] == [] and d["recipe"]["critical"] is True
    assert any("rijkritisch" in w for w in d["recipe"]["warnings_nl"]) and d["recipe"]["preconditions"]["battery_min_v"] >= 12.2
    # 0x27 op de BCM
    tl, _, tid = await record(session, home, 0x740, 0x748, [(b"\x27\x01", b"\x67\x01\x11\x22"), (b"\x2F\x09\x12\x03\x01", b"\x6F\x09\x12\x03\x01")])
    d = tl.draft(tid, 1, 2, "Beveiligd", "actuator")
    assert d["problems_nl"]
    with pytest.raises(BadRequest):
        tl.confirm(d["draft_id"], human=True)
    # VIN schrijven
    tl, _, tid = await record(session, home, 0x740, 0x748, [(b"\x2E\xF1\x90" + b"Z" * 17, b"\x6E\xF1\x90")])
    assert tl.draft(tid, 1, 1, "Chassisnummer", "service")["problems_nl"]
    # flashdienst wordt als weigering getoond, niet stil weggelaten
    tl, _, tid = await record(session, home, 0x740, 0x748, [(b"\x34\x00\x44\x00", b"\x74\x20\x01\x00")])
    assert any("nooit" in p for p in tl.draft(tid, 1, 1, "Flash", "service")["problems_nl"])


async def test_owner_store_tamper_ignored(session, home):
    tl, owner, tid = await record(session, home, 0x740, 0x748, [(b"\x2F\x09\x12\x03\x01", b"\x6F\x09\x12\x03\x01")])
    d = tl.draft(tid, 1, 1, "Lamp", "actuator")
    tl.confirm(d["draft_id"], human=True)
    p = next((home / "service" / "learned").glob("*.json"))
    assert len(owner.list_valid()) == 1
    rec = json.loads(p.read_text())
    rec["max_seconds"] = 59
    p.write_text(json.dumps(rec))
    assert owner.list_valid() == []
    rec.pop("mac")
    p.write_text(json.dumps(rec))
    assert owner.list_valid() == []
    assert owner.get(d["recipe"]["id"]) is None


async def test_add_confirmed_refuses_forbidden(session, home):
    owner = OwnerRecipeStore(home)
    bad = {"id": "eigen_x_12345678", "name_nl": "x", "module": {"role": "rfhub"}, "steps": [{"id": "s1", "type": "io", "did": "0x0912"}]}
    with pytest.raises(BadRequest):
        owner.add_confirmed(bad)
