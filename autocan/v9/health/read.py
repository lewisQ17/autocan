"""Which values of this car say something about its drive battery, its particulate filter or its cylinders, and reading them once.

The open signal lists (OBDb) have tens of thousands of such values under many names ("HV battery cell voltage, #37", "Cell 5 voltage",
"HV battery module 15 cell 3 voltage"). `role_of` brings a name back to a role and a number; what it does not recognise is left out, never guessed.
Reading only, through vehicles/probe.py (services 01, 21 and 22). First what is known for this very model; the list of the make is asked only
for what the model list did not answer. A module that stays silent is left alone after a few questions.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from ...core.model import AdapterError, NotConnected
from ...i18n import t as _t
from ...kb import pids as kb_pids
from ...protocols.obd import Obd
from ...vehicles.condition import hold_reason
from ...vehicles.probe import ask_command

PACE_S = 0.04
SILENT_MAX = 3
MAX_COMMANDS = 260
TOTAL_S = 90.0
NOT_ASKED = ("niet_ondersteund", "geweigerd")          # what the earlier question round of this car already answered

LOW_V = re.compile(r"\b(12|24|48) ?v\b|\baux|auxiliary|starter|service|battery sensor|start.?stop|control module|engine|charger|\bobc\b|lithium-ion", re.I)
NOISE = re.compile(r"\braw\b|limit|set ?point|request|sensor v|flag|status|resist|threshold", re.I)
CELL = re.compile(r"(?:cell|block|module|slot|cmu)\D*?\b([ab]?\d+)", re.I)
MOD_CELL = re.compile(r"module (\d+)\D+cell (\d+)", re.I)
PACK_V = re.compile(r"^(?:hv|high voltage|traction|hybrid) battery,? (?:pack |total |system )?voltage(?:, dc)?$")
LAST_NO = re.compile(r"(\d+)(?!.*\d)")
VOLT = {"volts": 1.0, "millivolts": 0.001}
GAS = re.compile(r"gasoline|\bgpf\b|petrol", re.I)
CORRECTION = re.compile(r"balance rate|(?:amount|quantity|time) deviation|balance correction|quantity correction|fuel (?:mass |flow )?correction|injector (?:flow )?correction|"
                        r"fuel compensation|basic correction factor|injection feedback|^cylinder \d+ correction", re.I)


@dataclass(frozen=True, slots=True)
class Found:
    role: str
    no: str                    # "" or the number of the cell, sensor or cylinder ("37", "15.3")
    family: str = ""           # per-cylinder lists: values of one list may be compared, values of two lists may not


def _plain(no: str) -> str:
    return no.lstrip("0") or "0" if no.isdigit() else no.upper()


def _cell(name: str) -> str | None:
    m = MOD_CELL.search(name)
    if m:
        return f"{_plain(m[1])}.{_plain(m[2])}"
    m = CELL.search(name)
    return _plain(m[1]) if m else None


def _ev(name: str, low: str, unit: str, suggested: str | None) -> Found | None:
    if LOW_V.search(name):
        return None
    if unit == "percent":
        if suggested == "stateOfHealth":
            return Found("soh", "")
        return Found("soc", "") if suggested == "stateOfCharge" else None
    if suggested == "tractionBatteryVoltage" or low == "battery total voltage" or unit == "volts" and PACK_V.search(low):
        return Found("pack_v", "")
    if suggested == "tractionBatteryCurrent" or low == "battery total current":
        return Found("pack_a", "")
    if NOISE.search(name):
        return None
    lowest, highest = re.search(r"\b(min|minimum|lowest)\b", low), re.search(r"\b(max|maximum|highest)\b", low)
    if unit in VOLT:
        if lowest or highest:
            if "cell" not in low or re.search(r"\d", low):           # "pack 3 lowest voltage cell": one part of the battery, not the battery
                return None
            return Found("cell_min" if lowest else "cell_max", "")
        if re.search(r"\b(sum|total)\b", low) or ("average" in low and "block" not in low):
            return None
        no = _cell(name)
        return Found("cell", no) if no else None
    if unit in ("celsius", "fahrenheit"):
        if re.search(r"heater|inlet|outlet|intake|coolant|cooling|number|#\)|unknown|too (low|high)", low) or not re.search(r"batt|module|cell|pack", low):
            return None
        if lowest or highest:
            return None if re.search(r"\d", low) else Found("temp_min" if lowest else "temp_max", "")
        m = LAST_NO.search(name)
        return Found("temp", _plain(m[1]) if m else "1")
    return None


def _dpf(name: str, low: str, unit: str, gas: bool) -> Found | None:
    if re.search(r"adblue|exhaust fluid|\burea\b|reagent|\bdef\b", low):
        if "level" in low and unit == "percent":
            return Found("adblue_pct", "")
        return Found("adblue_km", "") if unit in ("kilometers", "miles") and "remain" in low else None
    if bool(GAS.search(name)) != gas and GAS.search(name):
        return None
    bank = re.search(r"bank (\d)", low)
    no = bank[1] if bank else ""
    if re.search(r"interrupted regen", low):
        return Found("interrupted", no)
    if re.search(r"charge limit for service", low):
        return Found("soot_limit", no)
    if re.search(r"regen", low):
        if re.search(r"request|lock|block|service|forced|sensor|cancel|fuel|odometer|brake|torque|demand|inhibit|number|count", low):
            return None
        if unit in ("offon", "noyes") and re.search(r"active|state|status|progress|running", low):
            return Found("active", no)
        if unit in ("kilometers", "miles"):
            if re.search(r"average|between", low):
                return Found("avg_km", no)
            return Found("since_km", no) if re.search(r"since|last", low) else None
        return None
    if NOISE.search(name) or "sensor" in low:
        return None
    if re.search(r"soot", low):
        if unit == "percent":
            return Found("soot_pct", no)
        if re.search(r"mass|load", low) and not re.search(r"flow|index|volume|combustion|exhaust", low) and unit in ("unknown", "scalar", "gravity"):
            return Found("soot_calc" if "calc" in low or "simulat" in low else "soot_mass", no)
    if re.search(r"\bash\b.*(load|ratio)", low) and unit == "percent":
        return Found("ash_pct", no)
    if re.search(r"particul|dpf", low) and re.search(r"differential pressure|delta pressure", low) and unit in ("kilopascal", "bars", "psi") and "offset" not in low:
        return Found("dp_kpa", no)
    return None


def _cyl(name: str, low: str, unit: str) -> Found | None:
    text = re.sub(r"(?:per|/)\s*\d+ ?(?:rpm|rev\w*)?|variant \d+|bank \d+|sensor \d+", " ", name, flags=re.I)
    m = re.search(r"cyl(?:inder)?\.?\s*(?:no\.?|number|#)?\s*(\d+)", text, re.I) or LAST_NO.search(text)
    if not m or not 1 <= int(m[1]) <= 12:
        return None
    family = " ".join(re.sub(r"\W+", " ", re.sub(r"\d+", " ", name)).lower().split())
    if "misfire" in low:
        if unit not in ("scalar", "percent") or re.search(r"accel|load|speed|air|temp|threshold|monitor|status|limit|since|detect", low):
            return None
        return Found("misfire", _plain(m[1]), family)
    if CORRECTION.search(name) and "ignition" not in low:
        return Found("correction", _plain(m[1]), family)
    return None


def role_of(subject: str, name: str, unit: str | None, suggested: str | None = None, gas: bool = False) -> Found | None:
    """What a value of the signal lists is about, for subject "ev", "dpf" or "cyl"; None when it is something else."""
    low = " ".join(name.lower().split())
    u = unit or ""
    return _ev(name, low, u, suggested) if subject == "ev" else _dpf(name, low, u, gas) if subject == "dpf" else _cyl(name, low, u)


PLAUSIBLE = {"soh": (20, 110), "soc": (0, 100.5), "pack_v": (20, 1200), "pack_a": (-2000, 2000), "cell": (1.4, 60), "cell_min": (1.4, 4.7), "cell_max": (1.4, 4.7),
             "temp": (-40, 95), "temp_min": (-40, 95), "temp_max": (-40, 95), "soot_pct": (0, 250), "soot_mass": (-20, 400), "soot_calc": (-20, 400),
             "soot_limit": (1, 400), "ash_pct": (0, 200), "since_km": (0, 20000), "avg_km": (1, 20000), "adblue_pct": (0, 100), "adblue_km": (0, 40000),
             "dp_kpa": (-20, 200), "interrupted": (0, 255), "active": (0, 1), "misfire": (0, 65535), "correction": (-10000, 10000)}


def wanted(profile: Any, subject: str, gas: bool = False, known: dict | None = None) -> list[tuple[Any, list[tuple[Any, Found]]]]:
    """[(command, [(signal, Found)])] in the order to ask: this model first, then what was refused before is left out."""
    out = []
    for c in profile.commands:
        if c.unsupported or c.address is None or ((known or {}).get(c.key) or {}).get("state") in NOT_ASKED:
            continue
        hits = [(s, f) for s in c.signals if not s.hidden and s.fmt and (f := role_of(subject, s.name, s.fmt.get("unit"), s.suggested, gas))]
        if hits:
            out.append((c, hits))
    return sorted(out, key=lambda x: x[0].layer == "obdb_make")


def _step(fmt: dict) -> float:
    try:
        return abs(float(fmt.get("mul") or 1) / float(fmt.get("div") or 1)) * VOLT.get(fmt.get("unit"), 1.0)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


@dataclass(slots=True)
class Value:
    found: Found
    value: float
    unit: str
    step: float                # smallest difference this value can show
    name: str
    sure: bool                 # the formula is made for this model


def values_of(cmd: Any, hits: list, payload: bytes) -> list[Value]:
    data = cmd.response_data(payload) or b""
    out = []
    for s, f in hits:
        d = s.decode(data, payload)
        v = d.value
        if f.role == "active" and isinstance(d.raw, int):
            v = d.raw
        if not d.ok or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        v, unit = float(v), d.unit
        if unit == "mV":
            v, unit = v / 1000, "V"
        lo, hi = PLAUSIBLE[f.role]
        if lo <= v <= hi:
            out.append(Value(f, v, unit, _step(s.fmt), s.name, cmd.layer != "obdb_make" and not s.formula_doubt))
    return out


class Reader:
    """One round of questions. `enough(found roles)` stops the list of the make when the model list already gave what is needed."""

    def __init__(self, session: Any, note: Callable[[float, str], None] | None = None):
        self.s = session
        self.note = note or (lambda p, text: None)
        self.answered: list[tuple[Any, list]] = []
        self.truncated = False

    async def ask(self, todo: Iterable[tuple[Any, list]], timeout: float = 0.5) -> list[Value]:
        ad, out = self.s._diag(), []
        silent: dict[int, int] = {}
        spoke: set[int] = set()
        have: set[str] = set()
        todo = list(todo)
        self.truncated = len(todo) > MAX_COMMANDS
        end = time.monotonic() + TOTAL_S
        for i, (c, hits) in enumerate(todo[:MAX_COMMANDS]):
            if time.monotonic() > end:
                self.truncated = True
                break
            tx = c.address.tx_id
            general = c.layer == "obdb_make"
            if (tx not in spoke and silent.get(tx, 0) >= SILENT_MAX) or hold_reason(c, self.s.bus):
                continue
            if general and {f.role for _, f in hits} <= have:
                continue
            self.note(i / len(todo), _t("Vraag {i} van {n}", i=i + 1, n=min(len(todo), MAX_COMMANDS)))
            state, payload, _ = await ask_command(ad, c, timeout)
            if state == "bezet":
                await asyncio.sleep(0.3)
                state, payload, _ = await ask_command(ad, c, timeout)
            if state == "geen_antwoord":
                silent[tx] = silent.get(tx, 0) + 1
            elif state != "fout":
                spoke.add(tx)
            if state == "antwoordt" and payload is not None:
                got = values_of(c, hits, payload)
                if got:
                    self.answered.append((c, hits))
                    out += got
                    if not general:
                        have |= {v.found.role for v in got}
            await asyncio.sleep(PACE_S)
        return out


def one(values: list[Value], role: str, tolerance: float) -> Value | None:
    """The answer for a role; None when two lists give numbers that contradict each other (then neither can be trusted)."""
    got = [v for v in values if v.found.role == role]
    sure = [v for v in got if v.sure] or got
    if not sure or max(v.value for v in sure) - min(v.value for v in sure) > tolerance:
        return None
    return sure[0]


def numbered(values: list[Value], role: str, tolerance: float) -> dict[str, Value]:
    """{number: value}; a number about which two lists disagree is left out."""
    per: dict[str, list[Value]] = {}
    for v in values:
        if v.found.role == role:
            per.setdefault(v.found.no, []).append(v)
    return {no: x for no, vs in per.items() if (x := one(vs, role, tolerance)) is not None}


# ---- the standard values (SAE J1979), for cars of every make -----------------------------------------------------------------------------
def _u16(d: bytes, i: int) -> int:
    return d[i] << 8 | d[i + 1]


def _s16(d: bytes, i: int) -> int:
    v = _u16(d, i)
    return v - 65536 if v & 0x8000 else v


def decode_standard(pid: int, d: bytes) -> dict[str, float]:
    """The composed values kb/pids.py keeps raw. Layout: the public SAE J1979 signal set of OBDb (first byte: which parts are there)."""
    a = d[0] if d else 0
    out: dict[str, float] = {}
    if pid in (0x7A, 0x7B) and len(d) >= 3 and a & 1:
        out["dp_kpa"] = _s16(d, 1) / 100
    elif pid == 0x8B and len(d) >= 7:
        if a & 0x01:
            out["active"] = d[1] & 1
        if a & 0x10:
            out["soot_pct"] = round(d[2] * 100 / 255, 1)
        if a & 0x40:
            out["avg_km"] = _u16(d, 5)
    elif pid == 0x85 and len(d) >= 6 and a & 0x04:
        out["adblue_pct"] = round(d[5] * 100 / 255, 1)
    elif pid == 0x9B and len(d) >= 4 and a & 0x08:
        out["adblue_pct"] = round(d[3] * 100 / 255, 1)
    elif pid == 0x9A and len(d) >= 6:
        if a & 0x02:
            out["pack_v"] = _u16(d, 2) / 64
        if a & 0x04:
            out["pack_a"] = _s16(d, 4) / 10
    elif pid == 0x83 and len(d) >= 3:
        for i in range(4):
            if a >> i & 1 and not a >> (i + 4) & 1 and len(d) >= 3 + 2 * i and _u16(d, 1 + 2 * i) != 0xFFFF:
                out[f"nox_{i + 1}"] = _u16(d, 1 + 2 * i)
    elif pid not in (0x7A, 0x7B, 0x8B, 0x85, 0x9B, 0x9A, 0x83):
        out = {v.key: float(v.value) for v in kb_pids.decode(pid, d) if v.ok and isinstance(v.value, (int, float)) and not isinstance(v.value, bool)}
    return out


async def standard(session: Any, pids: Iterable[int]) -> dict[str, float]:
    """{key: number} of the standard values the car offers. What it does not offer is not asked and not in the answer."""
    obd, out = Obd(session._diag()), {}
    offered = session.supported_pid_set()
    for pid in pids:
        if offered and pid not in offered:
            continue
        try:
            got = await obd.read_pid(pid)
        except NotConnected:
            raise
        except AdapterError:
            continue
        for data in got.values():
            for k, v in decode_standard(pid, data).items():
                out.setdefault(k, v)
    return out
