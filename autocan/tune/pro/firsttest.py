"""Eerste test op je auto (docs/V4.md, pro area "firsttest"): a guided, strictly read-only wizard plus a shareable self-diagnosis report.

Purpose: let the owner (own STM32G474 3xCAN dongle, SGW bypassed) and other PCB builders check on a real car, step by step, whether AutoCAN
works: adapter, bus/bitrate per channel, SGW state, ECM/TCM identification, OBD PIDs, manufacturer DIDs, a 2-minute idle log, a short drive
log and a health verdict. Every step ends as `geslaagd`, `mislukt` or `onbekend` with its evidence. The result can be exported as JSON +
markdown with the VIN partially masked and no location unless the human opted in.

What it guarantees (and how)
* Read-only towards the car. Every diagnostic request goes through `ReadOnlyAdapter`, which only lets OBD modes 01/02/03/07/09/0A and UDS 0x22
  through and refuses everything else (0x10/0x27/0x2E/0x31/0x34... ) before it reaches the adapter. The report lists the services that were
  actually sent. No flash, coding, DTC clear, security access, session change or raw CAN transmit exists in this module.
* Bus detection only listens (monitor, optional listen-only bitrate trial that restores the previous bitrate afterwards).
* Nothing here has been tested on a real car. Simulator results are flagged as such in every report and prove nothing about a real car.
* Unknown stays "onbekend": no invented thresholds. The few comparison ranges are labelled "indicatief" and only ever set `attention`.

Sources: docs/research/tune-pro-bronnen.md (section firsttest). Re-implemented from public specs only (ISO 15765-4 / SAE J1979 service
numbers, ISO 14229 service 0x22); no third-party code.
"""
from __future__ import annotations

from ...safejson import loads as safe_loads
from ...i18n import t as _t
import asyncio
import json
import logging
import re
import statistics
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from ...core.model import AdapterError, Blocked, Busy, Capability, DiagRequest, NotConnected, Unsupported
from ...kb import pids as kb_pids
from ...protocols.obd import Obd
from ...protocols.uds import Uds, UdsNegative
from ...session import paths
from ...session.durable import write_text_durable
from ...session.errors import BadRequest, NotFound
from ..datalog import COLUMN_KEYS, COLUMN_LABELS, COLUMN_UNITS, Log, analyse, detect_wot
from ..ident import identify, ident_json

log = logging.getLogger("autocan.tune.pro.firsttest")

SCHEMA = "autocan-firsttest/1"
RUN_RE = re.compile(r"^ft_[0-9a-f]{12}$")
SAVED_RE = re.compile(r"^ft_[0-9a-f]{12}$")
DID_RE = re.compile(r"^(0[xX])?([0-9a-fA-F]{4})$")
MAX_RUNS = 5
MAX_DIDS = 16
DID_PACE_S = 0.12
SAMPLE_PERIOD_S = 0.5

# the only diagnostic services this module may ever send (SAE J1979 modes 01,02,03,07,09,0A and ISO 14229 0x22)
READ_SIDS = frozenset({0x01, 0x02, 0x03, 0x07, 0x09, 0x0A, 0x22})

STATUSES = ("geslaagd", "mislukt", "onbekend")

# id, Dutch title, what it does, expected seconds, needs
STEPS: tuple[dict, ...] = (
    {"id": "adapter", "title": "Adapter controleren", "seconds": 5, "needs": "adapter verbonden",
     "what": "Welke adapter is verbonden, wat kan hij (diagnose, meeluisteren, meerdere bussen) en welke spanning van de accu meet hij."},
    {"id": "buses", "title": "Bussen en bitrate per kanaal", "seconds": 15, "needs": "contact aan",
     "what": "Luistert per CAN-kanaal een paar seconden mee en meldt of er verkeer is en op welke bitrate. Zenden doet deze stap nooit."},
    {"id": "sgw", "title": "Security Gateway (SGW)", "seconds": 2, "needs": "geen",
     "what": "Wat AutoCAN weet of afleidt over de gateway: aanwezig, omzeild of onbekend, met de reden."},
    {"id": "ecus", "title": "Motor- en versnellingsbakcomputer herkennen", "seconds": 30, "needs": "contact aan",
     "what": "Vindt ECM en TCM, leest de standaard identificatie (alleen lezen) en zoekt de computerfamilie op."},
    {"id": "obd_pids", "title": "Standaard OBD-waarden", "seconds": 10, "needs": "motor mag aan of uit",
     "what": "Leest de waarden die Tunen nodig heeft (toerental, snelheid, belasting, inlaatdruk, correcties, ...) en meldt wat de auto wel/niet geeft."},
    {"id": "mfr_dids", "title": "Merk-DID's beschikbaar?", "seconds": 10, "needs": "contact aan; DID's die jij opgeeft",
     "what": "Probeert alleen de DID's die jij opgeeft (of in de logconfig staan), traag en alleen-lezen. Zonder lijst blijft dit 'onbekend'."},
    {"id": "idle_log", "title": "Stationair-log (2 minuten)", "seconds": 120, "needs": "motor aan, auto stil, handrem",
     "what": "Neemt 2 minuten stationair draaien op en beoordeelt toerental, temperatuur, accu en correcties."},
    {"id": "drive_log", "title": "Korte rit-log", "seconds": 300, "needs": "veilig en legaal rijden; een tweede persoon of stilstaan om te starten",
     "what": "Neemt een korte rit op (standaard 5 minuten) en kijkt of snelheid, toerental en belasting netjes binnenkomen."},
    {"id": "health", "title": "Gezondheid en zelfdiagnose", "seconds": 5, "needs": "bij voorkeur eerst de rit-log",
     "what": "Draait de bestaande log-analyse op de rit (of stationair-log) en controleert AutoCAN zelf: noodstop, schrijf-instellingen, aantal gezonden diensten."},
)
STEP_IDS = tuple(s["id"] for s in STEPS)

NOTES_NL = [
    "Alles hier is alleen-lezen. AutoCAN stuurt in deze test uitsluitend leesopdrachten (OBD-standen 01/02/03/07/09/0A en UDS 0x22); "
    "het rapport toont welke diensten er echt verstuurd zijn.",
    "Niets hiervan is eerder op een echte auto getest. Resultaten van de simulator zeggen niets over een echte auto en staan zo in het rapport.",
    "Het rapport is bedoeld om te delen: het chassisnummer is deels afgeschermd, computer-serienummers en adressen van de adapter ook, "
    "en er staat geen locatie in tenzij jij dat zelf aanzet.",
    "'Onbekend' betekent: niet te beoordelen met wat de auto gaf. Dat is een eerlijk antwoord, geen fout van jou.",
    "Rijd alleen op een veilige, legale plek. Een rit-log is geen reden om harder te rijden.",
]


class FirstTestError(BadRequest):
    pass


# ---------------------------------------------------------------------------------------------------------------------------------
# read-only guard
class ReadOnlyAdapter:
    """Wraps an adapter and lets only read services through. Everything else raises Blocked before reaching the adapter."""

    def __init__(self, adapter: Any, sent: dict[str, int] | None = None, stats: dict | None = None):
        self._ad = adapter
        self.sent: dict[str, int] = sent if sent is not None else {}
        self.stats: dict = stats if stats is not None else {}
        self.stats.setdefault("refused", 0)

    @property
    def refused(self) -> int:
        return int(self.stats.get("refused", 0))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ad, name)

    async def request(self, req: DiagRequest):
        payload = bytes(req.payload or b"")
        sid = payload[0] if payload else None
        if sid not in READ_SIDS:
            self.stats["refused"] = self.stats.get("refused", 0) + 1
            raise Blocked(f"De eerste test is alleen-lezen: dienst {sid:02X} is geweigerd." if sid is not None
                          else "De eerste test is alleen-lezen: lege aanvraag geweigerd.")
        key = f"{sid:02X}"
        self.sent[key] = self.sent.get(key, 0) + 1
        return await self._ad.request(req)


# ---------------------------------------------------------------------------------------------------------------------------------
# redaction (pure)
VIN_RE = re.compile(r"(?<![A-Za-z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Za-z0-9])")
MAC_RE = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
IP_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?$")
GPS_KEY_RE = re.compile(r"(^|[._-])(gps|lat|lon|lng|latitude|longitude)([._-]|$)", re.I)
SECRET_KEYS = {"serial", "f18c"}


def mask_vin(vin: str | None) -> str | None:
    """Keep the manufacturer code (positions 1-3) and the model-year character (position 10); hide what identifies the car."""
    if not isinstance(vin, str) or not vin:
        return None
    if len(vin) != 17:
        return "*" * len(vin)
    return vin[:3] + "*" * 6 + vin[9] + "*" * 7


def _mask_serial(v: Any) -> Any:
    s = str(v)
    return ("*" * max(0, len(s) - 3)) + s[-3:] if len(s) > 3 else "***"


def _scrub_text(text: str, vin: str | None, home: str | None) -> str:
    if vin:
        text = text.replace(vin, mask_vin(vin) or "")
        for variant in (vin.encode("ascii", "ignore").hex(), vin.encode("ascii", "ignore").hex().upper()):
            text = text.replace(variant, "*" * len(variant))

    def vin_like(m: re.Match) -> str:
        s = m.group(0)
        return mask_vin(s) if (any(c.isdigit() for c in s) and any(c.isalpha() for c in s)) else s

    text = VIN_RE.sub(vin_like, text)
    text = MAC_RE.sub("**:**:**:**:**:**", text)
    if home:
        text = text.replace(home, "<home>")
    return text


def redact(obj: Any, vin: str | None = None, *, gps: bool = False, home: str | None = None, _depth: int = 0) -> Any:
    """Deep copy of `obj` that is safe to share: VIN masked (also hex-encoded and in free text), serials masked, MAC/IP hidden,
    home path hidden, location keys dropped unless `gps`."""
    if _depth > 12:
        return None
    if isinstance(obj, str):
        return _scrub_text(obj, vin, home)
    if isinstance(obj, dict):
        out: dict = {}
        for k, v in obj.items():
            ks = str(k)
            if not gps and GPS_KEY_RE.search(ks):
                continue
            if ks.lower() in SECRET_KEYS and v is not None:
                out[ks] = _mask_serial(v)
            elif ks.lower() == "address" and isinstance(v, str) and (IP_RE.match(v) or MAC_RE.search(v) or ":" in v):
                out[ks] = "<adres verborgen>"
            elif ks.lower() == "vin" and isinstance(v, str):
                out[ks] = mask_vin(v) if len(v) == 17 else _scrub_text(v, vin, home)
            else:
                out[ks] = redact(v, vin, gps=gps, home=home, _depth=_depth + 1)
        return out
    if isinstance(obj, (list, tuple, set)):
        return [redact(v, vin, gps=gps, home=home, _depth=_depth + 1) for v in obj]
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    return _scrub_text(str(obj), vin, home)


# ---------------------------------------------------------------------------------------------------------------------------------
# pure analysis
def _vals(samples: dict, col: str) -> list[float]:
    return [v for v in (samples.get(col) or []) if isinstance(v, (int, float)) and not isinstance(v, bool)]


def coverage(samples: dict, col: str) -> float:
    n = len(samples.get("t") or [])
    return round(len(_vals(samples, col)) / n, 3) if n else 0.0


def _fmt(v: float | None, d: int = 0, unit: str = "") -> str:
    if v is None:
        return "onbekend"
    s = f"{v:.{d}f}".replace(".", ",")
    return f"{s} {unit}".strip()


def _result(status: str, summary: str, evidence: list[str], data: dict | None = None, attention: bool = False) -> dict:
    assert status in STATUSES
    return {"status": status, "summary": summary, "evidence": evidence, "data": data or {}, "attention": attention}


def _stalled(rpm: list[float | None]) -> bool:
    """True when the engine ran (>= 3 ticks above 300 rpm) and later was at or below 100 rpm for >= 3 ticks in a row."""
    run = low = 0
    for v in rpm:
        if v is None:
            continue
        if v > 300:
            run += 1
            low = 0
        elif run >= 3 and v <= 100:
            low += 1
            if low >= 3:
                return True
    return False


def analyse_idle(samples: dict) -> dict:
    """Judge an idle recording. Ranges are 'indicatief' and only set `attention`; they never fail a step on their own."""
    n = len(samples.get("t") or [])
    dur = (samples["t"][-1] - samples["t"][0]) if n > 1 else 0.0
    ev: list[str] = [f"{n} metingen in {_fmt(dur, 0, 's')}."]
    rpm = _vals(samples, "rpm")
    cov = {c: coverage(samples, c) for c in ("rpm", "speed", "coolant", "volt", "load", "stft", "ltft") if c in samples}
    data: dict = {"ticks": n, "seconds": round(dur, 1), "coverage": cov}
    if not n or not rpm:
        return _result("mislukt", "Geen toerental ontvangen.", ev + ["Er kwam geen toerental binnen: de OBD-waarden worden niet gelezen."], data)
    running = [r for r in rpm if r > 300]
    if len(running) < 0.5 * len(rpm) and not _stalled(samples.get("rpm") or []):
        return _result("onbekend", "De motor draaide niet (of nauwelijks).",
                       ev + [f"Toerental hoogstens {_fmt(max(rpm), 0, 'tpm')}; een stationair-oordeel is zo niet mogelijk. Start de motor en herhaal."], data)
    speed = _vals(samples, "speed")
    if speed and max(speed) > 3:
        return _result("onbekend", "De auto reed tijdens de stationair-test.",
                       ev + [f"Snelheid tot {_fmt(max(speed), 0, 'km/u')} gezien. Herhaal met stilstaande auto."], data)
    attention = False
    status = "geslaagd"
    summary = "Stationair gelogd; waarden binnen komen."
    med = statistics.median(running)
    sd = statistics.pstdev(running) if len(running) > 1 else 0.0
    data["rpm"] = {"median": round(med, 1), "min": min(running), "max": max(running), "sd": round(sd, 1)}
    ev.append(f"Toerental: mediaan {_fmt(med, 0, 'tpm')}, bereik {_fmt(min(running), 0)} tot {_fmt(max(running), 0)}, spreiding {_fmt(sd, 0, 'tpm')}.")
    if _stalled(samples.get("rpm") or []):
        return _result("mislukt", "De motor sloeg af tijdens de test.", ev + ["Het toerental viel terug naar bijna nul nadat de motor liep."], data)
    if cov.get("rpm", 0) < 0.8:
        status, attention = "onbekend", True
        summary = "Te veel gaten in het toerental om te oordelen."
        ev.append(f"Toerental was maar in {cov['rpm'] * 100:.0f}% van de metingen aanwezig (minimaal 80% nodig).")
    if not (500 <= med <= 1200):
        attention = True
        ev.append("Let op (indicatief): het mediane stationaire toerental ligt buiten 500-1200 tpm; dat is een algemene richtlijn, geen merkgrens.")
    if sd > 100:
        attention = True
        ev.append("Let op (indicatief): het toerental schommelt meer dan 100 tpm (standaarddeviatie).")
    cool = _vals(samples, "coolant")
    if len(cool) >= 2:
        ev.append(f"Koelvloeistof: {_fmt(cool[0], 0)} naar {_fmt(cool[-1], 0, '°C')}.")
        data["coolant"] = {"start": cool[0], "end": cool[-1]}
    volt = _vals(samples, "volt")
    if volt:
        vm = statistics.median(volt)
        data["volt"] = {"median": round(vm, 2), "min": min(volt)}
        ev.append(f"Accu: mediaan {_fmt(vm, 1, 'V')}, laagste {_fmt(min(volt), 1, 'V')}.")
        if vm < 12.8:
            attention = True
            ev.append("Let op (indicatief): bij draaiende motor is de spanning laag (onder 12,8 V); laat de lader/accu controleren als dit blijft.")
    for c, label in (("stft", "kortetermijncorrectie"), ("ltft", "langetermijncorrectie")):
        v = _vals(samples, c)
        if v:
            m = statistics.fmean(v)
            data[c] = {"mean": round(m, 2)}
            ev.append(f"Brandstof-{label}: gemiddeld {_fmt(m, 1, '%')}.")
            if abs(m) > 10:
                attention = True
                ev.append(f"Let op (indicatief): {label} wijkt gemiddeld meer dan 10% af.")
    missing = [COLUMN_LABELS[c] for c in ("coolant", "volt", "load") if c in samples and coverage(samples, c) == 0.0]
    if missing:
        ev.append("Niet ontvangen: " + ", ".join(missing) + " (onbekend, geen fout).")
        data["missing"] = missing
    return _result(status, summary, ev, data, attention)


def analyse_drive(samples: dict, min_cover: float = 0.8) -> dict:
    n = len(samples.get("t") or [])
    dur = (samples["t"][-1] - samples["t"][0]) if n > 1 else 0.0
    ev = [f"{n} metingen in {_fmt(dur, 0, 's')}."]
    cov = {c: coverage(samples, c) for c in samples if c != "t"}
    data: dict = {"ticks": n, "seconds": round(dur, 1), "coverage": {c: v for c, v in cov.items() if v > 0}}
    speed, rpm = _vals(samples, "speed"), _vals(samples, "rpm")
    if not n or not speed or not rpm:
        return _result("mislukt", "Geen snelheid en/of toerental ontvangen.",
                       ev + ["Zonder snelheid en toerental is een rit niet te beoordelen: de OBD-waarden komen niet binnen."], data)
    vmax = max(speed)
    data["speed_max"] = vmax
    ev.append(f"Snelheid tot {_fmt(vmax, 0, 'km/u')}, toerental tot {_fmt(max(rpm), 0, 'tpm')}.")
    if vmax < 10:
        return _result("onbekend", "De auto reed (nauwelijks) tijdens de rit-log.", ev + ["Rijd een stuk en herhaal; stilstaand valt er niets te beoordelen."], data)
    attention = False
    status, summary = "geslaagd", "Rit gelogd; waarden komen binnen."
    for c in ("rpm", "speed"):
        if cov.get(c, 0) < min_cover:
            status, attention = "onbekend", True
            summary = "Te veel gaten in snelheid of toerental."
            ev.append(f"{COLUMN_LABELS[c]} was maar in {cov.get(c, 0) * 100:.0f}% van de metingen aanwezig (minimaal {min_cover * 100:.0f}% nodig).")
    useful = {c: cov[c] for c in ("load", "map", "boost", "iat", "coolant", "advance", "stft", "ltft", "lambda_cmd", "torque", "oil", "gear", "pedal", "throttle")
              if cov.get(c, 0) > 0}
    if useful:
        ev.append("Ontvangen voor Tunen: " + ", ".join(f"{COLUMN_LABELS[c]} ({v * 100:.0f}%)" for c, v in useful.items()) + ".")
    absent = [COLUMN_LABELS[c] for c in ("load", "map", "iat", "advance", "lambda_cmd") if c in samples and cov.get(c, 0) == 0.0]
    if absent:
        ev.append("Niet ontvangen (onbekend, de auto geeft ze niet of AutoCAN vroeg ze niet): " + ", ".join(absent) + ".")
        data["absent"] = absent
    gears = {v for v in _vals(samples, "gear") if v > 0}
    if gears:
        data["gears_seen"] = sorted(int(g) for g in gears)
        ev.append(f"Versnellingen gezien (schatting): {', '.join(str(int(g)) for g in sorted(gears))}.")
    return _result(status, summary, ev, data, attention)


def samples_to_log(samples: dict, name: str = "eerste-test") -> Log:
    t0 = samples["t"][0] if samples.get("t") else 0.0
    t = [round(x - t0, 3) for x in samples.get("t") or []]
    cols = {c: list(v) for c, v in samples.items() if c != "t" and any(x is not None for x in v)}
    return Log.from_columns(t, cols, name=name)


def analyse_health(drive: dict | None, idle: dict | None, self_checks: list[str], self_bad: bool, sent: dict[str, int]) -> dict:
    """Health = the existing log analysis (tune/datalog.analyse) on the drive (or idle) samples + checks of AutoCAN itself."""
    ev: list[str] = []
    data: dict = {"sent_services": dict(sent), "writes_sent": 0}
    src, label = (drive, "rit") if drive and len(drive.get("t") or []) > 5 else (idle, "stationair") if idle and len(idle.get("t") or []) > 5 else (None, "")
    verdict = "onbekend"
    attention = False
    if src is None:
        ev.append("Nog geen rit- of stationair-log: de gezondheidsanalyse heeft data nodig. Doe eerst een van die stappen.")
    else:
        try:
            lg = samples_to_log(src, f"eerste-test-{label}")
            h = analyse(lg)
            verdict = h.verdict
            data["wot_windows"] = h.wot_windows
            ev.append(f"Analyse op de {label}-log: oordeel '{h.verdict}'. {h.summary_nl}".strip())
            for f in h.findings[:12]:
                ev.append(f"[{f.level}] {f.text}" + (f" ({f.basis})" if f.basis else ""))
            if h.wot_windows == 0:
                ev.append("Er is geen vol-gas-trek herkend; dat is niet gevraagd. Voor een volledig motoroordeel is er een trek nodig.")
        except Exception as e:  # noqa: BLE001 - an analysis crash is reported, not hidden
            log.exception("firsttest: analyse faalde")
            ev.append(f"De analyse kon niet draaien: {type(e).__name__}.")
    ev.extend(self_checks)
    if sent:
        ev.append("Verstuurde diensten (hex): " + ", ".join(f"{k} x{v}" for k, v in sorted(sent.items())) + ". Dat zijn alleen leesdiensten.")
    if verdict == "stop" or self_bad:
        return _result("mislukt", "Er is iets dat aandacht vraagt voor je verder gaat." if verdict == "stop" else "AutoCAN meldt een eigen probleem.", ev, data, True)
    if verdict == "goed":
        return _result("geslaagd", "Geen bijzonderheden in de log.", ev, data, False)
    attention = verdict == "let_op"
    return _result("onbekend", "Nog niet te beoordelen." if verdict == "onbekend" else "Er zijn aandachtspunten; zie de bewijsregels.", ev, data, attention)


def overall(results: dict[str, dict]) -> dict:
    counts = {s: 0 for s in STATUSES}
    for r in results.values():
        counts[r["status"]] += 1
    missing = [s for s in STEP_IDS if s not in results]
    if counts["mislukt"]:
        verdict = "mislukt"
    elif missing:
        verdict = "onvolledig"
    elif counts["onbekend"]:
        verdict = "onbekend"
    else:
        verdict = "geslaagd"
    return {"verdict": verdict, "counts": counts, "not_done": missing,
            "attention": [s for s, r in results.items() if r.get("attention")]}


# ---------------------------------------------------------------------------------------------------------------------------------
# report (pure)
def build_report(run: dict, *, gps: bool = False, home: str | None = None, version: str | None = None) -> dict:
    """Redacted JSON + markdown for a run. `run` is the in-memory run (it may contain the raw VIN)."""
    vin = run.get("vin")
    steps = []
    for s in STEPS:
        r = run["results"].get(s["id"])
        steps.append({"id": s["id"], "title": s["title"], "status": r["status"] if r else "niet_gedaan",
                      "summary": r["summary"] if r else "Deze stap is niet uitgevoerd.", "attention": bool(r and r.get("attention")),
                      "evidence": list(r["evidence"]) if r else [], "data": r["data"] if r else {},
                      "seconds": r.get("seconds") if r else None})
    ov = overall(run["results"])
    doc = {
        "schema": SCHEMA, "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "run": run["id"],
        "label": run.get("label") or "", "autocan_version": version, "redacted": True, "location_included": bool(gps and run.get("gps_opt_in")),
        "simulator": bool(run.get("simulator")), "overall": ov, "steps": steps,
        "vehicle": run.get("vehicle") or {}, "adapter": (run["results"].get("adapter") or {}).get("data", {}).get("adapter"),
        "bus_requests": {"sent_services_hex": dict(run.get("sent") or {}), "refused": run.get("refused", 0),
                         "writes_sent": 0, "note_nl": "Alleen leesdiensten verstuurd; elke andere dienst wordt geweigerd. De standaardscan van AutoCAN "
                                                                  "(alleen-lezen, V2) zit niet in deze telling."},
        "notes_nl": list(NOTES_NL) + ([] if not run.get("simulator") else
                                      ["Dit rapport komt van de SIMULATOR. Het bewijst niets over een echte auto."]),
        "tested_on_real_car": False if run.get("simulator") else "onbekend",
    }
    if run.get("gps_opt_in") and gps:
        doc["gps"] = run.get("gps") or {"onbekend": "Geen locatiebron beschikbaar in AutoCAN."}
    doc = redact(doc, vin, gps=bool(gps and run.get("gps_opt_in")), home=home)
    return {"json": doc, "markdown": to_markdown(doc)}


def to_markdown(doc: dict) -> str:
    ov = doc["overall"]
    lines = [f"# AutoCAN eerste test ({doc['run']})", "",
             f"- Gemaakt: {doc['generated']}", f"- AutoCAN: {doc.get('autocan_version') or 'onbekend'}",
             f"- Simulator: {'ja (zegt niets over een echte auto)' if doc['simulator'] else 'nee'}",
             f"- Eindoordeel: **{ov['verdict'].upper()}** (geslaagd {ov['counts']['geslaagd']}, mislukt {ov['counts']['mislukt']}, "
             f"onbekend {ov['counts']['onbekend']}; niet gedaan: {', '.join(ov['not_done']) or 'geen'})"]
    v = doc.get("vehicle") or {}
    if v:
        lines.append("- Auto: " + ", ".join(f"{k} {val}" for k, val in v.items() if val not in (None, "")))
    a = doc.get("adapter") or {}
    if a:
        lines.append(f"- Adapter: {a.get('name', 'onbekend')} ({a.get('kind', '?')}, firmware {a.get('firmware') or 'onbekend'})")
    br = doc["bus_requests"]
    lines += [f"- Verstuurde diensten: {', '.join(f'{k} x{n}' for k, n in sorted(br['sent_services_hex'].items())) or 'geen'}; "
              f"geschreven naar de auto: {br['writes_sent']}", "", "## Stappen", "", "| Stap | Uitkomst | Samenvatting |", "|---|---|---|"]
    for s in doc["steps"]:
        flag = " (aandacht)" if s["attention"] else ""
        lines.append(f"| {s['title']} | {s['status'].upper()}{flag} | {s['summary'].replace('|', '/')} |")
    for s in doc["steps"]:
        if s["evidence"]:
            lines += ["", f"### {s['title']} - {s['status']}", ""] + [f"- {e}" for e in s["evidence"]]
    lines += ["", "## Eerlijke grenzen", ""] + [f"- {n}" for n in doc["notes_nl"]]
    lines += ["", "Stuur dit bestand (of de JSON) naar de ontwikkelaar. Het chassisnummer is afgeschermd; er staat geen locatie in "
              "tenzij je die zelf aanzette."]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------------------------------------------
# helpers on the session
def find_ecu(ecus: list[dict], kind: str) -> dict | None:
    """ECM or TCM from a scan: by conventional address first (7E0/7E1, or 29-bit source 0x10/0x18), then by reported name."""
    want = {"ecm": (0x7E0, 0x10, ("ecm", "motor", "engine")), "tcm": (0x7E1, 0x18, ("tcm", "versnellingsbak", "transmission", "gearbox"))}[kind]
    for e in ecus or []:
        tx = e.get("tx_id")
        if isinstance(tx, int) and not isinstance(tx, bool):
            if tx == want[0] or (tx > 0x7FF and (tx >> 8) & 0xFF == want[1] and tx & 0xFF == 0xF1):
                return e
    for e in ecus or []:
        name = str(e.get("name") or "").lower()
        if any(w in name for w in want[2]):
            return e
    return None


def parse_dids(raw: Any) -> list[int]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise FirstTestError(_t("'dids' moet een lijst zijn, bv. [\"F190\", \"1A2B\"]."))
    out: list[int] = []
    for d in raw:
        m = DID_RE.match(d.strip()) if isinstance(d, str) else None
        if m is None:
            raise FirstTestError(_t("Ongeldig DID '{d}': vier hex-tekens, bv. F190.", d=d))
        v = int(m.group(2), 16)
        if v not in out:
            out.append(v)
    if len(out) > MAX_DIDS:
        raise FirstTestError(_t("Hoogstens {MAX_DIDS} DID's per keer.", MAX_DIDS=MAX_DIDS))
    return out


def _clamp(v: Any, lo: float, hi: float, default: float, name: str) -> float:
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise FirstTestError(_t("{name} moet tussen {lo} en {hi} liggen.", name=name, lo=format(lo, "g"), hi=format(hi, "g")))
    return float(v)


# tune-relevant standard PIDs: (pid, column key in datalog, Dutch name, required)
TUNE_PIDS: tuple[tuple[int, str, bool], ...] = (
    (0x0C, "rpm", True), (0x0D, "speed", True), (0x05, "coolant", True), (0x04, "load", False), (0x0B, "map", False),
    (0x33, "baro", False), (0x0F, "iat", False), (0x0E, "advance", False), (0x06, "stft", False), (0x07, "ltft", False),
    (0x44, "lambda_cmd", False), (0x62, "torque", False), (0x10, "maf", False), (0x5C, "oil", False), (0x11, "throttle", False),
    (0x42, "volt", False),
)
POLL_PIDS = [0x0C, 0x0D, 0x05, 0x04, 0x0B, 0x33, 0x0F, 0x0E, 0x06, 0x07, 0x44, 0x62, 0x5C, 0x11, 0x42, 0x49, 0x5E, 0x63]


class FirstTest:
    """Owns the runs (in memory) and the saved reports (<home>/tune/firsttest/). The raw data of a run never leaves memory unredacted."""

    def __init__(self, session: Any = None, mgr: Any = None, home: Path | None = None, *,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, clock: Callable[[], float] = time.time,
                 limits: dict | None = None):
        self.session = session
        self.mgr = mgr
        self.home = Path(home) if home is not None else Path(getattr(mgr, "home", None) or getattr(session, "home", None) or paths.home())
        self._sleep = sleep
        self._clock = clock
        # (min, max, default) seconds; tests may lower the minimum
        self.limits = {"idle_s": (30.0, 600.0, 120.0), "drive_s": (60.0, 1800.0, 300.0), "bus_s": (0.5, 10.0, 2.0)}
        if limits:
            self.limits.update(limits)
        self.runs: dict[str, dict] = {}
        self._task: asyncio.Task | None = None
        self._task_run: str | None = None

    # ---- paths / saved reports
    @property
    def dir(self) -> Path:
        return self.home / "tune" / "firsttest"

    def status(self) -> dict:
        return {"steps": [dict(s) for s in STEPS], "notes_nl": NOTES_NL, "read_sids_hex": [f"{s:02X}" for s in sorted(READ_SIDS)],
                "limits": {k: {"min": v[0], "max": v[1], "default": v[2]} for k, v in self.limits.items()},
                "runs": [self._brief(r) for r in self.runs.values()], "saved": self.list_saved(),
                "busy": self._task is not None and not self._task.done(),
                "connected": self._connected()}

    def _connected(self) -> bool:
        try:
            return self.session is not None and self.session.conn.connected_adapter() is not None
        except Exception:  # noqa: BLE001
            return False

    # ---- runs
    def new_run(self, body: dict, *, author: str = "mens") -> dict:
        body = body if isinstance(body, dict) else {}
        label = str(body.get("label") or "")[:80]
        gps = body.get("include_gps", False)
        if not isinstance(gps, bool):
            raise FirstTestError(_t("'include_gps' is true of false."))
        rid = "ft_" + uuid.uuid4().hex[:12]
        sim = False
        try:
            ad = self.session.conn.connected_adapter() if self.session is not None else None
            sim = bool(ad is not None and ad.info is not None and ad.info.kind == "simulator")
        except Exception:  # noqa: BLE001
            pass
        run = {"id": rid, "label": label, "by": author, "created": self._clock(), "gps_opt_in": gps, "results": {}, "sent": {}, "refused": 0,
               "vin": None, "vehicle": {}, "simulator": sim, "current": None, "samples": {}, "gps": None}
        self.runs[rid] = run
        while len(self.runs) > MAX_RUNS:
            self.runs.pop(next(iter(self.runs)))
        return self._public(run)

    def _run(self, rid: str) -> dict:
        r = self.runs.get(rid) if isinstance(rid, str) and RUN_RE.match(rid) else None
        if r is None:
            raise NotFound(_t("Deze eerste test bestaat niet (meer)."))
        return r

    def _brief(self, r: dict) -> dict:
        ov = overall(r["results"])
        return {"id": r["id"], "label": r["label"], "created": r["created"], "simulator": r["simulator"], "by": r["by"],
                "done": [s for s in STEP_IDS if s in r["results"]], "verdict": ov["verdict"], "current": r["current"]}

    def _public(self, r: dict) -> dict:
        """What leaves the process: always redacted (never the raw VIN, never a location)."""
        view = {**self._brief(r), "location_opt_in": r["gps_opt_in"], "overall": overall(r["results"]),
                "results": r["results"], "vehicle": r["vehicle"], "sent_services_hex": dict(r["sent"])}
        return redact(view, r.get("vin"), home=str(self.home))

    def get_run(self, rid: str) -> dict:
        return self._public(self._run(rid))

    def list_runs(self) -> dict:
        return {"items": [self._brief(r) for r in self.runs.values()]}

    def cancel(self, rid: str) -> dict:
        self._run(rid)
        if self._task is not None and not self._task.done() and self._task_run == rid:
            self._task.cancel()
            return {"cancelled": True}
        return {"cancelled": False}

    # ---- steps
    def start_step(self, rid: str, step: str, body: dict | None = None, *, author: str = "mens") -> dict:
        run = self._run(rid)
        if step not in STEP_IDS:
            raise NotFound(_t("Deze stap bestaat niet."))
        body = body if isinstance(body, dict) else {}
        if self._task is not None and not self._task.done():
            raise Busy(_t("Er loopt al een stap van de eerste test. Wacht tot die klaar is of annuleer hem."))
        if self.session is None:
            raise Unsupported(_t("Er is geen sessie."))
        opts = self._validate(step, body)
        run["current"] = {"step": step, "started": self._clock(), "elapsed_s": 0.0, "total_s": opts.get("seconds")}
        self._task = asyncio.create_task(self._execute(run, step, opts, author), name=f"firsttest-{rid}-{step}")
        self._task_run = rid

        def done(_t: asyncio.Task, run: dict = run, step: str = step, author: str = author) -> None:
            if step not in run["results"]:           # cancelled before the step even started
                res = _result("onbekend", "Afgebroken door de gebruiker.", ["De stap is gestopt voor hij klaar was."])
                res.update(cancelled=True, seconds=0.0, by=author)
                run["results"][step] = res
            run["current"] = None
        self._task.add_done_callback(done)
        return {"run": rid, "step": step, "state": "bezig", "note_nl": "Alleen-lezen. Volg de voortgang via de eerste-test-run."}

    async def wait(self) -> None:
        """Wait for the running step (used by tests and callers that want the result)."""
        t = self._task
        if t is not None:
            try:
                await t
            except asyncio.CancelledError:
                pass

    def _validate(self, step: str, body: dict) -> dict:
        o: dict = {}
        if step == "buses":
            o["window"] = _clamp(body.get("window_s"), *self.limits["bus_s"][:2], self.limits["bus_s"][2], "window_s")
            ab = body.get("autobaud", True)
            if not isinstance(ab, bool):
                raise FirstTestError(_t("'autobaud' is true of false."))
            o["autobaud"] = ab
        elif step == "idle_log":
            o["seconds"] = _clamp(body.get("seconds"), *self.limits["idle_s"][:2], self.limits["idle_s"][2], "seconds")
        elif step == "drive_log":
            o["seconds"] = _clamp(body.get("seconds"), *self.limits["drive_s"][:2], self.limits["drive_s"][2], "seconds")
        elif step == "mfr_dids":
            o["dids"] = parse_dids(body.get("dids"))
            o["ecu"] = body.get("ecu") if isinstance(body.get("ecu"), str) else None
            o["use_logconfig"] = bool(body.get("use_logconfig", True))
        return o

    async def _execute(self, run: dict, step: str, opts: dict, author: str) -> None:
        t0 = self._clock()
        fn = getattr(self, f"_step_{step}")
        opts = {**opts, "_author": author}
        try:
            res = await fn(run, opts)
        except asyncio.CancelledError:
            res = _result("onbekend", "Afgebroken door de gebruiker.", ["De stap is gestopt voor hij klaar was."], {}, False)
            res["cancelled"] = True
        except NotConnected:
            res = _result("onbekend", "Niet verbonden.", ["Er is geen adapter verbonden. Verbind eerst met de adapter."])
        except Blocked as e:
            res = _result("onbekend", "Geweigerd door de veiligheidsregels.", [str(e)])
        except (AdapterError, Unsupported, BadRequest) as e:
            res = _result("mislukt", "De stap kon niet uitgevoerd worden.", [str(e)])
        except Exception as e:  # noqa: BLE001 - never leave a run hanging; report the crash class, details go to the log
            log.exception("firsttest: stap %s crashte", step)
            res = _result("mislukt", "Onverwachte fout in de test zelf.", [f"{type(e).__name__}: dit is een fout in AutoCAN, geen oordeel over de auto."])
        res["seconds"] = round(self._clock() - t0, 1)
        res["by"] = author
        run["results"][step] = res
        run["current"] = None

    # ---- shared read helpers
    def _ro(self, run: dict) -> ReadOnlyAdapter:
        ad = self.session._diag()
        ro = ReadOnlyAdapter(ad, run["sent"], run)
        return ro

    def _estop(self) -> None:
        g = getattr(self.session, "guard", None)
        if g is not None and getattr(g, "estop", False):
            raise Blocked(_t("De noodstop staat aan: pas na vrijgeven kan er weer gelezen worden."))

    def _refuse_while_writing(self) -> None:
        f = getattr(self.mgr, "_refuse_while_writing", None)
        if callable(f):
            f()

    async def _ensure_scan(self, run: dict) -> dict:
        s = self.session
        if s.vehicle is None:
            job = s.start_scan(False)
            for _ in range(600):
                j = s.job(job["id"])
                if j["state"] != "running":
                    break
                await self._sleep(0.2)
            else:
                raise AdapterError(_t("De scan duurde te lang."))
            if j["state"] != "done":
                raise AdapterError("De scan lukte niet: " + str(j.get("error") or j["state"]))
        v = s.vehicle or {}
        if v.get("vin"):
            run["vin"] = v["vin"]
        vi = v.get("vin_info") or {}
        run["vehicle"] = {"vin": v.get("vin"), "make": vi.get("manufacturer"), "model": vi.get("model"), "model_year": vi.get("model_year"),
                          "protocol": v.get("protocol")}
        return v

    async def _collect(self, run: dict, seconds: float, cols: list[str] | None = None) -> dict:
        """Sample the signal bus at 2 Hz for `seconds`; returns {"t": [...], col: [...]}. Reads nothing from the car by itself."""
        cols = cols or list(COLUMN_KEYS)
        bus = self.session.bus
        out: dict[str, list] = {"t": [], **{c: [] for c in cols}}
        t_start = self._clock()
        total = seconds
        while True:
            now = self._clock()
            out["t"].append(now)
            for c in cols:
                val = bus.fresh(COLUMN_KEYS[c], max_age=3.0, now=now)
                out[c].append(float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None)
            elapsed = now - t_start
            if run.get("current"):
                run["current"]["elapsed_s"] = round(elapsed, 1)
                run["current"]["total_s"] = total
            if elapsed >= seconds:
                break
            await self._sleep(min(SAMPLE_PERIOD_S, max(0.01, seconds - elapsed)))
        return out

    async def _with_polling(self, run: dict, coro_fn: Callable[[], Awaitable[Any]]) -> Any:
        """Make sure the standard values are polled while `coro_fn` samples; only stop what we started ourselves."""
        s = self.session
        started = False
        if not (s.live_status().get("running")):
            sup = s.supported_pid_set()
            pids = [p for p in POLL_PIDS if (not sup or p in sup)] or [0x0C, 0x0D]
            fast = [p for p in (0x0D, 0x0C) if p in pids]
            await s.live_start({"pids": pids, "fast": fast})
            started = True
        try:
            return await coro_fn()
        finally:
            if started:
                try:
                    await s.live_stop()
                except Exception:  # noqa: BLE001
                    log.exception("firsttest: live stoppen faalde")

    def _gps_snapshot(self, run: dict) -> None:
        if not run.get("gps_opt_in"):
            return
        snap = {k: v for k, v in self.session.bus.snapshot().items() if GPS_KEY_RE.search(k)}
        if snap:
            run["gps"] = {k: {"v": round(v["v"], 2) if isinstance(v.get("v"), float) else v.get("v")} for k, v in snap.items()}

    # ---- steps
    async def _step_adapter(self, run: dict, _o: dict) -> dict:
        s = self.session
        ad = s.conn.connected_adapter()
        if ad is None or ad.info is None:
            return _result("mislukt", "Geen adapter verbonden.", ["Verbind eerst met de adapter (Verbinden-scherm)."])
        info = ad.info
        caps = sorted(c.value for c in info.capabilities)
        ev = [f"Adapter: {info.name} (soort {info.kind}, transport {info.transport}).", f"Firmware: {info.firmware or 'onbekend'}.",
              "Kan: " + (", ".join(caps) or "onbekend") + "."]
        data = {"adapter": {"name": info.name, "kind": info.kind, "transport": info.transport, "address": info.address,
                            "firmware": info.firmware, "protocol": info.protocol, "capabilities": caps,
                            "buses": [b.to_json() for b in info.buses]}}
        attention = False
        if info.kind == "simulator":
            ev.append("Dit is de SIMULATOR: de uitkomsten zeggen niets over een echte auto.")
            attention = True
        status = "geslaagd"
        summary = "Adapter verbonden en kan diagnose."
        if Capability.DIAG not in info.capabilities:
            status, summary = "mislukt", "Deze adapter kan geen diagnose doen."
        if info.buses:
            ev.append("Kanalen: " + ", ".join(f"{b.index}={b.name} {('%d bit/s' % b.bitrate) if b.bitrate else 'bitrate onbekend'}" for b in info.buses) + ".")
        if Capability.SNIFF not in info.capabilities:
            ev.append("Kan niet meeluisteren: de bus-stap kan de bitrate dan niet meten (onbekend).")
        volt = None
        if ad.has(Capability.BATTERY):
            try:
                volt = await ad.battery_voltage()
            except AdapterError as e:
                ev.append(f"Accu lezen mislukte: {e}")
        if volt is None:
            sig = s.bus.fresh("afgeleid.accu", max_age=30.0)
            volt = float(sig) if isinstance(sig, (int, float)) else None
        if volt is not None:
            data["battery_v"] = round(float(volt), 2)
            ev.append(f"Accu: {_fmt(float(volt), 1, 'V')}.")
            if volt < 11.8:
                attention = True
                ev.append("Let op (indicatief): accu laag; laad de accu voor een test.")
        else:
            ev.append("Accu: onbekend (de adapter meet de spanning niet en er is geen waarde binnen).")
        return _result(status, summary, ev, data, attention)

    async def _step_buses(self, run: dict, o: dict) -> dict:
        s = self.session
        ad = s.conn.require()
        info = ad.info
        if Capability.SNIFF not in info.capabilities:
            return _result("onbekend", "Deze adapter kan niet meeluisteren.",
                           [f"Bitrate per kanaal is niet te meten met {info.name}. Protocol volgens de adapter: {info.protocol or 'onbekend'}."],
                           {"buses": []})
        window = o["window"]
        was_running = bool(s.monitor_running)
        per_bus: list[dict] = []
        results: dict[int, dict] = {}

        def rows_for(table: dict, idx: int) -> dict:
            rows = [r for r in table.get("rows", []) if r.get("bus") == idx]
            return {"frames": sum(int(r.get("count") or 0) for r in rows), "ids": len(rows)}

        if was_running:
            before = s.monitor_table()
            await self._sleep(window)
            after = s.monitor_table()
            for b in info.buses or []:
                a, bf = rows_for(after, b.index), rows_for(before, b.index)
                results[b.index] = {"frames": max(0, a["frames"] - bf["frames"]), "ids": a["ids"]}
        else:
            for b in info.buses or []:
                await s.monitor_start({"bus": b.index})
                s.monitor_clear()
                try:
                    await self._sleep(window)
                    results[b.index] = rows_for(s.monitor_table(), b.index)
                finally:
                    await s.monitor_stop()
        ev: list[str] = []
        good = bad = 0
        for b in info.buses or []:
            r = results.get(b.index, {"frames": 0, "ids": 0})
            entry = {"bus": b.index, "name": b.name, "configured_bitrate": b.bitrate, "listen_only": b.listen_only,
                     "frames": r["frames"], "ids": r["ids"], "detected_bitrate": None, "trials": []}
            if r["frames"] > 0:
                entry["detected_bitrate"] = b.bitrate
                entry["how"] = "verkeer gezien op de ingestelde bitrate"
                good += 1
                ev.append(f"Kanaal {b.index} ({b.name}): {r['frames']} berichten, {r['ids']} verschillende id's op {b.bitrate or 'onbekende'} bit/s.")
            else:
                if o["autobaud"] and Capability.SET_BITRATE in info.capabilities and not was_running and b.bitrate:
                    found = await self._autobaud(b, window, entry)
                    if found:
                        entry["detected_bitrate"] = found
                        entry["how"] = "gevonden met een luister-proef; vorige instelling is hersteld"
                        good += 1
                        ev.append(f"Kanaal {b.index} ({b.name}): stil op {b.bitrate} bit/s, wel verkeer op {found} bit/s (ingestelde waarde hersteld).")
                        per_bus.append(entry)
                        continue
                bad += 1
                ev.append(f"Kanaal {b.index} ({b.name}): geen verkeer in {window:g} s op {b.bitrate or 'onbekende'} bit/s. Contact uit, niets aangesloten "
                          "of verkeerde bitrate: dat is hieruit niet te onderscheiden (onbekend).")
            per_bus.append(entry)
        if not per_bus:
            return _result("onbekend", "De adapter meldt geen kanalen.", ["Geen kanalen om te meten."], {"buses": []})
        if good and not bad:
            status, summary = "geslaagd", f"Op alle {good} kanalen verkeer gezien."
        elif good:
            status, summary = "onbekend", f"Verkeer op {good} van {good + bad} kanalen; de rest is stil."
        else:
            status, summary = "onbekend", "Op geen enkel kanaal verkeer gezien."
        ev.append("Foutframes en het ontbreken van bevestiging worden niet gemeten: een stil kanaal blijft 'onbekend'.")
        return _result(status, summary, ev, {"buses": per_bus, "monitor_was_running": was_running}, attention=bool(bad))

    async def _autobaud(self, b: Any, window: float, entry: dict) -> int | None:
        """Listen-only trial of common bitrates on one bus; always restores the previous bitrate and listen-only flag."""
        s = self.session
        ad = s.conn.require()
        orig_rate, orig_lo = b.bitrate, b.listen_only
        found: int | None = None
        try:
            for rate in (500000, 250000, 125000, 1000000):
                if rate == orig_rate:
                    continue
                await ad.configure_bus(b.index, bitrate=rate, listen_only=True)
                await s.monitor_start({"bus": b.index})
                s.monitor_clear()
                try:
                    await self._sleep(window)
                    rows = [r for r in s.monitor_table().get("rows", []) if r.get("bus") == b.index]
                finally:
                    await s.monitor_stop()
                frames = sum(int(r.get("count") or 0) for r in rows)
                entry["trials"].append({"bitrate": rate, "frames": frames})
                if frames > 0:
                    found = rate
                    break
        finally:
            try:
                await ad.configure_bus(b.index, bitrate=orig_rate, listen_only=orig_lo)
            except AdapterError:
                log.exception("firsttest: bitrate herstellen faalde")
        return found

    async def _step_sgw(self, run: dict, _o: dict) -> dict:
        st = self.session.sgw.status()
        det = st.get("detected") or {}
        eff = st.get("effective") or det.get("state") or "onbekend"
        ev = [f"Gedetecteerd: {det.get('state', 'onbekend')}; ingesteld: {st.get('setting')}; geldt nu: {eff}."]
        ev += [str(e) for e in (det.get("evidence") or [])[:6]]
        ev += [str(e) for e in (st.get("effects") or [])[:4]]
        data = {"detected": det.get("state"), "setting": st.get("setting"), "effective": eff}
        if eff in ("omzeild", "afwezig", "ongefilterd"):
            return _result("geslaagd", f"Gateway: {eff}; lezen en meeluisteren zijn mogelijk.", ev, data)
        if eff == "aanwezig":
            ev.append("Een actieve gateway laat lezen meestal toe maar weigert schrijven. AutoCAN omzeilt de gateway nooit.")
            return _result("onbekend", "Gateway aanwezig: lezen kan werken, bewerken niet.", ev, data, True)
        return _result("onbekend", "Niet te zeggen of er een gateway is.",
                       ev + ["Leg het zelf vast bij Instellingen als je het weet (omzeild, aanwezig, afwezig)."], data)

    async def _step_ecus(self, run: dict, _o: dict) -> dict:
        self._estop()
        v = await self._ensure_scan(run)
        ecus = v.get("ecus") or []
        ro = self._ro(run)
        ev: list[str] = [f"{len(ecus)} computers gevonden in de scan (alleen-lezen scan)."]
        data: dict = {"ecus": {}, "count": len(ecus)}
        statuses: dict[str, str] = {}
        for kind, label in (("ecm", "Motor (ECM)"), ("tcm", "Versnellingsbak (TCM)")):
            e = find_ecu(ecus, kind)
            if e is None:
                statuses[kind] = "onbekend" if kind == "tcm" else "mislukt"
                ev.append(f"{label}: niet gevonden in de scan." + (" Niet elke auto heeft een aparte bakcomputer op OBD (onbekend)." if kind == "tcm" else ""))
                data["ecus"][kind] = None
                continue
            entry: dict = {"key": e.get("key"), "name": e.get("name"), "tx_id": e.get("tx_id"), "rx_id": e.get("rx_id"), "extended": bool(e.get("extended")),
                           "bus": e.get("bus"), "supported_pid_count": len(e.get("supported_pids") or []),
                           "obd_identification": [{"did": i.get("did"), "name": i.get("name"), "value": i.get("value")} for i in e.get("identification") or []]}
            ev.append(f"{label}: adres {e.get('tx_id'):X}, {len(e.get('supported_pids') or [])} standaardwaarden." if isinstance(e.get("tx_id"), int)
                      else f"{label}: adres onbekend.")
            for i in entry["obd_identification"]:
                ev.append(f"  {i['name']}: {i['value']}")
            got = False
            tx = e.get("tx_id")
            if isinstance(tx, int) and not isinstance(tx, bool) and tx not in (0x7DF,) and not 0x18DB0000 <= tx <= 0x18DBFFFF:
                try:
                    ident = await identify(lambda a, e=e: Uds(ro, e["tx_id"], e.get("rx_id"), bool(e.get("extended")), int(e.get("bus") or 0)), tx, timeout=0.6)
                    entry["uds_ident"] = ident_json(ident)
                    got = True
                    ev.append(f"  UDS-identificatie: {len(ident.dids)} DID's beantwoord; familie {ident.family or 'onbekend'} (zekerheid {ident.family_confidence}).")
                    for k in ("hardware", "software", "supplier"):
                        ev.append(f"  {k}: {getattr(ident, k) or 'onbekend'}")
                except NotConnected:
                    raise
                except Blocked:
                    raise
                except AdapterError as e2:
                    entry["uds_ident"] = None
                    ev.append(f"  UDS-identificatie (0x22 F1xx): geen antwoord ({e2}). Dat kan normaal zijn; OBD-identificatie hierboven blijft geldig.")
            if entry["obd_identification"] or got:
                statuses[kind] = "geslaagd"
            else:
                statuses[kind] = "onbekend"
                ev.append("  Geen enkele identificatie ontvangen (onbekend).")
            data["ecus"][kind] = entry
        if statuses.get("ecm") == "geslaagd" and statuses.get("tcm") in ("geslaagd", "onbekend"):
            status = "geslaagd" if statuses.get("tcm") == "geslaagd" else "onbekend"
        elif statuses.get("ecm") == "mislukt":
            status = "mislukt"
        else:
            status = "onbekend"
        summary = {"geslaagd": "Motor- en bakcomputer herkend.", "mislukt": "Motorcomputer niet gevonden.",
                   "onbekend": "Motorcomputer herkend; bakcomputer onbekend." if statuses.get("ecm") == "geslaagd" else "Niet alles te herkennen."}[status]
        return _result(status, summary, ev, data, attention=status != "geslaagd")

    async def _step_obd_pids(self, run: dict, _o: dict) -> dict:
        self._estop()
        v = await self._ensure_scan(run)
        ecm = find_ecu(v.get("ecus") or [], "ecm")
        sup = set(ecm.get("supported_pids") or []) if ecm else self.session.supported_pid_set()
        ro = self._ro(run)
        want = [p for p, _c, _r in TUNE_PIDS if not sup or p in sup]
        answers = await Obd(ro).read_pids(want) if want else {}
        got: dict[int, list] = {}
        for _rx, by_pid in answers.items():
            for pid, data in by_pid.items():
                vals = [x for x in kb_pids.decode(pid, data) if x.ok]
                if vals:
                    got.setdefault(pid, vals)
        ev: list[str] = []
        table = []
        missing_required: list[str] = []
        for pid, col, required in TUNE_PIDS:
            label = COLUMN_LABELS.get(col, col)
            if pid in got:
                x = got[pid][0]
                ev.append(f"PID {pid:02X} {label}: {x.value} {x.unit}".strip())
                table.append({"pid": pid, "column": col, "status": "geslaagd", "value": x.value, "unit": x.unit})
            elif sup and pid not in sup:
                table.append({"pid": pid, "column": col, "status": "niet_ondersteund"})
                ev.append(f"PID {pid:02X} {label}: niet ondersteund door de auto (onbekend wat de auto wel zou geven).")
                if required:
                    missing_required.append(label)
            else:
                table.append({"pid": pid, "column": col, "status": "geen_antwoord"})
                ev.append(f"PID {pid:02X} {label}: gevraagd maar geen bruikbaar antwoord.")
                if required:
                    missing_required.append(label)
        have = {c for p, c, _r in TUNE_PIDS if p in got}
        caps = {"boost_afleidbaar": {"map", "baro"} <= have, "toerental_snelheid": {"rpm", "speed"} <= have,
                "correcties": {"stft", "ltft"} <= have, "ontsteking": "advance" in have, "lambda_gevraagd": "lambda_cmd" in have,
                "koppel": "torque" in have, "olietemperatuur": "oil" in have}
        ev.append("Wat Tunen hiermee kan: " + ", ".join(f"{k} {'ja' if v2 else 'onbekend/nee'}" for k, v2 in caps.items()) + ".")
        data = {"pids": table, "tune_capabilities": caps, "read": len(got), "asked": len(want)}
        if not got:
            return _result("mislukt", "Geen enkele standaardwaarde gelezen.", ev + ["De auto geeft geen OBD-waarden (contact uit? verkeerde bus?)."], data)
        if missing_required:
            return _result("mislukt", "Basiswaarden ontbreken: " + ", ".join(missing_required) + ".", ev, data, True)
        return _result("geslaagd", f"{len(got)} van {len(want)} gevraagde waarden gelezen; basiswaarden zijn binnen.", ev, data, False)

    async def _step_mfr_dids(self, run: dict, o: dict) -> dict:
        self._estop()
        self._refuse_while_writing()
        v = await self._ensure_scan(run)
        ecus = v.get("ecus") or []
        dids = list(o["dids"])
        src = "opgegeven door jou" if dids else ""
        if o["use_logconfig"] and self.mgr is not None:
            for d in (getattr(self.mgr, "_log_cfg", {}) or {}).get("dids", []) or []:
                try:
                    n = int(str(d.get("did")), 16)
                except (TypeError, ValueError):
                    continue
                if n not in dids and len(dids) < MAX_DIDS:
                    dids.append(n)
                    src = (src + " + " if src else "") + "logconfig"
        if not dids:
            return _result("onbekend", "Geen DID's om te testen.",
                           ["AutoCAN verzint geen merk-DID's. Geef zelf een lijst (bv. uit een eigen forum-/dealerbron) of zet ze in de logconfig, "
                            "en draai deze stap opnieuw."], {"dids": []})
        ecu = None
        if o["ecu"]:
            ecu = next((e for e in ecus if e.get("key") == o["ecu"]), None)
            if ecu is None:
                raise NotFound(_t("Deze module is niet gevonden. Doe eerst een scan."))
        else:
            ecu = find_ecu(ecus, "ecm")
        if ecu is None or not isinstance(ecu.get("tx_id"), int) or ecu["tx_id"] == 0x7DF or 0x18DB0000 <= ecu["tx_id"] <= 0x18DBFFFF:
            return _result("onbekend", "Geen computer met een eigen (fysiek) adres gevonden.", ["Merk-DID's lezen kan alleen fysiek."], {"dids": []})
        # Parity with the discover agent gate: only a verified human may read manufacturer DIDs on a drive- or
        # safety-critical module (engine, gearbox, brakes, steering, airbag, ...); an agent is refused there.
        if o.get("_author", "agent") != "mens" and self.session is not None and self.session.guard.is_critical_module(ecu):
            raise Blocked(_t("Een agent mag geen merk-DID's lezen op een rij- of veiligheidskritische module. Start deze stap zelf."))
        uds = Uds(self._ro(run), ecu["tx_id"], ecu.get("rx_id"), bool(ecu.get("extended")), int(ecu.get("bus") or 0))
        rows: list[dict] = []
        ev = [f"Computer {ecu.get('name') or ecu.get('key')}: {len(dids)} DID's ({src}), traag en alleen-lezen."]
        for did in dids:
            row: dict = {"did": f"{did:04X}"}
            try:
                raw = await uds.read_did(did, timeout=0.4)
                row.update(status="antwoord", length=len(raw))
                ev.append(f"DID {did:04X}: antwoord van {len(raw)} bytes (inhoud staat niet in het rapport).")
            except UdsNegative as e:
                row.update(status="geweigerd", nrc=f"{e.nrc:02X}")
                ev.append(f"DID {did:04X}: de computer weigert (NRC {e.nrc:02X}); bestaat niet of vraagt toegang die AutoCAN niet heeft.")
            except (AdapterError,) as e:
                if isinstance(e, (NotConnected, Blocked)):
                    raise
                row.update(status="geen_antwoord")
                ev.append(f"DID {did:04X}: geen antwoord.")
            rows.append(row)
            await self._sleep(DID_PACE_S)
        ok_n = sum(1 for r in rows if r["status"] == "antwoord")
        data = {"ecu": ecu.get("key"), "dids": rows, "answered": ok_n}
        if ok_n == len(rows):
            return _result("geslaagd", f"Alle {ok_n} DID's beantwoord.", ev, data)
        if ok_n == 0:
            return _result("mislukt", "Geen enkele opgegeven DID beantwoord.", ev + ["Controleer de DID's of het adres; 'onbekend' is hier vaak het eerlijke antwoord."], data, True)
        return _result("onbekend", f"{ok_n} van {len(rows)} DID's beantwoord.", ev, data, True)

    async def _step_idle_log(self, run: dict, o: dict) -> dict:
        self._estop()
        await self._ensure_scan(run)

        async def go():
            return await self._collect(run, o["seconds"])
        s = await self._with_polling(run, go)
        run["samples"]["idle"] = s
        self._gps_snapshot(run)
        res = analyse_idle(s)
        res["data"]["requested_seconds"] = o["seconds"]
        return res

    async def _step_drive_log(self, run: dict, o: dict) -> dict:
        self._estop()
        await self._ensure_scan(run)

        async def go():
            return await self._collect(run, o["seconds"])
        s = await self._with_polling(run, go)
        run["samples"]["drive"] = s
        self._gps_snapshot(run)
        res = analyse_drive(s)
        try:
            wins = detect_wot(samples_to_log(s))
            res["data"]["wot_windows"] = len(wins)
            res["evidence"].append(f"Vol-gas-trekken herkend: {len(wins)} (niet gevraagd; alleen ter info).")
        except Exception:  # noqa: BLE001
            log.debug("firsttest: WOT-detectie niet mogelijk", exc_info=True)
        return res

    async def _step_health(self, run: dict, _o: dict) -> dict:
        g = getattr(self.session, "guard", None)
        checks: list[str] = []
        bad = False
        if g is not None and getattr(g, "estop", False):
            checks.append("De noodstop staat aan.")
            bad = True
        st = getattr(self.session, "settings", None)
        for key, label in (("allow_write", "schrijven"), ("allow_send", "zenden")):
            try:
                on = bool(st.get(key)) if st is not None else None
            except KeyError:
                on = None
            if on is None:
                checks.append(f"Instelling '{label}': onbekend.")
            elif on:
                checks.append(f"Instelling '{label}' staat AAN. De eerste test gebruikt dat niet, maar zet het uit voor een alleen-lezen proef.")
            else:
                checks.append(f"Instelling '{label}' staat uit (alleen-lezen).")
        if run.get("refused"):
            checks.append(f"{run['refused']} niet-lees-aanvragen zijn geweigerd door de eerste-test-bewaker.")
        res = analyse_health(run["samples"].get("drive"), run["samples"].get("idle"), checks, bad, run["sent"])
        return res

    # ---- reports
    def report(self, rid: str, *, gps: bool = False) -> dict:
        run = self._run(rid)
        run["refused"] = run.get("refused", 0)
        return build_report(run, gps=gps, home=str(self.home), version=getattr(self.session, "version", None))

    def save(self, rid: str, *, human: bool, gps: bool = False) -> dict:
        if not human:
            raise Blocked(_t("Een rapport opslaan doet alleen jijzelf in de app; een agent kan erom vragen."))
        rep = self.report(rid, gps=gps)
        self.dir.mkdir(parents=True, exist_ok=True)
        write_text_durable(self.dir / f"{rid}.json", json.dumps(rep["json"], indent=2, ensure_ascii=False))
        write_text_durable(self.dir / f"{rid}.md", rep["markdown"])
        return {"saved": rid, "json": f"{rid}.json", "markdown": f"{rid}.md", "redacted": True}

    def list_saved(self) -> list[dict]:
        out = []
        if self.dir.is_dir():
            for p in sorted(self.dir.glob("ft_*.json")):
                if SAVED_RE.match(p.stem):
                    try:
                        d = safe_loads(p.read_text(encoding="utf-8"))
                        out.append({"id": p.stem, "generated": d.get("generated"), "verdict": (d.get("overall") or {}).get("verdict"),
                                    "simulator": d.get("simulator")})
                    except (OSError, ValueError):
                        continue
        return out

    def get_saved(self, rid: str) -> dict:
        if not isinstance(rid, str) or not SAVED_RE.match(rid):
            raise NotFound(_t("Dit rapport bestaat niet."))
        p = self.dir / f"{rid}.json"
        try:
            return {"json": safe_loads(p.read_text(encoding="utf-8")), "markdown": (self.dir / f"{rid}.md").read_text(encoding="utf-8")}
        except (OSError, ValueError) as e:
            raise NotFound(_t("Dit rapport bestaat niet.")) from e
