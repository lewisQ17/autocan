"""Comfort-bus (bus 1) behaviour of the virtual Giulia and the BCM's Proxi block. Simulation only.

Everything here is invented to exercise AutoCAN; none of it is known to exist like this in a real car.

Bus 1 messages (autocan_giulia_body_sim.dbc):
- MIRROR_SWITCH_SIM (960): the mirror switch on the driver's door. At rest SW_SELECT/SW_DIR are 0. An "action
  frame" (SW_SELECT 1|2 and SW_DIR 1..4, or SW_FOLD) that ARRIVES on bus 1 makes the simulated mirrors move
  (MIRROR_STATE_SIM shows the real position), exactly what a learned action replay should cause.
- SEAT_HEAT_SWITCH_SIM (976): has a rolling counter and a checksum. The seat module only accepts a frame whose
  checksum is right AND whose counter is the next one after the last one the car sent. A recorded frame replayed
  later is ignored; this is why AutoCAN refuses to replay such frames.
- DRIVE_MODE_SIM (1088): the DNA knob (A/N/D). Follows the driving style unless the knob is turned by hand.
- BODY_LIGHTS_SIM.REVERSE_LIGHT: on while the selector is in R.

Behind a simulated Security Gateway (sgw="present") frames sent to bus 1 are dropped, like everything else that is
not a diagnostic request.
"""
from __future__ import annotations

import logging
import random
from collections import deque
from typing import TYPE_CHECKING

from ..core.model import CanFrame
from .feed import ChangeFeed

if TYPE_CHECKING:  # pragma: no cover
    from .car import VirtualCar

log = logging.getLogger("autocan.sim.body")

MIRROR_SWITCH_ID = 960
MIRROR_STATE_ID = 961
SEAT_HEAT_ID = 976
DRIVE_MODE_ID = 1088
DOORS_ID = 949
COMFORT_BUS = 1

# doors the simulated car has; "FL" is the driver's door (left-hand drive), "FR" the passenger's
DOOR_NAMES = ("FL", "FR", "RL", "RR", "TRUNK", "HOOD")
DOOR_TEXT = {"FL": "bestuurdersportier", "FR": "passagiersportier", "RL": "achterportier links",
             "RR": "achterportier rechts", "TRUNK": "kofferklep", "HOOD": "motorkap"}

SEL_NONE, SEL_LEFT, SEL_RIGHT = 0, 1, 2
DIR_NEUTRAL, DIR_UP, DIR_DOWN, DIR_LEFT, DIR_RIGHT = 0, 1, 2, 3, 4
SEL_TEXT = {SEL_NONE: "geen spiegel gekozen", SEL_LEFT: "linker spiegel gekozen", SEL_RIGHT: "rechter spiegel gekozen"}
DIR_TEXT = {DIR_NEUTRAL: "niet bewogen", DIR_UP: "omhoog", DIR_DOWN: "omlaag", DIR_LEFT: "naar links",
            DIR_RIGHT: "naar rechts"}
SIDES = {"links": SEL_LEFT, "rechts": SEL_RIGHT}
DIRECTIONS = {"omhoog": DIR_UP, "omlaag": DIR_DOWN, "links": DIR_LEFT, "rechts": DIR_RIGHT}

MIRROR_STEP_DEG = 0.5        # one accepted action frame moves the target this far
MIRROR_SPEED_DEG_S = 6.0     # the motor
MIRROR_V_LIMIT = 12.0        # tilt range +-12 deg (DBC range is +-12.8)
MIRROR_H_LIMIT = 12.0
FOLD_TIME_S = 1.5
FOLD_DEBOUNCE_S = 1.5
SWITCH_BACKLIGHT = 0x40


def mirror_switch_frame(sel: int, direction: int, fold: bool = False, bus: int = 1) -> CanFrame:
    """The 4-byte MIRROR_SWITCH_SIM frame (bits per the DBC): what the switch sends / what a replay must send."""
    b0 = (sel & 3) | ((direction & 7) << 2) | (0x20 if fold else 0)
    return CanFrame(arb_id=MIRROR_SWITCH_ID, data=bytes([b0, SWITCH_BACKLIGHT, 0, 0]), bus=bus)


def _clamp(v: float, lim: float) -> float:
    return max(-lim, min(lim, v))


class BodyState:
    """Mirrors, seat heating and knob of the simulated comfort bus."""

    def __init__(self, car: "VirtualCar"):
        self.car = car
        self.mirror_pos = {"L": [0.0, 0.0], "R": [0.0, 0.0]}      # [vertical, horizontal] degrees
        self.mirror_target = {"L": [0.0, 0.0], "R": [0.0, 0.0]}
        self.fold_target = False
        self.fold_progress = 0.0                                  # 0 = open, 1 = folded
        self._last_fold_toggle = -1e9
        self._press: tuple[int, int, bool, float] | None = None   # (sel, dir, fold, until t): a human on the switch
        self.seat_drv = 0
        self.seat_pas = 0
        self.wheel_heat = 0
        self.counter_sent: dict[str, int] = {}                    # last rolling counter the car transmitted
        self._last_mode: int | None = None
        self._mode_changing_until = -1.0
        # what happened to frames sent to the car on bus 1 (for tests and for a debug view)
        self.accepted = 0
        self.rejected: deque[str] = deque(maxlen=50)
        self.rejected_count = 0
        # ground truth of what people did with the buttons (see feed.py); the decoder under test must find the same
        self.changes = ChangeFeed(sim_time=lambda: self.car.state.t)
        self.doors = {name: False for name in DOOR_NAMES}         # True = open
        self.tire_bar_cold = {"FL": 2.4, "FR": 2.4, "RL": 2.3, "RR": 2.3}   # gauge bar at ambient temperature
        self._sw_prev = (0, 0, False)
        self._moving_prev = False
        self._folded_prev = 0
        self._mode_prev: int | None = None

    # ---- a human (or a test) uses the real switches ----------------------------------------------
    def press_mirror(self, side: str, direction: str, hold_s: float = 0.6) -> None:
        """Hold the mirror switch: the switch frames on bus 1 show the action bits and the mirror moves."""
        if side not in SIDES or direction not in DIRECTIONS:
            raise ValueError("kant is 'links' of 'rechts'; richting is 'omhoog', 'omlaag', 'links' of 'rechts'")
        self._press = (SIDES[side], DIRECTIONS[direction], False, self.car.state.t + max(0.05, hold_s))
        self._note_switch()

    def press_fold(self, hold_s: float = 0.3) -> None:
        self._press = (SEL_NONE, DIR_NEUTRAL, True, self.car.state.t + max(0.05, hold_s))
        self._toggle_fold(self.car.state.t)
        self._note_switch()

    def turn_knob(self, mode: int | None) -> None:
        """Turn the DNA knob (0 A, 1 N, 2 D); None = follow the driving style again."""
        self.car.drive.set_drive_mode(mode)

    def set_door(self, name: str, is_open: bool) -> None:
        """Open or close a door (FL = driver, FR = passenger, RL, RR, TRUNK, HOOD). Shows up on the BODY_DOORS_SIM
        message, in the OBDb-style door DID and in the change feed."""
        key = str(name).upper()
        if key not in self.doors:
            raise ValueError(f"onbekende deur {name!r}; kies uit {', '.join(DOOR_NAMES)}")
        was, now = self.doors[key], bool(is_open)
        self.doors[key] = now
        self.changes.record(COMFORT_BUS, DOORS_ID, f"DOOR_{key}" if key not in ("TRUNK", "HOOD") else key,
                            int(was), int(now), f"{DOOR_TEXT[key].capitalize()} {'open' if now else 'dicht'}")

    def set_tire_pressure(self, wheel: str, bar_cold: float) -> None:
        """Set the (cold, gauge) pressure of one tyre: FL, FR, RL or RR. Lets a test simulate a slow puncture."""
        key = str(wheel).upper()
        if key not in self.tire_bar_cold:
            raise ValueError("wiel is FL, FR, RL of RR")
        self.tire_bar_cold[key] = max(0.0, float(bar_cold))

    def tire(self, wheel: str) -> tuple[float, float]:
        """(pressure in bar gauge, temperature in degC) of a tyre now. Physics: the tyre warms up with driving
        (about +20 K after 15 minutes) and the gas pressure follows the absolute temperature (ideal gas law)."""
        st = self.car.state
        cold = self.tire_bar_cold[wheel]
        t0 = st.ambient_c + 3.0
        warm = min(1.0, st.run_time_s / 900.0)
        temp = t0 + 20.0 * warm * (0.6 + 0.4 * min(1.0, st.speed_kmh / 80.0))
        bar = (cold + 1.01325) * (temp + 273.15) / (t0 + 273.15) - 1.01325
        return bar, temp

    # ---- the change feed (what a person did, for ground truth) -----------------------------------
    def _note_switch(self) -> None:
        press = self._press
        now = (press[0], press[1], press[2]) if press else (0, 0, False)
        old, self._sw_prev = self._sw_prev, now
        if now[0] != old[0]:
            self.changes.record(COMFORT_BUS, MIRROR_SWITCH_ID, "SW_SELECT", old[0], now[0],
                                "Spiegelknop: " + SEL_TEXT[now[0]] if now[0] else "Spiegelknop losgelaten")
        if now[1] != old[1]:
            self.changes.record(COMFORT_BUS, MIRROR_SWITCH_ID, "SW_DIR", old[1], now[1],
                                "Spiegelknop " + DIR_TEXT[now[1]] + (" gedrukt" if now[1] else " (richting losgelaten)"))
        if now[2] != old[2]:
            self.changes.record(COMFORT_BUS, MIRROR_SWITCH_ID, "SW_FOLD", int(old[2]), int(now[2]),
                                "Inklapknop van de spiegels " + ("ingedrukt" if now[2] else "losgelaten"))

    def _note_state(self) -> None:
        moving = self.mirror_moving
        if moving != self._moving_prev:
            self.changes.record(COMFORT_BUS, MIRROR_STATE_ID, "MOVING", int(self._moving_prev), int(moving),
                                "Spiegel beweegt" if moving else "Spiegel staat stil")
            self._moving_prev = moving
        folded = 2 if self.fold_progress >= 1.0 else (0 if self.fold_progress <= 0.0 else 1)
        if folded != self._folded_prev:
            if folded == 1:
                self.changes.record(COMFORT_BUS, MIRROR_STATE_ID, "FOLDED", self._folded_prev, 1,
                                    "Spiegels klappen " + ("in" if self.fold_target else "uit"))
            else:
                self.changes.record(COMFORT_BUS, MIRROR_STATE_ID, "FOLDED", self._folded_prev, folded,
                                    "Spiegels zijn ingeklapt" if folded == 2 else "Spiegels staan open")
            self._folded_prev = folded
        mode = self.car.state.drive_mode
        if self._mode_prev is not None and mode != self._mode_prev:
            names = {0: "A (zuinig)", 1: "N (normaal)", 2: "D (dynamisch)"}
            self.changes.record(COMFORT_BUS, DRIVE_MODE_ID, "DNA_MODE", self._mode_prev, mode,
                                f"Rijmodus verandert naar {names.get(mode, mode)}")
        self._mode_prev = mode

    # ---- time ----------------------------------------------------------------------------------
    def step(self, dt: float) -> None:
        """Called every drive tick (50 ms): move the motors, expire the human press, see the knob change."""
        t = self.car.state.t
        press = self._press
        if press is not None:
            if t >= press[3]:
                self._press = None
                self._note_switch()
            elif press[0] in (SEL_LEFT, SEL_RIGHT) and press[1] != DIR_NEUTRAL:
                self._nudge(press[0], press[1], MIRROR_SPEED_DEG_S * dt)
        for side in ("L", "R"):
            pos, tgt = self.mirror_pos[side], self.mirror_target[side]
            for i in (0, 1):
                delta = tgt[i] - pos[i]
                move = MIRROR_SPEED_DEG_S * dt
                pos[i] = tgt[i] if abs(delta) <= move else pos[i] + move * (1 if delta > 0 else -1)
        goal = 1.0 if self.fold_target else 0.0
        if self.fold_progress != goal:
            move = dt / FOLD_TIME_S
            self.fold_progress = goal if abs(goal - self.fold_progress) <= move else \
                self.fold_progress + move * (1 if goal > self.fold_progress else -1)
        mode = self.car.state.drive_mode
        if self._last_mode is not None and mode != self._last_mode:
            self._mode_changing_until = t + 1.5
        self._last_mode = mode
        self._note_state()

    @property
    def mirror_moving(self) -> bool:
        for side in ("L", "R"):
            if any(abs(a - b) > 1e-6 for a, b in zip(self.mirror_pos[side], self.mirror_target[side])):
                return True
        return self.fold_progress not in (0.0, 1.0)

    def _nudge(self, sel: int, direction: int, amount: float) -> None:
        tgt = self.mirror_target["L" if sel == SEL_LEFT else "R"]
        if direction == DIR_UP:
            tgt[0] = _clamp(tgt[0] + amount, MIRROR_V_LIMIT)
        elif direction == DIR_DOWN:
            tgt[0] = _clamp(tgt[0] - amount, MIRROR_V_LIMIT)
        elif direction == DIR_LEFT:
            tgt[1] = _clamp(tgt[1] - amount, MIRROR_H_LIMIT)
        elif direction == DIR_RIGHT:
            tgt[1] = _clamp(tgt[1] + amount, MIRROR_H_LIMIT)

    def _toggle_fold(self, t: float) -> bool:
        if t - self._last_fold_toggle < FOLD_DEBOUNCE_S:
            return False
        self._last_fold_toggle = t
        self.fold_target = not self.fold_target
        return True

    # ---- frames sent TO the car on bus 1 ---------------------------------------------------------
    def on_frame(self, frame: CanFrame) -> None:
        """Handle a frame somebody (a learned-action replay, a test) put on the comfort bus. Never raises."""
        try:
            if frame.extended:
                return
            if frame.arb_id == MIRROR_SWITCH_ID:
                self._on_mirror_switch(frame)
            elif frame.arb_id == SEAT_HEAT_ID:
                self._on_seat_heat(frame)
        except Exception:  # noqa: BLE001 - a bad frame must not stop the car
            log.exception("simulatie: fout bij frame %X op de comfortbus", frame.arb_id)

    def _reject(self, why: str) -> None:
        self.rejected_count += 1
        self.rejected.append(why)

    def _on_mirror_switch(self, frame: CanFrame) -> None:
        d = frame.data
        if len(d) < 4:
            self._reject("spiegelknop: te kort bericht")
            return
        sel, direction, fold = d[0] & 3, (d[0] >> 2) & 7, bool(d[0] & 0x20)
        acted = False
        if sel in (SEL_LEFT, SEL_RIGHT) and DIR_UP <= direction <= DIR_RIGHT:
            self._nudge(sel, direction, MIRROR_STEP_DEG)
            acted = True
        if fold:
            acted = self._toggle_fold(self.car.state.t) or acted
        if acted:
            self.accepted += 1
        # a frame without action bits is just the switch at rest: nothing to do, nothing to complain about

    def _on_seat_heat(self, frame: CanFrame) -> None:
        from .broadcast import giorgio_checksum     # same CRC-8 as the Giorgio messages (simulation choice)
        d = frame.data
        if len(d) != 8:
            self._reject("stoelverwarming: lengte klopt niet")
            return
        if d[7] != giorgio_checksum(SEAT_HEAT_ID, bytes(d)):
            self._reject("stoelverwarming: checksum fout")
            return
        sent = self.counter_sent.get("SEAT_HEAT_SWITCH_SIM")
        if sent is None:
            self._reject("stoelverwarming: nog geen teller gezien")
            return
        # the car already sent counter `sent`; the next valid frame carries sent + 1
        if d[6] & 0x0F != (sent + 1) & 0x0F:
            self._reject("stoelverwarming: teller klopt niet (oud bericht?)")
            return
        old = (self.seat_drv, self.seat_pas, self.wheel_heat)
        self.seat_drv, self.seat_pas, self.wheel_heat = d[0] & 3, (d[0] >> 2) & 3, (d[0] >> 4) & 1
        for i, (fname, text) in enumerate((("HEAT_DRV", "Stoelverwarming bestuurder"),
                                           ("HEAT_PAS", "Stoelverwarming passagier"),
                                           ("HEAT_WHEEL", "Stuurverwarming"))):
            now_v = (self.seat_drv, self.seat_pas, self.wheel_heat)[i]
            self.changes.record(COMFORT_BUS, SEAT_HEAT_ID, fname, old[i], now_v, f"{text}: stand {now_v}")
        self.accepted += 1

    # ---- values for the periodic messages --------------------------------------------------------
    def note_counter(self, message: str, value: int) -> None:
        self.counter_sent[message] = value & 0x0F

    def values(self, name: str) -> dict[str, float]:
        st = self.car.state
        if name == "MIRROR_SWITCH_SIM":
            press = self._press
            sel, direction, fold = (press[0], press[1], press[2]) if press else (0, 0, False)
            return {"SW_SELECT": sel, "SW_DIR": direction, "SW_FOLD": 1 if fold else 0,
                    "SW_BACKLIGHT": SWITCH_BACKLIGHT}
        if name == "MIRROR_STATE_SIM":
            folded = 2 if self.fold_progress >= 1.0 else (0 if self.fold_progress <= 0.0 else 1)
            return {"L_VERT": self.mirror_pos["L"][0], "L_HORIZ": self.mirror_pos["L"][1],
                    "R_VERT": self.mirror_pos["R"][0], "R_HORIZ": self.mirror_pos["R"][1],
                    "FOLDED": folded, "MOVING": 1 if self.mirror_moving else 0}
        if name == "SEAT_HEAT_SWITCH_SIM":
            return {"HEAT_DRV": self.seat_drv, "HEAT_PAS": self.seat_pas, "HEAT_WHEEL": self.wheel_heat}
        if name == "BODY_DOORS_SIM":
            return {"DOOR_FL": int(self.doors["FL"]), "DOOR_FR": int(self.doors["FR"]),
                    "DOOR_RL": int(self.doors["RL"]), "DOOR_RR": int(self.doors["RR"]),
                    "TRUNK": int(self.doors["TRUNK"]), "HOOD": int(self.doors["HOOD"])}
        if name == "DRIVE_MODE_SIM":
            return {"DNA_MODE": st.drive_mode, "DNA_CHANGING": 1 if st.t < self._mode_changing_until else 0}
        return {}


# ---- BCM Proxi block ---------------------------------------------------------------------------
# Byte offsets are 0-based into the DID data. The numbers are the ones of the owner's notes in docs/V2.md
# (owner's non-public notes); whether the real car counts from 0 or 1 is not known, and the content around them is invented.
PROXI_START_BYTES = {
    66: 0x3C,     # never touched by the coding catalog
    88: 0xAC,     # factory value of the drive-mode/pedal map byte
    108: 0x10,    # remote start: bit 0 clear
    159: 0x01,    # 0xC0 bits clear
    166: 0x61,    # bit 6 (blind spot) set, bits 4-5 = stand 2
    167: 0x14,    # bit 3 (hand on wheel) clear
    177: 0x02,    # bit 6 clear
    202: 0x10,    # bit 0 clear
}


# Bytes 12-21 are static ASCII "OUTPUT-SIT" in the owner's/forum byte list (docs/research/features.md 1.3: TazzTham's
# Giulia list on giuliaforums.com, thread "desirable proxi configurations", page 14; the Lancia Delta example dump on
# multiecuscan.net/forum/viewtopic.php?t=7267 also starts with ASCII "...OUTPUT..."). Whether a real car counts the
# first byte as 0 or as 1 is not known: here the offsets are 0-based and 12..21 inclusive is exactly 10 bytes.
PROXI_ASCII = (12, b"OUTPUT-SIT")


def choose_proxi_layout(seed: int) -> tuple[int, int]:
    """(DID, length) of the Proxi block for this simulated car. Chosen by the simulation from the seed and NOT a
    claim about a real car: nothing else in AutoCAN may hardcode it."""
    did = 0x5000 + (seed * 7919 + 0x2B) % 0x0F00
    length = 216 + (seed % 4) * 8
    return did, length


def make_proxi(seed: int, length: int) -> bytearray:
    """A plausible-looking configuration block: mostly zeros and flag bytes, a few free-looking ones."""
    if length < 203:
        raise ValueError("proxi-blok moet minstens 203 bytes lang zijn")
    rng = random.Random(seed * 104729 + 3)
    out = bytearray(length)
    for i in range(length):
        r = rng.random()
        if r < 0.45:
            out[i] = 0x00
        elif r < 0.75:
            out[i] = 1 << rng.randrange(8)
        elif r < 0.9:
            out[i] = rng.randrange(256) & rng.randrange(256)
        else:
            out[i] = rng.randrange(256)
    for off, val in PROXI_START_BYTES.items():
        out[off] = val
    start, text = PROXI_ASCII
    out[start:start + len(text)] = text
    return out
