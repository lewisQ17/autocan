"""Made-up control units on the simulated bus: XCP, CCP and a CANopen node. They keep every command they got."""
import asyncio
import struct

from autocan.core.model import CanFrame

MEMORY = {0x1000: struct.pack(">H", 8000), 0x1002: b"\x5a", 0x1004: struct.pack(">f", 1.5), 0x1008: struct.pack(">h", -40), 0x2000: b"\x82"}


def memory(address, size):
    for start, raw in MEMORY.items():
        if start <= address < start + len(raw):
            return raw[address - start:address - start + size]
    return None


class Xcp:
    """Dynamic lists, absolute list numbers, numbers high byte first (or low byte first with big=False)."""

    def __init__(self, rig, tx=0x3E1, rx=0x3E2, locked=0, big=True, free=True, daq=True, ident=0, stamp=0):
        self.rig, self.tx, self.rx, self.locked, self.big, self.free, self.daq, self.ident, self.stamp = rig, tx, rx, locked, big, free, daq, ident, stamp
        self.log, self.lists, self.ptr, self.task, self.silent = [], {}, None, None, False
        rig.attach(self.on)

    def say(self, *data):
        if not self.silent:
            self.rig.say(self.rx, bytes(data))

    def n(self, raw):
        return int.from_bytes(raw, "big" if self.big else "little")

    def w(self, v, size=2):
        return v.to_bytes(size, "big" if self.big else "little")

    def on(self, f):
        if f.arb_id != self.tx or f.extended:
            return
        d = f.data
        self.log.append(d)
        cmd = d[0]
        if cmd == 0xFF:
            self.say(0xFF, 4 * self.daq | 1, int(self.big), 8, *self.w(8), 1, 1)
        elif cmd == 0xFD:
            self.say(0xFF, 0, self.locked, 0, 0, 0)
        elif cmd == 0xF4:
            raw = memory(self.n(d[4:8]), d[1])
            self.say(*(b"\xff" + raw if raw else b"\xfe\x22"))
        elif cmd == 0xDA:
            self.say(0xFF, int(self.free), *self.w(1), *self.w(2), 0, self.ident << 6)
        elif cmd == 0xD9:
            self.say(0xFF, 1, 7, 1, 0, 8 | self.stamp if self.stamp else 0, *self.w(1))
        elif cmd == 0xE2:
            self.ptr = [d[4], d[5]]
            self.say(0xFF)
        elif cmd == 0xE1:
            self.lists.setdefault(self.ptr[0], []).append((self.n(d[4:8]), d[2]))
            self.say(0xFF)
        elif cmd == 0xDE:
            self.say(0xFF, 0x10 if self.ident == 0 else 0)
        elif cmd == 0xDD:
            if d[1] == 1:
                self.task = asyncio.get_running_loop().create_task(self.stream())
            elif self.task:
                self.task.cancel()
            self.say(0xFF)
        else:
            self.say(0xFF)

    async def stream(self):
        while True:
            for odt, entries in self.lists.items():
                head = bytes([0x10 + odt]) if self.ident == 0 else bytes([odt]) + bytes(self.ident)
                stamp = bytes(self.stamp) if odt == 0 else b""
                self.say(*(head + stamp + b"".join(memory(a, n) for a, n in entries)))
            await asyncio.sleep(0.02)


class Ccp:
    def __init__(self, rig, tx=0x3E1, rx=0x3E2, locked=0):
        self.rig, self.tx, self.rx, self.locked = rig, tx, rx, locked
        self.log, self.lists, self.ptr, self.task = [], {}, None, None
        rig.attach(self.on)

    def on(self, f):
        if f.arb_id != self.tx:
            return
        d, say = f.data, lambda *x: self.rig.say(self.rx, bytes(x).ljust(8, b"\0"))
        self.log.append(d)
        cmd, ctr = d[0], d[1]
        if cmd == 0x17:
            say(0xFF, 0, ctr, 4, 1, 2, self.locked)
        elif cmd == 0x0F:
            say(0xFF, 0, ctr, *memory(int.from_bytes(d[4:8], "big"), d[2]))
        elif cmd == 0x14:
            say(0xFF, 0, ctr, 8, 0x20)
        elif cmd == 0x15:
            self.ptr = d[3]
            say(0xFF, 0, ctr)
        elif cmd == 0x16:
            self.lists.setdefault(self.ptr, []).append((int.from_bytes(d[4:8], "big"), d[2]))
            say(0xFF, 0, ctr)
        elif cmd == 0x06:
            if d[2] == 1:
                self.task = asyncio.get_running_loop().create_task(self.stream(say))
            elif self.task:
                self.task.cancel()
            say(0xFF, 0, ctr)
        else:
            say(0xFF, 0, ctr)

    async def stream(self, say):
        while True:
            for odt, entries in self.lists.items():
                say(0x20 + odt, *b"".join(memory(a, n) for a, n in entries))
            await asyncio.sleep(0.02)


class Node:
    """CANopen node 5 with a short number, a long name and one thing it refuses."""

    def __init__(self, rig):
        self.rig, self.log, self.rest, self.toggle = rig, [], b"", 0
        rig.attach(self.on)

    def alive(self):
        self.rig.say(0x705, b"\x05")

    def on(self, f: CanFrame):
        if f.arb_id != 0x605:
            return
        d, at = f.data, f.data[1:4]
        self.log.append(d)
        index = int.from_bytes(d[1:3], "little")
        if d[0] == 0x40 and index == 0x1018:
            self.rig.say(0x585, b"\x43" + at + (0x1234).to_bytes(4, "little"))
        elif d[0] == 0x40 and index == 0x1008:
            self.rest, self.toggle = b"Forklift drive 48V", 0
            self.rig.say(0x585, b"\x41" + at + len(self.rest).to_bytes(4, "little"))
        elif d[0] == 0x40:
            self.rig.say(0x585, b"\x80" + at + (0x06020000).to_bytes(4, "little"))
        elif d[0] & 0xE0 == 0x60:
            part, self.rest = self.rest[:7], self.rest[7:]
            self.rig.say(0x585, bytes([self.toggle << 4 | (7 - len(part)) << 1 | (not self.rest)]) + part.ljust(7, b"\0"))
            self.toggle ^= 1
