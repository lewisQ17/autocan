"""Security Gateway detector. Passive by construction: it has no adapter and cannot transmit (V2.md rule 10).

It only looks at what the rest of AutoCAN already saw: the VIN, ECU names, frames on the OBD bus and the answers to
requests that were sent anyway. Feed `observe_frame` only while the monitor runs on the OBD connector bus; a quiet port
can otherwise not be told apart from a monitor that was off.

The FCA model-year threshold comes from docs/V2.md (FCA MY2018+). The result stays an estimate unless a module names
itself as a gateway; the user can overrule it with setting `sgw`.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from ..core.model import CanFrame, DiagRequest, DiagResponse
from .guard import is_diagnostic_id

log = logging.getLogger("autocan.session.sgw")

SGW_FROM_MODEL_YEAR = 2018
OPEN_PORT_FRAMES = 20           # non-diagnostic frames before we call the port "open"
QUIET_SECONDS = 5.0             # seconds of diagnostic answers without any other traffic
REPEATED_NO_ANSWER = 3

_FCA = re.compile(r"ALFA|FIAT|JEEP|CHRYSLER|DODGE|\bRAM\b|LANCIA|MASERATI|ABARTH", re.I)
FCA_RE = _FCA        # the makes of the FCA group, where a Security Gateway is documented; the UI (web/js/format.js FCA_RE) uses the same list
# Only an explicit gateway name counts: a bare "gateway" is also the name of ordinary CAN gateway modules on cars without an SGW.
_GATEWAY = re.compile(r"\bSGW\b|SECURITY\s+GATEWAY", re.I)
_READ_SERVICES = frozenset({0x01, 0x02, 0x03, 0x06, 0x07, 0x09, 0x0A, 0x19, 0x22, 0x3E})
_WRITE_SERVICES = frozenset({0x2E, 0x31})
_SETTING_STATE = {"aanwezig": "aanwezig", "afwezig": "afwezig", "bypass": "omzeild"}

_EFFECTS = {
    "aanwezig": ["Uitlezen van foutcodes en live waarden werkt gewoon.",
                 "Schrijven en coderen zal de module vermoedelijk weigeren: de gateway laat dat niet door.",
                 "Op de OBD-poort zie je waarschijnlijk alleen diagnoseverkeer, dus Ontdekken heeft weinig om mee te werken."],
    "waarschijnlijk": ["Uitlezen van foutcodes en live waarden werkt gewoon.",
                       "Schrijven en coderen zal de module mogelijk weigeren.",
                       "Dit is een inschatting. Je kan het zelf vastleggen bij Instellingen."],
    "ongefilterd": ["Uitlezen werkt gewoon.",
                    "Je ziet gewoon verkeer op de OBD-poort: er is geen gateway die filtert, of er hangt een bypass-kabel aan. AutoCAN kan dat niet onderscheiden.",
                    "Zeg je het zelf bij Instellingen, dan houdt AutoCAN daar rekening mee."],
    "waarschijnlijk_afwezig": ["Uitlezen werkt gewoon.",
                               "Schrijven hangt vooral af van wat de module zelf toelaat.",
                               "Dit is een inschatting uit het verkeer. Weet je het zeker, leg het dan zelf vast bij Instellingen."],
    "omzeild": ["Uitlezen werkt gewoon.",
                "Schrijven kan de module toch nog weigeren als ze beveiligingstoegang vraagt; die sleutels heeft AutoCAN niet."],
    "afwezig": ["Uitlezen werkt gewoon.", "Schrijven hangt alleen af van wat de module zelf toelaat."],
    "onbekend": ["Uitlezen werkt gewoon.",
                 "Of schrijven zal lukken is niet gekend. Doe een diepe scan, of leg het zelf vast bij Instellingen."],
}


def _setting(settings: Any, key: str) -> Any:
    try:
        return settings.get(key)
    except KeyError:
        return None


def _payload_of(obj: Any) -> bytes | None:
    if isinstance(obj, (bytes, bytearray)):
        return bytes(obj)
    if isinstance(obj, (DiagRequest, DiagResponse)):
        return bytes(obj.payload)
    return None


class SgwDetector:
    def __init__(self, settings: Any, obd_bus: int = 0):
        self._settings = settings
        self._obd_bus = obd_bus
        self.reset()

    def reset(self) -> None:
        """Forget all evidence (call on connect to another car)."""
        self._make: str | None = None
        self._year: int | None = None
        self._gateway_name: str | None = None
        self._other_frames = 0
        self._diag_first: float | None = None
        self._diag_last: float | None = None
        self._read_ok_tx: set[int | None] = set()
        self._read_denied = 0
        self._read_no_answer = 0
        self._write_denied = 0
        self._write_no_answer = 0

    # ---- observations ------------------------------------------------------------------------
    def observe_vehicle(self, v: dict | None) -> None:
        if not isinstance(v, dict):
            return
        info = v.get("vin_info") or {}
        if info.get("manufacturer"):
            self._make = str(info["manufacturer"])
        year = info.get("model_year")
        if isinstance(year, int) and not isinstance(year, bool):
            self._year = year
        for ecu in v.get("ecus") or []:
            names = [item.get("value") for item in ecu.get("identification") or [] if item.get("did") == 0xF197]
            for name in names:
                if name and _GATEWAY.search(str(name)):
                    self._gateway_name = str(name)

    def observe_frame(self, f: CanFrame) -> None:
        if f.bus != self._obd_bus or not f.rx or f.error:
            return
        if is_diagnostic_id(f.arb_id):
            if self._diag_first is None:
                self._diag_first = f.ts
            self._diag_last = f.ts
        else:
            self._other_frames += 1

    def observe_uds(self, req: Any, resp: Any) -> None:
        """`req`: DiagRequest or payload bytes. `resp`: DiagResponse, payload bytes, or None / an exception for no answer."""
        payload = _payload_of(req)
        if not payload:
            return
        sid = payload[0]
        tx = req.tx_id if isinstance(req, DiagRequest) else None
        answer = _payload_of(resp)
        if answer is None:
            if sid in _WRITE_SERVICES:
                self._write_no_answer += 1
            elif sid in _READ_SERVICES and tx in self._read_ok_tx:
                self._read_no_answer += 1
            return
        if len(answer) >= 3 and answer[0] == 0x7F:
            if answer[2] == 0x33:
                if sid in _WRITE_SERVICES:
                    self._write_denied += 1
                elif sid in _READ_SERVICES:
                    self._read_denied += 1
            return
        if sid in _READ_SERVICES:
            self._read_ok_tx.add(tx)

    # ---- verdict -----------------------------------------------------------------------------
    def _fca_new(self) -> bool:
        return bool(self._make and _FCA.search(self._make) and self._year is not None
                    and self._year >= SGW_FROM_MODEL_YEAR)

    def _open_port(self) -> bool:
        return self._other_frames >= OPEN_PORT_FRAMES

    def _quiet_port(self) -> bool:
        return (self._other_frames == 0 and self._diag_first is not None and self._diag_last is not None
                and self._diag_last - self._diag_first >= QUIET_SECONDS)

    def _evidence(self) -> list[str]:
        ev: list[str] = []
        if self._make and self._year is not None:
            if self._fca_new():
                ev.append(f"{self._make}, modeljaar {self._year}: FCA-auto's vanaf modeljaar {SGW_FROM_MODEL_YEAR} hebben meestal een Security Gateway.")
            else:
                ev.append(f"{self._make}, modeljaar {self._year}: geen aanwijzing voor een Security Gateway op basis van merk en bouwjaar.")
        elif self._make:
            ev.append(f"{self._make}: het modeljaar is niet gekend, dus dit zegt nog niets.")
        if self._gateway_name:
            ev.append(f"Een module noemt zichzelf '{self._gateway_name}'.")
        if self._open_port():
            ev.append(f"{self._other_frames} gewone CAN-berichten gezien op de OBD-poort: daar wordt niet gefilterd.")
        if self._quiet_port():
            ev.append(f"Minstens {QUIET_SECONDS:.0f} s diagnose-antwoorden maar geen enkel ander bericht op de OBD-poort.")
        if self._read_denied:
            ev.append(f"{self._read_denied} leesaanvraag/-aanvragen geweigerd met NRC 33 (beveiligingstoegang geweigerd). "
                      "Dat kan ook de gewone beveiliging van die ene waarde zijn en bewijst geen gateway.")
        if self._read_no_answer >= REPEATED_NO_ANSWER:
            ev.append(f"{self._read_no_answer} leesaanvragen zonder antwoord bij een module die eerder wel antwoordde.")
        if self._write_denied:
            ev.append(f"{self._write_denied} schrijfpoging(en) geweigerd met NRC 33. Dat kan ook gewone modulebeveiliging zijn.")
        if self._write_no_answer:
            ev.append(f"{self._write_no_answer} schrijfpoging(en) zonder antwoord.")
        return ev

    def _state(self) -> str:
        """What the evidence supports. 'omzeild' (bypass cable) and 'afwezig' are things only the user can state; traffic
        alone can show an open port ('ongefilterd') but not why it is open, and never proves there is no gateway."""
        expected = self._gateway_name is not None or self._fca_new()
        if self._open_port() and expected:
            return "ongefilterd"
        if self._gateway_name is not None:
            return "aanwezig"
        if self._fca_new():
            return "waarschijnlijk"
        if self._open_port():
            return "waarschijnlijk_afwezig"
        return "onbekend"

    def status(self) -> dict:
        setting = _setting(self._settings, "sgw")
        if setting not in ("auto", *_SETTING_STATE):
            setting = "auto"
        state = self._state()
        evidence = self._evidence()
        if state == "ongefilterd":
            evidence.append("Gateway verwacht en toch verkeer zichtbaar: de poort filtert niet. Dat kan een auto zonder gateway "
                            "zijn of een bypass-kabel; AutoCAN kan dat niet zien, dus kies het zelf bij Instellingen.")
        effective = _SETTING_STATE.get(setting, state)
        return {"setting": setting, "detected": {"state": state, "evidence": evidence}, "effective": effective,
                "effects": list(_EFFECTS[effective])}
