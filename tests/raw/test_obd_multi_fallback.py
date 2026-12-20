"""Regression: a multi-PID request that gets no/partial answers falls back to single-PID requests."""
import pytest

from autocan.core.adapter import Adapter
from autocan.core.model import AdapterInfo, DiagRequest, DiagResponse, NoData
from autocan.protocols.obd import Obd


class MultiBrokenAdapter(Adapter):
    """Answers single-PID requests; multi-PID requests either get no answer or only the first PID."""
    kind = "fake-multi"

    def __init__(self, mode: str):
        super().__init__("x", {})
        self.mode = mode
        self.log: list[str] = []
        self.info = AdapterInfo(kind="fake-multi", name="Fake", transport="virtual", address="x", protocol="ISO 15765-4 CAN")
        self.data = {0x0C: b"\x1a\xf8", 0x0D: b"\x32", 0x05: b"\x5a"}

    async def connect(self):
        return self.info

    async def close(self):
        pass

    @property
    def connected(self):
        return True

    async def request(self, req: DiagRequest):
        p = bytes(req.payload)
        self.log.append(p.hex())
        pids = list(p[1:])
        if len(pids) > 1:
            if self.mode == "nodata":
                raise NoData("geen antwoord")
            pids = pids[:1]                                   # 'first_only'
        out = bytes([0x41]) + b"".join(bytes([x]) + self.data[x] for x in pids)
        return [DiagResponse(rx_id=0x7E8, payload=out)]


@pytest.mark.parametrize("mode", ["first_only", "nodata"])
async def test_missing_pids_are_read_one_by_one_and_batching_is_switched_off(mode):
    ad = MultiBrokenAdapter(mode)
    res = await Obd(ad).read_pids([0x0C, 0x0D, 0x05])
    assert res == {0x7E8: {0x0C: b"\x1a\xf8", 0x0D: b"\x32", 0x05: b"\x5a"}}
    assert "010d" in ad.log and "0105" in ad.log
    ad.log.clear()
    res = await Obd(ad).read_pids([0x0C, 0x0D, 0x05])        # next round: no multi-PID request any more
    assert res[0x7E8].keys() == {0x0C, 0x0D, 0x05}
    assert all(len(h) == 4 for h in ad.log), ad.log
