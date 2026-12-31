"""Mode 06 ("zelftests motor") in plain Dutch.

Mode 06 (SAE J1979 / ISO 15031-5 service 06) returns, per monitor, the latest test value together with the limits the ECU tests it
against. A test can pass and still sit close to its limit: that is the use of this view. It is read-only (standard OBD requests only).

What we know and what we do not (unknown stays unknown):
* The record layout (MID, TID, UASID, value, min, max; 16-bit big-endian; UASID >= 0x80 means signed) is parsed by protocols/obd.py.
* The meaning of the monitor ids is the usual J1979-DA grouping; that table is paywalled, so names come from kb/obd_info.py
  (`mode6_text`), which marks itself best-effort. An id we cannot name stays "Onbekende test".
* The UNIT and SCALE of a value are set by the UASID. Ids in the public table below (`_U`) are converted and added as "scaled";
  any other id stays raw. The raw numbers and limits are always shown as received.
* "Dicht bij de grens" = less than 10 % margin to a meaningful limit. That 10 % is our own rule of thumb, not a norm.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from ..core.model import AdapterError, Capability, NoData, NotConnected, Unsupported
from ..kb import obd_info
from ..protocols.obd import Obd
from .common import nl

log = logging.getLogger("autocan.extras.mode06")

READ_TIMEOUT_S = 60.0
NEAR_LIMIT = 0.10
GROUPS: list[tuple[range, str, str]] = [
    (range(0x01, 0x09), "Zuurstofsensoren", "De sensoren in de uitlaat die meten of het mengsel te arm of te rijk is. De motorcomputer test hoe snel en hoe sterk ze reageren."),
    (range(0x21, 0x25), "Katalysator", "De katalysator reinigt de uitlaatgassen. De test meet hoe goed hij werkt; een waarde dicht bij de grens betekent dat hij slijt."),
    (range(0x31, 0x35), "EGR (uitlaatgasrecirculatie)", "Een klep die een deel van de uitlaatgassen terug naar de motor leidt om de uitstoot te verlagen."),
    (range(0x35, 0x39), "Variabele kleptiming (VVT)", "Het systeem dat de nokkenas verdraait. De test kijkt of de nokkenas de gevraagde stand volgt."),
    (range(0x39, 0x3E), "Brandstofdampsysteem (EVAP)", "Het systeem dat benzinedamp opvangt. De lektest kijkt of de tank en de leidingen dicht zijn (denk aan een losse tankdop)."),
    (range(0x41, 0x49), "Verwarming van de zuurstofsensoren", "Elke zuurstofsensor heeft een verwarming zodat hij snel werkt."),
    (range(0x61, 0x63), "Verwarmde katalysator", "Een katalysator die snel op temperatuur gebracht wordt."),
    (range(0x71, 0x75), "Secundaire lucht", "Een pomp die in de koude start extra lucht in de uitlaat blaast."),
    (range(0x81, 0x83), "Brandstofsysteem", "De regeling van de hoeveelheid brandstof (mengselcorrectie)."),
    (range(0xA1, 0xAE), "Misfire (verbrandingsmissers)", "De motorcomputer telt hoe vaak een cilinder niet goed verbrandt. Misfire kan de katalysator beschadigen."),
]
UNIT_NOTE_NL = ("Waar de eenheid en schaal (UASID) openbaar bekend zijn, rekenen we om. Anders tonen we de ruwe getallen: vergelijk "
                "een waarde dan alleen met de grenzen ernaast.")

# Unit-and-scaling IDs: (factor, unit, offset). Copied from the public table in python-OBD
# (https://github.com/brendan-w/python-OBD/blob/master/obd/UnitsAndScaling.py). UASID >= 0x80 is signed. Missing = unknown.
_U = {0x01: (1, ""), 0x02: (0.1, ""), 0x03: (0.01, ""), 0x04: (0.001, ""), 0x05: (0.0000305, ""), 0x06: (0.000305, ""),
      0x07: (0.25, "rpm"), 0x08: (0.01, "km/h"), 0x09: (1, "km/h"), 0x0A: (0.122, "mV"), 0x0B: (0.001, "V"), 0x0C: (0.01, "V"),
      0x0D: (0.00390625, "mA"), 0x0E: (0.001, "A"), 0x0F: (0.01, "A"), 0x10: (1, "ms"), 0x11: (100, "ms"), 0x12: (1, "s"),
      0x13: (1, "mΩ"), 0x14: (1, "Ω"), 0x15: (1, "kΩ"), 0x16: (0.1, "°C", -40.0), 0x17: (0.01, "kPa"), 0x18: (0.0117, "kPa"),
      0x19: (0.079, "kPa"), 0x1A: (1, "kPa"), 0x1B: (10, "kPa"), 0x1C: (0.01, "°"), 0x1D: (0.5, "°"), 0x1E: (0.0000305, "λ"),
      0x1F: (0.05, ""), 0x20: (0.00390625, ""), 0x21: (1, "mHz"), 0x22: (1, "Hz"), 0x23: (1, "kHz"), 0x24: (1, ""),
      0x25: (1, "km"), 0x26: (0.1, "mV/ms"), 0x27: (0.01, "g/s"), 0x28: (1, "g/s"), 0x29: (0.25, "Pa/s"), 0x2A: (0.001, "kg/h"),
      0x2B: (1, ""), 0x2C: (0.01, "g"), 0x2D: (0.01, "mg"), 0x2F: (0.01, "%"), 0x30: (0.001526, "%"), 0x31: (0.001, "L"),
      0x34: (1, "min"), 0x35: (10, "ms"), 0x36: (0.01, "g"), 0x37: (0.1, "g"), 0x38: (1, "g"), 0x39: (0.01, "%", -327.68),
      0x3A: (0.001, "g"), 0x3B: (0.0001, "g"), 0x3C: (0.1, "µs"), 0x3D: (0.01, "mA"), 0x3F: (0.01, "L"), 0x40: (1, "ppm"),
      0x41: (0.01, "µA"),
      0x81: (1, ""), 0x82: (0.1, ""), 0x83: (0.01, ""), 0x84: (0.001, ""), 0x85: (0.0000305, ""), 0x86: (0.000305, ""),
      0x87: (1, "ppm"), 0x8A: (0.122, "mV"), 0x8B: (0.001, "V"), 0x8C: (0.01, "V"), 0x8D: (0.00390625, "mA"), 0x8E: (0.001, "A"),
      0x90: (1, "ms"), 0x96: (0.1, "°C"), 0x99: (0.1, "kPa"), 0x9C: (0.01, "°"), 0x9D: (0.5, "°"), 0xA8: (1, "g/s"),
      0xA9: (0.25, "Pa/s"), 0xAD: (0.01, "mg"), 0xAE: (0.1, "mg"), 0xAF: (0.01, "%"), 0xB0: (0.003052, "%"), 0xB1: (2, "mV/s"),
      0xFC: (0.01, "kPa"), 0xFD: (0.001, "kPa"), 0xFE: (0.25, "Pa")}


def converted(rec: dict) -> dict | None:
    """Value and limits with unit, None when the UASID is not in the public table (then the raw numbers stand)."""
    u = _U.get(rec["uasid"])
    if u is None:
        return None
    k, unit, off = u[0], u[1], u[2] if len(u) > 2 else 0.0
    return {"unit": unit, **{n: round(rec[n] * k + off, 4) for n in ("value", "min", "max")}}
WHAT_NL = ("Zelftests motor (mode 06) zijn de tests die de motorcomputer zelf draait. Elke test heeft een waarde en een toegestaan bereik. Een test die "
           "slaagt maar dicht bij de grens zit, kan een eerste teken zijn van slijtage voordat er een foutcode verschijnt. Een falende test "
           "hoeft nog geen foutcode of motorlampje te geven.")


def group_of(mid: int) -> tuple[str, str]:
    for r, name, expl in GROUPS:
        if mid in r:
            return name, expl
    return "Overige tests", "Tests waarvan we de naam niet kennen. De getallen zijn wel te lezen."


def _limits(rec: dict) -> tuple[float | None, float | None]:
    """Meaningful limits: a minimum of 0 (unsigned) or a maximum at the end of the 16-bit range means 'no limit on that side'."""
    signed = rec["uasid"] >= 0x80
    lo, hi = rec["min"], rec["max"]
    lo_ok = lo > (-32768 if signed else 0)
    hi_ok = hi < (32767 if signed else 65535)
    return (lo if lo_ok else None, hi if hi_ok else None)


def judge(rec: dict) -> dict:
    """status: faalt | dicht_bij_grens | slaagt | onbekend, with a margin in percent of the nearest meaningful limit."""
    v, lo, hi = rec["value"], rec["min"], rec["max"]
    if lo > hi:
        return {"status": "onbekend", "margin_pct": None, "text_nl": "De grenzen van deze test kloppen niet; geen oordeel."}
    mlo, mhi = _limits(rec)
    if v < lo or v > hi:
        side = "onder het minimum" if v < lo else "boven het maximum"
        return {"status": "faalt", "margin_pct": None, "text_nl": f"Faalt: de waarde ligt {side} ({nl(v, 0)} tegenover {nl(lo, 0)} tot {nl(hi, 0)})."}
    margins = []
    if mlo is not None:
        margins.append((v - mlo, abs(mlo) if mlo else (hi - lo)))
    if mhi is not None:
        margins.append((mhi - v, abs(mhi) if mhi else (hi - lo)))
    if not margins:
        return {"status": "slaagt", "margin_pct": None, "text_nl": "Slaagt (de test heeft geen vaste grens die we kunnen beoordelen)."}
    pct = min(100.0 * d / max(base, 1.0) for d, base in margins)
    if pct < NEAR_LIMIT * 100:
        return {"status": "dicht_bij_grens", "margin_pct": round(pct, 1),
                "text_nl": f"Slaagt, maar dicht bij de grens: nog ongeveer {nl(pct, 0, '%')} marge (onze eigen vuistregel: minder dan 10 % is 'dichtbij')."}
    return {"status": "slaagt", "margin_pct": round(pct, 1), "text_nl": f"Slaagt met ongeveer {nl(pct, 0, '%')} marge."}


def _tid_label(tid: int) -> str:
    return obd_info.MODE6_TIDS.get(tid) or ("Fabrikantspecifieke test (naam onbekend)" if tid >= 0x80 else f"Test 0x{tid:02X}")


def interpret(raw: dict[Any, list[dict]], ecu_name: Callable[[Any], str] | None = None) -> dict:
    """Group the raw records (Obd.mode6()) per ECU and monitor, with Dutch judgements and a summary."""
    ecus = []
    counts = {"faalt": 0, "dicht_bij_grens": 0, "slaagt": 0, "onbekend": 0}
    for rx, recs in sorted(raw.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
        groups: dict[str, dict] = {}
        for rec in recs:
            gname, gexpl = group_of(rec["mid"])
            g = groups.setdefault((gname, rec["mid"]), {"mid": rec["mid"], "name_nl": obd_info.mode6_text(rec["mid"]), "group_nl": gname,
                                                         "explain_nl": gexpl, "tests": []})
            j = judge(rec)
            counts[j["status"]] += 1
            tid = rec["tid"]
            g["tests"].append({"tid": tid, "label_nl": _tid_label(tid),
                               "uasid": rec["uasid"], "value": rec["value"], "min": rec["min"], "max": rec["max"], "unit": None, "scaled": converted(rec), **j})
        order = {"faalt": 0, "dicht_bij_grens": 1, "onbekend": 2, "slaagt": 3}
        mons = list(groups.values())
        for m in mons:
            m["status"] = min((t["status"] for t in m["tests"]), key=lambda s: order[s])
        mons.sort(key=lambda m: (order[m["status"]], m["mid"]))
        ecus.append({"rx_id": rx, "name_nl": ecu_name(rx) if ecu_name else (f"Module {rx:X}" if rx is not None else "Module"),
                     "monitors": mons})
    total = sum(counts.values())
    if counts["faalt"]:
        verdict = (f"{counts['faalt']} test(s) falen. Dat hoeft nog geen foutcode te geven, maar het kan verklaren waarom een monitor "
                   "niet klaar is of een code verschijnt. Laat het nakijken als het motorlampje brandt of de auto anders loopt.")
    elif counts["dicht_bij_grens"]:
        verdict = (f"Alle tests slagen, maar {counts['dicht_bij_grens']} zitten dicht bij hun grens. Houd die in de gaten: het is geen fout, "
                   "wel een mogelijk eerste teken van slijtage.")
    elif total:
        verdict = "Alle tests slagen met ruime marge."
    else:
        verdict = "Er zijn geen testresultaten gelezen."
    return {"ecus": ecus, "counts": counts, "total": total, "verdict_nl": verdict, "what_nl": WHAT_NL, "unit_note_nl": UNIT_NOTE_NL,
            "names_note_nl": "De namen van de tests volgen de gebruikelijke indeling; niet elke fabrikant gebruikt ze op dezelfde manier."}


class Mode06:
    def __init__(self, get_adapter: Callable[[], Any], ecu_name: Callable[[Any], str] | None = None,
                 clock: Callable[[], float] = time.time):
        self._adapter = get_adapter
        self._ecu_name = ecu_name
        self._clock = clock
        self._last: dict | None = None
        self._lock = asyncio.Lock()

    def last(self) -> dict | None:
        return self._last

    def _unavailable(self, why: str) -> dict:
        return {"available": False, "reason_nl": why, "read_at": self._clock(), "what_nl": WHAT_NL, "ecus": [], "counts": None,
                "verdict_nl": why, "unit_note_nl": UNIT_NOTE_NL}

    async def read(self) -> dict:
        ad = self._adapter()
        if ad is None or not getattr(ad, "connected", False):
            return self._unavailable("Geen adapter verbonden. Verbind met de auto om de zelftests motor te lezen.")
        if not ad.has(Capability.DIAG):
            return self._unavailable("Deze verbinding doet geen diagnose (bijvoorbeeld een opname).")
        async with self._lock:
            try:
                async with asyncio.timeout(READ_TIMEOUT_S):
                    raw = await Obd(ad).mode6()
            except NoData:
                self._last = self._unavailable("De auto geeft geen zelftests motor (mode 06). Niet elke auto of elk protocol ondersteunt dat.")
                return self._last
            except (Unsupported, NotConnected) as e:
                self._last = self._unavailable(str(e))
                return self._last
            except TimeoutError:
                self._last = self._unavailable("Het lezen duurde te lang en is gestopt. Probeer het opnieuw met de motor uit en het contact aan.")
                return self._last
            except AdapterError as e:
                self._last = self._unavailable(f"Lezen mislukt: {e}")
                return self._last
        if not raw:
            self._last = self._unavailable("De auto geeft geen zelftests motor (mode 06). Niet elke auto of elk protocol ondersteunt dat.")
            return self._last
        res = interpret(raw, self._ecu_name)
        res.update(available=True, read_at=self._clock(), reason_nl=None)
        self._last = res
        return res
