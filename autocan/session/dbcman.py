"""DBC manager: bundled DBCs (autocan/dbc) plus user uploads stored in <home>/dbc/. Decodes frames for the monitor.

The list of loaded DBCs is persisted in <home>/dbc/loaded.json so it survives a restart.

Next to DBC files it holds the other descriptions of v9/buses/described.py (LDF, FIBEX, EDS/DCF, NMEA 2000): same list, same decoding,
but ids of LIN and FlexRay are only found with `kind`. In a J1939 file the sender and the priority are part of the id: such a message is
also recognised from another sender, with that address behind its name (EEC1_SA21).
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import asyncio
import copy
import json
import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from .. import dbc as bundled
from ..v9.buses import described, fibex, n2k
from . import dbcconvert
from .durable import write_text_durable
from .errors import BadRequest, NotFound
from .paths import dbc_dir

log = logging.getLogger("autocan.session.dbc")

MAX_UPLOAD = 20 * 1024 * 1024
PARSE_TIMEOUT = 30.0
DEFAULT_LOADED = ["obd2_responses"]
_NAME_RE = re.compile(r"[^A-Za-z0-9_.\-]+")


def _no_mux(sig: object) -> object:
    """A copy of this signal that is no longer a multiplexer selector."""
    c = copy.copy(sig)
    c.is_multiplexer = False
    return c


@dataclass
class _Loaded:
    name: str
    source: str            # "meegeleverd" | "upload"
    db: object             # cantools Database, or v9/buses/described.Described
    kind: str = "can"      # "can" | "lin" | "flexray" | "canopen" | "n2k"
    j1939: bool = False    # the sender in the id does not count


def _parse_file(path: Path):
    import cantools  # local import: keeps startup fast

    return cantools.database.load_file(str(path), database_format="dbc", strict=False)


def _fmt_value(v) -> tuple[object, str]:
    """cantools value -> (JSON value, short text without unit)."""
    if hasattr(v, "name") and hasattr(v, "value"):          # NamedSignalValue (choices)
        return str(v.name), str(v.name)
    if isinstance(v, bool):
        return v, "ja" if v else "nee"
    if isinstance(v, int):
        return (v, str(v)) if abs(v) <= 2 ** 53 else (hex(v), hex(v))      # a browser would round a longer number
    if isinstance(v, float):
        if not math.isfinite(v):                       # e.g. float signal 0xFFFFFFFF = NaN: "invalid" marker
            return None, "ongeldig"
        r = round(v, 4)
        txt = f"{r:.4f}".rstrip("0").rstrip(".").replace(".", ",")
        return r, txt
    return str(v), str(v)


def is_j1939(db: object) -> bool:
    """The file says so itself (attributes VFrameFormat = J1939PG or ProtocolType = J1939)."""
    if any(getattr(m, "protocol", None) == "j1939" for m in getattr(db, "messages", [])):
        return True
    attrs = getattr(getattr(db, "dbc", None), "attributes", None) or {}
    return "1939" in str(getattr(attrs.get("ProtocolType"), "value", ""))


def _pgn(arb_id: int) -> int:
    """What a J1939 message is about: without priority and sender, and without the receiver of an addressed message."""
    return (arb_id >> 8 & 0x3FFFF) & (0x3FF00 if arb_id >> 16 & 0xFF < 240 else 0x3FFFF)


def j1939_gap(raw: int, bits: int) -> str | None:
    """J1939 has no empty field: all ones means "not available", and FE in the highest byte means the sensor reports a fault."""
    if not 2 <= bits <= 32:
        return None
    top = raw >> (bits - 8) if bits >= 8 else raw | 0xFF << bits & 0xFF
    return "niet beschikbaar" if top == 0xFF else "fout" if top == 0xFE and bits != 3 else None


class DbcManager:
    def __init__(self) -> None:
        self._loaded: list[_Loaded] = []
        self._index: dict[tuple[int, bool], object] = {}
        self._pgns: dict[int, tuple] = {}              # J1939: what a message is about -> (message, own decoder or None)
        self._nodes: dict[int, object] = {}            # CANopen: first id of a group of 127 nodes -> message
        self._kinds: dict[str, dict] = {"lin": {}, "flexray": {}}              # "lin": {id: message}, "flexray": {slot: [(first cycle, every, message)]}
        self._options_file = dbc_dir() / "options.json"
        self._options: dict[str, dict] = {}            # file name -> {"j1939": bool, "node": int}, what the user chose
        self._state_file = dbc_dir() / "loaded.json"
        self.left_out: list[str] = []          # messages of the last upload that a DBC can not hold
        self.version = 0          # bumps on every change (monitor re-decodes rows)
        described.set_active(self)

    # ---- persistence ------------------------------------------------------------------------
    async def restore(self) -> None:
        names = DEFAULT_LOADED
        try:
            if self._options_file.exists():
                raw = safe_loads(self._options_file.read_text(encoding="utf-8"))
                self._options = {str(k): v for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}
        except (OSError, ValueError) as e:
            log.warning("Keuzes bij signaalbestanden niet leesbaar: %s", e)
        try:
            if self._state_file.exists():
                raw = safe_loads(self._state_file.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    names = [str(x) for x in raw]
        except (OSError, ValueError) as e:
            log.warning("Lijst met geladen DBC's niet leesbaar: %s", e)
        for name in names:
            try:
                await self.load_bundled(name, persist=False)         # bundled, stored upload or an opendbc file: it knows all three
            except Exception as e:  # noqa: BLE001 - one bad DBC must not stop startup
                log.warning("DBC '%s' niet geladen: %s", name, e)

    def _persist(self) -> None:
        try:
            tmp = self._state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps([x.name for x in self._loaded]), encoding="utf-8")
            os.replace(tmp, self._state_file)
        except OSError as e:
            log.error("Lijst met geladen DBC's bewaren mislukt: %s", e)

    # ---- listing ----------------------------------------------------------------------------
    def loaded(self) -> list[dict]:
        return [{"name": x.name, "messages": len(getattr(x.db, "messages", [])), "source": x.source, **self._extra(x)}
                for x in self._loaded]

    def _extra(self, x: _Loaded) -> dict:
        if x.kind == "can":
            return {"j1939": x.j1939} if any(m.is_extended_frame for m in getattr(x.db, "messages", [])) else {}
        out = {"kind": x.kind}
        if x.kind == "canopen" and x.name.lower().endswith(".eds"):
            out["node"] = self._options.get(x.name, {}).get("node")
        return out

    def others(self) -> list[_Loaded]:
        return [x for x in self._loaded if x.kind != "can"]

    def available(self) -> list[dict]:
        out = [{"name": d["name"], "description": d["description"]} for d in bundled.available()]
        out.append({"name": n2k.NAME, "description": "NMEA 2000: motoren, tanks, positie en sensoren op een boot. Uit CANboat (Apache-2.0)."})
        names = {d["name"] for d in out}
        try:
            for p in sorted(dbc_dir().glob("*.dbc")) + sorted(x for x in dbc_dir().iterdir() if x.suffix in described.SUFFIXES):
                name = p.stem if p.suffix == ".dbc" else p.name
                if name not in names:
                    out.append({"name": name, "description": "Eigen bestand (eerder opgeladen)."})
        except OSError as e:
            log.warning("DBC-map niet leesbaar: %s", e)
        return out

    def is_loaded(self, name: str) -> bool:
        return any(x.name == name for x in self._loaded)

    # ---- loading ----------------------------------------------------------------------------
    async def _parse(self, path: Path, label: str):
        try:
            return await asyncio.wait_for(asyncio.to_thread(_parse_file, path), PARSE_TIMEOUT)
        except asyncio.TimeoutError as e:
            raise BadRequest(_t("DBC '{label}' inlezen duurt te lang.", label=label)) from e
        except Exception as e:  # noqa: BLE001 - cantools raises many types; show a Dutch message
            log.warning("DBC '%s' niet leesbaar: %s", label, e)
            raise BadRequest(_t("DBC '{label}' kan niet gelezen worden: {v}", label=label, v=str(e)[:200])) from e

    def _add(self, item: _Loaded, persist: bool) -> None:
        if item.kind == "can":
            item.j1939 = bool(self._options.get(item.name, {}).get("j1939", is_j1939(item.db)))
        self._loaded = [x for x in self._loaded if x.name != item.name] + [item]
        self._reindex()
        if persist:
            self._persist()
        log.info("DBC geladen: %s (%d berichten)", item.name, len(getattr(item.db, "messages", [])))

    async def set_option(self, name: str, *, j1939: bool | None = None, node: int | None = None) -> list[dict]:
        """What the user says about a file: its messages come from any sender (J1939), or the number of the CANopen device."""
        item = next((x for x in self._loaded if x.name == name), None)
        if item is None:
            raise NotFound(_t("DBC '{name}' is niet geladen.", name=name))
        chosen = dict(self._options.get(name, {}))
        if j1939 is not None and item.kind == "can":
            chosen["j1939"] = item.j1939 = j1939
        elif item.kind == "canopen":
            chosen["node"] = node
            item.db = await asyncio.to_thread(described.parse_file, dbc_dir() / name, node)
        self._options[name] = chosen
        await asyncio.to_thread(write_text_durable, self._options_file, json.dumps(self._options, ensure_ascii=False))
        self._reindex()
        return self.loaded()

    async def _load_other(self, name: str, persist: bool) -> list[dict]:
        """An LDF, FIBEX or EDS file the user loaded before."""
        try:
            db = await asyncio.wait_for(asyncio.to_thread(described.parse_file, dbc_dir() / name, self._options.get(name, {}).get("node")), PARSE_TIMEOUT)
        except asyncio.TimeoutError as e:
            raise BadRequest(_t("DBC '{label}' inlezen duurt te lang.", label=name)) from e
        self._add(_Loaded(name, "upload", db, db.kind), persist)
        return self.loaded()

    async def load_bundled(self, name: str, persist: bool = True) -> list[dict]:
        if name == n2k.NAME:
            self._add(_Loaded(name, "meegeleverd", await asyncio.to_thread(n2k.described), "n2k"), persist)
            return self.loaded()
        if Path(name).suffix in described.SUFFIXES and _NAME_RE.sub("_", name) == name and (dbc_dir() / name).is_file():
            return await self._load_other(name, persist)
        if name not in bundled.BUNDLED:
            if (dbc_dir() / f"{name}.dbc").is_file():
                return await self.load_stored(name, persist)
            opendbc = await self._opendbc(name)          # the opendbc files of autocan/vehicles/data (gzipped): VW, Toyota, Ford, ...
            if opendbc is not None:
                self._add(_Loaded(name, "meegeleverd", opendbc), persist)
                return self.loaded()
            raise NotFound(_t("DBC '{name}' bestaat niet.", name=name))
        try:
            db = await asyncio.wait_for(asyncio.to_thread(bundled.load, name), PARSE_TIMEOUT)
        except Exception as e:  # noqa: BLE001
            log.warning("meegeleverde DBC %s niet leesbaar: %s", name, e)
            raise BadRequest(_t("DBC '{name}' kan niet gelezen worden: {v}", name=name, v=str(e)[:200])) from e
        self._add(_Loaded(name, "meegeleverd", db), persist)
        return self.loaded()

    async def _opendbc(self, name: str):
        """The parsed bundled opendbc file `name` (MIT, autocan/vehicles/data/opendbc), or None when there is none."""
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,80}", name):
            return None
        from ..decode.fingerprint import DbcCatalog, default_dirs
        cat = DbcCatalog(default_dirs()[1:])
        entry = next((e for e in cat.entries() if e.name == name), None)
        if entry is None:
            return None
        return await asyncio.wait_for(asyncio.to_thread(cat.load, entry.path), PARSE_TIMEOUT)

    async def load_stored(self, name: str, persist: bool = True) -> list[dict]:
        safe = _NAME_RE.sub("_", name).strip("._")
        p = dbc_dir() / f"{safe}.dbc"
        if not safe or not p.is_file():
            raise NotFound(_t("DBC '{name}' bestaat niet.", name=name))
        db = await self._parse(p, safe)
        self._add(_Loaded(safe, "upload", db), persist)
        return self.loaded()

    async def load_upload(self, filename: str, data: bytes) -> list[dict]:
        """Store and load a file of the user. ARXML, KCD and SYM become a DBC here; `left_out` names what did not fit."""
        self.left_out = []
        suffix = Path(unquote(filename or "")).suffix.lower()
        if suffix != ".dbc" and suffix not in dbcconvert.KINDS and suffix not in described.SUFFIXES:
            raise BadRequest(_t("Kies een bestand met signalen: .dbc, .arxml, .kcd, .sym, .ldf, .xml, .eds of .dcf."))
        if len(data) > MAX_UPLOAD:
            raise BadRequest(_t("Dit DBC-bestand is groter dan 20 MB."))
        if not data.strip():
            raise BadRequest(_t("Dit DBC-bestand is leeg."))
        left_out: list[str] = []
        if suffix in described.SUFFIXES:
            return await self._upload_other(Path(unquote(filename)).stem, suffix, data)
        if suffix != ".dbc":
            label = unquote(filename)
            try:
                data, left_out = await asyncio.wait_for(asyncio.to_thread(dbcconvert.to_dbc, data, suffix), PARSE_TIMEOUT)
            except asyncio.TimeoutError as e:
                raise BadRequest(_t("DBC '{label}' inlezen duurt te lang.", label=label)) from e
            except BadRequest:
                raise
            except Exception as e:  # noqa: BLE001 - cantools raises many types; show a Dutch message
                log.warning("'%s' niet leesbaar: %s", label, e)
                raise BadRequest(_t("DBC '{label}' kan niet gelezen worden: {v}", label=label, v=str(e)[:200])) from e
        stem = _NAME_RE.sub("_", Path(unquote(filename)).stem).strip("._")[:80] or "eigen"
        if stem in bundled.BUNDLED:
            stem = f"{stem}_eigen"
        final = dbc_dir() / f"{stem}.dbc"
        tmp = dbc_dir() / f".{stem}.upload.tmp"
        try:
            await asyncio.to_thread(tmp.write_bytes, data)
            db = await self._parse(tmp, unquote(filename))
            await asyncio.to_thread(os.replace, tmp, final)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError as e:
                    log.warning("tijdelijk DBC-bestand niet verwijderd: %s", e)
        self._add(_Loaded(stem, "upload", db), True)
        self.left_out = left_out
        return self.loaded()

    async def _upload_other(self, stem: str, suffix: str, data: bytes) -> list[dict]:
        name = (_NAME_RE.sub("_", stem).strip("._")[:80] or "eigen") + suffix
        try:
            db = await asyncio.wait_for(asyncio.to_thread(described.parse, data, suffix, self._options.get(name, {}).get("node")), PARSE_TIMEOUT)
        except asyncio.TimeoutError as e:
            raise BadRequest(_t("DBC '{label}' inlezen duurt te lang.", label=name)) from e
        except BadRequest:
            raise
        except Exception as e:  # noqa: BLE001 - a damaged file ends in a sentence
            log.warning("'%s' niet leesbaar: %s", name, e)
            raise BadRequest(_t("DBC '{label}' kan niet gelezen worden: {v}", label=name, v=str(e)[:200])) from e
        tmp = dbc_dir() / f".{name}.upload.tmp"
        await asyncio.to_thread(tmp.write_bytes, data)
        await asyncio.to_thread(os.replace, tmp, dbc_dir() / name)
        self._add(_Loaded(name, "upload", db, db.kind), True)
        self.left_out = list(db.left_out)
        return self.loaded()

    def unload(self, name: str) -> list[dict]:
        if not self.is_loaded(name):
            raise NotFound(_t("DBC '{name}' is niet geladen.", name=name))
        self._loaded = [x for x in self._loaded if x.name != name]
        self._reindex()
        self._persist()
        log.info("DBC verwijderd: %s", name)
        return self.loaded()

    def _reindex(self) -> None:
        idx: dict[tuple[int, bool], object] = {}
        pgns: dict[int, tuple] = {}
        nodes: dict[int, object] = {}
        kinds: dict[str, dict] = {"lin": {}, "flexray": {}}
        for item in self._loaded:        # first loaded wins on an id clash
            kind = getattr(item, "kind", "can")
            if kind == "lin":
                for m in item.db.messages:
                    kinds["lin"].setdefault(m.frame_id, m)
                continue
            if kind == "flexray":
                for slot, entries in item.db.slots.items():
                    kinds["flexray"].setdefault(slot, []).extend(entries)
                continue
            free = {id(m) for entries in item.db.slots.values() for _a, _b, m in entries} if kind == "canopen" else ()
            for m in getattr(item.db, "messages", []):
                if kind == "n2k" or (getattr(item, "j1939", False) and m.is_extended_frame):
                    pgns.setdefault(_pgn(int(m.frame_id)), (m, getattr(item.db, "decoder", None)))
                if id(m) in free:
                    nodes.setdefault(int(m.frame_id), m)
                elif kind != "n2k":
                    idx.setdefault((int(m.frame_id), bool(m.is_extended_frame)), m)
        self._index, self._pgns, self._nodes, self._kinds = idx, pgns, nodes, kinds
        self.version += 1

    @staticmethod
    def _plain_signals(m: object, data: bytes) -> dict:
        """A multiplexer value the DBC does not describe: the signals that are always present are still valid."""
        if not m.is_multiplexed():
            return {}
        try:
            flat = [s for s in m.signals if not s.multiplexer_ids]
            plain = type(m)(frame_id=m.frame_id, name=m.name, length=m.length, signals=[_no_mux(s) for s in flat],
                            is_extended_frame=m.is_extended_frame, strict=False)
            return plain.decode(data, decode_choices=True, scaling=True, allow_truncated=True)
        except Exception:  # noqa: BLE001
            return {}

    def database(self, name: str) -> tuple[str, object]:
        """(source, cantools database) of a loaded DBC."""
        for item in self._loaded:
            if item.name == name and item.kind != "can":
                raise BadRequest(_t("Dit soort bestand leest AutoCAN alleen. Bewerken kan met een DBC-bestand."))
            if item.name == name:
                return item.source, item.db
        raise NotFound(_t("DBC '{name}' is niet geladen.", name=name))

    @staticmethod
    def user_name(name: str) -> str:
        """A safe file name (without .dbc) for a DBC of the user: never the name of a file that AutoCAN ships."""
        stem = _NAME_RE.sub("_", name).strip("._")[:80] or "eigen"
        from ..decode.fingerprint import DbcCatalog, default_dirs
        shipped = {e.name for e in DbcCatalog(default_dirs()[1:]).entries()} | set(bundled.BUNDLED)
        while stem in shipped:
            stem = f"{stem}_eigen"
        return stem

    async def save_user(self, name: str, text: str) -> str:
        """Write a DBC text into the user's folder (checked by parsing it) and load it. Returns the file's stem."""
        stem = await asyncio.to_thread(self.user_name, name)
        await self.load_upload(f"{stem}.dbc", text.encode("cp1252", errors="replace"))
        stem = self._loaded[-1].name                      # the person's own file goes first: it wins on a shared id
        self._loaded = [self._loaded[-1]] + self._loaded[:-1]
        self._reindex()
        self._persist()
        return stem

    # ---- decoding ---------------------------------------------------------------------------
    def _find(self, arb_id: int, extended: bool) -> tuple[object | None, str]:
        """(message, what to put behind its name). The exact id first, then the same J1939 message of another sender, then a CANopen node."""
        m = self._index.get((arb_id, extended))
        if m is not None:
            return m, ""
        if extended:
            hit = self._pgns.get(_pgn(arb_id)) if self._pgns else None
            return (hit[0], f"_SA{arb_id & 0xFF:02X}") if hit is not None else (None, "")
        if self._nodes and arb_id & 0x7F:
            m = self._nodes.get(arb_id & 0x780)
            if m is not None:
                return m, f"_{arb_id & 0x7F}"
        return None, ""

    def message(self, arb_id: int, extended: bool, kind: str = "can"):
        if kind != "can":
            found = self._kinds.get(kind, {}).get(arb_id)
            return found if kind != "flexray" else found[0][2] if found else None
        return self._find(arb_id, extended)[0]

    def message_name(self, arb_id: int, extended: bool, kind: str = "can") -> str | None:
        if kind == "flexray":
            return " / ".join(m.name for m in fibex.pick(self._kinds["flexray"].get(arb_id, []), None)) or None
        m, tail = (self.message(arb_id, extended, kind), "") if kind != "can" else self._find(arb_id, extended)
        return m.name + tail if m is not None else None

    def decode(self, arb_id: int, extended: bool, data: bytes, *, kind: str = "can", cycle: int | None = None,
               whole: bytes | None = None) -> tuple[str, list[dict]] | None:
        """(message name, signals). `cycle` only counts on FlexRay; `whole` is the message that frames of a boat form together."""
        if kind == "flexray":
            options = fibex.pick(self._kinds["flexray"].get(arb_id, []), cycle)
            if len(options) != 1:                      # shared slot and no cycle: the names, never a guess
                return (" / ".join(m.name for m in options), []) if options else None
            return self._read(options[0], data, "", False)
        if kind != "can":
            m = self._kinds.get(kind, {}).get(arb_id)
            return self._read(m, data, "", False) if m is not None else None
        m, tail = self._find(arb_id, extended)
        if m is None:
            return None
        hit = self._pgns.get(_pgn(arb_id)) if extended and self._pgns else None
        if hit is None or (not tail and hit[0] is not m):
            return self._read(m, data, tail, False)
        found = hit[1](arb_id, bytes(data), whole) if hit[1] is not None else None
        return (found[0] + tail, found[1]) if found is not None else self._read(m, data, tail, True)

    def _read(self, m: object, data: bytes, tail: str, j1939: bool) -> tuple[str, list[dict]]:
        try:
            vals = m.decode(bytes(data), decode_choices=True, scaling=True, allow_truncated=True)
        except Exception as e:  # noqa: BLE001 - a frame that does not fit the DBC is normal; show no signals
            log.debug("DBC-decodering %s faalde: %s", m.name, e)
            vals = self._plain_signals(m, bytes(data))
            if not vals:
                return m.name + tail, []
        missing = self._not_available(m, bytes(data)) if j1939 else {}
        sigs = []
        units = {s.name: (s.unit or "") for s in m.signals}
        for name, v in vals.items():
            value, txt = _fmt_value(v)
            if name in missing and not isinstance(value, str):
                value, txt = None, missing[name]
            unit = units.get(name, "")
            sigs.append({"name": name, "value": value, "unit": unit,
                         "text": f"{txt} {unit}".strip() if value is not None and not isinstance(value, str) else txt})
        return m.name + tail, sigs

    @staticmethod
    def _not_available(m: object, data: bytes) -> dict[str, str]:
        raw = m.decode(data, decode_choices=False, scaling=False, allow_truncated=True)
        out = {}
        for s in m.signals:
            v = raw.get(s.name)
            why = j1939_gap(v, s.length) if isinstance(v, int) and not s.is_signed else None
            if why:
                out[s.name] = why
        return out

    def has_gaps(self, arb_id: int, extended: bool) -> bool:
        """Whether a raw value of this message can mean "no value" (j1939_gap): a graph must not draw those."""
        hit = self._pgns.get(_pgn(arb_id)) if extended else None
        return hit is not None and hit[0] is self._find(arb_id, extended)[0]
