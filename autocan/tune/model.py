"""Shared types of the Tunen module (docs/V4.md). Lead-owned: do not change; propose changes in your report.

Nothing here has been tested on a real ECU. Addresses are offsets into the calibration image (bytes), not CPU addresses,
unless a definition says otherwise (CalDef.base_address is subtracted when loading).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class DataType(str, Enum):
    U8 = "u8"
    S8 = "s8"
    U16 = "u16"
    S16 = "s16"
    U32 = "u32"
    S32 = "s32"
    F32 = "f32"

    @property
    def size(self) -> int:
        return {"u8": 1, "s8": 1, "u16": 2, "s16": 2, "u32": 4, "s32": 4, "f32": 4}[self.value]


# Roles a profile may touch (docs/V4.md T3). Definitions may tag tables with a role; users may tag in the UI.
ROLES = (
    "torque_limit",        # max engine torque / driver demand ceiling
    "torque_request",      # pedal -> torque map
    "boost_target",        # boost / charge pressure target
    "boost_limit",         # boost ceiling
    "ignition_base",       # base ignition advance
    "ignition_knock",      # knock limit / knock retard tables (only lowered = safer)
    "lambda_wot",          # full-load enrichment target
    "rev_limit",
    "speed_limit",
    "throttle_response",
    "other",
)

# Categories (policy.classify). "verboden_*" are hard-refused (T2).
CATEGORIES = (
    "brandstof", "ontsteking", "lucht_turbo", "koppel", "begrenzers", "pedaal", "versnellingsbak", "koeling",
    "diagnose", "overig",
    "verboden_emissie", "verboden_kilometer", "verboden_immobilizer", "verboden_vin",
)


@dataclass(slots=True)
class Axis:
    name: str
    unit: str = ""
    address: int | None = None        # None = fixed values below
    count: int = 1
    dtype: DataType = DataType.U16
    big_endian: bool = True
    scale: str = "X"                  # expression in X (raw) -> physical, see tune/scaling.py
    values: list[float] | None = None  # fixed axis values when address is None
    editable: bool = False            # True when the definition loader found the axis in the image (address set) and its
                                      # formula can be inverted; AxisEdit then writes it (docs/V5.md, as-bewerking)


@dataclass(slots=True)
class TableDef:
    name: str
    address: int
    rows: int = 1
    cols: int = 1
    dtype: DataType = DataType.U16
    big_endian: bool = True
    scale: str = "X"
    unit: str = ""
    description: str = ""
    category: str = "overig"          # from the definition when present; policy.classify decides the final one
    role: str | None = None           # one of ROLES or None
    x_axis: Axis | None = None        # columns
    y_axis: Axis | None = None        # rows
    column_major: bool = False
    phys_min: float | None = None
    phys_max: float | None = None
    source_id: str = ""               # id/uniqueid in the source definition


@dataclass(slots=True)
class CalDef:
    id: str                           # sha256 of the definition file
    name: str
    fmt: str                          # "xdf" | "a2l" | "romraider" | "json" | "csv" | "mappack"
    tables: list[TableDef] = field(default_factory=list)
    base_address: int = 0
    image_size: int | None = None
    family: str | None = None         # FamilyInfo.key when known
    ecu_match: dict = field(default_factory=dict)  # e.g. {"software": "...", "hardware": "..."} from the definition
    warnings: list[str] = field(default_factory=list)  # Dutch, shown to the user (skipped tables, unsupported features)


@dataclass(slots=True)
class EcuIdent:
    address: int                      # diagnostic request id (11 or 29 bit)
    extended: bool = False
    dids: dict[str, str] = field(default_factory=dict)  # "F187" -> printable/hex
    hardware: str | None = None
    software: str | None = None
    serial: str | None = None
    vin: str | None = None
    supplier: str | None = None
    family: str | None = None
    family_confidence: str = "onbekend"  # "hoog" | "middel" | "laag" | "onbekend"

    @property
    def key(self) -> str:
        return f"{self.family or 'onbekend'}:{self.hardware or '?'}:{self.software or '?'}:{self.serial or '?'}"


@dataclass(slots=True)
class CalImage:
    id: str                           # sha256 hex of data
    size: int
    source: str                       # "import" | "autocan_read" | "edited" | "sim"
    label: str = ""
    ecu_key: str | None = None
    stock: bool = False
    parent: str | None = None         # id of the image it was edited from
    created: float = 0.0
    note: str = ""
    data: bytes = b""                 # not serialised in listings


@dataclass(slots=True)
class TableValues:
    name: str
    values: list[list[float]]         # rows x cols, physical units
    raw: list[list[int | float]]
    x: list[float] | None = None
    y: list[float] | None = None
    unit: str = ""


@dataclass(slots=True)
class Edit:
    table: str                        # TableDef.name
    row: int
    col: int
    value: float                      # new physical value
    reason: str = ""                  # Dutch


@dataclass(slots=True)
class AxisEdit:
    table: str                        # TableDef.name whose axis is changed
    axis: str                         # "x" (columns) | "y" (rows)
    index: int                        # point on the axis
    value: float                      # new physical value
    reason: str = ""                  # Dutch


@dataclass(slots=True)
class EditSet:
    edits: list[Edit] = field(default_factory=list)
    profile: str | None = None
    author: str = "mens"              # "mens" | "profiel" | "agent:<name>"
    note: str = ""
    axis_edits: list[AxisEdit] = field(default_factory=list)


@dataclass(slots=True)
class LimitIssue:
    severity: str                     # "blok" | "let_op"
    table: str
    message: str                      # Dutch
    cells: list[tuple[int, int]] = field(default_factory=list)
    rule: str = ""                    # "T2" | "T3-delta" | "T3-torque" | "T3-lspi" | "range" | ...


@dataclass(slots=True)
class FamilyInfo:
    key: str
    name: str
    supplier: str
    kind: str                         # "motor" | "versnellingsbak"
    obd_read: bool | None = None      # None = onbekend
    obd_write: bool | None = None
    bench: bool | None = None
    boot: bool | None = None
    tools: list[str] = field(default_factory=list)
    vehicles: list[str] = field(default_factory=list)
    autocan: str = "lezen_importeren"  # what AutoCAN itself can do: "lezen_importeren" | "volledig" (sim only)
    notes_nl: str = ""
    sources: list[str] = field(default_factory=list)
    confidence: str = "laag"
    match: dict = field(default_factory=dict)  # hints for ident matching (supplier/hardware prefixes) from research only


@dataclass(slots=True)
class Finding:
    level: str                        # "goed" | "let_op" | "stop"
    text: str                         # Dutch
    signal: str = ""
    t_from: float | None = None
    t_to: float | None = None
    basis: str = ""                   # "t.o.v. stock-log" | "indicatief (forumbron)" | "gemeten"


@dataclass(slots=True)
class Health:
    verdict: str                      # "goed" | "let_op" | "stop" | "onbekend"
    findings: list[Finding] = field(default_factory=list)
    summary_nl: str = ""
    wot_windows: int = 0
