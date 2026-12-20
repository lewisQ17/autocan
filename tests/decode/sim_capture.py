"""Run the simulator's broadcast in fake time, fast, and hand back frames, OBD references and the DBC truth."""
from __future__ import annotations

import heapq

from autocan.core.model import CanFrame
from autocan.sim import VirtualCar
from autocan.sim.broadcast import Broadcast

T0 = 1_000_000.0


def capture(seconds: float, seed: int = 1, batch_s: float = 0.25):
    """Yields (frames, refs_so_far) per batch. refs are the OBD values the live poller would have published (2 Hz)."""
    car = VirtualCar(seed=seed, buses=2, reverse=True)
    br = Broadcast(car, seed=seed)
    heap = [(i * 0.0009, i) for i in range(len(br.items))]
    heapq.heapify(heap)
    t, next_step, next_ref, next_batch = 0.0, 0.05, 0.0, batch_s
    frames: list[CanFrame] = []
    refs: dict[str, list[tuple[float, float]]] = {"speed": [], "rpm": [], "pedal_d": [], "coolant_temp": []}
    while t < seconds:
        due, idx = heapq.heappop(heap)
        t = due
        while next_step <= t:
            car.drive.step(0.05)
            car.body.step(0.05)
            next_step += 0.05
        while next_ref <= t:
            st = car.state
            for k, v in (("speed", st.speed_kmh), ("rpm", st.rpm), ("pedal_d", st.pedal_pct), ("coolant_temp", st.coolant_c)):
                refs[k].append((T0 + next_ref, float(v)))
            next_ref += 0.5
        item = br.items[idx]
        f = br.encode(item, car.state.t)
        if f is not None:
            f.ts = T0 + t
            frames.append(f)
        heapq.heappush(heap, (due + item.period, idx))
        if t >= next_batch:
            yield frames, refs
            frames = []
            next_batch += batch_s
    if frames:
        yield frames, refs


def truth(seed: int = 1):
    """[(bus, frame_id, extended, message)] of everything the simulator transmits."""
    car = VirtualCar(seed=seed, buses=2)
    br = Broadcast(car, seed=seed)
    return [(i.bus, i.message.frame_id, bool(i.message.is_extended_frame), i.message) for i in br.items]
