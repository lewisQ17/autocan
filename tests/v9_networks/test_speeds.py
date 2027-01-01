"""Bus speeds and CAN FD: what each driver is really told, against the installed python-can."""
import asyncio
import shutil
import subprocess
from pathlib import Path

import can
import pytest

from autocan.adapters.pythoncan import PythonCanAdapter, bus_speed
from autocan.core.model import AdapterError, CanFrame, Capability, DiagRequest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("iface, rate, want", [("pcan", 33333, 33000), ("pcan", 83333, 83000), ("pcan", 95238, 95000), ("pcan", 50000, 50000),
                                               ("slcan", 83333, 83300), ("kvaser", 33333, 33333), ("vector", 500000, 500000)])
def test_slow_buses(iface, rate, want):
    assert bus_speed(iface, rate, False, None) == {"bitrate": want}


def test_pcan_never_silently_falls_back_to_500():
    with pytest.raises(AdapterError, match="123"):
        bus_speed("pcan", 123000, False, None)


@pytest.mark.parametrize("data", [2_000_000, 5_000_000])
def test_fd_timing(data):
    for iface in ("pcan", "slcan"):
        t = bus_speed(iface, 500000, True, data)["timing"]
        assert isinstance(t, can.BitTimingFd) and t.nom_bitrate == 500000 and t.data_bitrate == data
    assert bus_speed("kvaser", 500000, True, data) == {"bitrate": 500000, "fd": True, "data_bitrate": data}


async def test_fd_adapter_asks_and_hears_fd_frames():
    """Options as the connect screen sends them, on python-can's own virtual bus: a long question really leaves as one FD frame."""
    ad = PythonCanAdapter("fdbus", {"interface": "virtual", "bitrate": 500000, "fd": True, "data_bitrate": 2000000, "isotp_fd": True,
                                    "listen_only": False})
    info = await ad.connect()
    other = can.Bus(interface="virtual", channel="fdbus", protocol=can.CanProtocol.CAN_FD)
    seen = []

    async def module():
        while True:
            m = await asyncio.to_thread(other.recv, 0.1)
            if m and m.arbitration_id == 0x7E0:
                seen.append(m)
                answer = bytes([0x62, 0xF1, 0x90]) + bytes(range(40))
                other.send(can.Message(arbitration_id=0x7E8, is_extended_id=False, is_fd=True, data=bytes([0, len(answer)]) + answer + bytes(3)))
                return
    task = asyncio.create_task(module())
    try:
        assert info.buses[0].fd and info.buses[0].data_bitrate == 2000000 and Capability.FD in info.capabilities
        got = await ad.request(DiagRequest(b"\x22" + bytes(range(20)), tx_id=0x7E0))
        assert got[0].payload[3:] == bytes(range(40)) and seen[0].is_fd and len(seen[0].data) == 24
        assert ad.fd_count == 1
        ad._dispatch(CanFrame(0, b"", error=True))
        assert ad.error_count == 1
    finally:
        task.cancel()
        await ad.close()
        other.shutdown()


async def test_socketcand_on_the_own_network_only():
    """A tiny stand-in for the server: the handshake of python-can's client, then one frame."""
    async def serve(r, w):
        w.write(b"< hi >")
        for reply in (b"< ok >", b"< ok >"):
            await r.readuntil(b">")
            w.write(reply)
        w.write(b"< frame 123 23.424242 1122 >")
        await w.drain()
        await asyncio.sleep(1)
        w.close()
    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    ad = PythonCanAdapter("can0", {"interface": "socketcand", "bitrate": 500000, "bus_kwargs": {"host": "127.0.0.1", "port": port}})
    got = []
    await ad.connect()
    try:
        await ad.start_monitor(got.append)
        for _ in range(40):
            await asyncio.sleep(0.05)
            if got:
                break
        assert ad.rx_count >= 1 or got
    finally:
        await ad.close()
        server.close()
    for host in ("8.8.8.8", ""):
        with pytest.raises(AdapterError):
            await PythonCanAdapter("can0", {"interface": "socketcand", "bus_kwargs": {"host": host}}).connect()


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
def test_connect_screen_options():
    out = subprocess.run(["node", str(ROOT / "tests/v9_networks/connect_pure.mjs")], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
