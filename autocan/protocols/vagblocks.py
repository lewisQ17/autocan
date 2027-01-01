"""Measuring blocks of Volkswagen, Audi, SEAT and Skoda: each value is three bytes, a kind and two numbers a and b.

Source: the table on https://www.blafusel.de/obd/obd2_kw1281.html. Its author marks which kinds he checked on his own modules; only
those are calculated here. Every other kind is shown with its raw numbers: the table calls them unconfirmed.
"""
from __future__ import annotations

KINDS = {
    1: ("Toerental", "rpm", lambda a, b: 0.2 * a * b),
    5: ("Temperatuur", "°C", lambda a, b: 0.1 * a * (b - 100)),
    6: ("Spanning", "V", lambda a, b: 0.001 * a * b),
    7: ("Snelheid", "km/h", lambda a, b: 0.01 * a * b),
    19: ("Tankinhoud", "l", lambda a, b: 0.01 * a * b),
    33: ("Stand", "%", lambda a, b: 100 * b / a if a else 100 * b),
    35: ("Verbruik", "l/h", lambda a, b: 0.01 * a * b),
    36: ("Kilometerstand", "km", lambda a, b: 2560 * a + 10 * b),
    64: ("Weerstand", "Ω", lambda a, b: a + b),
}
SPEED = 7


def decode(data: bytes) -> list[dict]:
    out = []
    for i in range(0, len(data) - 2, 3):
        kind, a, b = data[i:i + 3]
        name, unit, fn = KINDS.get(kind, (None, None, None))
        value = round(fn(a, b), 3) if fn else None
        if kind == 44:
            name, value = "Klok", f"{a:02d}:{b:02d}"
        out.append({"kind": kind, "name_nl": name, "value": value, "unit": unit, "raw": f"{kind:02X} {a:02X} {b:02X}"})
    return out
