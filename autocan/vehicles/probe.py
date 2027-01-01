"""Read-only probe: ask the car which of the candidate readings it really answers ("wat deze auto echt antwoordt").

What it sends: only service 0x01, 0x21 and 0x22 requests built by `commands.build_request` (which refuses anything else),
one at a time, with a pause between requests, in the default session. It never sends SecurityAccess, never writes, never
retries a refusal. Politeness and stability:
- A module that never answers is skipped after a few silent requests (it is simply not in this car), so a wrong profile does
  not cost minutes of timeouts.
- A refusal with NRC 0x33 (security access denied) or 0x31/0x11/0x12 (not supported) is recorded and not repeated.
- A custom value with a condition ("alleen als het toerental boven 500 is") is only asked while that condition is True; else it is
  "overgeslagen" with the reason and nothing is sent for it (the `hold` callable, wired by the manager).
- Security Gateway (FCA 2018+): when the gateway is known or likely and the first requests are refused or ignored, the probe
  stops and says so in plain Dutch; it never tries to get around the gateway. With a gateway the pause is longer.
- Every request has a hard timeout, the whole job a time limit, and cancel stops it within one request.
Result per command: antwoordt / niet_ondersteund / geweigerd / bezet / geen_antwoord / overgeslagen / onverwacht / fout.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from ..core.adapter import Adapter
from ..core.model import (AdapterError, AdapterTimeout, BusError, DiagRequest, NoData, NotConnected, Unsupported)
from .commands import Command, build_request

log = logging.getLogger("autocan.vehicles.probe")

PACE_S = 0.05
PACE_SGW_S = 0.25
REQUEST_TIMEOUT = 0.5
HARD_TIMEOUT = 8.0                 # includes the adapter's own 0x78 (response pending) wait
BUSY_PAUSE_S = 0.4
JOB_LIMIT_S = 900.0
MAX_COMMANDS = 2500
SILENT_NEW_ECU = 4                 # silent requests before a module that never answered is skipped
SILENT_KNOWN_ECU = 12
SGW_REFUSALS = 6                   # refusals/silence at the start that make us stop when a gateway is known or likely
MAX_TOTAL_SILENT = 40
_NOT_SUPPORTED = {0x11, 0x12, 0x31, 0x7E, 0x7F}
_SECURITY = {0x33, 0x34, 0x35, 0x36, 0x37}
_BUSY = {0x21, 0x22}


class ProbeStop(Exception):
    """The probe ends early for a reason the user should read (Dutch text); results so far are kept."""


def _sgw_gateway_likely(sgw: dict | None) -> bool:
    return bool(sgw) and sgw.get("effective") in ("aanwezig", "waarschijnlijk")


async def ask_command(adapter: Adapter, cmd: Command, timeout: float = REQUEST_TIMEOUT) -> tuple[str, bytes | None, int | None]:
    """One read request -> (state, whole positive payload or None, NRC or None). Raises NotConnected / Unsupported only."""
    try:
        req: DiagRequest = build_request(cmd, timeout)
    except ValueError as e:
        # refused before anything left (address outside the diagnostic bands or a drive-critical id): never ask again
        cmd.unsupported = str(e)
        log.warning("probe %s: niet verstuurd: %s", cmd.key, e)
        return "niet_ondersteund", None, None
    try:
        async with asyncio.timeout(HARD_TIMEOUT):
            resps = await adapter.request(req)
    except NotConnected:
        raise
    except (NoData, AdapterTimeout, TimeoutError):
        return "geen_antwoord", None, None
    except BusError as e:
        log.info("probe %s: busfout %s", cmd.key, e)
        return "geen_antwoord", None, None
    except Unsupported:
        raise
    except AdapterError as e:
        log.info("probe %s: %s", cmd.key, e)
        return "fout", None, None
    if not resps:
        return "geen_antwoord", None, None
    want = cmd.address.rx_id if cmd.address else None
    r = next((x for x in resps if want is None or x.rx_id in (None, want)), resps[0])
    if r.negative:
        nrc = r.nrc
        if nrc in _SECURITY:
            return "geweigerd", None, nrc
        if nrc in _NOT_SUPPORTED:
            return "niet_ondersteund", None, nrc
        if nrc in _BUSY:
            return "bezet", None, nrc
        return "fout", None, nrc
    data = cmd.response_data(bytes(r.payload))
    if data is None:
        return "onverwacht", None, None
    return "antwoordt", bytes(r.payload), None



class Prober:
    def __init__(self, get_adapter: Callable[[], Adapter | None], sgw_status: Callable[[], dict] | None = None,
                 pace: float | None = None, request_timeout: float = REQUEST_TIMEOUT, clock: Callable[[], float] = time.monotonic,
                 hold: Callable[[Command], str | None] | None = None):
        self._hold = hold                  # command -> Dutch reason it must not be asked now (a condition), or None
        self._get_adapter = get_adapter
        self._sgw = sgw_status
        self._pace = pace
        self._timeout = request_timeout
        self._clock = clock

    async def _ask(self, adapter: Adapter, cmd: Command) -> tuple[str, bytes | None, int | None]:
        return await ask_command(adapter, cmd, self._timeout)

    async def _alive(self, adapter: Adapter) -> None:
        """One standard request first: with the ignition off nothing answers and the probe would only collect timeouts."""
        try:
            async with asyncio.timeout(HARD_TIMEOUT):
                resps = await adapter.request(DiagRequest(payload=b"\x01\x00", timeout=1.0))
        except NotConnected:
            raise
        except (NoData, AdapterTimeout, TimeoutError, BusError):
            resps = []
        except AdapterError:
            resps = []
        if not resps:
            raise AdapterError("De auto antwoordt niet. Zet het contact aan (motor mag uit) en probeer opnieuw.")

    async def run(self, job: Any, commands: list[Command], *, on_partial: Callable[[dict], None] | None = None) -> dict:
        """Probe `commands`. `job` has update(progress, step) and note(line). Returns the result dict (also when stopped early)."""
        adapter = self._get_adapter()
        if adapter is None or not adapter.connected:
            raise NotConnected("Geen adapter verbonden.")
        sendable = [c for c in commands if c.unsupported is None and c.address is not None]
        skipped_unsupported = [c for c in commands if c.unsupported is not None]
        capped = len(sendable) > MAX_COMMANDS
        # Likely-real modules first: the gateway stop below must not fire on a car whose first addresses simply do not exist.
        # Before that what is known for this very model: the long list of the make may leave a module "silent" before its real value is asked.
        sendable = sorted(sendable, key=lambda c: (c.layer == "obdb_make", not _standard_address(c), c.address.extended, c.address.tx_id, c.service, c.pid))[:MAX_COMMANDS]
        result: dict = {"t": time.time(), "complete": False, "stopped": None, "capped": capped, "commands": {}, "counts": {}}
        for c in skipped_unsupported:
            result["commands"][c.key] = {"state": "overgeslagen", "reason": c.unsupported, "ecu": c.ecu_label()}
        job.update(0.0, "Controleren of de auto antwoordt…")
        await self._alive(adapter)
        sgw = self._sgw() if self._sgw else None
        gateway = _sgw_gateway_likely(sgw)
        pace = self._pace if self._pace is not None else (PACE_SGW_S if gateway else PACE_S)
        if gateway:
            job.note("Er is waarschijnlijk een Security Gateway: AutoCAN gaat extra rustig te werk en stopt bij weigeringen.")
        started = self._clock()
        ecu_answered: set[tuple] = set()
        silent: dict[tuple, int] = {}
        dead: set[tuple] = set()
        refused_at_start = 0
        total_silent = 0
        # Every absent module may use up its own silent requests before the car as a whole counts as not answering.
        silent_limit = max(MAX_TOTAL_SILENT, SILENT_NEW_ECU * len({(c.address.extended, c.address.tx_id) for c in sendable}) + 8)
        try:
            total = len(sendable)
            for n, cmd in enumerate(sendable):
                if self._clock() - started > JOB_LIMIT_S:
                    raise ProbeStop("Gestopt: de proefronde duurde te lang. De resultaten tot hier zijn bewaard.")
                ecu = (cmd.address.extended, cmd.address.tx_id)
                job.update(n / max(1, total), f"Module {cmd.ecu_label()}: {n + 1} van {total}")
                if ecu in dead:
                    result["commands"][cmd.key] = {"state": "overgeslagen", "reason": "Deze module antwoordt niet.", "ecu": cmd.ecu_label()}
                    continue
                held = self._hold(cmd) if self._hold else None
                if held:
                    result["commands"][cmd.key] = {"state": "overgeslagen", "reason": held + " Probeer opnieuw als het zover is.",
                                                   "ecu": cmd.ecu_label()}
                    continue
                await asyncio.sleep(pace)
                state, payload, nrc = await self._ask(adapter, cmd)
                if state == "bezet":
                    await asyncio.sleep(BUSY_PAUSE_S)
                    state, payload, nrc = await self._ask(adapter, cmd)
                entry: dict = {"state": state, "ecu": cmd.ecu_label()}
                if nrc is not None:
                    entry["nrc"] = nrc
                if state == "antwoordt" and payload is not None:
                    data = cmd.response_data(payload) or b""
                    entry["data"] = data[:32].hex()
                    entry["length"] = len(data)
                    entry["signals"] = {}
                    for s in cmd.signals:
                        d = s.decode(data, payload)
                        entry["signals"][s.id] = {"state": d.state, "value": d.value if d.ok else None,
                                                  "text": d.text, "unit": d.unit}
                    ecu_answered.add(ecu)
                    silent[ecu] = 0
                    total_silent = 0
                    refused_at_start = 0
                else:
                    if state in ("geen_antwoord", "onverwacht"):
                        silent[ecu] = silent.get(ecu, 0) + 1
                        total_silent += 1
                        limit = SILENT_KNOWN_ECU if ecu in ecu_answered else SILENT_NEW_ECU
                        if silent[ecu] >= limit:
                            dead.add(ecu)
                    elif state in ("geweigerd", "niet_ondersteund"):
                        silent[ecu] = 0
                        total_silent = 0 if state == "niet_ondersteund" else total_silent
                    # Only an explicit refusal points at a gateway. Silence is normal: most profiles list modules this car
                    # does not have (the first Alfa commands are for electric cars), and those are skipped per module above.
                    if state == "geweigerd" and not ecu_answered:
                        refused_at_start += 1
                result["commands"][cmd.key] = entry
                if gateway and refused_at_start >= SGW_REFUSALS and not ecu_answered:
                    raise ProbeStop("Gestopt: de Security Gateway lijkt deze aanvragen te blokkeren of te negeren. AutoCAN probeert daar niets "
                                    "omheen te doen; waarden uitlezen kan op zo'n auto beperkt zijn. De standaard OBD-waarden bij Alle waarden blijven gewoon werken.")
                if total_silent >= silent_limit:
                    raise ProbeStop("Gestopt: de auto antwoordt op bijna niets meer (staat het contact nog aan?). De resultaten tot hier zijn bewaard.")
            result["complete"] = True
        except ProbeStop as e:
            result["stopped"] = str(e)
            job.note(str(e))
        finally:
            result["counts"] = _counts(result["commands"])
            result["finished"] = time.time()
            if on_partial is not None:
                try:
                    on_partial(result)
                except Exception:  # noqa: BLE001 - saving must never mask the real outcome
                    log.exception("proefresultaat bewaren faalde")
        c = result["counts"]
        job.note(f"Klaar: {c.get('antwoordt', 0)} waarden antwoorden, {c.get('niet_ondersteund', 0)} niet ondersteund, "
                 f"{c.get('geweigerd', 0)} geweigerd, {c.get('geen_antwoord', 0)} zonder antwoord.")
        return result


def _standard_address(c: Command) -> bool:
    """ISO 15765 diagnostic addressing: 29-bit, or the 11-bit request ids 7E0-7E7."""
    return c.address.extended or 0x7E0 <= c.address.tx_id <= 0x7E7


def _counts(cmds: dict) -> dict:
    out: dict[str, int] = {}
    for e in cmds.values():
        out[e["state"]] = out.get(e["state"], 0) + 1
    return out
