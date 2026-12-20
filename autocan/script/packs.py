"""Script packs: reading an uploaded `.script` or `.zip`, and writing the export zip.

An upload is untrusted. Nothing here writes a file by a path that came from the archive: entries are read into memory,
checked, and handed on as text; the script store picks its own file name (`^[a-z0-9-]{1,64}$`). Still, an archive that
tries to escape ("zip-slip": `../x`, an absolute path, a drive letter, a symbolic link, a NUL in the name) is refused as a
whole, because a harmless archive never contains those.

Limits (all hard): upload size, number of entries, size per script, total unpacked size (read in bounded chunks, so a zip
that lies about its size or compresses 1000:1 cannot fill the memory), number of scripts per upload.
"""
from __future__ import annotations

import io
import json
import re
import time
import zipfile
from dataclasses import dataclass, field
from typing import Iterable

from ..session.errors import BadRequest
from . import limits as L
from .library.header import clean_text

MAX_UPLOAD_BYTES = 2 * 1024 * 1024            # the upload itself
MAX_ZIP_ENTRIES = 200                         # entries in the archive, directories included
MAX_SCRIPT_BYTES = L.MAX_SOURCE_CHARS * 4     # UTF-8 of a script at the character limit
MAX_UNPACKED_BYTES = 4 * 1024 * 1024          # all scripts together, as really read
MAX_SCRIPTS_PER_UPLOAD = 50
MANIFEST = "manifest.json"
FORMAT = "autocan-scripts"
_ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")
_DRIVE = re.compile(r"^[A-Za-z]:")
_IGNORED = ("__MACOSX/", ".DS_Store", "Thumbs.db", MANIFEST)


@dataclass(slots=True)
class Unpacked:
    """What an upload held: `files` = [(display name, text)], `skipped` = [{"file", "reason"}] (Dutch reasons)."""
    files: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    kind: str = "script"           # "script" | "zip"


def is_zip(filename: str, data: bytes) -> bool:
    return data[:4] in _ZIP_MAGIC or (filename or "").lower().endswith(".zip")


def unsafe_entry_name(name: str) -> str | None:
    """Dutch reason when an archive entry name tries to leave its folder, else None."""
    if "\x00" in name:
        return "een naam met een nulteken"
    flat = name.replace("\\", "/")
    if flat.startswith("/") or _DRIVE.match(flat):
        return "een absoluut pad"
    if any(part == ".." for part in flat.split("/")):
        return "een pad met '..'"
    return None


def decode_script(raw: bytes) -> str:
    if b"\x00" in raw:
        raise ValueError("Dit bestand bevat geen leesbare tekst.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Dit bestand is geen tekst in UTF-8.") from None


def _display(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return clean_text(base, 80) or "bestand"


def unpack(filename: str, data: bytes) -> Unpacked:
    """Scripts held by an upload. Raises BadRequest (Dutch) when the upload as a whole cannot be accepted."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise BadRequest("Het bestand is leeg.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise BadRequest(f"Het bestand is te groot (maximum {MAX_UPLOAD_BYTES // 1024 // 1024} MB).")
    data = bytes(data)
    if is_zip(filename, data):
        return _unpack_zip(data)
    name = (filename or "").lower()
    if not (name.endswith(".script") or name.endswith(".txt") or not name):
        raise BadRequest("Stuur een .script-bestand of een .zip met scripts.")
    if len(data) > MAX_SCRIPT_BYTES:
        raise BadRequest(f"Dit script is te groot (maximum {MAX_SCRIPT_BYTES // 1024} kB).")
    try:
        text = decode_script(data)
    except ValueError as e:
        raise BadRequest(str(e)) from None
    return Unpacked([(_display(filename or "script.script"), text)], [], "script")


def _unpack_zip(data: bytes) -> Unpacked:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        raise BadRequest("Dit is geen geldig zipbestand.") from None
    out = Unpacked(kind="zip")
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise BadRequest(f"Het zipbestand bevat te veel onderdelen (maximum {MAX_ZIP_ENTRIES}).")
        for info in infos:                       # judge the whole archive before reading anything
            bad = unsafe_entry_name(info.filename)
            if bad:
                raise BadRequest(f"Dit zipbestand is niet veilig: het bevat {bad}. Er is niets geïnstalleerd.")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise BadRequest("Dit zipbestand is niet veilig: het bevat een snelkoppeling (symbolic link). Er is niets geïnstalleerd.")
        seen: set[str] = set()
        total = 0
        for info in infos:
            flat = info.filename.replace("\\", "/")
            shown = _display(flat)
            if flat.endswith("/") or any(flat.startswith(p) or flat.endswith(p) for p in _IGNORED):
                continue
            if not flat.lower().endswith(".script"):
                out.skipped.append({"file": shown, "reason": "Geen .script-bestand."})
                continue
            if flat.lower() in seen:
                out.skipped.append({"file": shown, "reason": "Dezelfde bestandsnaam staat twee keer in het zipbestand."})
                continue
            seen.add(flat.lower())
            if len(out.files) >= MAX_SCRIPTS_PER_UPLOAD:
                out.skipped.append({"file": shown, "reason": f"Te veel scripts in één keer (maximum {MAX_SCRIPTS_PER_UPLOAD})."})
                continue
            if info.flag_bits & 0x1:
                out.skipped.append({"file": shown, "reason": "Dit bestand is met een wachtwoord beveiligd."})
                continue
            if info.file_size > MAX_SCRIPT_BYTES:
                out.skipped.append({"file": shown, "reason": f"Dit script is te groot (maximum {MAX_SCRIPT_BYTES // 1024} kB)."})
                continue
            try:
                with zf.open(info) as fh:
                    raw = fh.read(MAX_SCRIPT_BYTES + 1)        # bounded: the declared size may lie
            except (zipfile.BadZipFile, RuntimeError, OSError, NotImplementedError, EOFError, ValueError):
                out.skipped.append({"file": shown, "reason": "Dit bestand in het zipbestand is beschadigd."})
                continue
            if len(raw) > MAX_SCRIPT_BYTES:
                out.skipped.append({"file": shown, "reason": f"Dit script is te groot (maximum {MAX_SCRIPT_BYTES // 1024} kB)."})
                continue
            total += len(raw)
            if total > MAX_UNPACKED_BYTES:
                raise BadRequest("Het zipbestand is uitgepakt veel te groot. Er is niets geïnstalleerd.")
            try:
                out.files.append((shown, decode_script(raw)))
            except ValueError as e:
                out.skipped.append({"file": shown, "reason": str(e)})
    if not out.files and not out.skipped:
        raise BadRequest("Er zitten geen scripts in dit zipbestand.")
    return out


# ---- export -----------------------------------------------------------------------------------------------------------
def export_zip(scripts: Iterable[dict], exported_at: float | None = None) -> bytes:
    """Zip of `{id, text, name?, enabled?}` items: `<id>.script` per script plus a manifest. Ids are re-checked, so even a
    damaged store cannot put an odd name in the archive."""
    now = time.time() if exported_at is None else exported_at
    stamp = time.gmtime(now)[:6]
    buf = io.BytesIO()
    manifest = {"format": FORMAT, "versie": 1,
                "geexporteerd": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "scripts": []}
    used: set[str] = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in scripts:
            sid = str(item.get("id") or "")
            if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?", sid) or sid in used:
                continue
            used.add(sid)
            info = zipfile.ZipInfo(f"{sid}.script", date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, str(item.get("text") or "").encode("utf-8"))
            manifest["scripts"].append({"bestand": f"{sid}.script", "naam": clean_text(str(item.get("name") or sid), 128),
                                        "stond_aan": bool(item.get("enabled"))})
        info = zipfile.ZipInfo(MANIFEST, date_time=stamp)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        zf.writestr(info, json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8"))
    return buf.getvalue()
