"""Regression tests for the connection manager (review round): link loss while resuming, abortable connect."""
from __future__ import annotations

import asyncio
import time

import pytest

from autocan.core.adapter import Adapter
from autocan.core.model import AdapterInfo, Capability, ConnState, DiagRequest, NotConnected
from autocan.session import connection as conn_mod
from autocan.session.connection import ConnectionManager
from autocan.session.settings import Settings


class FakeAd(Adapter):
    kind = "fake"

    def __init__(self, connect_delay: float = 0.0):
        super().__init__("x", {})
        self._up = False
        self.connect_delay = connect_delay
        self.connects = 0
        self.info = AdapterInfo(kind="fake", name="Fake", transport="virtual", address="x",
                                capabilities={Capability.DIAG})

    async def connect(self):
        self.connects += 1
        if self.connect_delay:
            await asyncio.sleep(self.connect_delay)
        self._reset_lost()
        self._up = True
        return self.info

    async def close(self):
        self._up = False

    @property
    def connected(self):
        return self._up

    async def request(self, req: DiagRequest):
        raise NotImplementedError

    def drop(self, reason="kabel eruit"):
        self._up = False
        self._lost(reason)


def make_cm(tmp_path, ad, on_connected):
    st = Settings(tmp_path / "s.json")

    async def make(kind, transport, address, options):
        return ad

    cm = ConnectionManager(st, lambda: None, on_connected, lambda a, r: None, lambda lvl, msg: None)
    cm._make = make
    return cm


async def _before():
    return None


async def test_link_loss_during_reconnect_resume_is_retried_not_reported_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(conn_mod, "BACKOFF", (0.01,))
    ad = FakeAd()
    calls = []

    async def on_connected(a, reconnect):
        calls.append(reconnect)
        if reconnect and calls.count(True) == 1:
            await asyncio.sleep(0.05)
            a.drop("tweede keer weg tijdens hervatten")      # the dongle drops again while resuming
    cm = make_cm(tmp_path, ad, on_connected)
    await cm.connect({"kind": "elm327", "transport": "tcp", "address": "1.2.3.4:35000"}, _before)
    assert cm.state == ConnState.CONNECTED
    ad.drop("eerste keer")
    for _ in range(300):
        if cm.state == ConnState.CONNECTED and calls.count(True) >= 2:
            break
        await asyncio.sleep(0.02)
    assert calls.count(True) == 2, calls
    assert cm.state == ConnState.CONNECTED and ad.connected, "must only report CONNECTED with a live adapter"
    assert cm.connected_adapter() is ad
    await cm.disconnect(_before)


async def test_disconnect_aborts_a_connect_in_flight(tmp_path):
    ad = FakeAd(connect_delay=30.0)
    cm = make_cm(tmp_path, ad, lambda a, r: asyncio.sleep(0))
    task = asyncio.ensure_future(cm.connect({"kind": "elm327", "transport": "tcp", "address": "1.2.3.4:35000"},
                                            _before))
    await asyncio.sleep(0.1)
    assert cm.state == ConnState.CONNECTING
    t0 = time.monotonic()
    await cm.disconnect(_before)
    assert time.monotonic() - t0 < 2.0, "disconnect must not wait for the connect attempt"
    assert cm.state == ConnState.DISCONNECTED
    with pytest.raises(NotConnected):
        await task
    # and a normal connect works afterwards
    ad.connect_delay = 0
    await cm.connect({"kind": "elm327", "transport": "tcp", "address": "1.2.3.4:35000"}, _before)
    assert cm.state == ConnState.CONNECTED
    await cm.disconnect(_before)
