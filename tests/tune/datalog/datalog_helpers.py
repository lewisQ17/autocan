"""Synthetic datalogs for the tune datalog tests (no real car data)."""
from __future__ import annotations

from dataclasses import dataclass

from autocan.tune.datalog import Log


@dataclass
class Style:
    """How the synthetic engine behaves in a pull. Defaults model an unremarkable stock engine."""
    lam: float = 0.86            # WOT lambda (measured)
    retard: float = 0.5          # peak ignition retard in a pull (degrees)
    iat_rise: float = 12.0       # IAT rise over ambient at the end of a pull
    boost: float = 90.0          # peak boost (kPa)
    torque: float = 100.0        # reference torque % at peak
    advance: float = 18.0        # ignition advance in a pull
    ltft: float = 1.0
    coolant: float = 92.0
    oil: float = 100.0
    ambient: float | None = 15.0
    lam_cmd_only: bool = False   # no wide-band signal, only commanded lambda
    with_pedal: bool = True
    start_rpm: float = 2000.0
    end_rpm: float = 6000.0


def make_log(name: str = "test", role: str = "", style: Style | None = None, pulls: int = 2, hz: float = 10.0,
             cruise_s: float = 6.0, pull_s: float = 6.0, log_id: str = "") -> Log:
    s = style or Style()
    dt = 1.0 / hz
    t: list[float] = []
    cols: dict[str, list[float | None]] = {k: [] for k in (
        "rpm", "speed", "load", "pedal", "throttle", "boost", "iat", "ambient", "lambda_meas", "lambda_cmd", "ltft", "advance",
        "retard", "coolant", "oil", "torque", "gear")}
    segs: list[tuple[str, float]] = [("cruise", cruise_s)]
    for _ in range(pulls):
        segs += [("pull", pull_s), ("cruise", cruise_s)]
    now = 0.0
    for kind, dur in segs:
        n = int(round(dur * hz))
        for k in range(n):
            f = k / max(1, n - 1)
            t.append(round(now, 3))
            now += dt
            if kind == "pull":
                rpm = s.start_rpm + (s.end_rpm - s.start_rpm) * f
                cols["rpm"].append(rpm)
                cols["speed"].append(60 + 60 * f)
                cols["load"].append(95.0)
                cols["pedal"].append(100.0 if s.with_pedal else None)
                cols["throttle"].append(98.0)
                cols["boost"].append(s.boost * min(1.0, 0.3 + f * 1.4))
                cols["iat"].append((s.ambient or 15.0) + s.iat_rise * f)
                cols["lambda_meas"].append(None if s.lam_cmd_only else s.lam)
                cols["lambda_cmd"].append(s.lam)
                cols["advance"].append(s.advance)
                cols["retard"].append(s.retard * f)
                cols["torque"].append(s.torque)
                cols["gear"].append(3.0)
            else:
                cols["rpm"].append(2000.0)
                cols["speed"].append(60.0)
                cols["load"].append(30.0)
                cols["pedal"].append(20.0 if s.with_pedal else None)
                cols["throttle"].append(25.0)
                cols["boost"].append(0.0)
                cols["iat"].append((s.ambient or 15.0) + 2.0)
                cols["lambda_meas"].append(None if s.lam_cmd_only else 1.0)
                cols["lambda_cmd"].append(1.0)
                cols["advance"].append(30.0)
                cols["retard"].append(0.0)
                cols["torque"].append(30.0)
                cols["gear"].append(6.0)
            cols["ltft"].append(s.ltft)
            cols["coolant"].append(s.coolant)
            cols["oil"].append(s.oil)
            cols["ambient"].append(s.ambient)
    return Log.from_columns(t, cols, name=name, role=role, log_id=log_id or name)
