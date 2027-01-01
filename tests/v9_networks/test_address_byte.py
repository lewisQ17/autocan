"""ISO-TP with an address byte in front of every frame (BMW 6F1, Toyota 750)."""
import asyncio

import pytest

from autocan.core.model import Blocked, CanFrame, DiagRequest, NoData
from autocan.protocols import isotp
from autocan.protocols.uds import Uds, discover_ecus
from autocan.session import scan


@pytest.mark.parametrize("n", [1, 6, 7, 12, 40, 200, 4095, 4200])
@pytest.mark.parametrize("dl", [8, 64])
def test_segments_come_back_whole_behind_the_address(n, dl):
    payload = bytes(i & 0xFF for i in range(n))
    frames = isotp.segment_ext(payload, 0x12, dl)
    assert all(f[0] == 0x12 and len(f) in (8, 12, 16, 20, 24, 32, 48, 64) and len(f) <= dl for f in frames)
    r = isotp.Reassembler(addressed=True)
    got = [x for f in frames if (x := r.feed(f[1:])).payload is not None]
    assert len(got) == 1 and got[0].payload == payload and not got[0].error


def test_known_bmw_frames():
    """Written out in public logs: 6F1 12 03 22 F1 90, and the flow control 12 30 00 00."""
    assert isotp.segment_ext(b"\x22\xf1\x90", 0x12, 8, 0)[0].hex() == "120322f190000000"
    r = isotp.Reassembler(addressed=True)
    fc = r.feed(bytes.fromhex("101462f1905742")).send
    assert isotp.with_address(0x12, fc, 0).hex() == "1230000000000000"


async def test_reads_a_long_answer_and_only_from_the_right_module(sim):
    ad = await sim(ext_module=True)
    motor, cluster = (Uds(ad, 0x6F1, address_ext=a) for a in (0x12, 0x60))
    vin, name = await asyncio.gather(motor.read_did(0xF190), cluster.read_did(0xF197))
    assert vin.startswith(b"WBAS1M") and name == b"INSTRUMENTEN SIMULATIE"
    with pytest.raises(NoData):
        await Uds(ad, 0x6F1, address_ext=0x33).read_did(0xF190)


async def test_hostile_frames_with_another_address_are_not_ours(sim):
    ad = await sim(ext_module=True)
    for _ in range(3):
        ad.car.transmit(CanFrame(0x612, bytes.fromhex("F2026299AA000000"), bus=0))        # other tester
    task = asyncio.create_task(Uds(ad, 0x6F1, address_ext=0x12).read_did(0xF187))
    await asyncio.sleep(0)
    ad.car.transmit(CanFrame(0x612, b"\xf1", bus=0))                                       # only an address, no data
    ad.car.transmit(CanFrame(0x612, bytes.fromhex("F12F112233445566"), bus=0))             # a loose consecutive frame
    assert await task == b"6T000012"


async def test_scan_finds_them_only_on_a_make_that_uses_them(sim, job):
    ad = await sim(ext_module=True)
    plain = await discover_ecus(ad, include_29bit=False)
    assert not any("address_ext" in e for e in plain)
    v = await scan.ecu_scan(ad, job, None, (0,), False)
    mods = {e["key"]: e for e in v["ecus"]}
    assert v["vin"].startswith("WBA") and {"6f1-12", "6f1-60"} <= set(mods)
    m = mods["6f1-60"]
    assert m["address"] == "6F1:60" and m["rx_id"] == 0x660 and m["name"] == "Instrumenten (simulatie)"
    assert [d["code"] for d in m["dtcs"]["uds"]] == ["U0100"]


async def test_code_that_does_not_know_the_byte_reads_the_right_module_or_is_refused(sim):
    ad = await sim(ext_module=True)
    await discover_ecus(ad, include_29bit=False, make="BMW")
    r = await ad.request(DiagRequest(b"\x22\xf1\x97", tx_id=0x6F1, rx_id=0x660, expect_multiple=False))
    assert r[0].payload[3:] == b"INSTRUMENTEN SIMULATIE"
    module = ad._extras.modules[0]
    module.frames.clear()
    for req in (DiagRequest(b"\x22\xf1\x97", tx_id=0x6F1), DiagRequest(b"\x2e\x01\x00\x01", tx_id=0x6F1, rx_id=0x660),
                DiagRequest(b"\x14\xff\xff\xff", tx_id=0x6F1, rx_id=0x660)):
        with pytest.raises(Blocked):
            await ad.request(req)
    fresh = await sim(ext_module=True)
    with pytest.raises(Blocked):                       # also before any scan: nothing that changes a module leaves half addressed
        await fresh.request(DiagRequest(b"\x2e\x01\x00\x01", tx_id=0x6F1, rx_id=0x660))
    assert module.frames == [] and fresh._extras.modules[0].frames == []


@pytest.mark.parametrize("hdr, rax, eax, want", [("6F1", None, "12", (0x6F1, 0x612, 0x12)), ("6F1", "660", "60", (0x6F1, 0x660, 0x60)),
                                                 ("750", None, "40", (0x750, 0x758, 0x40))])
async def test_obdb_addresses_with_eax(sim, hdr, rax, eax, want):
    from autocan.vehicles.addressing import AddressError, resolve_obdb, short_form
    a = resolve_obdb(hdr, rax, eax=eax, allow_ext=True)
    assert (a.tx_id, a.rx_id, a.address_ext) == want and short_form(a) == f"{hdr}:{eax}"
    with pytest.raises(AddressError):                                        # a caller that does not know about the byte
        resolve_obdb(hdr, rax, eax=eax)
    for bad in (("7DF", "12"), ("DA10", "12"), ("6F1", "123"), ("6F1", "x")):
        with pytest.raises(AddressError):
            resolve_obdb(bad[0], eax=bad[1], allow_ext=True)
    if hdr == "6F1":
        ad = await sim(ext_module=True)
        r = await ad.request(DiagRequest(b"\x22\xf1\x87", tx_id=a.tx_id, rx_id=a.rx_id, address_ext=a.address_ext, expect_multiple=False))
        assert r[0].payload.endswith(f"6T0000{eax}".encode())


async def test_the_shared_id_is_never_probed_without_its_byte(sim):
    ad = await sim()
    sent = []
    plain = ad._send

    async def spy(frame):
        sent.append((frame.arb_id, frame.data))
        await plain(frame)
    ad._send = spy
    await discover_ecus(ad, include_29bit=False, make="Toyota")
    assert {d[0] for i, d in sent if i == 0x750 and d[1:3] == b"\x02\x3e"} >= {0x40, 0x2A}
    assert not any(i == 0x750 and d[:2] == b"\x02\x3e" for i, d in sent)
