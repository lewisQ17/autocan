"""Calibration image store, apply and diff (docs/V4.md, CAL).

Files: <home>/tune/images/<sha256>.bin + <sha256>.json. The JSON carries an HMAC-SHA256 over all its fields with a key
kept OUTSIDE the images folder (<home>/tune/images.key), like session/coding.py: an image or meta file edited or made by
hand (sha256 recomputed) no longer verifies. Writes are durable (tmp, fsync, rename, fsync dir).

Stock rules (T3): the first imported/read image for an ECU (EcuIdent.key) becomes `stock` automatically. A human may move
the stock mark to another non-edited image of the same ECU; edited images can never become stock (otherwise limits
could be ratcheted). The stock image cannot be deleted. Nothing here has been tested on a real ECU.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import hashlib
import hmac
import json
import logging
import math
import os
import re
import threading
import time
from dataclasses import asdict
from pathlib import Path

from autocan.tune.model import CalDef, CalImage, EcuIdent, Edit, EditSet, TableDef

log = logging.getLogger("autocan.tune.image")

MAX_IMAGE = 16 * 1024 * 1024
_ID = re.compile(r"^[0-9a-f]{64}$")
IMPORT_SOURCES = ("import", "autocan_read", "sim")
_LABEL_MAX = 200


class ImageError(Exception):
    """Dutch message for the user."""


def _fsync_dir(d: Path) -> None:
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_durable(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def _clean_label(s: object) -> str:
    if not isinstance(s, str):
        return ""
    s = "".join(ch for ch in s if ch.isprintable())
    return s.strip()[:_LABEL_MAX]


class ImageStore:
    def __init__(self, home: Path, clock=time.time):
        self._home = Path(home)
        self._dir = self._home / "tune" / "images"
        self._key_path = self._home / "tune" / "images.key"
        self._clock = clock
        self._lock = threading.RLock()

    # ---- key + MAC -----------------------------------------------------------------------------
    def _mac_key(self) -> bytes:
        kp = self._key_path
        try:
            raw = kp.read_bytes()
        except FileNotFoundError:
            raw = None
        except OSError as e:
            raise ImageError(_t("De sleutel van de ECU-beelden ({name}) is niet leesbaar ({e}). Los dit eerst op (rechten, schijf); AutoCAN maakt geen nieuwe sleutel aan.", name=kp.name, e=e)) from e
        if raw is not None:
            if len(raw) >= 16:
                return raw
            raise ImageError(_t("De sleutel van de ECU-beelden ({name}) is beschadigd. AutoCAN maakt geen nieuwe aan, want dan is geen enkel bewaard beeld nog geldig. Zet het bestand terug uit een kopie.", name=kp.name))
        raw = os.urandom(32)
        try:
            kp.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
                fh.flush()
                os.fsync(fh.fileno())
        except FileExistsError:
            return self._mac_key()
        except OSError as e:
            raise ImageError(_t("De sleutel voor de ECU-beelden kon niet bewaard worden ({e}).", e=e)) from e
        log.warning("nieuwe sleutel voor ECU-beelden aangemaakt (%s)", kp)
        return raw

    def _mac(self, meta: dict) -> str:
        body = json.dumps({k: v for k, v in meta.items() if k != "mac"}, sort_keys=True, separators=(",", ":"))
        return hmac.new(self._mac_key(), body.encode(), hashlib.sha256).hexdigest()

    def sign(self, purpose: str, obj: dict) -> str:
        """HMAC of any JSON-able dict under the store's key, domain-separated by `purpose` (the manager's human-only state,
        definition role tags). Raises ImageError when the key cannot be read."""
        body = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
        return hmac.new(self._mac_key(), purpose.encode() + b"\0" + body.encode(), hashlib.sha256).hexdigest()

    def check_sig(self, purpose: str, obj: dict, mac: object) -> bool:
        """True only for a mac made by sign(); False on any problem (fail closed, also when the key is unreadable)."""
        if not isinstance(mac, str):
            return False
        try:
            return hmac.compare_digest(mac, self.sign(purpose, obj))
        except ImageError:
            return False

    # ---- paths + meta -------------------------------------------------------------------------
    def _paths(self, image_id: str) -> tuple[Path, Path]:
        if not isinstance(image_id, str) or not _ID.match(image_id):
            raise ImageError(_t("Ongeldige beeld-id."))
        return self._dir / f"{image_id}.bin", self._dir / f"{image_id}.json"

    def _write_meta(self, meta: dict) -> None:
        meta = dict(meta)
        meta["mac"] = self._mac(meta)
        _, jp = self._paths(meta["id"])
        _write_durable(jp, json.dumps(meta, sort_keys=True, indent=1).encode())

    def _read_meta(self, image_id: str) -> dict:
        _, jp = self._paths(image_id)
        try:
            meta = safe_loads(jp.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ImageError(_t("Dit beeld bestaat niet.")) from None
        except (OSError, ValueError) as e:
            raise ImageError(_t("De gegevens van dit beeld zijn onleesbaar ({e}).", e=e)) from e
        if not isinstance(meta, dict) or meta.get("id") != image_id:
            raise ImageError(_t("De gegevens van dit beeld zijn ongeldig."))
        mac = meta.get("mac")
        if not isinstance(mac, str) or not hmac.compare_digest(mac, self._mac(meta)):
            raise ImageError(_t("De handtekening (HMAC) van dit beeld klopt niet: het is buiten AutoCAN gewijzigd of gemaakt. AutoCAN gebruikt het niet."))
        return meta

    @staticmethod
    def _to_image(meta: dict, data: bytes = b"") -> CalImage:
        return CalImage(id=meta["id"], size=int(meta["size"]), source=meta["source"], label=meta.get("label", ""),
                        ecu_key=meta.get("ecu_key"), stock=bool(meta.get("stock")), parent=meta.get("parent"),
                        created=float(meta.get("created", 0.0)), note=meta.get("note", ""), data=data)

    def _load(self, image_id: str) -> tuple[dict, bytes]:
        meta = self._read_meta(image_id)
        bp, _ = self._paths(image_id)
        try:
            data = bp.read_bytes()
        except OSError as e:
            raise ImageError(_t("Het beeldbestand ontbreekt of is onleesbaar ({e}).", e=e)) from e
        if hashlib.sha256(data).hexdigest() != image_id or len(data) != meta.get("size"):
            raise ImageError(_t("Het beeldbestand komt niet overeen met zijn sha256: beschadigd of gewijzigd. AutoCAN gebruikt het niet."))
        return meta, data

    def _all_meta(self) -> list[dict]:
        out = []
        if not self._dir.is_dir():
            return out
        for jp in sorted(self._dir.glob("*.json")):
            image_id = jp.stem
            if not _ID.match(image_id):
                continue
            try:
                out.append(self._read_meta(image_id))
            except ImageError:
                log.warning("ongeldig beeld overgeslagen: %s", image_id)
        return out

    def _store(self, data: bytes, meta: dict) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        bp, _ = self._paths(meta["id"])
        if not bp.exists() or hashlib.sha256(bp.read_bytes()).hexdigest() != meta["id"]:
            _write_durable(bp, data)
        self._write_meta(meta)

    # ---- public API ---------------------------------------------------------------------------
    def import_image(self, data: bytes, ecu: EcuIdent | None = None, source: str = "import", label: str = "") -> CalImage:
        if source not in IMPORT_SOURCES:
            raise ImageError(_t("Onbekende bron; bewerkte beelden ontstaan alleen via toepassen."))
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise ImageError(_t("Geen beeldgegevens."))
        data = bytes(data)
        if not data:
            raise ImageError(_t("Het beeld is leeg."))
        if len(data) > MAX_IMAGE:
            raise ImageError(_t("Het beeld is te groot (max {v} MB).", v=MAX_IMAGE // (1024 * 1024)))
        image_id = hashlib.sha256(data).hexdigest()
        ecu_key = ecu.key if isinstance(ecu, EcuIdent) else None
        with self._lock:
            try:
                meta = self._read_meta(image_id)
            except ImageError:
                meta = None
            if meta is not None:
                changed = False
                if meta.get("ecu_key") is None and ecu_key and meta.get("source") != "edited":
                    meta["ecu_key"] = ecu_key
                    changed = True
                    if self._stock_meta(ecu_key) is None:
                        meta["stock"] = True
                if changed:
                    self._store(data, meta)
                return self._to_image(meta, data)
            meta = {"id": image_id, "size": len(data), "source": source, "label": _clean_label(label),
                    "ecu_key": ecu_key, "stock": False, "parent": None, "created": float(self._clock()), "note": "",
                    "edits": [], "profile": None, "author": None, "sha256": image_id}
            if ecu_key and self._stock_meta(ecu_key) is None:
                meta["stock"] = True          # first imported/read image of this ECU
            self._store(data, meta)
            return self._to_image(meta, data)

    def get(self, image_id: str) -> CalImage:
        with self._lock:
            meta, data = self._load(image_id)
            return self._to_image(meta, data)

    def verify(self, image_id: str) -> bool:
        """True when the bin matches its sha256 and the meta its HMAC (used for the flash backup check)."""
        try:
            self.get(image_id)
            return True
        except ImageError:
            return False

    def meta(self, image_id: str) -> dict:
        """The stored meta (edits, profile, author) without the MAC; verified."""
        with self._lock:
            m = dict(self._read_meta(image_id))
        m.pop("mac", None)
        return m

    def list(self) -> list[CalImage]:
        with self._lock:
            metas = self._all_meta()
        metas.sort(key=lambda m: (m.get("created", 0.0), m["id"]))
        return [self._to_image(m) for m in metas]

    def _stock_meta(self, ecu_key: str | None) -> dict | None:
        if not ecu_key:
            return None
        for m in self._all_meta():
            if m.get("stock") and m.get("ecu_key") == ecu_key:
                return m
        return None

    def stock_for(self, ecu_key: str | None) -> CalImage | None:
        with self._lock:
            m = self._stock_meta(ecu_key)
            if m is None:
                return None
            try:
                meta, data = self._load(m["id"])
            except ImageError:
                return None
            return self._to_image(meta, data)

    def mark_stock(self, image_id: str, human: bool = True, ecu_key: str | None = None) -> CalImage:
        """Human-only. Moves the stock mark of that ECU to this (non-edited, verified) image. `ecu_key` attaches an ECU to
        an image imported without one."""
        if human is not True:
            raise ImageError(_t("Alleen een mens kan een beeld als stock markeren."))
        with self._lock:
            meta, data = self._load(image_id)
            if meta.get("source") == "edited" or meta.get("parent"):
                raise ImageError(_t("Een bewerkt beeld kan nooit stock worden; stock is het originele beeld van de ECU."))
            key = meta.get("ecu_key")
            if ecu_key and key and ecu_key != key:
                raise ImageError(_t("Dit beeld hoort bij een andere ECU."))
            key = key or ecu_key
            if not key:
                raise ImageError(_t("Koppel het beeld eerst aan een ECU (identificatie), dan kan het stock worden."))
            old = self._stock_meta(key)
            if old is not None and old["id"] != image_id:
                old["stock"] = False
                self._write_meta(old)
            meta["ecu_key"] = key
            meta["stock"] = True
            self._write_meta(meta)
            return self._to_image(meta, data)

    def save_edited(self, base_id: str, es: EditSet, data: bytes) -> CalImage:
        data = bytes(data)
        if not data or len(data) > MAX_IMAGE:
            raise ImageError(_t("Ongeldige beeldgrootte."))
        with self._lock:
            base, base_data = self._load(base_id)
            if len(data) != len(base_data):
                raise ImageError(_t("Het bewerkte beeld heeft een andere grootte dan het basisbeeld."))
            image_id = hashlib.sha256(data).hexdigest()
            try:
                existing = self._read_meta(image_id)
            except ImageError:
                existing = None
            if existing is not None:
                return self._to_image(existing, data)
            meta = {"id": image_id, "size": len(data), "source": "edited", "label": _clean_label(es.note)[:80],
                    "ecu_key": base.get("ecu_key"), "stock": False, "parent": base_id, "created": float(self._clock()),
                    "note": _clean_label(es.note), "edits": [asdict(e) for e in es.edits],
                    "axis_edits": [asdict(e) for e in es.axis_edits], "profile": es.profile,
                    "author": es.author, "sha256": image_id}
            self._store(data, meta)
            return self._to_image(meta, data)

    def delete(self, image_id: str) -> None:
        with self._lock:
            meta = self._read_meta(image_id)
            if meta.get("stock"):
                raise ImageError(_t("Het stock-beeld kan niet verwijderd worden: alle grenzen gelden t.o.v. stock. Markeer eerst een ander origineel beeld als stock."))
            bp, jp = self._paths(image_id)
            for p in (jp, bp):
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
            _fsync_dir(self._dir)


# ---------------------------------------------------------------------------------------------------------------------
# apply + diff
# ---------------------------------------------------------------------------------------------------------------------
def _table_span(t: TableDef) -> tuple[int, int]:
    from autocan.tune.tables import table_span
    return table_span(t)


def apply_editset(img: CalImage, d: CalDef, es: EditSet) -> bytes:
    """New image bytes with the edits applied. Refuses forbidden tables (T2), unknown tables/cells, duplicate cells, and
    any change outside the edited tables or to cells that were not edited. Limits (T3) are checked by policy.check_editset;
    callers must check first."""
    from autocan.tune.policy import classify
    from autocan.tune.tables import encode_table, read_table
    if not img.data:
        raise ImageError(_t("Het beeld heeft geen gegevens."))
    tables = {t.name: t for t in d.tables}
    per_table: dict[str, dict[tuple[int, int], Edit]] = {}
    for e in es.edits:
        t = tables.get(e.table)
        if t is None:
            raise ImageError(_t("Tabel '{table}' bestaat niet in deze definitie.", table=e.table))
        if classify(t)[1]:
            raise ImageError(_t("Tabel '{name}' is verboden om te wijzigen: {v}", name=t.name, v=classify(t)[1]))
        if not (isinstance(e.row, int) and isinstance(e.col, int) and 0 <= e.row < t.rows and 0 <= e.col < t.cols):
            raise ImageError(_t("Cel ({row}, {col}) ligt buiten tabel '{name}'.", row=e.row, col=e.col, name=t.name))
        if isinstance(e.value, bool) or not isinstance(e.value, (int, float)) or not math.isfinite(e.value):
            raise ImageError(_t("Ongeldige waarde voor '{name}'.", name=t.name))
        cells = per_table.setdefault(t.name, {})
        if (e.row, e.col) in cells:
            raise ImageError(_t("Cel ({row}, {col}) van '{name}' wordt dubbel gewijzigd.", row=e.row, col=e.col, name=t.name))
        cells[(e.row, e.col)] = e
    buf = bytearray(img.data)
    allowed: list[tuple[int, int]] = []
    for name, cells in per_table.items():
        t = tables[name]
        work = CalImage(id=img.id, size=len(buf), source=img.source, data=bytes(buf))
        before = read_table(work, t)
        phys = [list(map(float, row)) for row in before.values]
        for (r, c), e in cells.items():
            phys[r][c] = float(e.value)
        try:
            encode_table(buf, t, phys)
        except Exception as ex:
            raise ImageError(_t("Waarde past niet in tabel '{name}': {ex}", name=name, ex=ex)) from ex
        after = read_table(CalImage(id="", size=len(buf), source="edited", data=bytes(buf)), t)
        for r in range(t.rows):
            for c in range(t.cols):
                if (r, c) not in cells and after.raw[r][c] != before.raw[r][c]:
                    raise ImageError(_t("Tabel '{name}': een niet-gewijzigde cel zou veranderen (afronding); AutoCAN weigert dit.", name=name))
        allowed.append(_table_span(t))
    allowed += _apply_axis_edits(buf, img, d, es)
    # No byte outside the edited tables (and edited axis points) may change.
    old = img.data
    for i in _changed_offsets(old, bytes(buf)):
        if not any(a <= i < b for a, b in allowed):
            raise ImageError(_t("Toepassen zou bytes buiten de bewerkte tabellen wijzigen; AutoCAN weigert dit."))
    return bytes(buf)


def axis_of(t: TableDef, which: str):
    return t.x_axis if which == "x" else t.y_axis if which == "y" else None


def tables_touching(d: CalDef, start: int, end: int) -> list[TableDef]:
    """Tables whose cells or axes overlap the byte range [start, end) (a shared axis belongs to every table that uses it)."""
    from autocan.tune.tables import TableError, axis_span
    out = []
    for t in d.tables:
        spans = []
        try:
            spans.append(_table_span(t))
        except TableError:
            pass
        for ax in (t.x_axis, t.y_axis):
            sp = axis_span(ax) if ax is not None else None
            if sp:
                spans.append(sp)
        if any(a < end and start < b for a, b in spans):
            out.append(t)
    return out


def _apply_axis_edits(buf: bytearray, img: CalImage, d: CalDef, es: EditSet) -> list[tuple[int, int]]:
    """Write es.axis_edits into buf. Refuses forbidden tables (also any forbidden table sharing the axis bytes), axes that
    are not editable, duplicates and an axis that would no longer be strictly monotonic. Returns the written byte spans."""
    from autocan.tune.policy import classify
    from autocan.tune.tables import TableError, encode_axis_point, read_axis
    if not es.axis_edits:
        return []
    tables = {t.name: t for t in d.tables}
    seen: set[tuple[int, int]] = set()
    per_axis: dict[tuple[str, str], list] = {}
    for e in es.axis_edits:
        t = tables.get(e.table)
        if t is None:
            raise ImageError(_t("Tabel '{table}' bestaat niet in deze definitie.", table=e.table))
        ax = axis_of(t, e.axis)
        if ax is None:
            raise ImageError(_t("Tabel '{name}' heeft geen {axis}-as.", name=t.name, axis=e.axis))
        if not ax.editable or ax.address is None:
            raise ImageError(_t("As '{name}' van '{name2}' is niet aanpasbaar (vaste waarden of formule niet omkeerbaar).", name=ax.name, name2=t.name))
        if isinstance(e.index, bool) or not isinstance(e.index, int) or not 0 <= e.index < ax.count:
            raise ImageError(_t("Punt {index} ligt buiten as '{name}' van '{name2}'.", index=e.index, name=ax.name, name2=t.name))
        if isinstance(e.value, bool) or not isinstance(e.value, (int, float)) or not math.isfinite(e.value):
            raise ImageError(_t("Ongeldige aswaarde voor '{name}'.", name=t.name))
        span = (ax.address, ax.address + ax.count * ax.dtype.size)
        for other in tables_touching(d, *span):
            why = classify(other)[1]
            if why:
                raise ImageError(_t("As '{name}' hoort (ook) bij verboden tabel '{name2}': {why}", name=ax.name, name2=other.name, why=why))
        key = (ax.address + e.index * ax.dtype.size, ax.dtype.size)
        if key in seen:
            raise ImageError(_t("Punt {index} van as '{name}' wordt dubbel gewijzigd.", index=e.index, name=ax.name))
        seen.add(key)
        per_axis.setdefault((t.name, e.axis), []).append(e)
    spans = []
    for (name, which), edits in per_axis.items():
        t = tables[name]
        ax = axis_of(t, which)
        what = f"kaart '{name}'"
        try:
            for e in edits:
                encode_axis_point(buf, ax, e.index, float(e.value), what)
            after = read_axis(bytes(buf), ax, None, what)
        except TableError as ex:
            raise ImageError(_t("Aswaarde past niet: {ex}", ex=ex)) from ex
        inc = all(after[i] < after[i + 1] for i in range(len(after) - 1))
        dec = all(after[i] > after[i + 1] for i in range(len(after) - 1))
        if len(after) > 1 and not (inc or dec):
            raise ImageError(_t("As '{name}' van '{name2}' zou niet meer strikt stijgend of dalend zijn; AutoCAN weigert dit.", name=ax.name, name2=name))
        spans.append((ax.address, ax.address + ax.count * ax.dtype.size))
    return spans


def _changed_offsets(a: bytes, b: bytes, chunk: int = 4096):
    n = min(len(a), len(b))
    for start in range(0, n, chunk):
        end = min(n, start + chunk)
        if a[start:end] != b[start:end]:
            for i in range(start, end):
                if a[i] != b[i]:
                    yield i


def _ranges(a: bytes, b: bytes, max_ranges: int = 1000) -> tuple[list[tuple[int, int]], bool]:
    out: list[list[int]] = []
    truncated = False
    for i in _changed_offsets(a, b):
        if out and out[-1][1] == i:
            out[-1][1] = i + 1
        else:
            if len(out) >= max_ranges:
                truncated = True
                break
            out.append([i, i + 1])
    return [(s, e) for s, e in out], truncated


def diff_images(a: CalImage, b: CalImage, d: CalDef | None = None) -> list[dict]:
    """Changes from a to b. With a definition: one {"kind": "tabel"} item per changed table (cells with a/b/delta), one
    {"kind": "as"} item per changed axis stored in the image (points with a/b/delta), plus
    {"kind": "bytes"} for changed ranges outside every known table. Without: {"kind": "bytes"} ranges only. A size
    difference adds {"kind": "grootte"}."""
    out: list[dict] = []
    if len(a.data) != len(b.data):
        out.append({"kind": "grootte", "a": len(a.data), "b": len(b.data),
                    "text": "De beelden hebben een andere grootte; alleen het gemeenschappelijke deel is vergeleken."})
    spans: list[tuple[int, int]] = []
    if d is not None:
        from autocan.tune.policy import classify
        from autocan.tune.tables import read_table
        for t in d.tables:
            try:
                va, vb = read_table(a, t), read_table(b, t)
            except Exception:
                continue
            spans.append(_table_span(t))
            for which, ax, xa, xb in (("x", t.x_axis, va.x, vb.x), ("y", t.y_axis, va.y, vb.y)):
                if ax is None or ax.address is None or xa is None or xb is None:
                    continue
                spans.append((ax.address, ax.address + ax.count * ax.dtype.size))
                pts = [{"index": i, "a": float(xa[i]), "b": float(xb[i]), "delta": float(xb[i]) - float(xa[i])}
                       for i in range(min(len(xa), len(xb))) if xa[i] != xb[i]]
                if pts:
                    cat, reason = classify(t)
                    out.append({"kind": "as", "table": t.name, "axis": which, "name": ax.name, "unit": ax.unit,
                                "category": cat, "forbidden": reason, "points": pts})
            cells = []
            for r in range(len(va.raw)):
                for c in range(len(va.raw[r])):
                    if va.raw[r][c] != vb.raw[r][c]:
                        pa, pb = float(va.values[r][c]), float(vb.values[r][c])
                        cells.append({"row": r, "col": c, "a": pa, "b": pb, "delta": pb - pa,
                                      "pct": ((pb - pa) / abs(pa) * 100) if pa else None})
            if cells:
                cat, reason = classify(t)
                out.append({"kind": "tabel", "table": t.name, "unit": t.unit, "category": cat, "role": t.role,
                            "forbidden": reason, "cells": cells})
    ranges, truncated = _ranges(a.data, b.data)
    union: list[list[int]] = []        # touching table spans merge, so one changed range over two adjacent tables is covered
    for x, y in sorted(spans):
        if union and x <= union[-1][1]:
            union[-1][1] = max(union[-1][1], y)
        else:
            union.append([x, y])
    for s, e in ranges:
        if any(x <= s and e <= y for x, y in union):
            continue
        out.append({"kind": "bytes", "offset": s, "length": e - s, "a": a.data[s:min(e, s + 64)].hex(),
                    "b": b.data[s:min(e, s + 64)].hex(), "outside_tables": d is not None})
    if truncated:
        out.append({"kind": "bytes_afgekapt", "text": "Meer dan 1000 gewijzigde gebieden; de lijst is afgekapt."})
    return out
