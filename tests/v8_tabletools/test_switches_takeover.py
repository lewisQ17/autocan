"""Switches, bit flags and patches; taking tables over from another file, also from another software version."""
import json

import pytest

from autocan.tabletools import switches, takeover
from autocan.tune.defs import load_def

from .conftest import B, DEF, image


def _patch(title, addr, base, new, extra=""):
    return (f'<XDFPATCH><title>{title}</title>{extra}<XDFPATCHENTRY name="deel" address="{addr:#x}" '
            f'datasize="{len(bytes.fromhex(base))}" patchdata="{new}" basedata="{base}"/></XDFPATCH>')


def _flag(title, addr, mask):
    return (f'<XDFFLAG><title>{title}</title><EMBEDDEDDATA mmedaddress="{addr:#x}" mmedelementsizebits="8"/>'
            f"<mask>{mask:#x}</mask></XDFFLAG>")


BASE = image()


def xdf(*items):
    return ('<?xml version="1.0"?><XDFFORMAT version="1.60"><XDFHEADER><deftitle>s</deftitle></XDFHEADER>'
            '<XDFTABLE><title>Brandstof</title><XDFAXIS id="z"><EMBEDDEDDATA mmedaddress="0x100" '
            'mmedelementsizebits="16" mmedcolcount="4"/></XDFAXIS></XDFTABLE>' + "".join(items) + "</XDFFORMAT>").encode()


ITEMS = (
    _flag("Sportknop", 0x400, 0x04),
    _patch("Snellere start", 0x500, BASE[0x500:0x504].hex(), "AABBCCDD"),
    _patch("Verkeerde versie", 0x600, "00000000", "11111111"),
    _patch("EGR uit", 0x700, BASE[0x700:0x702].hex(), "0000"),
    _flag("Foutcodes P0401 uit (DTC)", 0x710, 1),
    _patch("Immo off", 0x720, BASE[0x720:0x721].hex(), "00"),
    _patch("Kilometerstand", 0x730, BASE[0x730:0x731].hex(), "00"),
    _patch("Onschuldige naam", 0x700, BASE[0x700:0x701].hex(), "55"),       # same bytes as "EGR uit"
    _patch("Door de tabel", 0x102, BASE[0x102:0x104].hex(), "0000"),
)


async def _list(env, img, d):
    res = await env.ok("GET", f"/switches?image={img}&def={d}")
    return {x["name"]: x for x in res["items"]}


async def test_show_apply_undo(env):
    img, d = env.add_image(), env.add_def(xdf(*ITEMS), "s.xdf")
    got = await _list(env, img, d)
    assert got["Sportknop"]["state"] == ("aan" if BASE[0x400] & 4 else "uit")
    assert got["Snellere start"]["state"] == "origineel" and got["Verkeerde versie"]["state"] is None
    r = await env.ok("POST", "/switches", json={"image": img, "def": d, "id": got["Snellere start"]["id"],
                                               "state": "toegepast"})
    new = env.mgr.store.get(r["image"]["id"])
    assert new.data[0x500:0x504] == bytes.fromhex("AABBCCDD") and new.parent == img
    assert new.data[:0x500] == BASE[:0x500] and new.data[0x504:] == BASE[0x504:]
    assert (await _list(env, new.id, d))["Snellere start"]["state"] == "toegepast"
    back = await env.ok("POST", "/switches", json={"image": new.id, "def": d, "id": got["Snellere start"]["id"],
                                                   "state": "origineel"})
    assert env.mgr.store.get(back["image"]["id"]).data == BASE


async def test_flag_changes_only_its_bit(env):
    img, d = env.add_image(), env.add_def(xdf(*ITEMS), "s.xdf")
    f = (await _list(env, img, d))["Sportknop"]
    other = "uit" if f["state"] == "aan" else "aan"
    r = await env.ok("POST", "/switches", json={"image": img, "def": d, "id": f["id"], "state": other})
    new = env.mgr.store.get(r["image"]["id"]).data
    assert new[0x400] == BASE[0x400] ^ 0x04 and sum(a != b for a, b in zip(new, BASE)) == 1


async def test_locked_and_mismatching_switches_are_refused(env):
    img, d = env.add_image(), env.add_def(xdf(*ITEMS), "s.xdf")
    got = await _list(env, img, d)
    locked = {"EGR uit", "Foutcodes P0401 uit (DTC)", "Immo off", "Kilometerstand", "Onschuldige naam", "Door de tabel"}
    assert {n for n, x in got.items() if x["forbidden_reason"]} == locked
    before = len(env.mgr.store.list())
    for name in locked | {"Verkeerde versie"}:
        state = got[name]["states"][1]
        await env.refused("POST", "/switches", json={"image": img, "def": d, "id": got[name]["id"], "state": state})
    assert len(env.mgr.store.list()) == before


def test_romraider_switch():
    xml = b"""<roms><rom><romid><xmlid>a</xmlid></romid>
      <table type="Switch" name="Launch" category="Motor" storageaddress="500" sizey="2">
        <state name="aan" data="01 02"/><state name="uit" data="00 00"/></table></rom></roms>"""
    found, _w = switches.parse(xml, "romraider")
    s = found[0]
    data = bytearray(0x600)
    assert switches.state_of(bytes(data), s) == "uit"
    assert switches.change(bytes(data), s, "aan")[0x500:0x502] == b"\x01\x02"
    data[0x500] = 9
    with pytest.raises(Exception, match="komen niet overeen"):
        switches.change(bytes(data), s, "aan")


def test_locate_finds_a_moved_and_slightly_changed_table():
    d = load_def(json.dumps(DEF).encode())
    src = image()
    other = bytearray(image(shift=0x40, delta=2))       # moved 64 bytes and a little retuned
    hit = takeover.locate(src, bytes(other), d.tables[0])
    assert hit["address"] == 0x140 and hit["score"] > 0.9 and hit["reason"] == "assen en inhoud"
    moved = takeover.moved(src, bytes(other), d.tables[0], 0x140)
    assert moved.x_axis.address == 0xC0
    assert takeover.locate(src, bytes(len(src)), d.tables[0])["address"] is None


async def test_take_over_within_the_same_version(env):
    mine, theirs, d = env.add_image(), env.add_image(image(delta=30), "ander"), env.add_def()
    s = await env.ok("POST", "/api/tune/pro/editor/sessions",
                     json={"image": mine, "def": d, "tables": ["Brandstof hoofd"]})
    out = await env.ok("POST", f"/api/tune/pro/editor/sessions/{s['id']}/op",
                       json={"op": "take", "table": "Brandstof hoofd", "image": theirs})
    assert out["tables"]["Brandstof hoofd"]["values"][0][0] == 53.0 and len(out["changed_cells"]) == 12
    es = await env.ok("GET", f"/api/tune/pro/editor/sessions/{s['id']}/editset")
    assert es["count"] == 12
    back = await env.ok("POST", f"/api/tune/pro/editor/sessions/{s['id']}/undo", json={})
    assert back["tables"]["Brandstof hoofd"]["changed"] == 0


async def test_other_version_needs_confirmation_then_takes_over(env):
    theirs = env.add_image(image(delta=30), "ander")
    mine = env.add_image(image(shift=0x40), "mijn")
    d = env.add_def()
    res = await env.ok("POST", "/takeover/locate", json={"source": theirs, "target": mine, "def": d,
                                                         "tables": ["Brandstof hoofd"]})
    hit = res["items"][0]
    assert hit["address"] == 0x140 and hit["values"][0][0] == 50.0 and hit["source_values"][0][0] == 53.0
    assert len(env.mgr.list_defs()["items"]) == 1           # proposing changes nothing
    await env.refused("POST", "/takeover/confirm", json={"source": theirs, "target": mine, "def": d, "picks": []})
    new = await env.ok("POST", "/takeover/confirm", json={
        "source": theirs, "target": mine, "def": d, "picks": [{"table": "Brandstof hoofd", "address": hit["address"]}]})
    s = await env.ok("POST", "/api/tune/pro/editor/sessions",
                     json={"image": mine, "def": new["id"], "tables": ["Brandstof hoofd"]})
    out = await env.ok("POST", f"/api/tune/pro/editor/sessions/{s['id']}/op",
                       json={"op": "take", "table": "Brandstof hoofd", "image": theirs, "def": d})
    assert out["tables"]["Brandstof hoofd"]["values"][0][0] == 53.0


async def test_paste_special(env):
    img, d = env.add_image(), env.add_def()
    s = await env.ok("POST", "/api/tune/pro/editor/sessions", json={"image": img, "def": d, "tables": ["Brandstof hoofd"]})
    url = f"/api/tune/pro/editor/sessions/{s['id']}/op"

    async def op(mode, text, sel):
        r = await env.ok("POST", url, json={"op": "paste_special", "table": "Brandstof hoofd", "sel": sel,
                                            "params": {"mode": mode, "text": text}})
        return r["tables"]["Brandstof hoofd"]["values"]
    assert (await op("add", "1\t2", {"r0": 0, "c0": 0, "r1": 0, "c1": 1}))[0][:2] == [51.0, 54.0]
    assert (await op("percent", "10", {"r0": 0, "c0": 0, "r1": 0, "c1": 1}))[0][:2] == pytest.approx([56.1, 59.4])
    assert (await op("multiply", "2", {"r0": 0, "c0": 2, "r1": 0, "c1": 2}))[0][2] == pytest.approx(108.0)


def test_allowed_spans_cover_only_unlocked_known_states(tmp_path):
    from autocan.tune.manager import TuneManager
    mgr = TuneManager(None, home=tmp_path)
    d = mgr.import_def(xdf(*ITEMS), "s.xdf")["id"]
    new = bytearray(BASE)
    new[0x500:0x504] = bytes.fromhex("AABBCCDD")
    new[0x400] ^= 0x04
    spans = switches.allowed_spans(mgr, d, BASE, bytes(new))
    assert (0x500, 0x504) in spans and (0x400, 0x401) in spans
    assert not any(a in (0x600, 0x700, 0x710, 0x720, 0x730, 0x102) for a, _b in spans)
    new[0x400] ^= 0x80                              # another bit of the same byte: no longer only the flag
    assert (0x400, 0x401) not in switches.allowed_spans(mgr, d, BASE, bytes(new))
