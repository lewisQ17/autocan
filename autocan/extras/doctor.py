"""Adapter doctor: "why does it not work, and what do I do about it?" in five stages, in plain Dutch.

Stages: link (is there a connection to the adapter) -> adapter (does it answer) -> adapter-check (genuine or clone) ->
auto (does the car answer) -> speedtest (how many readings per second, in practice). Each stage ends `ok`, `waarschuwing`,
`mislukt` or `overgeslagen` and carries Dutch fix tips. Afterwards `impact` says per AutoCAN feature what this adapter
and car allow. Read-only: the only things sent are standard OBD mode-01 reads and (ELM327 only) AT *query* commands.

Facts used (nothing invented; unknown stays unknown):
* Clone detection reuses what adapters/elm327.py already found: v1.5 never came from Elm Electronics, ATAMC exists from v2.0 and
  ATIGN from v1.4 (ELM327 datasheet version history, as cited in that file). A chip that claims a version without its commands
  is a clone. A banner "v2.1" is not proof either way: genuine and fake adapters both use it (docs/research/wishes.md 2.3).
  We therefore never say "echt", only "geen kloon-tekens gevonden".
* Clone effects: roughly half the command set, freezing on long answers (Bluetooth), dropping out; AlfaOBD reports NO DATA / CAN
  ERROR with clones (docs/research/wishes.md 2.3: forum.forscan.org, cnx-software.com, alfaobd.com).
* iOS only talks to Bluetooth LE or WiFi adapters; a Classic-only adapter pairs but no app can use it (carscanner.info/
  bluetooth-troubleshooting, obdtrip.com/guides/obd2-adapter-for-iphone). A BLE adapter is NOT paired in iOS Settings but in
  the app (veepeak.com/pages/obdcheck-ble). Another app holding the adapter blocks it (carscanner.info).
* Security Gateway (FCA from model year 2018): reading works, clearing codes is blocked (alfaowner.com threads, alfaobd.com).
* Voltage rules of thumb are the same as session/insights.py.
Speed numbers of other apps are anecdotes (docs/research/wishes.md 4.1); the speed test here measures YOUR adapter and car.
"""
from __future__ import annotations

import asyncio
import logging
import re
import statistics
import time
from typing import Any, Callable

from ..core.model import AdapterError, AdapterTimeout, BusError, Capability, ConnState, NoData
from ..protocols.obd import Obd
from .common import nl
from .rates import FEATURE_PIDS, feature_rate_ok

log = logging.getLogger("autocan.extras.doctor")

SPEED_BUDGET_S = 7.0          # per speed test (single PID, then a batch)
SPEED_MAX_REQUESTS = 24
REQ_TIMEOUT = 2.5
STAGE_CAP_S = 40.0            # hard cap for any one stage
ELM_QUERIES = ("ATI", "AT@1", "ATAMC", "ATIGN", "ATDPN", "ATRV")
VERSION_RE = re.compile(r"v(\d+)\.(\d+)", re.I)

# ---- fix tips (Dutch) ---------------------------------------------------------------------------------------------------
TIPS_LINK_COMMON = ["Controleer of de adapter in de OBD-poort van de auto zit en of het lampje van de adapter brandt.",
                    "Sluit andere OBD-apps (Torque, Car Scanner, ...): zo'n app kan de adapter bezet houden. Een adapter praat "
                    "met één app tegelijk."]
TIPS_BY_TRANSPORT = {
    "bluetooth": ["Koppel de adapter eerst in de Bluetooth-instellingen van deze computer. Kies in AutoCAN daarna de poort van "
                  "die adapter (de koppeling loopt op het adres, niet op de naam: een andere adapter in de buurt kan verwisseld "
                  "worden).",
                  "Staat de adapter ook gekoppeld aan je telefoon? Zet Bluetooth op de telefoon even uit."],
    "ble": ["Een Bluetooth LE-adapter koppel je niet in de instellingen van je telefoon maar in de app zelf.",
            "Staat de adapter al verbonden met een telefoon? Een BLE-adapter heeft vaak maar één verbinding tegelijk: verbreek "
            "die eerst."],
    "tcp": ["Zit deze computer op het WiFi-netwerk van de adapter? Het adres en de poort staan in de handleiding van de adapter.",
            "Een WiFi-adapter weigert soms een tweede verbinding terwijl een telefoon nog verbonden is: verbreek die."],
    "serial": ["Haal de adapter uit de USB-poort en steek hem terug; controleer dat je de juiste poort gekozen hebt.",
               "Een USB-adapter heeft soms een stuurprogramma (driver) nodig; kijk in de handleiding."],
}
IOS_NOTE_NL = ("Waarom werkt mijn adapter wel op de computer maar niet met een iPhone? Een iPhone of iPad praat alleen met "
               "Bluetooth LE-adapters (of WiFi). Een adapter met alleen 'klassiek' Bluetooth kan wel gekoppeld worden, maar geen "
               "enkele app op de iPhone kan er dan mee praten. Een BLE-adapter koppel je niet in Instellingen maar in de app. "
               "AutoCAN zelf draait op een computer of Raspberry Pi en kan beide soorten gebruiken; de iPhone is dan alleen het "
               "scherm. Koop je een adapter om ook met iPhone-apps te gebruiken, kies dan een BLE- of WiFi-adapter.")
TIPS_ADAPTER = ["Haal de adapter even uit de OBD-poort en steek hem na een paar seconden terug: een adapter kan hangen.",
                "Verbreek de verbinding in AutoCAN en maak opnieuw verbinding.",
                "Blijft het mislukken met een goedkope adapter (zeker 'v2.1' of 'v1.5')? Dan kan de adapter een kloon zijn; zie de "
                "adaptercontrole hieronder."]
TIPS_CAR_NODATA = ["Zet het contact aan (de motor hoeft niet te draaien).",
                   "Controleer of de adapter helemaal in de OBD-poort zit.",
                   "Probeer het na een paar seconden opnieuw.",
                   "Een gewone adapter praat met één bus (pennen 6 en 14). Sommige auto's vanaf modeljaar 2018 (vooral uit de "
                   "FCA-groep) hebben een Security Gateway: die laat lezen toe maar blokkeert wissen en schrijven."]
TIPS_CAR_BUS = ["De adapter ziet verkeer maar begrijpt het niet. Controleer of het contact aan is en of de auto geen "
                "laadkabel/slaapstand heeft.",
                "Diagnose over CAN werkt op 500 of 250 kbit/s (ISO 15765-4). Lukt het automatisch zoeken niet, kies dan in Verbinden "
                "handmatig de andere snelheid of een ander protocol.",
                "Diagnoseprogramma's melden bij klonen vaak 'NO DATA / CAN ERROR'; een goede adapter "
                "(bv. vLinker of OBDLink) lost dat vaak op."]
TIPS_CLONE = ["Een kloon kan prima werken voor gewone foutcodes en live-waarden, maar valt sneller weg en ondersteunt maar een deel "
              "van de opdrachten.",
              "Gebruik een kloon niet om te coderen of te schrijven: een adapter die tijdens het schrijven wegvalt kan een module "
              "beschadigen. AutoCAN laat dat toe, maar wij raden het af.",
              "Wil je betrouwbaar loggen en coderen? Een adapter met een echte STN-chip (OBDLink) of een vLinker is een betere basis."]
TIPS_SLOW = ["Lees minder waarden tegelijk: elke waarde extra maakt alle andere trager.",
             "Bluetooth is trager dan een kabel of WiFi; een USB-adapter of WiFi-adapter vernieuwt vaak sneller.",
             "Zet andere live-waarden uit tijdens een 0-100-meting of dynorun."]


def _version(banner: str | None) -> tuple[int, int] | None:
    m = VERSION_RE.search(banner or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def stage(sid: str, title: str, state: str, detail: str, tips: list[str] | None = None, facts: dict | None = None,
          ms: float | None = None) -> dict:
    return {"id": sid, "title_nl": title, "state": state, "detail_nl": detail, "tips_nl": list(tips or []),
            "facts": facts or {}, "ms": round(ms, 0) if ms is not None else None}


# ---- ELM authenticity (pure) ---------------------------------------------------------------------------------------------
def authenticity(info: dict | None, probes: dict[str, list[str] | None] | None = None) -> dict:
    """Verdict from the facts the ELM adapter reported. verdict: kloon | mogelijk_kloon | geen_kloon_tekens | eigen_chip | onbekend."""
    extra = (info or {}).get("extra") or {}
    banner = extra.get("banner") or (info or {}).get("firmware")
    ver = _version(banner)
    reasons: list[str] = []
    asked = [c for c in (probes or {}) if c in ELM_QUERIES]
    unknown_cmds = [c for c in asked if probes[c] is None]
    if (info or {}).get("kind") != "elm327":
        return {"verdict": "onbekend", "label_nl": "Niet van toepassing", "reasons_nl": ["Dit is geen ELM327-adapter."],
                "banner": banner, "unknown_commands": [], "version": None}
    if extra.get("stn"):
        return {"verdict": "eigen_chip", "label_nl": "STN-chip (OBDLink-familie)", "banner": banner,
                "reasons_nl": [f"De adapter meldt een STN-chip ({extra.get('stn')}). Dat is een eigen chip, geen ELM327-nabouw."],
                "unknown_commands": unknown_cmds, "version": list(ver) if ver else None}
    if extra.get("clone"):
        reasons.append(extra.get("clone_note") or "De adapter meldt een versie maar mist opdrachten die erbij horen.")
    if ver == (1, 5):
        reasons.append("Versie 1.5 is nooit door Elm Electronics gemaakt: dit is altijd een nabouw.")
    if ver and ver >= (2, 0) and "ATAMC" in unknown_cmds and not any("ATAMC" in r for r in reasons):
        reasons.append("De opdracht ATAMC (bestaat vanaf v2.0) werd niet herkend.")
    if ver and ver >= (1, 4) and "ATIGN" in unknown_cmds and not any("ATIGN" in r for r in reasons):
        reasons.append("De opdracht ATIGN (bestaat vanaf v1.4) werd niet herkend.")
    if reasons:
        return {"verdict": "kloon", "label_nl": "Waarschijnlijk een kloon", "reasons_nl": reasons, "banner": banner,
                "unknown_commands": unknown_cmds, "version": list(ver) if ver else None}
    if ver is None:
        return {"verdict": "onbekend", "label_nl": "Niet te beoordelen",
                "reasons_nl": ["De adapter meldde geen versie die we herkennen, dus we kunnen niets zeggen."], "banner": banner,
                "unknown_commands": unknown_cmds, "version": None}
    if ver == (2, 1):
        return {"verdict": "mogelijk_kloon", "label_nl": "Onzeker: v2.1 wordt vaak door klonen gebruikt", "banner": banner,
                "reasons_nl": ["De adapter meldt versie 2.1. Echte adapters en veel klonen noemen zich zo. In onze test vonden we "
                               "geen tegenspraak, maar dat bewijst niets."],
                "unknown_commands": unknown_cmds, "version": [2, 1]}
    return {"verdict": "geen_kloon_tekens", "label_nl": "Geen kloon-tekens gevonden", "banner": banner,
            "reasons_nl": ["De versie en de opdrachten die erbij horen kloppen. Dat is een goed teken, geen garantie."],
            "unknown_commands": unknown_cmds, "version": list(ver)}


async def probe_elm(adapter: Any) -> dict[str, list[str] | None] | None:
    """AT query commands on an ELM327 adapter (read-only: ATI, AT@1, ATAMC, ATIGN, ATDPN, ATRV). None when it cannot be done
    safely (not an ELM327, monitor running, adapter busy). Uses the adapter's own lock so it never interleaves with a request."""
    at, lock = getattr(adapter, "_at", None), getattr(adapter, "_lock", None)
    if getattr(adapter, "kind", None) != "elm327" or not callable(at) or not isinstance(lock, asyncio.Lock):
        return None
    if getattr(adapter, "monitoring", False):
        return None
    try:
        await asyncio.wait_for(lock.acquire(), 4.0)
    except asyncio.TimeoutError:
        return None
    out: dict[str, list[str] | None] = {}
    try:
        for cmd in ELM_QUERIES:
            try:
                out[cmd] = await asyncio.wait_for(at(cmd, 1.0, True), 4.0)
            except (AdapterError, asyncio.TimeoutError) as e:
                log.info("adaptercontrole %s: %s", cmd, e)
                out[cmd] = None
                if isinstance(e, (AdapterTimeout, asyncio.TimeoutError)):
                    break                              # a chip that stops answering: do not keep pushing
    finally:
        lock.release()
    return out


# ---- per-feature impact (pure) --------------------------------------------------------------------------------------------
def feature_impact(facts: dict) -> list[dict]:
    """What this adapter + car allow, per AutoCAN feature. verdict goed | beperkt | niet | onbekend."""
    car = facts.get("car_ok")
    hz4, hz1 = facts.get("hz_batch"), facts.get("hz_single")
    hz = hz4 if hz4 is not None else hz1
    clone = facts.get("verdict") == "kloon"
    shaky = facts.get("verdict") in ("kloon", "mogelijk_kloon")
    out: list[dict] = []

    def add(fid: str, name: str, verdict: str, why: str) -> None:
        out.append({"id": fid, "name_nl": name, "verdict": verdict, "why_nl": why})

    if car is None:
        add("foutcodes", "Foutcodes lezen en wissen", "onbekend", "De auto is nog niet getest.")
    elif car:
        add("foutcodes", "Foutcodes lezen en wissen", "goed" if not facts.get("sgw") else "beperkt",
            "De auto antwoordt." if not facts.get("sgw") else "Lezen kan; wissen wordt door de Security Gateway geblokkeerd.")
    else:
        add("foutcodes", "Foutcodes lezen en wissen", "niet", "De auto antwoordt niet; los dat eerst op.")
    for fid in ("live", "tijden", "dyno", "rit"):
        spec = FEATURE_PIDS[fid]
        v = feature_rate_ok(fid, hz) if car else ("niet" if car is False else "onbekend")
        if v == "goed":
            why = (f"De adapter haalde {nl(hz, 1)} rondjes per seconde (vier waarden per rondje); voor deze functie is minstens {spec['min_hz']} nodig, dus voldoende. "
                   "Dat is wat de adapter aankan, niet wat je krijgt: lees je meer waarden tegelijk, dan vernieuwt elke waarde minder vaak.")
        elif v == "beperkt":
            why = (f"De adapter haalde slechts {nl(hz, 1)} rondjes per seconde (vier waarden per rondje); voor een nette uitkomst zijn er minstens {spec['min_hz']} "
                   "nodig. Het werkt, maar is minder nauwkeurig, en met meer waarden tegelijk wordt het nog trager.")
        elif v == "niet":
            why = "De auto antwoordt niet."
        else:
            why = "De snelheid van de adapter is nog niet gemeten."
        add(fid, spec["name_nl"], v, why)
    sniff = facts.get("sniff")
    if sniff is None:
        add("can", "CAN-monitor en automatisch ontcijferen", "onbekend", "Niet te beoordelen zonder verbonden adapter.")
    elif not sniff:
        add("can", "CAN-monitor en automatisch ontcijferen", "niet", "Deze adapter kan geen ruw CAN-verkeer meelezen.")
    elif facts.get("chip") == "ELM327" and not facts.get("stn"):
        add("can", "CAN-monitor en automatisch ontcijferen", "beperkt",
            "Een ELM327 kan meelezen maar mist berichten bij druk verkeer, en kan dan niet tegelijk live-waarden lezen."
            + (" Een kloon bevriest sneller." if shaky else ""))
    else:
        add("can", "CAN-monitor en automatisch ontcijferen", "goed", "Deze adapter kan ruw CAN-verkeer meelezen.")
    add("merk", "Merkspecifieke waarden en modules", "onbekend" if car is None else ("beperkt" if (clone or not car) else "goed"),
        "Een kloon kan merkspecifieke vragen laten mislukken (diagnoseprogramma's melden dat voor klonen)." if clone else
        ("Hangt af van de auto en of de Security Gateway het toelaat." if car else "De auto antwoordt niet."))
    add("coderen", "Coderen (schrijven naar een module)", "beperkt" if shaky else ("goed" if car else "onbekend"),
        "Wij raden coderen met een kloon of onzekere adapter af: valt de verbinding weg tijdens het schrijven, dan kan een module "
        "beschadigd raken." if shaky else "Technisch mogelijk; AutoCAN maakt eerst een back-up en controleert achteraf.")
    add("mode06", "Zelftests motor (mode 06)", "goed" if car else ("onbekend" if car is None else "niet"),
        "Standaard OBD-opdracht; niet elke auto ondersteunt alle tests." if car else "De auto antwoordt niet.")
    return out


# ---- the doctor ---------------------------------------------------------------------------------------------------------
class AdapterDoctor:
    def __init__(self, get_adapter: Callable[[], Any], conn_status: Callable[[], dict] | None = None,
                 polling: Callable[[], bool] | None = None, clock: Callable[[], float] = time.time,
                 sgw: Callable[[], str | None] | None = None):
        self._adapter = get_adapter
        self._conn = conn_status or (lambda: {})
        self._polling = polling or (lambda: False)
        self._clock = clock
        self._sgw = sgw or (lambda: None)
        self._last: dict | None = None
        self.running = False

    def last(self) -> dict | None:
        return self._last

    def static_help(self) -> dict:
        return {"ios_note_nl": IOS_NOTE_NL, "tips_nl": {k: list(v) for k, v in TIPS_BY_TRANSPORT.items()},
                "common_nl": TIPS_LINK_COMMON,
                "stages": [{"id": "link", "title_nl": "Verbinding met de adapter"},
                           {"id": "adapter", "title_nl": "De adapter antwoordt"},
                           {"id": "check", "title_nl": "Echte adapter of kloon"},
                           {"id": "auto", "title_nl": "De auto antwoordt"},
                           {"id": "speed", "title_nl": "Snelheidstest"}]}

    async def run(self, job: Any = None) -> dict:
        """Run all stages. `job` is an optional session Job (progress + log lines). Cancellation propagates cleanly."""
        if self.running:
            raise AdapterError("De adaptercheck loopt al.")
        self.running = True
        started = self._clock()
        stages: list[dict] = []
        facts: dict[str, Any] = {}

        def prog(p: float, step: str, line: str | None = None) -> None:
            if job is not None:
                job.update(progress=p, step=step, logline=line)

        try:
            ad = self._adapter()
            conn = self._conn() or {}
            ainfo = (conn.get("adapter") or {}) if isinstance(conn, dict) else {}
            info = ad.info.to_json() if ad is not None and getattr(ad, "info", None) is not None else (ainfo or None)
            transport = (info or {}).get("transport")
            prog(0.05, "Verbinding controleren…")
            stages.append(self._stage_link(ad, conn, info, transport))
            if stages[-1]["state"] == "mislukt":
                for sid, t in (("adapter", "De adapter antwoordt"), ("check", "Echte adapter of kloon"),
                               ("auto", "De auto antwoordt"), ("speed", "Snelheidstest")):
                    stages.append(stage(sid, t, "overgeslagen", "Eerst moet de verbinding met de adapter werken."))
                return self._finish(stages, facts, started, info)
            prog(0.15, "Adapter controleren…")
            st, voltage = await self._stage_adapter(ad, info)
            stages.append(st)
            facts["voltage"] = voltage
            prog(0.3, "Adapter-echtheid controleren…")
            probes = await probe_elm(ad) if st["state"] != "mislukt" else None
            auth = authenticity(info, probes)
            facts["verdict"], facts["stn"] = auth["verdict"], bool(((info or {}).get("extra") or {}).get("stn"))
            facts["chip"] = ((info or {}).get("extra") or {}).get("chip")
            facts["sniff"] = Capability.SNIFF.value in ((info or {}).get("capabilities") or [])
            stages.append(self._stage_check(auth, probes))
            if st["state"] == "mislukt":
                for sid, t in (("auto", "De auto antwoordt"), ("speed", "Snelheidstest")):
                    stages.append(stage(sid, t, "overgeslagen", "De adapter antwoordt niet."))
                return self._finish(stages, facts, started, info, auth)
            prog(0.45, "Kijken of de auto antwoordt…")
            car_stage, car_facts = await self._stage_car(ad, info)
            stages.append(car_stage)
            facts.update(car_facts)
            facts["sgw"] = self._sgw() in ("aanwezig", "waarschijnlijk")
            if car_stage["state"] == "mislukt":
                stages.append(stage("speed", "Snelheidstest", "overgeslagen", "De auto antwoordt niet, dus er valt niets te meten."))
                return self._finish(stages, facts, started, info, auth)
            prog(0.6, "Snelheid meten…")
            sp, sp_facts = await self._stage_speed(ad, job)
            stages.append(sp)
            facts.update(sp_facts)
            return self._finish(stages, facts, started, info, auth)
        finally:
            self.running = False

    # ---- stages ----------------------------------------------------------------------------------------------------------
    def _stage_link(self, ad: Any, conn: dict, info: dict | None, transport: str | None) -> dict:
        state = conn.get("state") if isinstance(conn, dict) else None
        bad_state = state in (ConnState.DISCONNECTED.value, ConnState.ERROR.value, ConnState.CONNECTING.value,
                              ConnState.RECONNECTING.value)
        if ad is None or bad_state or not getattr(ad, "connected", False):
            why = {"error": "De laatste poging om te verbinden is mislukt", "reconnecting": "De verbinding viel weg en AutoCAN "
                   "probeert opnieuw", "connecting": "AutoCAN is nog aan het verbinden"}.get(state or "", "Er is geen adapter verbonden")
            detail = conn.get("detail") if isinstance(conn, dict) else None
            tips = TIPS_BY_TRANSPORT.get(transport or "", []) + TIPS_LINK_COMMON
            if not transport:
                tips = TIPS_LINK_COMMON + [t for v in TIPS_BY_TRANSPORT.values() for t in v[:1]]
            tips = list(tips) + [IOS_NOTE_NL]
            return stage("link", "Verbinding met de adapter", "mislukt", why + (f": {detail}" if detail else "") + ".", tips,
                         {"state": state, "transport": transport})
        extra = f"{info.get('name')} via {transport}" if info else "adapter"
        return stage("link", "Verbinding met de adapter", "ok", f"Verbonden: {extra}.", [],
                     {"transport": transport, "address": (info or {}).get("address"), "name": (info or {}).get("name")})

    async def _stage_adapter(self, ad: Any, info: dict | None) -> tuple[dict, float | None]:
        t0 = time.monotonic()
        voltage = None
        try:
            if ad.has(Capability.BATTERY):
                voltage = await asyncio.wait_for(ad.battery_voltage(), 4.0)
        except (AdapterError, asyncio.TimeoutError) as e:
            return (stage("adapter", "De adapter antwoordt", "mislukt",
                          f"De adapter gaf geen antwoord op een eenvoudige vraag ({e or 'time-out'}).", TIPS_ADAPTER, {},
                          (time.monotonic() - t0) * 1000), None)
        ms = (time.monotonic() - t0) * 1000
        facts = {"voltage_v": voltage, "response_ms": round(ms)}
        if isinstance(voltage, (int, float)) and not isinstance(voltage, bool):
            if voltage < 11.0:
                return (stage("adapter", "De adapter antwoordt", "waarschuwing",
                              f"De adapter antwoordt. Spanning op de OBD-poort: {nl(voltage, 1, 'V')}: laag. Zwakke accu of "
                              "slecht contact in de poort.", ["Controleer de accu; start de motor niet met een bijna lege accu.",
                                                              "Duw de adapter goed in de poort."], facts, ms), voltage)
            txt = (f" Spanning op de OBD-poort: {nl(voltage, 1, 'V')} (richtwaarde: ongeveer 12,0 tot 12,8 V bij contact uit en "
                   "13 tot 14,7 V bij draaiende motor).")
            return stage("adapter", "De adapter antwoordt", "ok", "De adapter antwoordt." + txt, [], facts, ms), voltage
        return stage("adapter", "De adapter antwoordt", "ok", "De adapter is verbonden. Deze adapter meet de spanning van de accu niet.",
                     [], facts, ms), None

    @staticmethod
    def _stage_check(auth: dict, probes: dict | None) -> dict:
        v = auth["verdict"]
        state = {"kloon": "waarschuwing", "mogelijk_kloon": "waarschuwing"}.get(v, "ok")
        if v == "onbekend" and auth.get("version") is None and (auth.get("banner") is None):
            state = "overgeslagen"
        tips = list(TIPS_CLONE) if v in ("kloon", "mogelijk_kloon") else []
        detail = auth["label_nl"] + ". " + " ".join(auth["reasons_nl"])
        facts = {"verdict": v, "banner": auth.get("banner"), "probes": {k: (" ".join(x) if x else None) for k, x in (probes or {}).items()},
                 "unknown_commands": auth.get("unknown_commands")}
        return stage("check", "Echte adapter of kloon", state, detail, tips, facts)

    async def _stage_car(self, ad: Any, info: dict | None) -> tuple[dict, dict]:
        if not ad.has(Capability.DIAG):
            return stage("auto", "De auto antwoordt", "overgeslagen",
                         "Deze verbinding doet geen diagnose (bijvoorbeeld een opname of ruwe CAN)."), {"car_ok": None}
        t0 = time.monotonic()
        try:
            async with asyncio.timeout(STAGE_CAP_S):
                sup = await Obd(ad, timeout=2.0).supported_pids(1)
        except NoData as e:
            return (stage("auto", "De auto antwoordt", "mislukt", f"De auto antwoordt niet ({e}).", TIPS_CAR_NODATA, {},
                          (time.monotonic() - t0) * 1000), {"car_ok": False})
        except BusError as e:
            return (stage("auto", "De auto antwoordt", "mislukt", f"Er is een busprobleem ({e}).", TIPS_CAR_BUS, {},
                          (time.monotonic() - t0) * 1000), {"car_ok": False})
        except (AdapterError, TimeoutError) as e:
            return (stage("auto", "De auto antwoordt", "mislukt", f"Geen bruikbaar antwoord van de auto ({e or 'time-out'}).",
                          TIPS_CAR_NODATA, {}, (time.monotonic() - t0) * 1000), {"car_ok": False})
        ms = (time.monotonic() - t0) * 1000
        n_pids = len(set().union(*sup.values())) if sup else 0
        facts = {"responders": len(sup), "supported_pids": n_pids, "protocol": (info or {}).get("protocol")}
        return (stage("auto", "De auto antwoordt", "ok",
                      f"De auto antwoordt: {len(sup)} {'module' if len(sup) == 1 else 'modules'} meldden samen {n_pids} ondersteunde waarden "
                      f"({(info or {}).get('protocol') or 'protocol onbekend'}).", [], facts, ms),
                {"car_ok": True, "supported": n_pids, "responders": len(sup)})

    async def _measure(self, fn: Callable[[], Any], label: str, job: Any) -> dict:
        lat: list[float] = []
        fails = 0
        t_end = time.monotonic() + SPEED_BUDGET_S
        while len(lat) < SPEED_MAX_REQUESTS and time.monotonic() < t_end and fails < 3:
            t0 = time.monotonic()
            try:
                await asyncio.wait_for(fn(), REQ_TIMEOUT)
                lat.append((time.monotonic() - t0) * 1000)
                fails = 0
            except (AdapterError, asyncio.TimeoutError):
                fails += 1
        return {"n": len(lat), "fails": fails, "median_ms": round(statistics.median(lat), 0) if lat else None,
                "worst_ms": round(max(lat), 0) if lat else None,
                "per_s": round(1000.0 / statistics.median(lat), 2) if lat and statistics.median(lat) > 0 else None}

    async def _stage_speed(self, ad: Any, job: Any) -> tuple[dict, dict]:
        obd = Obd(ad, timeout=REQ_TIMEOUT)
        shared = bool(self._polling())
        one = await self._measure(lambda: obd.read_pid(0x0D), "enkel", job)
        batch = await self._measure(lambda: obd.read_pids([0x0D, 0x0C, 0x05, 0x11]), "bundel", job)
        single_only = bool(getattr(ad, "obd_single_only", False))
        facts = {"hz_single": one["per_s"], "hz_batch": batch["per_s"], "single": one, "batch": batch, "shared": shared,
                 "batch_works": not single_only, "median_ms_single": one["median_ms"]}
        if one["per_s"] is None and batch["per_s"] is None:
            return (stage("speed", "Snelheidstest", "waarschuwing",
                          "De test kreeg geen antwoorden. Staat de motor of het contact aan? Zonder antwoorden valt er niets te meten.",
                          TIPS_CAR_NODATA, facts), facts)
        hz = batch["per_s"] if batch["per_s"] is not None else one["per_s"]
        txt = (f"Eén waarde lezen duurt ongeveer {nl(one['median_ms'], 0, 'ms')} ({nl(one['per_s'], 1)} per seconde). "
               if one["per_s"] else "Eén waarde lezen lukte niet betrouwbaar. ")
        if batch["per_s"]:
            txt += (f"Vier waarden samen (snelheid, toerental, koelvloeistof, gas): {nl(batch['per_s'], 1)} keer per seconde, "
                    "als er verder niets anders gelezen wordt. Dat is wat de adapter aankan, niet wat je bij Alle waarden ziet: daar deelt elke "
                    "waarde de adapter met alle andere waarden en met een opname. Alle waarden toont per waarde hoe vaak ze echt ververst. ")
        if single_only:
            txt += "Deze adapter of auto beantwoordt gebundelde verzoeken niet: AutoCAN leest voortaan één waarde per verzoek. "
        if shared:
            txt += "Let op: de live-waarden liepen tijdens de test, dus de echte snelheid is waarschijnlijk iets hoger. "
        slow = hz is not None and hz < 3
        tips = list(TIPS_SLOW) if slow else []
        return (stage("speed", "Snelheidstest", "waarschuwing" if slow else "ok", txt.strip(), tips, facts), facts)

    def _finish(self, stages: list[dict], facts: dict, started: float, info: dict | None, auth: dict | None = None) -> dict:
        bad = [s for s in stages if s["state"] == "mislukt"]
        warn = [s for s in stages if s["state"] == "waarschuwing"]
        if bad:
            verdict, head = "probleem", f"Er is een probleem bij '{bad[0]['title_nl']}'. Volg de tips daaronder."
        elif warn:
            verdict, head = "beperkt", "Het werkt, met een kanttekening: " + warn[0]["detail_nl"].split(". ")[0] + "."
        else:
            verdict, head = "goed", "Alles werkt zoals het hoort."
        res = {"verdict": verdict, "headline_nl": head, "stages": stages, "authenticity": auth,
               "impact": feature_impact(facts), "facts": facts, "adapter": info, "ios_note_nl": IOS_NOTE_NL,
               "started": started, "finished": self._clock(),
               "disclaimer_nl": ("Dit is een controle van deze verbinding op dit moment. Niets hiervan is op een echte auto "
                                 "uitgeprobeerd door de makers van AutoCAN; 'geen kloon-tekens' is geen garantie.")}
        self._last = res
        return res
