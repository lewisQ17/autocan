"""Synthetic drive for the discover tests (no car)."""
from __future__ import annotations

import math
import random


def make_trace(*, wot: bool = True, seed: int = 7, knock: bool = True) -> dict:
    """400 s, one read every 0.25 s (round robin over 5 DIDs -> each DID about every 1.25 s)."""
    rnd = random.Random(seed)
    dids = ["1A2B", "2000", "3000", "BEEF", "4444"]
    t, did, hx = [], [], []
    refs: dict[str, list] = {k: [] for k in ("rpm", "pedal", "load", "boost", "map", "advance", "klop", "retard")}
    boost_state = 0.0
    for i in range(1600):
        ts = i * 0.25
        phase = ts % 50.0
        pull = wot and 30.0 <= phase < 42.0
        pedal = 100.0 if pull else 10.0 + 10 * math.sin(ts / 9.0)
        rpm = 1800 + (phase - 30.0) * 250 if pull else 1500 + 400 * math.sin(ts / 13.0)
        target = (140.0 if pull else 5.0 + 25 * math.sin(ts / 7.0) ** 2)
        boost_state += (target - boost_state) * 0.25
        load = min(100.0, 25 + boost_state * 0.5 + rnd.uniform(-9, 9))
        is_knock = knock and pull and 3.0 <= (phase - 30.0) <= 3.9
        refs["rpm"].append(round(rpm, 1))
        refs["pedal"].append(round(pedal, 1))
        refs["load"].append(round(load, 1))
        refs["boost"].append(round(boost_state, 2))
        refs["map"].append(round(boost_state + 100.0, 2))
        refs["advance"].append(round(20 - (4 if is_knock else 0) + rnd.uniform(-.3, .3), 2))
        refs["klop"].append(1.0 if is_knock else 0.0)
        refs["retard"].append(4.0 if is_knock else 0.0)
        d = dids[i % len(dids)]
        if d == "1A2B":                           # boost kPa = raw * 0.1 - 50
            raw = max(0, int(round((boost_state + 50.0 + rnd.uniform(-0.4, 0.4)) * 10)))
            data = raw.to_bytes(2, "big") + b"\x00\x00"
        elif d == "2000":                         # rpm / 4, big endian
            data = int(rpm * 4).to_bytes(2, "big")
        elif d == "3000":                         # one byte: 0 normally, jumps when "knock" fires
            data = bytes([min(255, (7 if is_knock else 0) + rnd.randint(0, 1))])
        elif d == "BEEF":                         # pure noise
            data = bytes(rnd.randint(0, 255) for _ in range(2))
        else:                                     # constant
            data = b"\x12\x34"
        t.append(round(ts, 3))
        did.append(d)
        hx.append(data.hex())
    return {"id": "tr_" + "0" * 12, "ecu": "ecm", "t": t, "did": did, "hex": hx, "refs": refs, "dids": dids}


