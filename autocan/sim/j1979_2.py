"""Simulated OBD on UDS (SAE J1979-2): an engine computer that stays silent on modes 01-0A and answers 22 F4xx/F6xx/F8xx,
19 42 / 19 55 / 19 04 and 14 FFFF33 instead. Values come from the same tables as the classic simulation."""
from __future__ import annotations

from typing import Any

GROUP = 0x33


async def handle(ecu: Any, p: bytes) -> tuple[bool, bytes | None]:
    """(handled, response). Handled with None = silent."""
    from .ecus import OBD_SERVICES, ST_CONFIRMED, ST_PENDING, bitmap, bitmap_available, dtc_obd_bytes, neg
    sid = p[0]
    if sid in OBD_SERVICES:
        return True, None
    if sid == 0x22 and len(p) == 3 and p[1] in (0xF4, 0xF6, 0xF8):
        page, n = p[1], p[2]
        data = None
        if page == 0xF4:
            sup = set(ecu.spec.mode01)
            if n % 0x20 == 0:
                data = bitmap(sup, n) if bitmap_available(sup, n) else None
            elif n in sup:
                data = ecu.pid_data(n)
        elif page == 0xF6:
            mids = {t[0] for t in ecu.spec.mode06}
            if n % 0x20 == 0:
                data = bitmap(mids, n) if bitmap_available(mids, n) else None
            else:
                recs = b"".join(bytes([t, u]) + v.to_bytes(2, "big") + lo.to_bytes(2, "big") + hi.to_bytes(2, "big")
                                for m, t, u, v, lo, hi in ecu.spec.mode06 if m == n)
                data = recs or None
        else:
            if n % 0x20 == 0:
                sup = set(ecu.spec.mode09)
                data = bitmap(sup, n) if bitmap_available(sup, n) else None
            else:
                resp = ecu._mode09(bytes([9, n]))
                data = resp[2:] if resp and resp[0] == 0x49 else None
        return True, neg(sid, 0x31) if data is None else bytes([0x62, page, n]) + data
    if sid == 0x19 and len(p) >= 3 and p[1] == 0x42 and p[2] == GROUP:
        mask = p[3]
        out = bytearray([0x59, 0x42, GROUP, 0xFF, 0x1E, 0x04])
        for d in ecu.dtcs:
            if d.emission and d.status & mask & (ST_CONFIRMED | ST_PENDING):
                out += bytes([0x02]) + dtc_obd_bytes(d.code) + bytes([d.ftb, d.status])
        return True, bytes(out)
    if sid == 0x19 and len(p) == 3 and p[1] == 0x55:
        out = bytearray([0x59, 0x55, GROUP, 0xFF, 0x04])
        for code in ecu.permanent:
            out += dtc_obd_bytes(code) + bytes([0x00, ST_CONFIRMED])
        return True, bytes(out)
    if sid == 0x19 and len(p) == 6 and p[1] == 0x04:
        if not ecu.freeze or p[2:4] != dtc_obd_bytes(ecu.freeze_dtc or "P0000"):
            return True, neg(sid, 0x31)
        values = {k: v for k, v in ecu.freeze.items() if k % 0x20 and k != 0x02}
        out = bytearray([0x59, 0x04]) + p[2:5] + bytes([ST_CONFIRMED, 0x01, len(values)])
        for pid, v in values.items():
            out += bytes([0xF4, pid]) + v
        return True, bytes(out)
    if sid == 0x14 and p[1:] == bytes([0xFF, 0xFF, GROUP]):
        ecu.clear_dtcs()
        return True, b"\x54"
    return False, None
