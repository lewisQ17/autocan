"""ATMA / STMA monitoring on literal transcripts (ELM327DS 'Monitoring' and 'Error Messages': BUFFER FULL, STOPPED).

While the chip monitors it is busy: any received character stops it, is discarded, and a prompt follows. Output is one
CR-terminated line per frame (headers on, ATCAF0 so no PCI interpretation).
"""
import asyncio

from autocan.adapters.elm327 import Elm327Adapter
from autocan.core.model import CanFrame, DiagRequest
from elm_script import ElmScript
from hw_transcripts import can_car
from hw_wire import ScriptedWire


class Monitorable:
    """ElmScript that goes busy on ATMA/STMA until a space arrives; then 'STOPPED'-less clean stop + prompt."""

    def __init__(self, chip: ElmScript, stream_lines: list[str], chunk: int = 7, stop_text: str = ""):
        self.chip = chip
        self.stream = stream_lines
        self.chunk = chunk
        self.busy = False
        self.stop_text = stop_text
        self.wire: ScriptedWire | None = None
        self.log = chip.log

    def __call__(self, cmd, wire):
        self.wire = wire
        n = cmd.decode().replace(" ", "").upper()
        if n in ("ATMA", "STMA"):
            self.chip.log.append(n)
            self.busy = True
            data = ("".join(l + "\r" for l in self.stream)).encode()
            return [data[i:i + self.chunk] for i in range(0, len(data), self.chunk)]
        if cmd == b" " and self.busy:
            self.busy = False
            return [(self.stop_text + "\r>").encode() if self.stop_text else b"\r>"]
        return self.chip(cmd, wire)


async def start(stream, **kw):
    chip = ElmScript(can_car())
    mon = Monitorable(chip, stream, **kw)
    wire = ScriptedWire(mon)
    a = Elm327Adapter("scripted", {}, transport=wire)
    await a.connect()
    return a, mon, chip, wire


async def test_frames_arrive_in_order_even_when_lines_are_cut_in_pieces():
    lines = [f"7E8 08 41 0C {i:02X} {i:02X} 00 00 00".replace(" ", "") for i in range(20)]
    a, mon, chip, wire = await start(lines, chunk=5)
    got: list[CanFrame] = []
    await a.start_monitor(got.append)
    await asyncio.sleep(0.4)
    assert [f.data[3] for f in got] == list(range(20))
    assert all(f.arb_id == 0x7E8 and not f.extended for f in got)
    assert "ATCAF0" in chip.log                                  # raw view: the chip must not interpret ISO-TP
    await a.stop_monitor()
    assert "ATCAF1" in chip.log[-6:]                              # diag settings are restored afterwards
    await a.close()


async def test_damaged_and_status_lines_are_counted_not_decoded():
    lines = ["7E8 08 41 0C 00 01 00 00 00".replace(" ", ""), "7E808410C99<RX ERROR",
             "BUFFER FULL", "7E8 08 41 0C 00 02 00 00 00".replace(" ", "")]
    a, mon, chip, wire = await start(lines)
    got: list[CanFrame] = []
    await a.start_monitor(got.append)
    await asyncio.sleep(0.3)
    assert [f.data[4] for f in got] == [1, 2]
    assert a.monitor_rx_errors == 1 and a.monitor_dropped == 1
    await a.stop_monitor()
    await a.close()


async def test_a_diagnostic_request_while_monitoring_pauses_then_resumes_the_monitor():
    a, mon, chip, wire = await start(["7E8 08 41 0C 00 01 00 00 00".replace(" ", "")])
    got: list[CanFrame] = []
    await a.start_monitor(got.append)
    await asyncio.sleep(0.2)
    res = await a.request(DiagRequest(b"\x01\x0c"))
    assert res[0].payload == bytes.fromhex("410C1AF8")
    await asyncio.sleep(0.3)
    assert chip.log.count("ATMA") >= 2                            # started again after the request
    assert a.monitoring
    await a.stop_monitor()
    await a.close()


async def test_stop_sends_exactly_one_space_and_waits_for_the_prompt():
    a, mon, chip, wire = await start(["7E8 08 41 0C 00 01 00 00 00".replace(" ", "")])
    await a.start_monitor(lambda f: None)
    await asyncio.sleep(0.1)
    before = [w for w in wire.written]
    await a.stop_monitor()
    stops = [w for w in wire.written[len(before):] if w == b" "]
    assert len(stops) == 1
    assert not mon.busy
    await a.close()
