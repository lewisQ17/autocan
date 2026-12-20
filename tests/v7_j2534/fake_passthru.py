"""Fake SAE J2534-1 (04.04) PassThru library: a Python object with the PassThru* functions.

It receives the same ctypes arguments a real DLL would (byref() pointers, PASSTHRU_MSG arrays, string buffers),
so the ctypes wrapper is exercised without any hardware or DLL.
"""
from __future__ import annotations

import threading

STATUS_NOERROR = 0x00
ERR_DEVICE_NOT_CONNECTED = 0x08
ERR_BUFFER_EMPTY = 0x10
ERR_FAILED = 0x07


def _obj(p):
    return p._obj if hasattr(p, "_obj") else p


class FakePassThru:
    def __init__(self, open_error: int = 0, connect_error: int = 0):
        self.calls: list[tuple] = []
        self.filters: list[dict] = []
        self.written: list[dict] = []
        self.incoming: list[tuple[int, bytes, bool, int]] = []    # (id, data, extended, rx_status)
        self.lock = threading.Lock()
        self.open_error = open_error
        self.connect_error = connect_error
        self.read_error = 0
        self.write_error = 0
        self.last_error = b""
        self.connected_with: dict | None = None

    # ---- device --------------------------------------------------------------------------------
    def PassThruOpen(self, name, p_dev):
        self.calls.append(("open", name))
        if self.open_error:
            self.last_error = b"Device not found"
            return self.open_error
        _obj(p_dev).value = 7
        return STATUS_NOERROR

    def PassThruClose(self, dev):
        self.calls.append(("close", dev))
        return STATUS_NOERROR

    def PassThruReadVersion(self, dev, fw, dll, api):
        fw.value, dll.value, api.value = b"1.2.3", b"4.5", b"04.04"
        return STATUS_NOERROR

    def PassThruGetLastError(self, buf):
        buf.value = self.last_error
        return STATUS_NOERROR

    # ---- channel -------------------------------------------------------------------------------
    def PassThruConnect(self, dev, proto, flags, baud, p_chan):
        self.calls.append(("connect", dev, proto, flags, baud))
        if self.connect_error:
            self.last_error = b"Baudrate not supported"
            return self.connect_error
        self.connected_with = {"protocol": proto, "flags": flags, "baud": baud}
        _obj(p_chan).value = 3
        return STATUS_NOERROR

    def PassThruDisconnect(self, chan):
        self.calls.append(("disconnect", chan))
        return STATUS_NOERROR

    def PassThruIoctl(self, chan, ioctl_id, inp, out):
        self.calls.append(("ioctl", chan, ioctl_id))
        return STATUS_NOERROR

    def PassThruStartMsgFilter(self, chan, ftype, p_mask, p_pattern, p_fc, p_id):
        def msg(p):
            if p is None:
                return None
            m = _obj(p)
            return {"protocol": m.ProtocolID, "flags": m.TxFlags, "data": bytes(m.Data[:m.DataSize])}
        self.filters.append({"type": ftype, "mask": msg(p_mask), "pattern": msg(p_pattern), "fc": msg(p_fc)})
        _obj(p_id).value = len(self.filters)
        return STATUS_NOERROR

    def PassThruStopMsgFilter(self, chan, fid):
        self.calls.append(("stopfilter", chan, fid))
        return STATUS_NOERROR

    # ---- messages ------------------------------------------------------------------------------
    def feed(self, arb_id: int, data: bytes, extended: bool = False, rx_status: int = 0) -> None:
        with self.lock:
            self.incoming.append((arb_id, bytes(data), extended, rx_status))

    def PassThruReadMsgs(self, chan, msgs, p_num, timeout):
        num = _obj(p_num)
        if self.read_error:
            num.value = 0
            self.last_error = b"USB link lost"
            return self.read_error
        with self.lock:
            n = min(int(num.value), len(self.incoming), len(msgs))
            batch, self.incoming = self.incoming[:n], self.incoming[n:]
        for i, (arb_id, data, ext, st) in enumerate(batch):
            m = msgs[i]
            m.ProtocolID = 5
            m.RxStatus = st | (0x100 if ext else 0)
            raw = arb_id.to_bytes(4, "big") + data
            m.DataSize = len(raw)
            m.ExtraDataIndex = len(raw)
            for j, b in enumerate(raw):
                m.Data[j] = b
        num.value = n
        if n == 0:
            import time
            time.sleep(0.005)
            return ERR_BUFFER_EMPTY
        return STATUS_NOERROR

    def PassThruWriteMsgs(self, chan, msgs, p_num, timeout):
        num = _obj(p_num)
        if self.write_error:
            self.last_error = b"Write failed"
            num.value = 0
            return self.write_error
        for i in range(int(num.value)):
            m = msgs[i]
            raw = bytes(m.Data[:m.DataSize])
            self.written.append({"protocol": m.ProtocolID, "flags": m.TxFlags,
                                 "id": int.from_bytes(raw[:4], "big"), "data": raw[4:]})
        return STATUS_NOERROR
