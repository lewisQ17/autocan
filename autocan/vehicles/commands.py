"""Commands and signals: the one shape every source (OBDb, packs, custom PIDs) is converted to.

A `Command` is one read request (service 0x01, 0x21 or 0x22 + 1 or 2 id bytes) to one module; it carries the
`Signal`s decoded from its answer. `build_request` is the ONLY place that turns a command into bytes for the car and it
refuses everything except those three read services (V3.md: probing and polling are read-only).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

from ..core.model import DiagRequest
from .addressing import Address, AddressError, resolve_obdb, resolve_text, with_reply
from .atinit import parse_at_init
from .condition import Condition
from .expr import Compiled, ExprError, compile_expr
from .fmtdecode import Decoded, decode_fmt, unit_text

READ_SERVICES = frozenset({0x01, 0x21, 0x22})
CONFIDENCES = ("verified", "answered", "likely", "uncertain", "unverified")
_SLUG = re.compile(r"[^a-z0-9]+")
_HEXRE = re.compile(r"^[0-9A-Fa-f]+$")
MIN_INTERVAL_S = 0.5
STATIC_INTERVAL_S = 600.0          # an OBDb freq of 86400 means "static": re-read now and then, not every second


def is_diag_tx(tx_id: int, extended: bool) -> bool:
    """Standard diagnostic request ids: 11-bit 0x700-0x7FF, 29-bit page DA (physical) / DB (functional), any priority."""
    if isinstance(tx_id, bool) or not isinstance(tx_id, int):
        return False
    return ((tx_id >> 16) & 0xFF) in (0xDA, 0xDB) if extended else 0x700 <= tx_id <= 0x7FF


def is_oem_diag_tx(tx_id: int, extended: bool) -> bool:
    """Where manufacturers put diagnostic requests: the standard ids plus the 11-bit 0x600 band (PSA/Stellantis 6A8, 6B4,
    BMW 6F1 ...) and any 29-bit id (VAG 1DD0xxxx, Stellantis 17FCxxxx ...). The floor for typed or imported headers."""
    if isinstance(tx_id, bool) or not isinstance(tx_id, int):
        return False
    return 0 <= tx_id <= 0x1FFFFFFF if extended else 0x600 <= tx_id <= 0x7FF


# Bundled, curated sources: their OEM headers are kept as they are (GM's 0x241 included). Everything typed or imported must
# at least sit in a manufacturer diagnostic band.
TRUSTED_LAYERS = frozenset({"verified", "obdb_model", "obdb_make", "ingebouwd"})    # packs can be uploaded: not trusted
_critical_check: Callable[[int], bool] | None = None


def set_critical_check(fn: Callable[[int], bool] | None) -> None:
    """Set once by the Session: the guard's drive-critical id test (DBC senders such as brakes, steering, engine). A read
    request on such an id would be read by that function as a normal message, so build_request refuses it."""
    global _critical_check
    _critical_check = fn


def _address_problem(cmd: "Command") -> str | None:
    a = cmd.address
    if a is None:
        return None
    if cmd.layer not in TRUSTED_LAYERS and not is_oem_diag_tx(a.tx_id, a.extended):
        return (f"Adres {a.tx_id:X} ligt buiten de diagnose-adressen (11-bit 600-7FF of 29-bit). Een verzoek daarheen zou op "
                "een gewoon CAN-bericht van de auto landen; AutoCAN stuurt het niet.")
    return None


def slug(text: str) -> str:
    return _SLUG.sub("_", str(text).lower()).strip("_")[:64] or "waarde"


@dataclass(slots=True)
class Signal:
    id: str                              # unique within the profile; the bus key is `mfr.<id>`
    name: str                            # English name from the source
    path: str = ""                       # OBDb group path ("Engine.Temperature") or ""
    fmt: dict | None = None              # OBDb fmt
    expr: Compiled | None = None         # custom-PID expression (mutually exclusive with fmt)
    unit: str = ""                       # unit for expr signals
    vmin: float | None = None
    vmax: float | None = None
    source: str = ""                     # human readable provenance ("obdb:Alfa-Romeo", "torque-csv:pids.csv")
    confidence: str = "unverified"
    reason: str = ""                     # Dutch: why confidence is what it is
    hidden: bool = False
    engine_dep: bool = False             # formula may differ per engine variant and the engine is not confirmed
    formula_doubt: bool = False          # a known reason the formula may be wrong for this car (engine unconfirmed, year unknown): a probe never lifts this
    suggested: str | None = None
    label_nl: str | None = None
    group_nl: str = ""
    when: Condition | None = None        # custom value: only read while this known value satisfies it (condition.py); None = always

    @property
    def key(self) -> str:
        return f"mfr.{self.id}"

    def decode(self, data: bytes, answer: bytes | None = None) -> Decoded:
        if self.fmt is not None:
            return decode_fmt(self.fmt, data)
        if self.expr is not None:
            try:
                v = self.expr.evaluate(data, answer)
            except ExprError as e:
                return Decoded(None, self.unit, "onbekend" if "kort" not in str(e) else "te_kort")
            if (self.vmin is not None and v < self.vmin) or (self.vmax is not None and v > self.vmax):
                return Decoded(None, self.unit, "buiten_bereik")
            return Decoded(round(v, 6), self.unit, "ok", None, None, None)
        return Decoded(None, "", "onbekend")


@dataclass(slots=True)
class Command:
    key: str                             # stable id: "<hdr>.<rax>.<service><pid>", e.g. "7E1.7E9.2204FE"
    service: int
    pid: bytes
    address: Address | None
    hdr: str = ""
    rax: str = ""
    freq: float = 1.0                    # seconds between reads asked for by the source
    signals: list[Signal] = field(default_factory=list)
    layer: str = ""                      # "verified" | "obdb_model" | "obdb_make" | "import" | "pack"
    source: str = ""
    year_uncertain: bool = False
    ecu_type: str | None = None          # OBDb ecu type ("engine", "transmission"...) when the signalset names one
    unsupported: str | None = None       # Dutch reason this command cannot be sent (eax, K-line, bad header)
    note: str = ""

    def __post_init__(self) -> None:
        # A read request is still a frame on tx_id: a header outside the diagnostic ranges would land on a normal function id
        # (brakes, steering ...). Such a command is kept and shown, but never sent (docs/V2.md rule 1).
        if not self.unsupported:
            self.unsupported = _address_problem(self)

    @property
    def payload(self) -> bytes:
        return bytes([self.service]) + self.pid

    def interval(self) -> float:
        f = self.freq if isinstance(self.freq, (int, float)) and self.freq > 0 else 1.0
        return STATIC_INTERVAL_S if f >= 3600 else max(MIN_INTERVAL_S, float(f))

    def response_data(self, payload: bytes) -> bytes | None:
        """Data bytes after the service byte and the PID/DID echo, or None when this is not the answer to us."""
        head = bytes([(self.service + 0x40) & 0xFF]) + self.pid
        if not payload.startswith(head):
            return None
        return payload[len(head):]

    def ecu_label(self) -> str:
        if self.address is None:
            return self.hdr or "?"
        return self.address.label()

    def to_json(self) -> dict:
        return {"key": self.key, "hdr": self.hdr, "rax": self.rax, "service": f"{self.service:02X}", "pid": self.pid.hex().upper(),
                "layer": self.layer, "source": self.source, "signals": [s.id for s in self.signals],
                "unsupported": self.unsupported}


def build_request(cmd: Command, timeout: float = 0.4) -> DiagRequest:
    """The only way a command becomes a request. Read services only; anything else is a programming error."""
    if cmd.service not in READ_SERVICES:
        raise ValueError(f"alleen leesdiensten (01, 21, 22) mogen verstuurd worden, niet {cmd.service:02X}")
    if cmd.address is None or cmd.unsupported:
        raise ValueError("dit commando kan niet verstuurd worden: " + (cmd.unsupported or "geen adres"))
    if len(cmd.pid) not in (1, 2) or (cmd.service == 0x22 and len(cmd.pid) != 2):
        raise ValueError("ongeldige PID-lengte")
    a = cmd.address
    problem = _address_problem(cmd)
    if problem:
        raise ValueError(problem)
    check = _critical_check
    if check is not None and not is_diag_tx(a.tx_id, a.extended) and check(a.tx_id):
        raise ValueError(f"Adres {a.tx_id:X} hoort bij een rijkritisch systeem volgens de DBC; AutoCAN stuurt daar nooit iets heen.")
    return DiagRequest(payload=cmd.payload, tx_id=a.tx_id, rx_id=a.rx_id, extended=a.extended, bus=0, timeout=timeout,
                       expect_multiple=a.functional, address_ext=a.address_ext)


def command_key(hdr: str, rax: str | None, service: int, pid: bytes) -> str:
    return f"{hdr.upper()}.{(rax or '').upper()}.{service:02X}{pid.hex().upper()}"


def parse_command_id(text: str) -> tuple[int, bytes]:
    """Torque 'ModeAndPID' / Car Scanner 'Command ID': `0105`, `2218E4`, `22 04FE` -> (service, pid bytes)."""
    t = re.sub(r"[\s_]", "", str(text or "")).upper().removeprefix("0X")
    if not t or not _HEXRE.match(t) or len(t) % 2:
        raise AddressError(f"Commando '{text}' is geen geldige hexadecimale code (bijvoorbeeld 0105 of 2218E4).")
    service, pid = int(t[:2], 16), bytes.fromhex(t[2:])
    if service not in READ_SERVICES:
        raise AddressError(f"Commando {t} gebruikt dienst {service:02X}; AutoCAN leest alleen met 01, 21 en 22.")
    want = 2 if service == 0x22 else 1
    if len(pid) != want and not (service == 0x21 and len(pid) in (1, 2)):
        raise AddressError(f"Commando {t} heeft {len(pid)} ID-byte(s) na de dienst; {want} verwacht.")
    return service, pid


def _filter_ok(flt: Any, year: int | None) -> bool | None:
    """True / False when the year decides, None when it cannot be decided (no year)."""
    if not isinstance(flt, dict) or not flt:
        return True
    if year is None:
        return None
    if isinstance(flt.get("years"), list) and year not in flt["years"]:
        return False
    if isinstance(flt.get("from"), int) and year < flt["from"]:
        return False
    if isinstance(flt.get("to"), int) and year > flt["to"]:
        return False
    return True


def commands_from_signalset(sset: dict, *, year: int | None, source: str, layer: str) -> list[Command]:
    """OBDb signalset JSON -> commands. Unusable ones stay in the list with `unsupported` set (shown, never sent)."""
    ecu_entries = [e for e in (sset.get("ecu") or []) if isinstance(e, dict)]
    out: list[Command] = []
    for raw in sset.get("commands") or []:
        if not isinstance(raw, dict) or not isinstance(raw.get("cmd"), dict) or not raw["cmd"]:
            continue
        ok = _filter_ok(raw.get("filter"), year)
        if ok is False:
            continue
        sigs = [s for s in raw.get("signals") or [] if isinstance(s, dict) and isinstance(s.get("fmt"), dict) and s.get("id")]
        if not sigs:
            continue
        service_txt, pid_txt = next(iter(raw["cmd"].items()))
        hdr, rax = str(raw.get("hdr", "")).upper(), str(raw.get("rax", "")).upper()
        try:
            service, pid = parse_command_id(service_txt + pid_txt)
        except AddressError as e:
            out.append(Command(f"{hdr}.{rax}.{service_txt}{pid_txt}", 0, b"", None, hdr, rax, layer=layer, source=source,
                               unsupported=str(e)))
            continue
        unsupported = None
        address = None
        proto = raw.get("proto")
        if proto in ("9141-2", "14230"):
            unsupported = "Dit commando hoort bij een oude K-lijn-verbinding (ISO 9141/14230); die ondersteunt AutoCAN niet."
        else:
            try:
                address = resolve_obdb(hdr, rax or None, raw.get("pri"), raw.get("tst"), raw.get("eax"), allow_ext=True)
            except AddressError as e:
                unsupported = str(e)
        ecu_type = _ecu_type(ecu_entries, hdr, rax, raw.get("eax"), year)
        key_hdr = f"{hdr}:{str(raw['eax']).upper()}" if raw.get("eax") else hdr       # many modules share one header
        cmd = Command(command_key(key_hdr, rax, service, pid), service, pid, address, hdr, rax,
                      float(raw["freq"]) if isinstance(raw.get("freq"), (int, float)) else 1.0, [], layer, source,
                      year_uncertain=ok is None, ecu_type=ecu_type, unsupported=unsupported)
        for s in sigs:
            f = s["fmt"]
            if not isinstance(f.get("len"), int):
                continue
            cmd.signals.append(Signal(id=slug(s["id"]), name=str(s.get("name") or s["id"]), path=str(s.get("path") or ""),
                                      fmt=f, source=source, hidden=bool(s.get("hidden")), suggested=s.get("suggestedMetric")))
        if cmd.signals:
            out.append(cmd)
    return out


def _ecu_type(entries: list[dict], hdr: str, rax: str, eax: Any, year: int | None) -> str | None:
    """OBDb `ecu` rule: the matching entry that sets the most of eax/rax/filter wins."""
    best, best_score = None, -1
    for e in entries:
        if str(e.get("hdr", "")).upper() != hdr:
            continue
        score = 0
        if e.get("rax"):
            if str(e["rax"]).upper() != rax:
                continue
            score += 1
        if e.get("eax"):
            if str(e["eax"]).upper() != str(eax or "").upper():
                continue
            score += 1
        if e.get("filter"):
            if _filter_ok(e["filter"], year) is not True:
                continue
            score += 1
        if score > best_score:
            best, best_score = e.get("type"), score
    return best


def command_from_expression(*, header: str, command_id: str, expr_text: str, name: str, unit: str, vmin: float | None,
                            vmax: float | None, source: str, layer: str = "import", sig_id: str | None = None,
                            rax: str = "", init: str = "", when: Condition | None = None) -> Command:
    """A Torque / Car Scanner / WiCAN / hand-made PID. Raises ExprError / AddressError (Dutch) when unusable.

    `rax` is the reply id when it is not "request + 8" (WiCAN `ATCRA`). `init` is an AT text (`ATSH7E0;ATCRA7E8`): it only fills in
    the header and reply id the person left empty and is never sent (atinit.py). Without a header a mode 01 request goes to the
    functional address 7DF like in Torque; any other service needs a module address."""
    service, pid = parse_command_id(command_id)
    at = parse_at_init(init)
    header = (header or "").strip() or at.header or ""
    if not header and service == 0x01:
        header = "7DF"
    address = with_reply(resolve_text(header), rax or at.rax)
    compiled = compile_expr(expr_text)
    hdr = f"{address.tx_id:X}"
    cmd = Command(command_key(hdr, f"{address.rx_id:X}" if address.rx_id is not None else "", service, pid), service, pid,
                  address, hdr, f"{address.rx_id:X}" if address.rx_id is not None else "", 1.0, [], layer, source)
    cmd.signals.append(Signal(id=slug(sig_id or name), name=name, expr=compiled, unit=unit, vmin=vmin, vmax=vmax,
                              source=source, confidence="unverified", when=when))
    return cmd
