from autocan.protocols.obd import Obd, parse_snapshot


async def test_detected_when_mode01_is_silent_and_everything_reads_through_uds(sim):
    classic, uds = await sim(), await sim(j1979_2=True)
    a, b = Obd(classic), Obd(uds, timeout=0.3)
    sup_a, sup_b = await a.supported_pids(1), await b.supported_pids(1)
    assert b.on_uds and not a.on_uds
    assert set().union(*sup_b.values()) == set().union(*sup_a.values())
    assert await b.vin() == await a.vin()
    values = await b.read_pids([0x0C, 0x05])
    assert all(len(d[0x0C]) == 2 and len(d[0x05]) == 1 for d in values.values() if 0x0C in d)
    for mode in (0x03, 0x07, 0x0A):
        assert await b.read_dtcs(mode) == await a.read_dtcs(mode)
    assert await b.mode6() == await a.mode6()
    frame = await b.freeze_frame()
    assert any(0x0C in f and f[0x02] for f in frame.values())


async def test_clear_uses_14_ffff33(sim):
    ad = await sim(j1979_2=True)
    obd = Obd(ad, timeout=0.3)
    await obd.supported_pids(1)
    assert all((await obd.clear_dtcs()).values())
    assert not any((await obd.read_dtcs(0x03)).values())


def test_snapshot_stops_at_an_unknown_identifier():
    assert parse_snapshot(bytes.fromhex("0102f40c0bb8" "1234ff")) == {0x0C: b"\x0b\xb8"}
