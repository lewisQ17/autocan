"""External sensors for Tunen: wideband lambda and EGT onto the SignalBus (docs/V4.md, pro area "sensors").

What is implemented, and why only this (no invented protocols):
* `aem_xseries`  AEM X-Series wideband over CAN (AEMnet). Verified against the AEM 30-0300 instruction manual (see
  docs/research/tune-pro-bronnen.md): 29-bit id 0x00000180-0x0000018F, 500 kbit/s, 100 Hz, DLC 8, big endian (Motorola),
  bytes 0-1 lambda u16 x 0.0001, bytes 2-3 oxygen s16 x 0.001 %, byte 4 system volts u8 x 0.1 V. The flag bits of byte 5 could
  not be read reliably from the public text, so they are NOT interpreted: validity comes from a plausibility check only.
* `can_fields`   a user-described CAN frame (id, offset, width, endian, scale): covers any CAN analog module or wideband whose
  documentation the user has. Combine with a user DBC through `dbc_analog` when the DBC already decodes the volts.
* `dbc_analog`   a SignalBus key (for instance `dbc.ANALOG1.CH0`, produced by a user DBC) in volts, mapped linearly to
  lambda / EGT with two calibration points the user takes from the sensor's data sheet.
* `serial_frame` a user-described fixed-length serial frame (sync bytes, length, optional checksum, fields).
* `spartan3_can` 14Point7 Spartan 3 CAN output, verified against the official user manual of 2021 (section 10): 11-bit id 0x400
  (configurable on the device, so a parameter), 500 kbit/s, 50 Hz, DLC 4: bytes 0-1 lambda u16 /1000 big endian, byte 2 sensor
  temperature x10 C, byte 3 status (the maker has not disclosed it: kept raw, NEVER interpreted). Warm-up is inferred from the
  sensor temperature (below 700 C, our inference, labelled as such); during warm-up or an implausible lambda NO lambda is published and the last one is removed (verwijderd) with
  SignalBus.unpublish, so neither the channel view nor the bus keeps an old number.
* `innovate_isp2` Innovate ISP2 serial stream (LC-1, LC-2, LM-1, multi-channel devices), verified against the primary spec "Innovate
  Serial Protocol 2 (ISP2) specification (preliminary)", 5/3/2004 (Seriallog-2.pdf, archive URL in `PROTOCOLS`; facts only, own code).
  19200 8N1, one packet every 81.92 ms, big-endian 16-bit words, header + n words; command-response packets are skipped. AutoCAN ONLY
  LISTENS: it never transmits an ISP2 command (no calibrate, erase, listen or name-list). Per Func code the state is honest: lambda is
  only published for Func 000; error codes are shown as a number only (their meaning is not documented). ISP1 (no header) is not covered.
  The AFR comes from the spec formula with the device's own multiplier (LM-1's, else the first LC-1's), not from a stoich setting.
  Aux-box words are exposed as raw counts; volts only labelled "bij standaard 10 bit" (the width can be 10 to 13 bits).
Still unknown, so NO built-in decoder (unknown stays unknown): the old Innovate MTS/ISP1 stream without header and the Spartan serial/UART stream (manual documents only an
ASCII command console, no baud rate, no measurement stream). The user can describe those as `serial_frame` / `can_fields`.
The registry reports that honestly (`PROTOCOLS`).

Output keys on the SignalBus: `ext_lambda` (`ext_lambda_2` ...), `ext_afr`, `ext_o2_pct`, `egt_1..n`, `ext_<name>` for custom
channels. Values outside a plausible range are dropped and counted, never clamped. Nothing here was tested on a real sensor.
"""
from __future__ import annotations

from ...i18n import t as _t
import asyncio
import logging
import math
import re
import struct
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ...core.model import CanFrame
from ...session.errors import BadRequest
from ...session.signals import Signal, SignalBus

log = logging.getLogger("autocan.tune.pro.sensors")

AEM_ID_FIRST, AEM_ID_LAST = 0x180, 0x18F
SPARTAN3_ID = 0x400             # default CAN id of the Spartan 3 (SETCANID can change it)
SPARTAN3_WARM_C = 700.0         # below this sensor temperature we call it "opwarmen" (our inference, not a manufacturer value)
STATE_NL = {"ok": "Meet", "opwarmen": "Opwarmen: de sensor is nog niet op temperatuur, nog geen lambda",
            "geen_geldig_signaal": "Geen geldig signaal: de waarde ligt buiten het geloofwaardige bereik",
            "o2_niveau": "O2-niveau (geen lambda)", "kalibratie_bezig": "vrije-lucht-kalibratie bezig (geen lambda)",
            "kalibratie_nodig": "vrije-lucht-kalibratie nodig (geen lambda)", "verwarmingskalibratie": "verwarmingskalibratie (geen lambda)",
            "foutcode": "foutcode (betekenis niet gedocumenteerd)", "gereserveerd": "gereserveerd"}
ISP2_BAUD = 19200
ISP2_AUX_MAX = 16               # aux words that are shown/published at most per packet
STOICH_PETROL = 14.7            # standard value for petrol (the user may enter another fuel's value)
LAMBDA_RANGE = (0.5, 2.5)       # plausible for a wideband sensor; outside this a reading is dropped
EGT_RANGE_C = (-50.0, 1500.0)
CUSTOM_KEY_RE = re.compile(r"^ext_[a-z][a-z0-9_]{0,23}$")
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
MAX_CHANNELS = 16
ROLES = ("lambda", "afr", "egt", "custom")
TYPES = ("aem_xseries", "can_fields", "dbc_analog", "serial_frame", "spartan3_can", "innovate_isp2")
SERIAL_BUF_MAX = 4096

# Honest registry (what AutoCAN decodes by itself, and what it does not).
PROTOCOLS: list[dict] = [
    {"id": "aem_xseries", "naam": "AEM X-Series (AEMnet, CAN)", "status": "ingebouwd",
     "bron": "https://www.manualslib.com/manual/1273740/Aem-30-0300.html?page=11",
     "uitleg_nl": "29-bit id 0x180, 500 kbit/s. Vlaggen van byte 5 worden niet gelezen: de waarde wordt alleen op plausibiliteit gecontroleerd."},
    {"id": "can_fields", "naam": "Eigen CAN-bericht (zelf beschreven)", "status": "ingebouwd",
     "bron": "", "uitleg_nl": "Je geeft id, byte-positie, breedte, volgorde en schaal uit de handleiding van je module."},
    {"id": "dbc_analog", "naam": "0-5 V via CAN-module en eigen DBC", "status": "ingebouwd", "bron": "",
     "uitleg_nl": "Een DBC-signaal in volt wordt met twee ijkpunten omgerekend naar lambda of EGT."},
    {"id": "serial_frame", "naam": "Eigen serieel frame (zelf beschreven)", "status": "ingebouwd", "bron": "",
     "uitleg_nl": "Sync-bytes, lengte, optionele controlesom en velden beschrijf je zelf."},
    {"id": "spartan3_can", "naam": "14Point7 Spartan 3 (CAN)", "status": "ingebouwd",
     "bron": "https://cdn.shopify.com/s/files/1/0189/1312/files/Spartan_3_User_Manual_05f586d2-18ff-4d86-b72b-8c1d7818e26d.pdf",
     "uitleg_nl": "11-bit id 0x400 (instelbaar op het toestel), 500 kbit/s. Lambda en sensortemperatuur worden gelezen; de statusbyte "
                  "is door de fabrikant niet vrijgegeven en wordt niet gebruikt. Opwarmen wordt afgeleid uit de sensortemperatuur."},
    {"id": "innovate_isp2", "naam": "Innovate ISP2 (LC-1, LC-2, LM-1, meerkanaals, serieel)", "status": "ingebouwd",
     "bron": "https://web.archive.org/web/2015/http://www.innovatemotorsports.com/support/downloads/Seriallog-2.pdf",
     "uitleg_nl": "19200 baud, 8N1, pakketten met koptwoord. AutoCAN luistert alleen en stuurt nooit een commando naar de sensor. "
                  "Lambda wordt alleen getoond als de sensor 'lambda geldig' meldt; foutcodes worden als getal getoond (betekenis niet "
                  "gedocumenteerd). ISP1 (stroom zonder koptwoord) wordt niet ondersteund."},
    {"id": "innovate_mts", "naam": "Innovate MTS / ISP1 (zonder koptwoord)", "status": "onbekend", "bron": "",
     "uitleg_nl": "Geen ingebouwde decoder voor de oude stroom zonder koptwoord (ISP1). Heeft je Innovate-toestel ISP2 (met koptwoord), "
                  "kies dan 'Innovate ISP2'. Anders beschrijf je het frame zelf als 'Eigen serieel frame'."},
    {"id": "spartan_serial", "naam": "14Point7 Spartan (serieel/USB)", "status": "onbekend", "bron": "",
     "uitleg_nl": "Geen ingebouwde decoder: de handleiding beschrijft de seriele poort alleen als tekstcommando's. Een meetstroom en "
                  "de baud-snelheid staan er niet in. Gebruik de CAN-uitgang (Spartan 3) of beschrijf zelf een frame."},
]


class SensorError(BadRequest):
    pass


# ---------------------------------------------------------------- pure helpers
def lambda_key(index: int) -> str:
    return "ext_lambda" if index <= 1 else f"ext_lambda_{index}"


def afr_key(index: int) -> str:
    return "ext_afr" if index <= 1 else f"ext_afr_{index}"


def o2_key(index: int) -> str:
    return "ext_o2_pct" if index <= 1 else f"ext_o2_pct_{index}"


def egt_key(index: int) -> str:
    return f"egt_{max(1, index)}"


def log_columns(indices_lambda: int = 1, indices_egt: int = 0) -> tuple[dict[str, str], dict[str, str]]:
    """(extra, units) for `TuneLogger.start(extra=..., extra_units=...)`: column name -> SignalBus key."""
    extra: dict[str, str] = {}
    units: dict[str, str] = {}
    for i in range(1, max(0, indices_lambda) + 1):
        extra[lambda_key(i)] = lambda_key(i)
        units[lambda_key(i)] = ""
        extra[afr_key(i)] = afr_key(i)
        units[afr_key(i)] = ""
    for i in range(1, max(0, indices_egt) + 1):
        extra[egt_key(i)] = egt_key(i)
        units[egt_key(i)] = "°C"
    return extra, units


def decode_aem_xseries(frame: CanFrame, arb_id: int = AEM_ID_FIRST) -> dict | None:
    """Decode one AEM X-Series AEMnet frame, or None when it is not that frame. No flag interpretation (see module doc)."""
    if frame.error or not frame.extended or frame.fd or frame.arb_id != arb_id or len(frame.data) < 5:
        return None
    lam_raw, o2_raw, volts_raw = struct.unpack(">HhB", frame.data[:5])
    return {"lambda": lam_raw * 0.0001, "o2_pct": o2_raw * 0.001, "volts": volts_raw * 0.1}


def decode_spartan3_can(frame: CanFrame, arb_id: int = SPARTAN3_ID) -> dict | None:
    """Decode one Spartan 3 CAN frame (11-bit id, DLC 4), or None when it is not that frame.

    `lambda` is None unless the state is "ok" (never a lambda during warm-up or for an implausible value);
    `lambda_raw` is the plain number from the frame. `status_byte` is returned raw and never interpreted."""
    if frame.error or frame.extended or frame.fd or frame.arb_id != arb_id or len(frame.data) != 4:
        return None
    d = frame.data
    lam = ((d[0] << 8) | d[1]) / 1000.0
    temp = d[2] * 10.0
    if temp < SPARTAN3_WARM_C:
        state = "opwarmen"
    elif not LAMBDA_RANGE[0] <= lam <= LAMBDA_RANGE[1]:
        state = "geen_geldig_signaal"
    else:
        state = "ok"
    return {"lambda": lam if state == "ok" else None, "lambda_raw": lam, "sensor_temp_c": temp, "status_byte": d[3], "state": state}


@dataclass(slots=True)
class Field:
    role: str                 # lambda | afr | egt | custom
    offset: int               # byte offset in the frame (CAN: in the data; serial: from the first sync byte)
    width: int = 2            # 1, 2 or 4 bytes
    signed: bool = False
    big_endian: bool = True
    scale: float = 1.0
    add: float = 0.0
    unit: str = ""
    index: int = 1            # sensor number (lambda 2, egt 3, ...)
    key: str = ""             # custom role only: ext_<name>

    def extract(self, data: bytes) -> float | None:
        if self.offset < 0 or self.offset + self.width > len(data):
            return None
        chunk = data[self.offset:self.offset + self.width]
        raw = int.from_bytes(chunk, "big" if self.big_endian else "little", signed=self.signed)
        return raw * self.scale + self.add

    def to_json(self) -> dict:
        return {"role": self.role, "offset": self.offset, "width": self.width, "signed": self.signed,
                "big_endian": self.big_endian, "scale": self.scale, "add": self.add, "unit": self.unit,
                "index": self.index, "key": self.key}


def _flt(v: Any, what: str, lo: float, hi: float, default: float | None = None) -> float:
    if v is None or v == "":
        if default is None:
            raise SensorError(_t("{what} is verplicht.", what=what))
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise SensorError(_t("{what} moet een getal zijn.", what=what))
    f = float(v)
    if not math.isfinite(f) or not lo <= f <= hi:
        raise SensorError(_t("{what} moet tussen {lo} en {hi} liggen.", what=what, lo=format(lo, "g"), hi=format(hi, "g")))
    return f


def parse_field(o: Any) -> Field:
    if not isinstance(o, dict):
        raise SensorError(_t("Een veld moet een object zijn."))
    role = o.get("role")
    if role not in ROLES:
        raise SensorError(_t("Veld: kies een rol (lambda, afr, egt of custom)."))
    width = int(_flt(o.get("width"), "De breedte", 1, 4, 2))
    if width not in (1, 2, 4):
        raise SensorError(_t("De breedte van een veld is 1, 2 of 4 bytes."))
    key = str(o.get("key") or "")
    if role == "custom" and not CUSTOM_KEY_RE.match(key):
        raise SensorError(_t("Een eigen kanaal heet ext_<naam> (kleine letters, cijfers, _)."))
    return Field(role=role, offset=int(_flt(o.get("offset"), "De byte-positie", 0, 64)), width=width,
                 signed=bool(o.get("signed", False)), big_endian=bool(o.get("big_endian", True)),
                 scale=_flt(o.get("scale"), "De schaal", -1e9, 1e9, 1.0), add=_flt(o.get("add"), "De optelling", -1e9, 1e9, 0.0),
                 unit=str(o.get("unit") or "")[:12], index=int(_flt(o.get("index"), "Het sensornummer", 1, 8, 1)), key=key)


# ---------------------------------------------------------------- channel = one configured source
@dataclass
class Channel:
    id: str
    type: str
    label: str = ""
    index: int = 1
    stoich: float = STOICH_PETROL
    # aem_xseries / can_fields
    arb_id: int = AEM_ID_FIRST
    extended: bool = True
    bus: int | None = None
    state: str | None = None          # spartan3_can: ok | opwarmen | geen_geldig_signaal
    fields: list[Field] = field(default_factory=list)
    # dbc_analog
    source_key: str = ""
    volt_lo: float = 0.0
    volt_hi: float = 5.0
    val_lo: float = 0.0
    val_hi: float = 0.0
    role: str = "lambda"
    # serial_frame
    transport: str = "serial"
    address: str = ""
    options: dict = field(default_factory=dict)
    sync: bytes = b""
    length: int = 0
    checksum: str = "none"
    # live counters
    ok: int = 0
    rejected: int = 0
    bad_frames: int = 0
    last_t: float = 0.0
    last: dict = field(default_factory=dict)
    state_text: str = ""              # innovate_isp2: Dutch text with numbers (warm-up %, error code)
    lambdas: list = field(default_factory=list)   # innovate_isp2: per lambda channel {index, state, state_nl}

    def to_json(self, live: bool = False) -> dict:
        o: dict = {"id": self.id, "type": self.type, "label": self.label, "index": self.index, "stoich": self.stoich}
        if self.type in ("aem_xseries", "can_fields", "spartan3_can"):
            o.update(arb_id=self.arb_id, extended=self.extended, bus=self.bus)
        if self.type in ("can_fields", "serial_frame"):
            o["fields"] = [f.to_json() for f in self.fields]
        if self.type == "dbc_analog":
            o.update(source_key=self.source_key, volt_lo=self.volt_lo, volt_hi=self.volt_hi, val_lo=self.val_lo,
                     val_hi=self.val_hi, role=self.role)
        if self.type in ("serial_frame", "innovate_isp2"):
            o.update(transport=self.transport, address=self.address, options=self.options)
        if self.type == "serial_frame":
            o.update(sync=self.sync.hex(), length=self.length, checksum=self.checksum)
        if live:
            o.update(state=self.state, state_nl=self.state_text or STATE_NL.get(self.state or "", ""))
            if self.type == "innovate_isp2":
                o["lambdas"] = list(self.lambdas)
            o.update(ok=self.ok, rejected=self.rejected, bad_frames=self.bad_frames, last=dict(self.last),
                     age_s=round(time.time() - self.last_t, 1) if self.last_t else None)
        return o


def parse_channel(o: Any) -> Channel:
    """Validate a channel description from the UI/agent. Raises SensorError (Dutch)."""
    if not isinstance(o, dict):
        raise SensorError(_t("Een sensorkanaal moet een JSON-object zijn."))
    cid = str(o.get("id") or "")
    if not ID_RE.match(cid):
        raise SensorError(_t("Geef het kanaal een korte naam (kleine letters, cijfers, _)."))
    typ = o.get("type")
    if typ not in TYPES:
        raise SensorError("Onbekend type. Kies: " + ", ".join(TYPES) + ". Innovate zonder koptwoord (ISP1) en de seriele Spartan zijn niet ingebouwd (formaat onbekend).")
    ch = Channel(id=cid, type=typ, label=str(o.get("label") or "")[:60], index=int(_flt(o.get("index"), "Het sensornummer", 1, 8, 1)),
                 stoich=_flt(o.get("stoich"), "De stoichiometrische AFR", 5.0, 20.0, STOICH_PETROL))
    if typ in ("aem_xseries", "can_fields", "spartan3_can"):
        dflt = {"aem_xseries": AEM_ID_FIRST, "spartan3_can": SPARTAN3_ID}.get(typ)
        ch.arb_id = int(_flt(o.get("arb_id"), "Het CAN-id", 0, 0x7FF if typ == "spartan3_can" else 0x1FFFFFFF, dflt))
        ch.extended = bool(o.get("extended", True)) if typ == "can_fields" else typ == "aem_xseries"
        b = o.get("bus")
        ch.bus = None if b in (None, "") else int(_flt(b, "Het buskanaal", 0, 7))
        if typ == "aem_xseries" and not AEM_ID_FIRST <= ch.arb_id <= AEM_ID_LAST:
            raise SensorError(_t("Een AEM X-Series gebruikt id 0x180 t/m 0x18F."))
    if typ in ("can_fields", "serial_frame"):
        fl = o.get("fields")
        if not isinstance(fl, list) or not fl or len(fl) > 8:
            raise SensorError(_t("Beschrijf 1 tot 8 velden."))
        ch.fields = [parse_field(f) for f in fl]
    if typ == "dbc_analog":
        ch.source_key = str(o.get("source_key") or "")
        if not re.match(r"^[A-Za-z0-9_.\-]{1,120}$", ch.source_key):
            raise SensorError(_t("Geef de SignalBus-sleutel van het volt-signaal (bv. dbc.ANALOG1.CH0)."))
        ch.role = o.get("role", "lambda")
        if ch.role not in ("lambda", "egt"):
            raise SensorError(_t("Rol voor een volt-kanaal: lambda of egt."))
        ch.volt_lo = _flt(o.get("volt_lo"), "Volt (laag)", -50, 50, 0.0)
        ch.volt_hi = _flt(o.get("volt_hi"), "Volt (hoog)", -50, 50, 5.0)
        ch.val_lo = _flt(o.get("val_lo"), "Waarde bij laag", -1e6, 1e6)
        ch.val_hi = _flt(o.get("val_hi"), "Waarde bij hoog", -1e6, 1e6)
        if ch.volt_hi == ch.volt_lo:
            raise SensorError(_t("De twee ijkpunten mogen niet dezelfde spanning hebben."))
    if typ == "innovate_isp2":
        ch.transport = str(o.get("transport") or "serial")
        ch.address = str(o.get("address") or "")[:200]
        if not ch.address:
            raise SensorError(_t("Geef de seriële poort of het adres."))
        opts = o.get("options") or {}
        baud = opts.get("baud") if isinstance(opts, dict) else None
        ch.options = {"baud": int(_flt(baud, "De baudsnelheid", 1200, 1000000, ISP2_BAUD))}
    if typ == "serial_frame":
        ch.transport = str(o.get("transport") or "serial")
        ch.address = str(o.get("address") or "")[:200]
        if not ch.address:
            raise SensorError(_t("Geef de seriële poort of het adres."))
        opts = o.get("options") or {}
        ch.options = {k: v for k, v in opts.items() if k in ("baud",)} if isinstance(opts, dict) else {}
        try:
            ch.sync = bytes.fromhex(str(o.get("sync") or ""))
        except ValueError:
            raise SensorError(_t("De sync-bytes zijn hexadecimaal (bv. 'B2').")) from None
        if not 1 <= len(ch.sync) <= 4:
            raise SensorError(_t("Geef 1 tot 4 sync-bytes."))
        ch.length = int(_flt(o.get("length"), "De framelengte", len(ch.sync) + 1, 64))
        ch.checksum = o.get("checksum", "none")
        if ch.checksum not in ("none", "sum8", "xor8"):
            raise SensorError(_t("Controlesom: none, sum8 of xor8 (laatste byte van het frame)."))
        for f in ch.fields:
            if f.offset + f.width > ch.length - (1 if ch.checksum != "none" else 0):
                raise SensorError(_t("Een veld valt buiten het frame."))
    return ch


# ---------------------------------------------------------------- publishing
class SensorHub:
    """Holds the channels, decodes frames/bytes/signals and publishes onto the SignalBus."""

    def __init__(self, bus: SignalBus, clock: Callable[[], float] = time.time):
        self.bus = bus
        self._clock = clock
        self.channels: dict[str, Channel] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._offs: dict[str, Callable[[], None]] = {}
        self._parsers: dict[str, SerialFrameParser] = {}

    # --- config
    def set_channels(self, items: list[Any]) -> list[Channel]:
        if not isinstance(items, list) or len(items) > MAX_CHANNELS:
            raise SensorError(_t("Geef een lijst met hoogstens {MAX_CHANNELS} kanalen.", MAX_CHANNELS=MAX_CHANNELS))
        chans = [parse_channel(o) for o in items]
        if len({c.id for c in chans}) != len(chans):
            raise SensorError(_t("Elk kanaal heeft een eigen naam."))
        self.stop_all()
        self.channels = {c.id: c for c in chans}
        for c in chans:
            if c.type == "serial_frame":
                self._parsers[c.id] = SerialFrameParser(c)
            elif c.type == "innovate_isp2":
                self._parsers[c.id] = Isp2Parser()
        self._subscribe_dbc()
        return chans

    def _subscribe_dbc(self) -> None:
        for c in self.channels.values():
            if c.type == "dbc_analog" and c.id not in self._offs:
                self._offs[c.id] = self.bus.subscribe(self._make_dbc_listener(c))

    def stop_all(self) -> None:
        for t in self._tasks.values():
            t.cancel()
        self._tasks.clear()
        for off in self._offs.values():
            off()
        self._offs.clear()

    # --- publishing
    def _put(self, ch: Channel, key: str, value: float, unit: str, label: str) -> None:
        self.bus.publish(key, round(value, 4), unit, "extern", label, t=self._clock())
        ch.last[key] = round(value, 4)

    def _drop(self, ch: Channel, key: str) -> None:
        ch.last.pop(key, None)
        self.bus.unpublish(key)

    def _publish_lambda(self, ch: Channel, lam: float, index: int) -> bool:
        if not LAMBDA_RANGE[0] <= lam <= LAMBDA_RANGE[1]:
            ch.rejected += 1
            return False
        self._put(ch, lambda_key(index), lam, "", f"Lambda (extern {index})")
        self._put(ch, afr_key(index), lam * ch.stoich, "", f"AFR (extern {index})")
        return True

    def _publish_egt(self, ch: Channel, c: float, index: int) -> bool:
        if not EGT_RANGE_C[0] <= c <= EGT_RANGE_C[1]:
            ch.rejected += 1
            return False
        self._put(ch, egt_key(index), c, "°C", f"Uitlaattemperatuur {index}")
        return True

    def _publish_fields(self, ch: Channel, data: bytes) -> None:
        any_ok = False
        for f in ch.fields:
            v = f.extract(data)
            if v is None or not math.isfinite(v):
                ch.rejected += 1
                continue
            if f.role == "lambda":
                any_ok |= self._publish_lambda(ch, v, f.index)
            elif f.role == "afr":
                any_ok |= self._publish_lambda(ch, v / ch.stoich, f.index)
            elif f.role == "egt":
                any_ok |= self._publish_egt(ch, v, f.index)
            else:
                self._put(ch, f.key, v, f.unit, f.key)
                any_ok = True
        if any_ok:
            ch.ok += 1
            ch.last_t = self._clock()

    def feed_frame(self, frame: CanFrame) -> None:
        """Hand every received CAN frame to this (cheap; wire it as the adapter monitor callback or from an existing one)."""
        for ch in self.channels.values():
            if ch.type not in ("aem_xseries", "can_fields", "spartan3_can") or frame.error or frame.arb_id != ch.arb_id:
                continue
            if ch.bus is not None and frame.bus != ch.bus:
                continue
            if ch.type == "aem_xseries":
                d = decode_aem_xseries(frame, ch.arb_id)
                if d is None:
                    continue
                if self._publish_lambda(ch, d["lambda"], ch.index):
                    self._put(ch, o2_key(ch.index), d["o2_pct"], "%", "Zuurstof (extern)")
                    ch.ok += 1
                    ch.last_t = self._clock()
            elif ch.type == "spartan3_can":
                self._feed_spartan3(ch, frame)
            elif frame.extended == ch.extended:
                self._publish_fields(ch, bytes(frame.data))

    def _feed_spartan3(self, ch: Channel, frame: CanFrame) -> None:
        if frame.extended:
            return
        d = decode_spartan3_can(frame, ch.arb_id)
        if d is None:
            ch.bad_frames += 1          # right id, wrong length (or FD): counted, never guessed at
            return
        ch.state = d["state"]
        ch.last_t = self._clock()       # every decoded frame proves the link; ch.ok only counts valid measurements
        self._put(ch, f"ext_lsu_temp_c{'' if ch.index <= 1 else '_' + str(ch.index)}", d["sensor_temp_c"], "°C", f"Sensortemperatuur (extern {ch.index})")
        if d["state"] == "ok":
            self._publish_lambda(ch, d["lambda"], ch.index)
            ch.ok += 1
            return
        for k in (lambda_key(ch.index), afr_key(ch.index)):
            self._drop(ch, k)           # no old lambda in the view or on the bus while the sensor is not measuring
        if d["state"] == "geen_geldig_signaal":
            ch.rejected += 1

    def _make_dbc_listener(self, ch: Channel) -> Callable[[Signal], None]:
        def on(sig: Signal) -> None:
            if sig.key != ch.source_key or isinstance(sig.value, bool) or not isinstance(sig.value, (int, float)):
                return
            v = float(sig.value)
            val = ch.val_lo + (v - ch.volt_lo) * (ch.val_hi - ch.val_lo) / (ch.volt_hi - ch.volt_lo)
            ok = self._publish_lambda(ch, val, ch.index) if ch.role == "lambda" else self._publish_egt(ch, val, ch.index)
            if ok:
                ch.ok += 1
                ch.last_t = self._clock()
        return on

    def feed_serial(self, channel_id: str, chunk: bytes) -> int:
        """Feed bytes of a serial channel; returns the number of decoded frames. (Used by the reader task and by tests.)"""
        ch, parser = self.channels.get(channel_id), self._parsers.get(channel_id)
        if ch is None or parser is None:
            return 0
        frames = parser.feed(chunk)
        ch.bad_frames = parser.bad
        for fr in frames:
            if ch.type == "innovate_isp2":
                self._feed_isp2(ch, fr)
            else:
                self._publish_fields(ch, fr)
        return len(frames)

    def _feed_isp2(self, ch: Channel, pkt: dict) -> None:
        """Publish one decoded ISP2 sensor packet. Read-only: nothing is ever sent to the sensor."""
        any_ok = False
        states: list[tuple[int, str, str]] = []
        for i, c in enumerate(pkt["channels"]):
            idx = ch.index + i
            state, text = isp2_state(c)
            lam_k, afr_k, o2_k = lambda_key(idx), afr_key(idx), o2_key(idx)
            if state == "ok":
                if self._publish_lambda_only(ch, c["lambda"], idx):
                    any_ok = True
                    if c["afr"] is not None:
                        self._put(ch, afr_k, c["afr"], "", f"AFR (extern {idx})")
                else:
                    state, text = "geen_geldig_signaal", STATE_NL["geen_geldig_signaal"]
                    self._drop(ch, afr_k)
            else:
                for k in (lam_k, afr_k):
                    self._drop(ch, k)    # never keep showing an old lambda while the sensor is not measuring
                if state == "o2_niveau":
                    if c["l"] / 10.0 <= 100.0:
                        self._put(ch, o2_k, c["l"] / 10.0, "%", f"Zuurstof (extern {idx})")
                    else:
                        ch.rejected += 1
            if state != "o2_niveau":
                self._drop(ch, o2_k)
            states.append((idx, state, text))
        if pkt.get("battery_v") is not None:
            self._put(ch, "ext_isp2_volt", pkt["battery_v"], "V", "Voedingsspanning sensor (ISP2)")
            any_ok = True
        else:
            self._drop(ch, "ext_isp2_volt")
        raws = list(pkt.get("lm1_aux") or []) + list(pkt.get("aux") or [])
        for k, raw in enumerate(raws[:ISP2_AUX_MAX], 1):
            self._put(ch, f"ext_isp2_aux{k}_raw", raw, "tellen", f"Hulpingang {k} (ruwe waarde)")
            if raw <= 1023:
                ch.last[f"isp2_aux{k}_volt_bij_10bit"] = round(raw * 5.0 / 1023, 4)   # only valid if the input is 10 bit (default)
            else:
                ch.last.pop(f"isp2_aux{k}_volt_bij_10bit", None)
            any_ok = True
        for k in range(len(raws[:ISP2_AUX_MAX]) + 1, ISP2_AUX_MAX + 1):
            self._drop(ch, f"ext_isp2_aux{k}_raw")
            ch.last.pop(f"isp2_aux{k}_volt_bij_10bit", None)
        bad = [x for x in states if x[1] == "geen_geldig_signaal"]
        ch.rejected += len(bad)
        first = next((x for x in states if x[1] != "ok"), states[0] if states else None)
        ch.state = first[1] if first else None
        ch.lambdas = [{"index": i, "state": st, "state_nl": tx} for i, st, tx in states]
        ch.state_text = ("" if not states else tx0 if len(states) == 1 and (tx0 := states[0][2]) else
                         "; ".join(f"Sensor {i}: {tx}" for i, _, tx in states))
        if any_ok:
            ch.ok += 1
        ch.last_t = self._clock()     # every decoded packet proves the link is alive (warm-up, calibration, error codes too)

    def _publish_lambda_only(self, ch: Channel, lam: float, index: int) -> bool:
        if not LAMBDA_RANGE[0] <= lam <= LAMBDA_RANGE[1]:
            return False
        self._put(ch, lambda_key(index), lam, "", f"Lambda (extern {index})")
        return True

    # --- serial reader (uses the existing transports)
    def start_serial(self, channel_id: str, transport: Any = None) -> None:
        ch = self.channels.get(channel_id)
        if ch is None or ch.type not in ("serial_frame", "innovate_isp2"):
            raise SensorError(_t("Dit kanaal is geen serieel kanaal."))
        if channel_id in self._tasks and not self._tasks[channel_id].done():
            return
        self._tasks[channel_id] = asyncio.get_running_loop().create_task(self._serial_loop(ch, transport))

    async def _serial_loop(self, ch: Channel, transport: Any) -> None:
        from ...core.transport import make_transport
        t = transport or make_transport(ch.transport, ch.address, ch.options)
        try:
            await t.open()
            while True:
                chunk = await t.read(256, timeout=0.5)
                if chunk:
                    self.feed_serial(ch.id, chunk)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - a broken sensor link must never break the app
            ch.last["fout"] = str(e)[:200]
            log.warning("sensor %s gestopt: %s", ch.id, e)
        finally:
            try:
                await t.close()
            except Exception:  # noqa: BLE001
                pass

    async def start_can(self, adapter: Any) -> None:
        """Convenience: read raw frames from the adapter into feed_frame (filters on the configured ids). The adapter has ONE monitor
        callback: when something else already monitors, the integrator should call feed_frame from there instead."""
        ids = sorted({c.arb_id for c in self.channels.values() if c.type in ("aem_xseries", "can_fields", "spartan3_can")})
        if ids:
            await adapter.start_monitor(self.feed_frame, None, [(i, 0x1FFFFFFF) for i in ids])

    def start_all(self) -> None:
        self._subscribe_dbc()
        for c in self.channels.values():
            if c.type in ("serial_frame", "innovate_isp2"):
                self.start_serial(c.id)

    def status(self) -> dict:
        now = self._clock()
        return {"channels": [c.to_json(live=True) for c in self.channels.values()], "protocols": PROTOCOLS,
                            "keys": sorted({k for c in self.channels.values() for k in c.last if k.startswith(("ext_", "egt_"))}),
                "uitleg_nl": "Externe sensoren zijn niet op een echte auto getest. Waarden buiten het geloofwaardige bereik worden "
                             "weggelaten en geteld.", "now": round(now, 3)}


def isp2_state(c: dict) -> tuple[str, str]:
    """(state, Dutch text) of one ISP2 lambda sub-channel from its Func code (spec table). Text only has what the spec documents."""
    f, n = c["func"], c["l"]
    pct = f"{n / 10:.1f}".replace(".", ",")
    if f == 0:
        return "ok", STATE_NL["ok"]
    if f == 1:
        return "o2_niveau", f"O2-niveau {pct} % (geen lambda)"
    if f == 2:
        return "kalibratie_bezig", "vrije-lucht-kalibratie bezig (geen lambda)"
    if f == 3:
        return "kalibratie_nodig", "vrije-lucht-kalibratie nodig (geen lambda)"
    if f == 4:
        return "opwarmen", f"opwarmen ({pct} %) van de bedrijfstemperatuur, nog geen lambda"
    if f == 5:
        return "verwarmingskalibratie", f"verwarmingskalibratie (afteller {n}, geen lambda)"
    if f == 6:
        return "foutcode", f"foutcode {n} (betekenis niet gedocumenteerd)"
    return "gereserveerd", (f"gereserveerd (flash-niveau {pct} %)" if c["kind"] == "lm1" else "gereserveerd")


def _w_plain(w: tuple[int, int]) -> bool:
    return (w[0] & 0xC0) == 0 and (w[1] & 0x80) == 0


def _w_val(w: tuple[int, int]) -> int:
    return ((w[0] & 0x3F) << 7) | (w[1] & 0x7F)


def _isp2_body(words: list[tuple[int, int]], n: int) -> tuple[str, dict | None]:
    """Decode the n words after a sensor-data header. ('bad'|'partial'|'ok', result). `words` may be incomplete (then 'partial' unless
    what is there is already wrong), so a false header is rejected early instead of swallowing the next real packet."""
    chans: list[dict] = []
    aux: list[int] = []
    lm1_aux: list[int] = []
    battery: float | None = None
    recording = False
    i = 0
    while i < len(words):
        b0, b1 = words[i]
        if (b0 & 0xA2) == 0xA2 and (b1 & 0x80):
            return "bad", None                       # a header inside a packet
        if (b0 & 0xA2) == 0x80 and not (b1 & 0x80):  # LM-1: 8 words, only first after the header
            if i != 0 or n < 8:
                return "bad", None
            if i + 8 > len(words):
                for w in words[1:]:
                    if not _w_plain(w):
                        return "bad", None
                return "partial", None
            blk = words[i:i + 8]
            if not all(_w_plain(w) for w in blk[1:]):
                return "bad", None
            mb, bv = (blk[2][0] >> 3) & 0x07, ((blk[2][0] & 0x07) << 7) | (blk[2][1] & 0x7F)
            battery = bv * 5.0 * mb / 1023 if mb else None        # mb = 0: multiplier meaning not documented -> no volts
            lm1_aux = [_w_val(w) for w in blk[3:8]]
            recording = bool(b0 & 0x40)
            chans.append({"kind": "lm1", "func": (b0 >> 2) & 7, "af": ((b0 & 1) << 7) | (b1 & 0x7F), "l": _w_val(blk[1])})
            i += 8
        elif (b0 & 0xE2) == 0x42 and not (b1 & 0x80):  # LC-1 pair
            if i + 1 >= len(words):
                return "partial", None
            if not _w_plain(words[i + 1]):
                return "bad", None
            chans.append({"kind": "lc1", "func": (b0 >> 2) & 7, "af": ((b0 & 1) << 7) | (b1 & 0x7F), "l": _w_val(words[i + 1])})
            i += 2
        elif _w_plain(words[i]):
            aux.append(_w_val(words[i]))
            i += 1
        else:
            return "bad", None
    if len(words) < n:
        return "partial", None
    mult = chans[0]["af"] if chans and chans[0]["kind"] == "lm1" else next((c["af"] for c in chans if c["kind"] == "lc1"), 0)
    for c in chans:
        c["lambda"] = c["l"] / 1000.0 + 0.5 if c["func"] == 0 else None
        c["afr"] = (c["l"] + 500) * mult / 10000.0 if c["func"] == 0 and mult else None
    return "ok", {"channels": chans, "battery_v": battery, "lm1_aux": lm1_aux, "aux": aux, "lm1_recording": recording}


class Isp2Parser:
    """Resynchronising reader for the Innovate ISP2 stream (header + n words, big endian). Listen-only: it has no output path.

    Header = bit 15, 13, 9 and 7 set: (b0 & 0xA2) == 0xA2 and (b1 & 0x80); length n = words that follow. D/S (bit 12) = 0 is a command
    response: skipped. A header whose body does not decode is counted in `bad` and the parser moves on one byte."""

    def __init__(self, max_buf: int = SERIAL_BUF_MAX):
        self.buf = bytearray()
        self.bad = 0
        self.max_buf = max_buf

    def feed(self, chunk: bytes) -> list[dict]:
        self.buf += chunk
        out: list[dict] = []
        buf = self.buf
        while True:
            i = 0
            while i + 1 < len(buf) and not ((buf[i] & 0xA2) == 0xA2 and (buf[i + 1] & 0x80)):
                i += 1
            if i + 1 >= len(buf):
                del buf[:i]                                     # keep at most the last byte (could be a header's first byte)
                break
            del buf[:i]
            n = ((buf[0] & 1) << 7) | (buf[1] & 0x7F)
            total = 2 + 2 * n
            if not buf[0] & 0x10:                               # command response: skip, never interpret
                if len(buf) < total:
                    if len(buf) > self.max_buf:
                        self.bad += 1
                        del buf[:1]
                        continue
                    break
                del buf[:total]
                continue
            avail = min(n, (len(buf) - 2) // 2)
            words = [(buf[2 + 2 * k], buf[3 + 2 * k]) for k in range(avail)]
            status, res = _isp2_body(words, n) if n else ("ok", None)
            if status == "bad" or (status == "partial" and len(buf) > self.max_buf):
                self.bad += 1
                del buf[:1]
                continue
            if status == "partial":
                break
            if res is not None:
                res.update(sensor_data=True, recording=bool(buf[0] & 0x40), can_log=bool(buf[0] & 0x08))
                out.append(res)
            del buf[:total]
        if len(buf) > self.max_buf:
            del buf[:len(buf) - self.max_buf]
        return out


class SerialFrameParser:
    """Resynchronising parser for fixed-length frames that start with sync bytes (generic, user-described)."""

    def __init__(self, ch: Channel):
        self.sync, self.length, self.checksum = ch.sync, ch.length, ch.checksum
        self.buf = bytearray()
        self.bad = 0

    def feed(self, chunk: bytes) -> list[bytes]:
        self.buf += chunk
        out: list[bytes] = []
        while True:
            i = self.buf.find(self.sync)
            if i < 0:
                del self.buf[:max(0, len(self.buf) - len(self.sync) + 1)]
                break
            if i:
                del self.buf[:i]
            if len(self.buf) < self.length:
                break
            fr = bytes(self.buf[:self.length])
            if self._ok(fr):
                out.append(fr)
                del self.buf[:self.length]
            else:
                self.bad += 1
                del self.buf[:1]
        if len(self.buf) > SERIAL_BUF_MAX:
            del self.buf[:-self.length]
        return out

    def _ok(self, fr: bytes) -> bool:
        if self.checksum == "none":
            return True
        body, cs = fr[:-1], fr[-1]
        if self.checksum == "sum8":
            return sum(body) & 0xFF == cs
        x = 0
        for b in body:
            x ^= b
        return x == cs


# ---------------------------------------------------------------- simulated sensors (tests, demo)
def sim_aem_frame(lam: float, o2_pct: float = 0.0, volts: float = 13.8, arb_id: int = AEM_ID_FIRST, bus: int = 0) -> CanFrame:
    """A frame laid out like the AEM X-Series description above. SIMULATED: made by us from the same description."""
    data = struct.pack(">HhB", int(round(lam * 10000)), int(round(o2_pct * 1000)), int(round(volts * 10))) + b"\x00\x00\x00"
    return CanFrame(arb_id=arb_id, data=data, extended=True, bus=bus)


def sim_spartan3_frame(lam: float, temp_c: float = 780.0, status: int = 0, arb_id: int = SPARTAN3_ID, bus: int = 0) -> CanFrame:
    """A frame laid out like the Spartan 3 manual (section 10). SIMULATED: made by us from that description."""
    data = struct.pack(">HBB", int(round(lam * 1000)), int(round(temp_c / 10)), status)
    return CanFrame(arb_id=arb_id, data=data, extended=False, bus=bus)


def sim_serial_frame(ch: Channel, values: dict[int, float]) -> bytes:
    """Pack field values (by field position) into one frame of a serial_frame channel (inverse of Field.extract)."""
    buf = bytearray(ch.length)
    buf[:len(ch.sync)] = ch.sync
    for i, v in values.items():
        f = ch.fields[i]
        raw = int(round((v - f.add) / f.scale))
        buf[f.offset:f.offset + f.width] = raw.to_bytes(f.width, "big" if f.big_endian else "little", signed=f.signed)
    if ch.checksum == "sum8":
        buf[-1] = sum(buf[:-1]) & 0xFF
    elif ch.checksum == "xor8":
        x = 0
        for b in buf[:-1]:
            x ^= b
        buf[-1] = x
    return bytes(buf)


def sim_isp2_header(n_words: int, recording: bool = False, can_log: bool = False, sensor_data: bool = True) -> bytes:
    """ISP2 header word for `n_words` following words (bit layout of the spec). SIMULATED."""
    return bytes([0xA2 | (0x40 if recording else 0) | (0x10 if sensor_data else 0) | (0x08 if can_log else 0) | ((n_words >> 7) & 1),
                  0x80 | (n_words & 0x7F)])


def sim_isp2_packet(lc1: list[dict] | None = None, lm1: dict | None = None, aux: list[int] | tuple = (), recording: bool = False,
                    can_log: bool = False, response_words: int | None = None) -> bytes:
    """A packet laid out like the ISP2 spec. `lc1` items {func, af, l}; `lm1` {func, af, l, bv, mb, aux[5]} (always first);
    `aux` raw counts of other aux words; `response_words=n` makes a command-response packet (D/S = 0) of n filler words.
    SIMULATED: made by us from the same description; nothing was tested on a real device."""
    if response_words is not None:
        return sim_isp2_header(response_words, sensor_data=False) + b"\x00\x00" * response_words
    body = b""
    if lm1 is not None:
        af, l, f = lm1.get("af", 147), lm1.get("l", 0), lm1.get("func", 0)
        bv, mb = lm1.get("bv", 0), lm1.get("mb", 0)
        ax = list(lm1.get("aux") or [0] * 5)
        body += bytes([0x80 | (0x40 if recording else 0) | (f << 2) | (af >> 7), af & 0x7F, l >> 7, l & 0x7F,
                       (mb << 3) | (bv >> 7), bv & 0x7F])
        for a in ax:
            body += bytes([a >> 7, a & 0x7F])
    for c in lc1 or []:
        af, l, f = c.get("af", 147), c.get("l", 0), c.get("func", 0)
        body += bytes([0x42 | (f << 2) | (af >> 7), af & 0x7F, l >> 7, l & 0x7F])
    for a in aux:
        body += bytes([a >> 7, a & 0x7F])
    return sim_isp2_header(len(body) // 2, recording, can_log) + body
