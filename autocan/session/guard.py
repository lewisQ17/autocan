"""The safety guard: hard rules 1-10 of docs/V2.md, implemented once.

Everything that transmits something non-read-only goes through this class. Nothing here is configurable through
settings, scripts or AI: the only inputs that matter are `allow_send` / `allow_write` (which can only make things
*more* restrictive when off) and facts observed on the bus.

Design: fail closed. Unknown speed, unknown battery, an unreadable DBC, a corrupt noodstop file, a malformed action or
an ECU without a reported name all mean "refuse", with a Dutch reason the UI can show as-is.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import json
import logging
import math
import os
import re
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Iterator

from ..core.model import AdapterError, Blocked
from .signals import SignalBus

log = logging.getLogger("autocan.session.guard")

MAX_SPEED_CAP_KMH = 30.0
MAX_SENDS_PER_SECOND = 2
MAX_FRAMES_PER_SEND = 20
MAX_FRAME_DELAY_MS = 500        # pause before one frame of an action
MIN_BATTERY_V = 12.2
TUNE_MIN_BATTERY_V = 12.6       # docs/V4.md T4: reprogramming an ECU needs this, known, and a confirmed charger
SPEED_KEY = "speed"             # kb.pids PID 0x0D
SPEED_MAX_AGE = 2.0             # s; older than this counts as unknown
RPM_KEY = "rpm"
ENGINE_RUNNING_RPM = 50         # above this the engine runs: no coding write, whoever asks (recipe, catalog or restore)
RPM_MAX_AGE = 5.0
QUIET_S = 60.0                  # s; how long a car must stay silent before its silence means anything (silence_problem)
QUIET_GAP_S = 45.0              # s; asked less often than this is not "again and again"
RESERVATION_S = 1.0             # s; a checked send must leave within this time to count as the same send

# Other measurements that show a moving car (DBC wheel speeds, GPS). They can only refuse, never vouch.
_ROAD_SPEED = re.compile(r"WH(EE)?L_?SP(EE)?D|VEH(ICLE)?_?SP(EE)?D|^gps\.snelheid$", re.I)
_ENGINE_SPEED = re.compile(r"(^|[._])(ENG(INE)?_?)?(RPM|SPEED_RPM|ENG(INE)?_?SP(EE)?D)($|[._])", re.I)
ROAD_SPEED_NOISE = 4.0          # km/h: a GPS that stands still wanders a little

# Flags (set by session/learn.py) that make replay wrong or unsafe. Rule 4.
BLOCKING_FLAGS = frozenset({"teller", "checksum", "checksum_verdacht", "onvoldoende_data", "doorlopende_waarde"})
_FLAG_TEXT = {
    "teller": "dit bericht bevat een lopende teller",
    "checksum": "dit bericht bevat een checksum",
    "checksum_verdacht": "dit bericht bevat vermoedelijk een checksum",
    "onvoldoende_data": "er waren te weinig berichten om een teller of checksum uit te sluiten",
    "doorlopende_waarde": "dit bericht bevat een waarde die steeds verandert (zoals een kilometerstand of snelheid)",
}

# Only these DBC senders are body/comfort. Everything else (ENGINE, ABS, EPS, CAMERA, RADAR, ECM, TCM and the many
# XXX = "unknown sender" messages in fca_giorgio.dbc) counts as drive-critical: unknown is not safe.
_BODY_SENDERS = frozenset({"BCM", "BCM_SIM", "IPC_SIM", "HVAC_SIM", "DOOR_SIM", "SEAT_SIM"})
_CRITICAL_NAME = re.compile(r"ABS|EPS|ENGINE|LKA|ACC_|ADAS|BRAKE|STEER|AIRBAG|GEAR|TRANS", re.I)
_BO_LINE = re.compile(r"^BO_\s+(\d+)\s+(\w+)\s*:\s*\d+\s+(\w+)", re.M)

# Modules that may be coded (rule 2): matched on the name the module reports in F197.
_ALLOW_NAME = re.compile(
    r"\bBCM\b|\bBODY\b|BODYCOMPUTER|BODY COMPUTER|CARROSSERIE|\bNBC\b|\bCBC\b|"
    r"\bIPC\b|INSTRUMENT|COMBINATION METER|QUADRO|KOMBI|"
    r"\bRADIO\b|INFOTAINMENT|UCONNECT|HEAD UNIT|"
    r"\bDOOR\b|\bDEUR|PORTIER|\bSEAT\b|STOEL|SEDILE|"
    r"CLIMATE|\bHVAC\b|AIRCO|\bCLIMA\b|KLIMA")
# Deny wins over allow, also when only the display name matches.
RF_HUB_SA_29 = 0xC7         # the RF hub (keys) of the Giulia/Stelvio: OBDb Alfa-Romeo header DAC7
_DENY_NAME = re.compile(
    r"\bECM\b|\bPCM\b|ENGINE|\bMOTOR|\bTCM\b|TRANSM|GEARBOX|VERSNELLING|AUTOMAATBAK|"
    r"\bABS\b|\bESC\b|\bESP\b|BRAKE|\bREM\b|REMSYSTEEM|"
    r"\bEPS\b|STEER|\bSTUUR|"
    r"AIRBAG|\bORC\b|\bSRS\b|RESTRAINT|BELT|PRETENSION|OCCUPANT|\bOCM\b|\bSBR\b|PARK(ING)? ?BRAKE|\bEPB\b|"
    r"FUEL|PUMP|TRANSFER|CLUTCH|\bAWD\b|\b4WD\b|DIFFERENTIAL|SUSPENSION|DAMPING|\bTPMS\b|IMMOBI|"
    r"RADAR|\bACC\b|\bDASM\b|CAMERA|\bHALF\b|\bLKA\b|\bLDW\b|ADAS|"
    r"\bSGW\b|GATEWAY")
# v7 (docs/V7.md §2): modules a human may never code, also not with the rijkritisch confirmation: immobilizer, keys (RF hub,
# keyless, PEPS, WCM) and the gateway. The owner does not want keys, and an SGW software bypass is illegal.
_NEVER_CODE_NAME = re.compile(
    r"IMMOBI|STARTONDERBREKER|WEGFAHRSPERRE|\bIMMO\b|KEYLESS|PASSIVE ENTRY|\bKES\b|\bPEPS\b|\bWCM\b|WIRELESS CONTROL|"
    r"\bRF ?HUB\b|\bRFH\b|\bRFHM\b|\bSGW\b|GATEWAY|\bCGW\b|\bKEY\b|SLEUTEL")
CRITICAL_CODING_NEVER_NL = ("Startonderbreker, sleutels (RF-hub, keyless) en de gateway codeert AutoCAN nooit, ook niet met "
                            "een extra bevestiging (docs/V7.md §5).")
# Verified body-module diagnostic addresses for this car. Deliberately empty: none are verified, and this list can
# only ever widen access, so it is never filled in with a guess.
BODY_ADDRESSES: dict[int, str] = {}
# Conventional engine/gearbox addresses (ISO 15765-4); never codable, whatever a module calls itself.
_OBD_TX_11 = range(0x7E0, 0x7E8)
_OBD_RX_11 = range(0x7E8, 0x7F0)
_OBD_SA_29 = frozenset({0x10, 0x11, 0x17, 0x18})


def is_diagnostic_id(arb_id: int) -> bool:
    """11-bit 0x700-0x7FF (UDS/OBD incl. 0x7DF) and 29-bit 0x18DAxxxx / 0x18DBxxxx."""
    return 0x700 <= arb_id <= 0x7FF or 0x18DA0000 <= arb_id <= 0x18DBFFFF


def bundled_dbc_paths() -> list[Path]:
    from .. import dbc as bundled
    return sorted(Path(bundled.__file__).parent.glob("*.dbc"))


def _setting(settings: Any, key: str) -> Any:
    """A settings value, or None when this settings object does not know the key."""
    try:
        return settings.get(key)
    except KeyError:
        return None


def _name_tokens(text: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", str(text or "").upper()).strip()

MAX_ACTION_BITRATE = 125_000   # learned actions: comfort bus only (Giulia pins 3/11 = 125 kbit/s)

# docs/V8.md rule 4: test traffic of the CAN screen (send list, playback, random messages) on the built-in simulator reaches no car, so
# the comfort-bus, speed and rate rules do not apply there. Two locks: the caller marks its own traffic with simulator_traffic(), and the
# guard asks the session itself whether the simulator is what is connected. Settings, noodstop and critical ids always apply.
_SIM_TRAFFIC: ContextVar[bool] = ContextVar("autocan_sim_traffic", default=False)


@contextmanager
def simulator_traffic() -> Iterator[None]:
    token = _SIM_TRAFFIC.set(True)
    try:
        yield
    finally:
        _SIM_TRAFFIC.reset(token)


class Guard:
    def __init__(self, settings: Any, bus: SignalBus, dbc_paths: list[Path], store_path: Path,
                 clock: Callable[[], float] = time.time,
                 bus_bitrate: Callable[[int], int | None] | None = None):
        self._bus_bitrate = bus_bitrate      # the Session always injects this; see _check_comfort_bus
        self.simulation: Callable[[], bool] | None = None    # set by autocan/can: True while the built-in simulator is connected
        self._settings = settings
        self._bus = bus
        self._store = Path(store_path)
        self._clock = clock
        self._sends: dict[str, deque[float]] = {}
        self._reserved: dict[str, float] = {}
        self._critical: set[int] = set()
        self._fail_closed: str | None = None
        for p in {*bundled_dbc_paths(), *(Path(x) for x in dbc_paths)}:
            self._load_dbc(p)
        self._linked_at, self._silent_since, self._silent_last = 0.0, None, None
        self._estop = False
        self._estop_reason: str | None = None
        self._estop_since: float | None = None
        self._load_estop()

    # ---- rule 1: critical ids ----------------------------------------------------------------
    def _load_dbc(self, path: Path) -> None:
        try:
            text = path.read_text(encoding="latin-1")
        except OSError as e:
            self._fail_closed = f"DBC '{path.name}' is niet leesbaar"
            log.error("DBC %s niet leesbaar; alle berichten gelden nu als kritiek: %s", path, e)
            return
        for raw_id, name, sender in _BO_LINE.findall(text):
            arb = int(raw_id) & 0x1FFFFFFF      # bit 31 only marks a 29-bit id in DBC files
            if sender not in _BODY_SENDERS or _CRITICAL_NAME.search(name):
                self._critical.add(arb)

    def is_critical_id(self, arb_id: int, bus_index: int) -> bool:
        """True for every id that may never be transmitted. `bus_index` is accepted but does not narrow the result:
        a gateway can route an id onto another bus, so a critical id is critical everywhere."""
        if self._fail_closed is not None:
            return True
        if isinstance(arb_id, bool) or not isinstance(arb_id, int) or not 0 <= arb_id <= 0x1FFFFFFF:
            return True
        return arb_id in self._critical or is_diagnostic_id(arb_id)

    def is_dbc_critical_id(self, arb_id: int) -> bool:
        """True for ids that a bundled/loaded DBC attributes to a drive-critical sender (diagnostic addresses excluded:
        those have their own rules). Also true when the DBCs could not be read (fail closed)."""
        if self._fail_closed is not None:
            return True
        if isinstance(arb_id, bool) or not isinstance(arb_id, int) or not 0 <= arb_id <= 0x1FFFFFFF:
            return True
        return arb_id in self._critical

    # ---- rules 3-7: learned actions ----------------------------------------------------------
    def check_action_send(self, action: dict, *, test_fire: bool = False, count: bool = True) -> None:
        """Raises Blocked with a Dutch reason, or returns and counts this send against the rate limit.

        `test_fire` is only for the one human-confirmed test of LearnedStore.test_action; every other rule still
        applies to it. `count=False` is only for check_reserved_send.
        """
        if self._estop:
            raise Blocked(_t("De noodstop staat aan: acties en scripts zijn uitgeschakeld tot je hem zelf vrijgeeft."))
        if _setting(self._settings, "allow_send") is not True:
            raise Blocked(_t("Zenden staat uit. Zet 'CAN-berichten zenden' aan bij Instellingen als je deze actie wil gebruiken."))
        if not isinstance(action, dict) or action.get("kind") != "actie":
            raise Blocked(_t("Dit is geen geleerde actie. AutoCAN verstuurt alleen acties die je zelf hebt aangeleerd."))
        name = action.get("name") or "deze actie"
        key = action.get("id")
        if not isinstance(key, str) or not key:
            raise Blocked(_t("Actie '{name}' heeft geen geldige herkomst en wordt niet verstuurd.", name=name))
        if not test_fire and action.get("tested") is not True:
            raise Blocked(_t("Actie '{name}' is nog niet getest. Test ze eerst één keer zelf (Ontdekken: 'Dit was ik').", name=name))
        self._check_flags(action, name)
        frames = self._check_frames(action, name)
        self._check_action_speed(action, name)
        if not count:
            return
        self._rate_limit(key, name, len(frames))
        self._reserved[key] = self._clock()

    def check_reserved_send(self, action: dict, *, test_fire: bool = False) -> None:
        """The check made right before the frames leave. All rules run again, but a send that a caller just checked
        with check_action_send (the script engine does) counts once against the rate limit, not twice."""
        key = action.get("id") if isinstance(action, dict) else None
        reserved = self._reserved.pop(key, None) if isinstance(key, str) else None
        if reserved is not None and self._clock() - reserved <= RESERVATION_S:
            self.check_action_send(action, test_fire=test_fire, count=False)
        else:
            self.check_action_send(action, test_fire=test_fire)
            self._reserved.pop(key, None)

    def recheck_send(self, action: dict, *, test_fire: bool = False) -> None:
        """All rules again, between the frames of one send: noodstop, allow_send, flags, frames and above all the speed
        (it may have risen since the send started; an unknown or stale speed refuses too). Counts nothing."""
        self.check_action_send(action, test_fire=test_fire, count=False)

    def _check_flags(self, action: dict, name: str) -> None:
        flags = action.get("flags")
        if not isinstance(flags, list):
            raise Blocked(_t("Actie '{name}': onbekend of dit bericht een teller of checksum bevat, dus ze wordt niet verstuurd.", name=name))
        hits = [f for f in flags if f in BLOCKING_FLAGS]
        if hits:
            why = ", ".join(_FLAG_TEXT[f] for f in hits)
            raise Blocked(_t("Actie '{name}' wordt geweigerd: {why}. Een opgenomen bericht opnieuw afspelen is dan fout of onveilig.", name=name, why=why))

    def _check_frames(self, action: dict, name: str) -> list[dict]:
        frames = action.get("frames")
        if not isinstance(frames, list) or not frames:
            raise Blocked(_t("Actie '{name}' bevat geen berichten.", name=name))
        if len(frames) > MAX_FRAMES_PER_SEND:
            raise Blocked(_t("Actie '{name}' bevat {v} berichten; het maximum is {MAX_FRAMES_PER_SEND}.", name=name, v=len(frames), MAX_FRAMES_PER_SEND=MAX_FRAMES_PER_SEND))
        for fr in frames:
            arb, bus = self._frame_fields(fr, name)
            delay = fr.get("delay_ms", 0)
            if delay is None:
                delay = 0
            if isinstance(delay, bool) or not isinstance(delay, int) or not 0 <= delay <= MAX_FRAME_DELAY_MS:
                raise Blocked(_t("Actie '{name}' bevat een ongeldige wachttijd tussen berichten (0 tot {MAX_FRAME_DELAY_MS} ms).", name=name, MAX_FRAME_DELAY_MS=MAX_FRAME_DELAY_MS))
            if self.is_critical_id(arb, bus):
                raise Blocked(_t("Actie '{name}' wordt geweigerd: bericht {arb} hoort bij een rijkritisch systeem of is een diagnose-adres. Dat verstuurt AutoCAN nooit.", name=name, arb=format(arb, "X")))
            self._check_comfort_bus(arb, bus, name)
        return frames

    def _check_comfort_bus(self, arb: int, bus: int, name: str) -> None:
        """The critical-id list only knows the ids in the DBCs, so an unknown id is not proof of harmlessness. Engine,
        brakes and steering live on the fast buses: a learned action may only go out on a bus known to be slow (comfort)."""
        if self._bus_bitrate is None:
            return
        try:
            rate = self._bus_bitrate(bus)
        except Exception:
            log.exception("bussnelheid niet leesbaar (bus %s)", bus)
            rate = None
        if not isinstance(rate, int) or isinstance(rate, bool) or not 0 < rate <= MAX_ACTION_BITRATE:
            shown = f"{rate // 1000} kbit/s" if isinstance(rate, int) and not isinstance(rate, bool) else "onbekende snelheid"
            raise Blocked(_t("Actie '{name}' wordt geweigerd: bericht {arb} gaat naar bus {bus} ({shown}). Geleerde acties mogen alleen op een trage comfortbus (tot {v} kbit/s), omdat motor, rem en stuur op de snelle bussen zitten.", name=name, arb=format(arb, "X"), bus=bus, shown=shown, v=MAX_ACTION_BITRATE // 1000))

    @staticmethod
    def _frame_fields(fr: Any, name: str) -> tuple[int, int]:
        try:
            arb, bus, ext, data = fr["id"], fr["bus"], fr["x"], bytes.fromhex(fr["d"])
        except (TypeError, KeyError, ValueError) as e:
            raise Blocked(_t("Actie '{name}' bevat een ongeldig bericht.", name=name)) from e
        if isinstance(arb, bool) or not isinstance(arb, int) or isinstance(bus, bool) or not isinstance(bus, int) \
                or not isinstance(ext, bool) or len(data) > 8 or arb < 0 or (not ext and arb > 0x7FF):
            raise Blocked(_t("Actie '{name}' bevat een ongeldig bericht.", name=name))
        return arb, bus

    def known_speed(self) -> float | None:
        """Public view of the trusted, fresh speed (km/h) the guard itself decides on; None = unknown."""
        return self._known_speed()

    def _known_speed(self) -> float | None:
        """A fresh speed from a trusted source, or None. A learned signal can never vouch for the speed."""
        sig = self._bus.get(SPEED_KEY)
        if sig is None or sig.source == "geleerd" or self._clock() - sig.t > SPEED_MAX_AGE:
            return None
        v = sig.value
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            return None
        return float(v)

    def _fresh_rpm(self) -> float | None:
        """A recent engine speed, or None when unknown. Unknown does not refuse (the preflight says so); a high one does."""
        sig = self._bus.get(RPM_KEY)
        if sig is None or self._clock() - sig.t > RPM_MAX_AGE:
            return None
        v = sig.value
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            return None
        return float(v)

    # ---- finishing an interrupted write: is a silent car really a car that stands still? (tune_write_problems) ----
    def new_link(self) -> None:
        """A (re)connection: what was heard before says nothing about the car on the cable now."""
        self._linked_at, self._silent_since, self._silent_last = self._clock(), None, None

    @property
    def link(self) -> float:
        """Changes with every connection: what a person said about the car before it does not count after it."""
        return self._linked_at

    def motion_round(self, silent: bool) -> None:
        """One round of asking for speed and engine speed. `silent`: the car was asked properly and gave no answer; an adapter error or a
        time-out of our own is not that, and starts the count again."""
        now = self._clock()
        if not silent:
            self._silent_since = self._silent_last = None
            return
        if self._silent_last is None or now - self._silent_last > QUIET_GAP_S:
            self._silent_since = now
        self._silent_last = now

    def contradiction(self) -> str | None:
        """A measurement that says the car moves or its engine runs, whoever measured it. Can only refuse, never vouch."""
        now = self._clock()
        speed, rpm = self._known_speed(), self._fresh_rpm()
        if speed:
            return f"Schrijven kan alleen bij stilstand; de auto rijdt nu {speed:.0f} km/u."
        if rpm is not None and rpm > ENGINE_RUNNING_RPM:
            return f"Zet eerst de motor uit (contact aan laten): hij draait nu ({rpm:.0f} toeren)."
        for key, limit, known in ((SPEED_KEY, 0, speed), (RPM_KEY, ENGINE_RUNNING_RPM, rpm)):
            sig = self._bus.get(key)
            if known is None and sig is not None and sig.source != "geleerd" and sig.t >= self._linked_at and self._number(sig.value) > limit:
                return ("De laatste snelheid of het laatste toerental dat de auto meldde was niet nul. Staat de auto echt stil met de motor "
                        "uit? Verbreek dan de verbinding en verbind opnieuw.")
        for key, sig in self._bus.items():
            if sig.source not in ("dbc", "gps", "mfr") or now - sig.t > QUIET_S:
                continue
            v = self._number(sig.value)
            kmh = v * 3.6 if sig.unit in ("m/s", "") else v       # without a unit: the reading that refuses sooner
            if (_ROAD_SPEED.search(key) and kmh > ROAD_SPEED_NOISE) or (_ENGINE_SPEED.search(key) and v > ENGINE_RUNNING_RPM):
                return f"Een andere meting zegt dat de auto beweegt of dat de motor draait ({sig.label or key}). Wacht tot dat een minuut voorbij is."
        return None

    @staticmethod
    def _number(v: Any) -> float:
        """Size of a measured value; what is not a usable number counts as large, so it refuses."""
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return math.inf
        return abs(float(v))

    def silence_problem(self) -> str | None:
        """None only when the car was asked again and again for QUIET_S on this connection, never answered, and nothing contradicts it."""
        why = self.contradiction()
        if why:
            return why
        now = self._clock()
        if self._silent_since is None or self._silent_last is None or now - self._silent_last > QUIET_GAP_S:
            return "AutoCAN kan de auto nu niet goed bevragen. Controleer de kabel en het contact."
        left = QUIET_S - (now - self._silent_since)
        if left > 0:
            return f"AutoCAN luistert een minuut of de auto nog iets meldt: nog {math.ceil(left)} seconden."
        return None

    def voltage_seen(self) -> bool:
        """Did anything measure the battery in the last minute? Then a typed voltage does not replace it."""
        return any(sig is not None and self._clock() - sig.t < QUIET_S for sig in map(self._bus.get, ("ecu_voltage", "systeem.accu")))

    def _check_action_speed(self, action: dict, name: str) -> None:
        limit = action.get("max_speed_kmh")
        if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not math.isfinite(limit) or limit < 0:
            raise Blocked(_t("Actie '{name}' heeft geen geldige snelheidslimiet.", name=name))
        speed = self._known_speed()
        if speed is None:
            raise Blocked(_t("Actie '{name}' wordt geweigerd: de snelheid is niet gekend. Lees de snelheid live uit en probeer opnieuw.", name=name))
        effective = min(float(limit), MAX_SPEED_CAP_KMH)
        if speed > effective:
            raise Blocked(_t("Actie '{name}' wordt geweigerd: je rijdt {speed} km/u en de limiet is {effective} km/u.", name=name, speed=format(speed, ".0f"), effective=format(effective, ".0f")))

    def _rate_limit(self, key: str, name: str, n_frames: int) -> None:
        now = self._clock()
        hist = self._sends.setdefault(key, deque())
        while hist and now - hist[0] >= 1.0:
            hist.popleft()
        if len(hist) >= MAX_SENDS_PER_SECOND:
            raise Blocked(_t("Actie '{name}' wordt te snel herhaald (maximaal {MAX_SENDS_PER_SECOND} keer per seconde).", name=name, MAX_SENDS_PER_SECOND=MAX_SENDS_PER_SECOND))
        hist.append(now)
        log.info("actie '%s' toegelaten (%d berichten)", name, n_frames)

    # ---- raw frames from the console ---------------------------------------------------------
    def _simulator_only(self) -> bool:
        """True only for marked test traffic while the session itself says the built-in simulator is connected. Fail closed."""
        if not _SIM_TRAFFIC.get() or self.simulation is None:
            return False
        try:
            return self.simulation() is True
        except Exception:  # noqa: BLE001 - unknown is a real car
            log.exception("simulator niet te bepalen: de gewone regels gelden")
            return False

    def raw_send_problem(self, arb: int, bus: int) -> str | None:
        """The part of check_raw_send that depends only on the id and the bus (nothing is counted): the Dutch reason why this id
        never leaves here, or None. For a dry run; check_raw_send still runs for every frame that is really sent."""
        if self.is_critical_id(arb, bus):
            return _t("Bericht {arb} hoort bij een rijkritisch systeem of is een diagnose-adres. Dat verstuurt AutoCAN nooit.", arb=format(arb, "X"))
        if not self._simulator_only():
            try:
                self._check_comfort_bus(arb, bus, f"bericht {arb:X}")
            except Blocked as e:
                return str(e)
        return None

    def count_raw_send(self) -> None:
        """The rate limit of loose frames: at most MAX_SENDS_PER_SECOND in any second, all senders together."""
        now = self._clock()
        hist = self._sends.setdefault("__raw__", deque())
        while hist and now - hist[0] >= 1.0:
            hist.popleft()
        if len(hist) >= MAX_SENDS_PER_SECOND:
            raise Blocked(_t("Te snel: AutoCAN verstuurt hoogstens {MAX_SENDS_PER_SECOND} losse berichten per seconde.", MAX_SENDS_PER_SECOND=MAX_SENDS_PER_SECOND))
        hist.append(now)

    def check_raw_send(self, arb: int, bus: int) -> None:
        """A hand-typed frame on a non-diagnostic id gets the same physical limits as a learned action: never a critical or
        diagnostic id, only on a slow comfort bus, only with a known speed under the cap, and at most a few per second.
        Marked test traffic on the built-in simulator (docs/V8.md rule 4) keeps the settings, noodstop and critical-id rules."""
        if self._estop:
            raise Blocked(_t("De noodstop staat aan. Zenden kan pas nadat je hem zelf hebt vrijgegeven."))
        if _setting(self._settings, "allow_send") is not True:
            raise Blocked(_t("Zenden staat uit. Zet 'CAN-berichten zenden' aan bij Instellingen als je weet wat je doet."))
        why = self.raw_send_problem(arb, bus)
        if why:
            raise Blocked(why)
        if self._simulator_only():
            return
        speed = self._known_speed()
        if speed is None:
            raise Blocked(_t("Zenden wordt geweigerd: de snelheid is niet gekend. Lees de snelheid live uit en probeer opnieuw."))
        if speed > MAX_SPEED_CAP_KMH:
            raise Blocked(_t("Zenden wordt geweigerd: je rijdt {speed} km/u en de limiet is {MAX_SPEED_CAP_KMH} km/u.", speed=format(speed, ".0f"), MAX_SPEED_CAP_KMH=format(MAX_SPEED_CAP_KMH, ".0f")))
        self.count_raw_send()

    def is_critical_module(self, ecu: dict) -> bool:
        """True for modules known to be drive- or safety-critical (engine, gearbox, brakes, steering, airbag, radar, camera,
        gateway) by address or by reported name, and for a functional address. Keeps heavy read jobs (a DID scan sends
        thousands of requests) off those modules; an unnamed module is not refused here (coding still refuses it)."""
        if not isinstance(ecu, dict):
            return True
        tx, rx, ext = ecu.get("tx_id"), ecu.get("rx_id"), bool(ecu.get("extended"))
        if isinstance(tx, bool) or not isinstance(tx, int):
            return True
        if tx == 0x7DF or 0x18DB0000 <= tx <= 0x18DBFFFF:
            return True
        if ecu.get("address_ext") is not None or ecu.get("protocol") == "gmlan" or ecu.get("source") == "doip":
            return True                    # the address does not tell which module this is: be careful
        if ext:
            if ((tx >> 8) & 0xFF) in _OBD_SA_29:
                return True
        elif tx in _OBD_TX_11 or (isinstance(rx, int) and rx in _OBD_RX_11):
            return True
        return bool(_DENY_NAME.search(_name_tokens(f"{self._reported_name(ecu) or ''} {ecu.get('name') or ''}")))

    # ---- rules 2, 5, 7, 9: coding ------------------------------------------------------------
    def check_coding(self, ecu: dict, battery_v: float | None, charger: bool, *, critical_human: bool = False,
                     wired: bool | None = None, align_human: bool = False) -> None:
        """`critical_human=True` only from CodingManager's human path (v7, docs/V7.md §2): a drive-critical module may then
        be coded too, and on top of every other condition the adapter must be known to be wired."""
        if self._estop:
            raise Blocked(_t("De noodstop staat aan: coderen kan pas nadat je hem zelf hebt vrijgegeven."))
        if _setting(self._settings, "allow_write") is not True:
            raise Blocked(_t("Schrijven staat uit. Zet 'Schrijven naar modules' aan bij Instellingen als je wil coderen."))
        if align_human is True:              # only CodingManager.align_write/align_restore: the content of the module is the proof there
            cls, why = self.align_class(ecu)
            if cls != "ok":
                raise Blocked(why)
        else:
            self.check_module_allowed(ecu, critical_human=critical_human)
        if (align_human is True or (critical_human is True and self.is_critical_coding_module(ecu))) and wired is not True:
            raise Blocked(_t("Een rijkritische module coderen gebeurt alleen via een adapter met kabel, niet draadloos (Bluetooth/wifi) of als AutoCAN niet weet hoe de adapter verbonden is."))
        speed = self._known_speed()
        if speed is None:
            raise Blocked(_t("Coderen wordt geweigerd: de snelheid is niet gekend. Lees de snelheid live uit terwijl de auto stilstaat."))
        if speed != 0:
            raise Blocked(_t("Coderen kan alleen bij stilstand; de auto rijdt nu {speed} km/u.", speed=format(speed, ".0f")))
        rpm = self._fresh_rpm()
        if rpm is None:
            raise Blocked(_t("Coderen wordt geweigerd: het toerental is niet gekend, dus AutoCAN weet niet of de motor uit staat. Zet het contact aan (motor uit) en probeer opnieuw."))
        if rpm > ENGINE_RUNNING_RPM:
            raise Blocked(_t("Zet eerst de motor uit (contact aan laten): hij draait nu ({rpm} toeren). AutoCAN schrijft niet terwijl de motor draait.", rpm=format(rpm, ".0f")))
        measured = not isinstance(battery_v, bool) and isinstance(battery_v, (int, float)) and math.isfinite(battery_v)
        if charger is True:
            # The charger box only stands in for an unknown voltage. A measured low voltage means the charger is not doing
            # its job (not connected, off, too weak): a write that browns out halfway can leave a module half-written.
            if measured and battery_v < MIN_BATTERY_V:
                raise Blocked(f"Coderen wordt geweigerd: je gaf aan dat er een lader aanhangt, maar de accu meet maar "
                              f"{battery_v:.1f} V (minstens {MIN_BATTERY_V:.1f} V nodig). Controleer de lader.".replace(".", ",", 2))
            return
        if not measured:
            raise Blocked(_t("Coderen wordt geweigerd: de spanning van de accu is niet gekend. Sluit een lader aan en bevestig dat, of lees eerst de spanning uit."))
        if battery_v < MIN_BATTERY_V:
            raise Blocked(f"Coderen wordt geweigerd: de accu staat op {battery_v:.1f} V en er is minstens "
                          f"{MIN_BATTERY_V:.1f} V nodig. Sluit een lader aan.".replace(".", ",", 2))

    def _coding_class(self, ecu: dict) -> tuple[str, str]:
        """(class, Dutch reason) of a module for coding: 'carrosserie' (rule 2), 'rijkritisch' (v7: human-only path),
        or a refusal class ('geen_adres', 'functioneel', 'nooit', 'onbekend'). Fail closed."""
        if not isinstance(ecu, dict):
            return "onbekend", "Onbekende module: coderen wordt geweigerd."
        tx, rx, ext = ecu.get("tx_id"), ecu.get("rx_id"), bool(ecu.get("extended"))
        label = ecu.get("name") or (f"{tx:X}" if isinstance(tx, int) and not isinstance(tx, bool) else "onbekend")
        if isinstance(tx, bool) or not isinstance(tx, int):
            return "geen_adres", f"Module {label} heeft geen eigen diagnose-adres: coderen wordt geweigerd."
        if tx == 0x7DF or 0x18DB0000 <= tx <= 0x18DBFFFF:
            return "functioneel", "Coderen naar een functioneel adres (alle modules tegelijk) wordt altijd geweigerd."
        f197 = self._reported_name(ecu)
        names = _name_tokens(f"{f197 or ''} {ecu.get('name') or ''}")
        if _NEVER_CODE_NAME.search(names):
            return "nooit", f"Module {label}: " + CRITICAL_CODING_NEVER_NL
        readonly = (f"Module {label} is rijkritisch (motor, versnellingsbak, ABS/ESC, EPB, stuurbekrachtiging, airbag, radar "
                    "of camera) en dus alleen-lezen, behalve voor jou zelf in de app met een extra bevestiging (docs/V7.md §2).")
        if ext:
            if ((tx >> 8) & 0xFF) in _OBD_SA_29:
                return "rijkritisch", readonly
        elif tx in _OBD_TX_11 or (isinstance(rx, int) and rx in _OBD_RX_11):
            return "rijkritisch", readonly
        if _DENY_NAME.search(names):
            return "rijkritisch", readonly
        if tx in BODY_ADDRESSES:
            return "carrosserie", ""
        if not f197:
            return "onbekend", f"Module {label} meldt geen naam (F197), dus AutoCAN weet niet wat ze doet: coderen wordt geweigerd."
        if not _ALLOW_NAME.search(_name_tokens(f197)):
            return "onbekend", (f"Module {label} ('{f197}') staat niet op de lijst van carrosserie- en comfortmodules: coderen "
                                "wordt geweigerd.")
        return "carrosserie", ""

    def align_class(self, ecu: dict) -> tuple[str, str]:
        """('ok', '') when a human may copy the body computer's own block to this module (functions/align.py), else the refusal.
        A module without a known name never passes: the RF hub (keys) holds this very block too, so holding it proves nothing there.
        Neither does the RF hub's own address, whatever name it reports; nor immobilizer, keys, gateway and shared addresses."""
        cls, why = self._coding_class(ecu)
        if cls in ("carrosserie", "rijkritisch"):
            if ecu.get("extended") and (ecu["tx_id"] >> 8) & 0xFF == RF_HUB_SA_29:
                return "nooit", f"Module {ecu.get('name')}: " + CRITICAL_CODING_NEVER_NL
            return "ok", ""
        return cls, why

    def is_critical_coding_module(self, ecu: dict) -> bool:
        """True for a module that rule 2 keeps read-only but a human may code since v7 (docs/V7.md §2)."""
        return self._coding_class(ecu)[0] == "rijkritisch"

    def check_module_allowed(self, ecu: dict, *, critical_human: bool = False) -> None:
        """Rule 2: body/comfort modules only, identified by the name the module itself reports (F197). With
        `critical_human=True` (only CodingManager's human path, v7) a drive-critical module passes too; immobilizer, keys and
        the gateway never do."""
        cls, why = self._coding_class(ecu)
        if cls == "carrosserie":
            return
        if cls == "rijkritisch" and critical_human is True:
            return
        raise Blocked(why)

    @staticmethod
    def _reported_name(ecu: dict) -> str | None:
        for item in ecu.get("identification") or []:
            if isinstance(item, dict) and item.get("did") == 0xF197 and item.get("value"):
                return str(item["value"])
        return None

    # ---- rule 7: noodstop --------------------------------------------------------------------
    @property
    def estop(self) -> bool:
        return self._estop

    def estop_status(self) -> dict:
        return {"estop": self._estop, "reason": self._estop_reason, "since": self._estop_since}

    def _load_estop(self) -> None:
        try:
            raw = self._store.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            self._trip_unreadable(str(e))
            return
        try:
            data = safe_loads(raw)
            if not isinstance(data, dict) or not isinstance(data.get("estop"), bool):
                raise ValueError("onverwachte vorm")
        except ValueError as e:
            self._trip_unreadable(str(e))
            return
        self._estop = data["estop"]
        self._estop_reason = data.get("reason")
        self._estop_since = data.get("since")

    def _trip_unreadable(self, detail: str) -> None:
        log.error("noodstopbestand %s niet leesbaar (%s); noodstop blijft uit voorzorg aan", self._store, detail)
        self._estop = True
        self._estop_reason = "Noodstopbestand was onleesbaar; uit voorzorg aan."
        self._estop_since = self._clock()

    def _persist_estop(self) -> None:
        self._store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._store.with_suffix(self._store.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"estop": self._estop, "reason": self._estop_reason, "since": self._estop_since}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self._store)

    def trip_estop(self, reason: str) -> None:
        """Effective immediately, before anything touches the disk."""
        self._estop = True
        self._estop_reason = str(reason or "Noodstop")
        self._estop_since = self._clock()
        try:
            self._persist_estop()
        except OSError:
            log.exception("noodstop bewaren mislukt; hij staat wel aan tot AutoCAN stopt")

    def release_estop(self) -> None:
        """Written to disk first: when that fails the noodstop stays on, so a restart cannot bring it back unnoticed."""
        was = self._estop, self._estop_reason, self._estop_since
        self._estop, self._estop_reason, self._estop_since = False, None, None
        try:
            self._persist_estop()
        except OSError as e:
            self._estop, self._estop_reason, self._estop_since = was
            log.exception("noodstop vrijgeven kon niet bewaard worden")
            raise AdapterError(_t("De noodstop kon niet vrijgegeven worden: opslaan mislukte.")) from e

    # ---- docs/V4.md T4/T5: writing an engine/gearbox computer (tune flasher only) ----------------
    def tune_write_problems(self, ecu: dict, battery_v: float | None, charger_confirmed: bool, wired: bool,
                            backup_ok: bool, *, engine_cut_off: bool = False) -> list[str]:
        """`engine_cut_off`: the flasher found its own sealed journal of an unfinished write to this engine computer, and the person said
        that the car stands still with the engine off. That computer is the one that reports speed and engine speed, so only their
        absence is then accepted; a value that is there counts as always, and see silence_problem.

        Every T4 condition the guard itself can judge, as Dutch problems (empty = allowed). Only the tune flasher
        (autocan/tune/flash.py) calls this; nothing here widens check_coding/check_module_allowed, and the conditions the
        flasher checks itself (method plug-in, checksum, dry-run, typed serial, human) come on top. Fail closed:
        anything unknown is a problem."""
        out: list[str] = []
        if self._estop:
            out.append("De noodstop staat aan: schrijven naar de motorcomputer kan pas nadat je hem zelf hebt vrijgegeven.")
        if _setting(self._settings, "allow_write") is not True:
            out.append("Schrijven staat uit. Zet 'Schrijven naar modules' aan bij Instellingen (dat gaat vanzelf weer uit "
                       "bij een nieuwe verbinding).")
        if wired is not True:
            out.append("Een computer herprogrammeren mag alleen via een adapter met kabel, niet draadloos (Bluetooth/wifi).")
        tx = ecu.get("tx_id") if isinstance(ecu, dict) else None
        if isinstance(tx, bool) or not isinstance(tx, int):
            out.append("Onbekende computer: er is geen eigen diagnose-adres, dus schrijven wordt geweigerd.")
        elif tx == 0x7DF or 0x18DB0000 <= tx <= 0x18DBFFFF:
            out.append("Schrijven naar een functioneel adres (alle computers tegelijk) wordt altijd geweigerd.")
        speed, rpm = self._known_speed(), self._fresh_rpm()
        silent = engine_cut_off is True and (speed is None or rpm is None)
        if speed is None:
            if not silent:
                out.append("De snelheid is niet gekend. Lees de snelheid live uit terwijl de auto stilstaat.")
        elif speed != 0:
            out.append(f"Schrijven kan alleen bij stilstand; de auto rijdt nu {speed:.0f} km/u.")
        if rpm is None:
            if not silent:
                out.append("Het toerental is niet gekend, dus AutoCAN weet niet of de motor uit staat. Zet het contact aan "
                           "(motor uit) en lees het toerental uit.")
        elif rpm > ENGINE_RUNNING_RPM:
            out.append(f"Zet eerst de motor uit (contact aan laten): hij draait nu ({rpm:.0f} toeren).")
        why = self.silence_problem() if silent else None
        if why and why not in out:
            out.append(why)
        measured = not isinstance(battery_v, bool) and isinstance(battery_v, (int, float)) and math.isfinite(battery_v)
        if not measured:
            out.append("De spanning van de accu is niet gekend. Lees ze eerst uit; ze moet minstens "
                       f"{TUNE_MIN_BATTERY_V:.1f}".replace(".", ",") + " V zijn.")
        elif battery_v < TUNE_MIN_BATTERY_V:
            out.append(f"De accu staat op {battery_v:.1f} V; voor herprogrammeren is minstens {TUNE_MIN_BATTERY_V:.1f} V "
                       "nodig. Hang een lader aan en wacht tot de spanning stijgt.".replace(".", ",", 2))
        if charger_confirmed is not True:
            out.append("Bevestig dat er een acculader aanhangt en aan staat. Herprogrammeren duurt lang; een lege accu "
                       "halverwege kan de motorcomputer onbruikbaar maken.")
        if backup_ok is not True:
            out.append("Er is geen gecontroleerde volledige back-up van precies deze computer. Lees eerst een back-up.")
        return out

    def check_tune_write(self, ecu: dict, battery_v: float | None, charger_confirmed: bool, wired: bool,
                         backup_ok: bool, *, engine_cut_off: bool = False) -> None:
        """Raises Blocked (first problem as message, all of them in `.problems`) unless every guard-side T4 condition
        holds. The ONLY way an ECM/TCM write can pass the guard, and only for the tune flasher (docs/V4.md T5)."""
        problems = self.tune_write_problems(ecu, battery_v, charger_confirmed, wired, backup_ok, engine_cut_off=engine_cut_off)
        if problems:
            exc = Blocked(problems[0])
            exc.problems = problems     # type: ignore[attr-defined]
            raise exc
        log.warning("tune-schrijven toegelaten door de guard (computer %s)",
                    f"{ecu['tx_id']:X}" if isinstance(ecu, dict) and isinstance(ecu.get("tx_id"), int) else "?")

    # ---- docs/V6.md §2-3: service and actuator recipes (the one new door to drive-critical modules) ----------------------
    def fresh_rpm(self) -> float | None:
        """Public view of the recent engine speed the guard decides on; None = unknown."""
        return self._fresh_rpm()

    def service_run_problems(self, ecu: dict, recipe: dict, ctx: Any) -> list[str]:
        """Every docs/V6.md §3 condition the guard can judge for a recipe run, as Dutch problems ([] = allowed). Only the
        service engine (autocan/service/engine.py) calls this. Nothing here widens check_coding, check_module_allowed, the
        console allowlists or raw sends: those stay shut for drive-critical modules. Fail closed on anything unknown."""
        from ..service import forbidden as fb
        from ..service import preconditions as pc
        from ..service.roles import role_of
        out: list[str] = []

        def add(msg: str) -> None:
            if msg not in out:
                out.append(msg)

        if not isinstance(recipe, dict):
            return ["Onbekend recept: AutoCAN weigert."]
        if getattr(ctx, "human", False) is not True:
            add("Een service- of actuatorfunctie start alleen een mens, in de AutoCAN-app zelf. Een agent kan het alleen vragen.")
        if getattr(ctx, "run_token_ok", False) is not True:
            add("Er is geen geldige goedkeuring voor deze run. Doe de controle opnieuw en keur goed.")
        source = recipe.get("source")
        learned = source == "eigen"
        if source not in ("bundled", "eigen"):
            add("Alleen een gekeurd recept van AutoCAN of een eigen, bevestigd recept mag schrijven naar een module.")
        if recipe.get("status") != "klaar":
            add("Dit recept is nog niet klaar: de nummers moeten eerst geleerd worden (Leren > Opnemen).")
        if recipe.get("sim_only") is True and getattr(ctx, "simulation", False) is not True:
            add("Dit recept is alleen voor de simulator.")
        for p in fb.recipe_problems(recipe, learned=learned):
            add(p)
        kind = recipe.get("kind")
        cap = pc.ACTUATOR_MAX_S if kind == "actuator" else pc.SERVICE_MAX_S
        ms = recipe.get("max_seconds")
        if isinstance(ms, bool) or not isinstance(ms, (int, float)) or not 0 < ms <= cap:
            add(f"De tijdslimiet van dit recept moet tussen 1 en {cap} seconden liggen.")
        # the module
        mod = recipe.get("module") if isinstance(recipe.get("module"), dict) else {}
        want = mod.get("role")
        tx = ecu.get("tx_id") if isinstance(ecu, dict) else None
        if isinstance(tx, bool) or not isinstance(tx, int):
            add("Onbekende module: er is geen eigen diagnose-adres, dus AutoCAN weigert.")
        elif tx == 0x7DF or 0x18DB0000 <= tx <= 0x18DBFFFF:
            add("Een recept naar een functioneel adres (alle modules tegelijk) wordt altijd geweigerd.")
        else:
            have = role_of(ecu)
            names = [_name_tokens(n) for n in (mod.get("names") or []) if isinstance(n, str) and n.strip()]
            text = f" {_name_tokens(self._reported_name(ecu) or '')} {_name_tokens(ecu.get('name') or '')} "
            match = (isinstance(mod.get("tx_id"), int) and mod.get("tx_id") == tx) or (have is not None and have == want) \
                or (have is None and any(f" {n} " in text for n in names))
            if isinstance(mod.get("tx_id"), int) and mod.get("tx_id") != tx:
                match = False
            if not match:
                add("Dit recept hoort bij een andere module. Kies de juiste module in de topologie.")
            if have is not None and want != have:
                # The recipe's own role is never trusted over the real module (v7): a pinned address with a false role
                # would dodge the cluster (km), access and rijkritisch rules.
                add(f"Dit recept zegt dat het voor een module met rol '{str(want)[:20]}' is, maar deze module heeft rol "
                    f"'{have}'. AutoCAN weigert.")
            if have in fb.NEVER_ROLES or (have == "rfhub" and (learned or recipe.get("category") != "banden")):
                add("Deze module (startonderbreker, sleutels, gateway of RF-hub) raakt AutoCAN met een recept nooit aan.")
        # live facts (§3)
        if self._estop:
            add("De noodstop staat aan. Geef hem eerst zelf vrij.")
        if _setting(self._settings, "allow_write") is not True:
            add("Schrijven staat uit. Zet 'Schrijven naar modules' aan bij Instellingen (gaat vanzelf uit bij een nieuwe verbinding).")
        if getattr(ctx, "wired", None) is not True:
            add("Dit gebeurt alleen via een adapter met kabel, niet draadloos (Bluetooth/wifi).")
        speed = self._known_speed()
        if speed is None:
            add("De snelheid is niet gekend. Zet het contact aan; AutoCAN start pas als de snelheid gekend en 0 is.")
        elif speed != 0:
            add(f"Dit kan alleen bij stilstand; de auto rijdt nu {speed:.0f} km/u.")
        rule = pc.engine_rule(recipe)
        rpm = self._fresh_rpm()
        if rule != "maakt_niet_uit":
            if rpm is None:
                add("Het toerental is niet gekend, dus AutoCAN weet niet of de motor draait. Zet het contact aan.")
            elif rule == "uit" and rpm > pc.ENGINE_OFF_MAX_RPM:
                add(f"Zet eerst de motor uit (contact aan laten): hij draait nu ({rpm:.0f} toeren).")
            elif rule == "draait" and rpm < pc.ENGINE_RUNNING_MIN_RPM:
                add("Start eerst de motor: deze functie werkt alleen met draaiende motor.")
        vmin = pc.battery_min(recipe, ecu)
        v = getattr(ctx, "battery_v", None)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            add("De spanning van de accu is niet gekend. Lees ze eerst uit.")
        elif v < vmin:
            add(f"De accu staat op {pc.fmt_v(v)} V; er is minstens {pc.fmt_v(vmin)} V nodig. Hang een acculader aan.")
        if getattr(ctx, "sgw_effective", None) in pc.SGW_BLOCKS:
            add("Deze auto heeft waarschijnlijk een Security Gateway die dit tegenhoudt. Je hebt een bypass-kabel of een eigen "
                "aftakking nodig; leg dat vast bij Instellingen > Security Gateway. AutoCAN omzeilt de gateway nooit in software.")
        if pc.needs_onbevestigd(recipe) and getattr(ctx, "onbevestigd_ok", False) is not True:
            add(pc.ONBEVESTIGD_NL + ": vink dat uitdrukkelijk aan voor je start.")
        if fb.needs_critical_confirm(recipe) or fb.needs_critical_confirm(recipe, ecu):
            if getattr(ctx, "critical_ok", False) is not True:
                add(pc.CRITICAL_NL + ": bevestig bij de start apart dat deze module rijkritisch is (kies haar naam).")
        if pc.needs_key_file(recipe) and getattr(ctx, "key_file_ok", False) is not True:
            add("Hiervoor is jouw eigen sleutelbestand nodig, of een extern toestel.")
        return out

    def check_service_run(self, ecu: dict, recipe: dict, step: dict | None, ctx: Any) -> None:
        """Raises Blocked (first problem as message, all in `.problems`) unless the run and this step are allowed. Together
        with check_tune_write the only path for a write to a drive-critical module (docs/V6.md §2)."""
        from ..service import forbidden as fb
        problems = self.service_run_problems(ecu, recipe, ctx)
        if step is not None:
            mod = recipe.get("module") if isinstance(recipe, dict) and isinstance(recipe.get("module"), dict) else {}
            from ..service.roles import role_of
            learned = isinstance(recipe, dict) and recipe.get("source") == "eigen"
            for role in {mod.get("role"), role_of(ecu)}:      # both the declared and the real role must allow the step
                why = fb.step_problem(step, role, learned=learned)
                if why and why not in problems:
                    problems.append(why)
        if problems:
            exc = Blocked(problems[0])
            exc.problems = problems     # type: ignore[attr-defined]
            raise exc
