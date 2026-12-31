"""DBC manager: bundled DBCs (autocan/dbc) plus user uploads stored in <home>/dbc/. Decodes frames for the monitor.

The list of loaded DBCs is persisted in <home>/dbc/loaded.json so it survives a restart.
"""
from __future__ import annotations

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
from . import dbcconvert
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
    db: object             # cantools Database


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
        return v, str(v)
    if isinstance(v, float):
        if not math.isfinite(v):                       # e.g. float signal 0xFFFFFFFF = NaN: "invalid" marker
            return None, "ongeldig"
        r = round(v, 4)
        txt = f"{r:.4f}".rstrip("0").rstrip(".").replace(".", ",")
        return r, txt
    return str(v), str(v)


class DbcManager:
    def __init__(self) -> None:
        self._loaded: list[_Loaded] = []
        self._index: dict[tuple[int, bool], object] = {}
        self._state_file = dbc_dir() / "loaded.json"
        self.left_out: list[str] = []          # messages of the last upload that a DBC can not hold
        self.version = 0          # bumps on every change (monitor re-decodes rows)

    # ---- persistence ------------------------------------------------------------------------
    async def restore(self) -> None:
        names = DEFAULT_LOADED
        try:
            if self._state_file.exists():
                raw = json.loads(self._state_file.read_text(encoding="utf-8"))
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
        return [{"name": x.name, "messages": len(getattr(x.db, "messages", [])), "source": x.source}
                for x in self._loaded]

    def available(self) -> list[dict]:
        out = [{"name": d["name"], "description": d["description"]} for d in bundled.available()]
        names = {d["name"] for d in out}
        try:
            for p in sorted(dbc_dir().glob("*.dbc")):
                if p.stem not in names:
                    out.append({"name": p.stem, "description": "Eigen bestand (eerder opgeladen)."})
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
        self._loaded = [x for x in self._loaded if x.name != item.name] + [item]
        self._reindex()
        if persist:
            self._persist()
        log.info("DBC geladen: %s (%d berichten)", item.name, len(getattr(item.db, "messages", [])))

    async def load_bundled(self, name: str, persist: bool = True) -> list[dict]:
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
        if suffix != ".dbc" and suffix not in dbcconvert.KINDS:
            raise BadRequest(_t("Kies een bestand met signalen: .dbc, .arxml, .kcd of .sym."))
        if len(data) > MAX_UPLOAD:
            raise BadRequest(_t("Dit DBC-bestand is groter dan 20 MB."))
        if not data.strip():
            raise BadRequest(_t("Dit DBC-bestand is leeg."))
        left_out: list[str] = []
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
        for item in self._loaded:        # first loaded wins on an id clash
            for m in getattr(item.db, "messages", []):
                idx.setdefault((int(m.frame_id), bool(m.is_extended_frame)), m)
        self._index = idx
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
    def message(self, arb_id: int, extended: bool):
        return self._index.get((arb_id, extended))

    def message_name(self, arb_id: int, extended: bool) -> str | None:
        m = self._index.get((arb_id, extended))
        return m.name if m is not None else None

    def decode(self, arb_id: int, extended: bool, data: bytes) -> tuple[str, list[dict]] | None:
        m = self._index.get((arb_id, extended))
        if m is None:
            return None
        try:
            vals = m.decode(bytes(data), decode_choices=True, scaling=True, allow_truncated=True)
        except Exception as e:  # noqa: BLE001 - a frame that does not fit the DBC is normal; show no signals
            log.debug("DBC-decodering %s faalde: %s", m.name, e)
            vals = self._plain_signals(m, bytes(data))
            if not vals:
                return m.name, []
        sigs = []
        units = {s.name: (s.unit or "") for s in m.signals}
        for name, v in vals.items():
            value, txt = _fmt_value(v)
            unit = units.get(name, "")
            sigs.append({"name": name, "value": value, "unit": unit,
                         "text": f"{txt} {unit}".strip() if value is not None and not isinstance(value, str) else txt})
        return m.name, sigs
