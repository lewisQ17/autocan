"""Which DBC fits the traffic on a bus? Compares the ids and lengths seen with every DBC in the catalog.

Idea from docs/research/datasources.md section 9 step 5. Catalog scan is a plain text pass over the BO_ lines, so all DBCs
cost milliseconds; only the winner is parsed with cantools.

`DbcCatalog(dirs)` is the whole interface: it takes any set of folders with *.dbc and *.dbc.gz files (the bundled opendbc files
are gzipped; until v3.2 only plain files were scanned, so no bundled opendbc file was ever found by a real app). By default that
is autocan/dbc and autocan/vehicles/data/opendbc.
"""
from __future__ import annotations

import gzip
import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("autocan.decode.fingerprint")

MIN_HITS = 5                # fewer equal id+length pairs than this is coincidence between DBCs with common low ids
MIN_SHARE = 0.2             # share of the ids seen on the bus that the DBC must explain
CLEAR_MARGIN = 1.25         # the winner must beat the runner-up by this factor, or the match is marked uncertain
MAX_FILE = 4 * 1024 * 1024
SKIP = {"obd2_responses"}   # diagnostic answers, present on every car: says nothing about the model
SIM_ONLY = frozenset({"autocan_giulia_body_sim"})   # made up for the simulator: never offered as a match for a real car
_BO = re.compile(r"^BO_\s+(\d+)\s+(\w+)\s*:\s*(\d+)", re.M)
_BO_LINE = re.compile(r"^(BO_\s+)(\d+)(\s)", re.M)
_ESTIMATE = re.compile(r"estimated|tbd|unknown|guess", re.I)
_CM_SG = re.compile(r'^CM_\s+SG_\s+(\d+)\s+(\w+)\s+"([^"]*)"', re.M)
EXTENDED_FLAG = 0x80000000


def default_dirs() -> list[Path]:
    root = Path(__file__).resolve().parent.parent
    return [root / "dbc", root / "vehicles" / "data" / "opendbc"]


@dataclass(frozen=True, slots=True)
class DbcEntry:
    name: str
    path: Path
    ids: dict[tuple[int, bool], int]        # (id, extended) -> length in bytes


@dataclass(frozen=True, slots=True)
class DbcMatch:
    bus: int
    name: str
    path: Path
    hits: int
    seen: int
    size: int
    certain: bool
    runner_up: str | None

    def to_json(self) -> dict:
        share = self.hits / self.seen if self.seen else 0.0
        return {"bus": self.bus, "name": self.name, "ids_matched": self.hits, "ids_seen": self.seen, "ids_in_dbc": self.size,
                "match": round(share, 2), "certain": self.certain, "runner_up": self.runner_up}


def dbc_name(path: Path) -> str:
    """`fca_giorgio.dbc` and `fca_giorgio.dbc.gz` are both called `fca_giorgio`."""
    n = path.name
    for suffix in (".gz", ".dbc"):
        if n.endswith(suffix):
            n = n[: -len(suffix)]
    return n


def read_dbc_text(path: Path) -> str:
    """Text of a plain or gzipped DBC file (opendbc files are latin-1 in places; nothing here needs exact characters)."""
    if path.name.endswith(".gz"):
        with gzip.open(path, "rb") as fh:
            return fh.read(MAX_FILE + 1).decode("utf-8", errors="replace")
    return path.read_text(encoding="utf-8", errors="replace")


def split_id(raw: int) -> tuple[int, bool]:
    if raw & EXTENDED_FLAG:
        return raw & 0x1FFFFFFF, True
    return raw, raw > 0x7FF                   # opendbc writes some 29-bit ids without the flag


def parse_ids(text: str) -> dict[tuple[int, bool], int]:
    out: dict[tuple[int, bool], int] = {}
    for m in _BO.finditer(text):
        if int(m.group(1)) == 3221225472:      # Vector's placeholder for "signals without message"
            continue
        out[split_id(int(m.group(1)))] = int(m.group(3))
    return out


class DbcCatalog:
    def __init__(self, dirs: list[Path] | None = None, hide_sim=None):
        self._dirs = [Path(d) for d in (dirs if dirs is not None else default_dirs())]
        self._hide_sim = hide_sim if hide_sim is not None else (lambda: False)      # True: the simulator-only files are not offered
        self._entries: list[DbcEntry] | None = None
        self._dbs: dict[Path, object] = {}

    def entries(self) -> list[DbcEntry]:
        if self._entries is None:
            self._entries = self._scan()
        return self._entries

    def _scan(self) -> list[DbcEntry]:
        out, names = [], set()
        for d in self._dirs:
            try:
                paths = sorted([*d.rglob("*.dbc"), *d.rglob("*.dbc.gz")]) if d.is_dir() else []
            except OSError as e:
                log.warning("DBC-map niet leesbaar: %s", e)
                continue
            for p in paths:
                name = dbc_name(p)
                if name in SKIP or name in names:
                    continue
                try:
                    if p.stat().st_size > MAX_FILE:
                        continue
                    ids = parse_ids(read_dbc_text(p))
                except (OSError, EOFError) as e:
                    log.warning("DBC '%s' niet leesbaar: %s", p.name, e)
                    continue
                if ids:
                    names.add(name)
                    out.append(DbcEntry(name, p, ids))
        return out

    def load(self, path: Path):
        """The parsed database, or None if cantools cannot read it. Extended ids missing bit 31 are flagged in memory only."""
        if path in self._dbs:
            return self._dbs[path]
        import cantools  # local import: keeps startup fast

        db = None
        try:
            text = _flag_extended(read_dbc_text(path))
            db = cantools.database.load_string(text, database_format="dbc", strict=False)
        except Exception as e:  # noqa: BLE001 - cantools raises many types; a bad file must not stop decoding
            log.warning("DBC '%s' niet leesbaar: %s", path.name, e)
        self._dbs[path] = db
        return db

    @staticmethod
    def estimates(path: Path) -> set[tuple[int, str]]:
        """(raw id, signal) whose DBC comment says the scale is estimated or to be determined."""
        try:
            text = read_dbc_text(path)
        except (OSError, EOFError):
            return set()
        return {(int(m.group(1)), m.group(2)) for m in _CM_SG.finditer(text) if _ESTIMATE.search(m.group(3))}

    def best(self, seen: dict[tuple[int, int, bool], int]) -> dict[int, DbcMatch]:
        """Per bus the best DBC for `seen` ((bus, id, extended) -> length); buses without a credible match are absent."""
        per_bus: dict[int, dict[tuple[int, bool], int]] = {}
        for (bus, arb, ext), dlc in seen.items():
            per_bus.setdefault(bus, {})[(arb, ext)] = dlc
        out: dict[int, DbcMatch] = {}
        for bus, ids in per_bus.items():
            scored = []
            hide = self._hide_sim()
            for e in self.entries():
                if hide and e.name in SIM_ONLY:
                    continue
                hits = sum(1 for k, dlc in ids.items() if e.ids.get(k) == dlc)
                if hits < MIN_HITS or hits / len(ids) < MIN_SHARE:
                    continue
                share, coverage = hits / len(ids), hits / len(e.ids)
                scored.append((hits * (share + coverage) / 2, hits, e))
            if not scored:
                continue
            scored.sort(key=lambda s: (-s[0], s[2].name))
            score, hits, e = scored[0]
            runner = scored[1] if len(scored) > 1 else None
            certain = runner is None or score >= runner[0] * CLEAR_MARGIN
            out[bus] = DbcMatch(bus, e.name, e.path, hits, len(ids), len(e.ids), certain, runner[2].name if runner else None)
        return out


def _flag_extended(text: str) -> str:
    def fix(m: re.Match) -> str:
        raw = int(m.group(2))
        if 0x7FF < raw < EXTENDED_FLAG:
            raw |= EXTENDED_FLAG
        return f"{m.group(1)}{raw}{m.group(3)}"
    return _BO_LINE.sub(fix, text)


class BroadcastVin:
    """Chassis number a Giulia or Stelvio sends by itself on the drive bus (0x416: byte 0 is the part, bytes 1 to 7 hold seven characters).
    Feed it frames; `vin` is there once all three parts were seen and together form 17 allowed characters followed by zeros."""
    ID = 0x416
    _OK = re.compile(rb"[A-HJ-NPR-Z0-9]{17}\x00{4}")

    def __init__(self) -> None:
        self._parts: dict[int, bytes] = {}
        self.vin: str | None = None

    def feed(self, arb_id: int, data: bytes) -> str | None:
        if arb_id == self.ID and len(data) == 8 and data[0] < 3:
            self._parts[data[0]] = bytes(data[1:])
            whole = b"".join(self._parts.get(i, b"") for i in range(3))
            if self._OK.fullmatch(whole):
                self.vin = whole[:17].decode("ascii")
        return self.vin
