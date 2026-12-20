"""A fake `bleak.BleakClient` that sits in front of an ElmScript: what the adapter writes goes to the script, the
script's reply bytes come back as GATT notifications of at most `notify_size` bytes (BLE: MTU - 3, 20 by default).

Modelled on the bleak API (BleakClient.connect/start_notify/write_gatt_char/disconnect, .services, .mtu_size,
.is_connected, disconnected_callback) as documented at bleak.readthedocs.io. No real radio was involved.
"""
from __future__ import annotations

import asyncio
import types

from hw_wire import DROP


def char(uuid, props, mw=0):
    return types.SimpleNamespace(uuid=uuid, properties=list(props), max_write_without_response_size=mw)


def svc(uuid, chars):
    return types.SimpleNamespace(uuid=uuid, characteristics=list(chars))


class FakeBle:
    """Holds the state of one pretend dongle; `client_class()` builds the class to monkeypatch into bleak."""

    def __init__(self, script, services, mtu=23, notify_size=20, connect_error=None):
        self.script = script
        self.services = services
        self.mtu = mtu
        self.notify_size = notify_size
        self.connect_error = connect_error
        self.writes: list[tuple[bytes, bool]] = []
        self.client = None
        self._line = bytearray()

    def client_class(self):
        owner = self

        class FakeClient:
            def __init__(self, address, disconnected_callback=None, timeout=10.0, **kw):
                self.address = address
                self.disconnected_callback = disconnected_callback
                self.is_connected = False
                self._cb = None
                owner.client = self

            @property
            def services(self):
                return owner.services

            @property
            def mtu_size(self):
                return owner.mtu

            async def connect(self):
                if owner.connect_error:
                    raise owner.connect_error
                self.is_connected = True

            async def disconnect(self):
                self.is_connected = False

            async def start_notify(self, char, cb):
                self._cb = cb

            async def stop_notify(self, char):
                self._cb = None

            async def write_gatt_char(self, char, data, response=False):
                if not self.is_connected:
                    raise RuntimeError("Not connected")
                owner.writes.append((bytes(data), bool(response)))
                for b in data:
                    if b == 0x0D:
                        cmd = bytes(owner._line)
                        owner._line.clear()
                        asyncio.get_running_loop().create_task(owner._answer(cmd))
                    elif b == 0x20 and not owner._line:
                        asyncio.get_running_loop().create_task(owner._answer(b" "))
                    else:
                        owner._line.append(b)

        return FakeClient

    async def _answer(self, cmd):
        items = self.script(cmd, None) or []
        for it in items:
            if it is DROP:
                self.drop()
                return
            if isinstance(it, float):
                await asyncio.sleep(it)
                continue
            for i in range(0, len(it), self.notify_size):
                if self.client is None or self.client._cb is None:
                    return
                self.client._cb(None, bytearray(it[i:i + self.notify_size]))
                await asyncio.sleep(0)

    def drop(self):
        c = self.client
        if c is not None and c.is_connected:
            c.is_connected = False
            if c.disconnected_callback:
                c.disconnected_callback(c)
