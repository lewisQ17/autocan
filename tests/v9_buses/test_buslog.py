"""LIN and FlexRay frames of a log file, with the names and values of a loaded description."""
from .test_described import FX, LDF

from autocan.v9.buses import ldf, otherlog


def asc(extra="", head="base hex  timestamps absolute"):
    out = ["date Fri Jan 1 12:00:00 pm 2027", head]
    for i in range(50):
        d = bytes([i * 2, 1])
        good = ldf.checksum(0x21, d)
        out.append(f"   {i * 0.01 + 1:.6f} Li 21 Rx 2 {d.hex(' ')} checksum = {good ^ (i == 7):02x} header time = 40, full time = 130 CSM = enhanced")
        out.append(f"   {i * 0.01 + 1.001:.6f} 1 123 Rx d 2 01 02")
        out.append(f"   {i * 0.01 + 1.002:.6f} Fr RMSG 0 0 1 1 d {i % 64:x} Rx 0 0 5 20 151 x 4 4 {i:02x} 27 ff fe 0 0 0")
    return "\n".join(out) + extra


async def test_a_log_gets_its_values_from_the_files_loaded_before_or_after(rig):
    res = await rig.upload("log", "rit.asc", asc())
    lin = next(r for r in res["rows"] if r["kind"] == "lin")
    assert (lin["id"], lin["count"], lin["ms"], lin["bad"], lin["signals"], lin["name"]) == (0x21, 50, 10.0, 1, [], None)
    await rig.upload("/api/dbc/load", "deur.ldf", LDF)
    await rig.upload("/api/dbc/load", "net.xml", FX)
    rows = (await rig.get("log"))["rows"]
    lin = next(r for r in rows if r["kind"] == "lin")
    assert lin["name"] == "WinStatus" and lin["signals"] == [{"name": "WindowPos", "text": "49 %", "graph": True}, {"name": "Moving", "text": "up", "graph": False}]
    assert [(r["name"], r["count"]) for r in rows if r["kind"] == "flexray"] == [("Gear", 25), ("Wheels", 25)], "one slot, two messages by cycle"
    got = await rig.get(f"log/line?row={lin['row']}&signal=WindowPos")
    assert got["unit"] == "%" and len(got["v"]) == 49 and got["v"][:3] == [0.0, 1.0, 2.0] and got["t"][1] == 0.01, "the damaged frame gives no point"
    await rig.get("log/line?row=99&signal=x", status=400)
    await rig.upload("log", "x.asc", "1.0 1 123 Rx d 2 01 02", status=400)


def test_relative_times_add_up():
    text = "base dec  timestamps relative\n 1.0 1 123 Rx d 1 1\n 0.5 Li 33 Rx 1 200\n 0.25 Li 33 Rx 1 201\n"
    assert [(f["t"], f["id"], f["data"]) for f in otherlog.read(text.encode())] == [(1.5, 33, b"\xc8"), (1.75, 33, b"\xc9")]
