"""One file with everything the user made, and back again (docs/V9.md, area program).

A backup is a zip: `inhoud.json` (manifest: path, size and sha256 of every file), `zegel.json` (an HMAC of the manifest) and the files
under `gegevens/`. Left out, and named in the manifest: passwords, tokens, keys, permissions a human gave on one computer, and caches.

Restoring never runs content and never touches a running app's files: `check` validates the whole zip, `stage` unpacks it next to the
data folder, and `apply_pending` swaps the files in at the next start, before anything is loaded, after a backup of what was there.
Permissions stay as they are on this computer: scripts come back switched off, plug-ins and requests need a new approval.

AutoCAN signs the files it may later put back into a car (ECU images, coding backups). The signing keys are secrets, so they are not in
the backup. On the same computer the signatures simply still hold. On another computer the restore code (shown once, not in the file)
proves that this is the file AutoCAN itself made; only then the signatures that were valid are made again with the keys of that computer.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import stat
import time
import unicodedata
import zipfile
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, BinaryIO, Callable, Iterator

from ...safejson import loads as safe_loads
from ...i18n import t as _t
from ...session.durable import write_text_durable
from ...session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.program.backup")

FORMAT, VERSION = "autocan-reservekopie", 1
MANIFEST, SEAL, DATA = "inhoud.json", "zegel.json", "gegevens/"
DIR, STAGE, PENDING = "reservekopie", "herstel", "klaar.json"
KEEP = 3
MAX_FILES = 50_000
MAX_FILE = 4 * 1024 ** 3
MAX_TOTAL = 16 * 1024 ** 3
MAX_UPLOAD = 8 * 1024 ** 3
MAX_MANIFEST = 32 * 1024 ** 2
CHUNK = 1024 * 1024
WORK = "garagewerk/"
_INVOICE = re.compile(r"^garagewerk/documenten/[fc]\d{4}-\d+\.json$")
_SCRIPT = re.compile(r"^scripts/(.+)\.script$")
FREE_MARGIN = 200 * 1024 ** 2
NAME_RE = re.compile(r"^(autocan-reserve|voor-herstel)-\d{8}-\d{6}(-\d+)?\.zip$")
_PART = re.compile(r'^(?!\.{1,2}$)[^<>:"/\\|?*\x00-\x1f]{1,200}(?<![. ])$')
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)

# Why a file stays out. The text is for the screen; the patterns are on the path inside the data folder, lower case.
SECRET = ("*.secret.json", "*secret*", "*password*", "*wachtwoord*", "*token*", "*.key", "*.pem", "*.p12", "lan_devices.json", "agent/*",
          "tune/plugins/keys/*")
PERMISSION = ("noodstop.json", "can/door.json", "scripts/_approved.json", "scripts/_state.json", "tune/manager.json", "tune/requests.json",
              "tune/proposals.json", "tune/ownread.json", "plugins/goedgekeurd.json", "contribute.json", "community.json", "verbinding.json", "update.json",
              "*.inflight.json")
CACHE = ("analyse-cache/*", "exports/*", "tune/exports/*", "logs/*", "*.tmp", "*.part", "*.lock", "*.corrupt", "*.corrupt?", ".ds_store", "*/.ds_store", "*/__pycache__/*",
         "__pycache__/*", f"{DIR}/*", f"{STAGE}/*")
_SECRET_FIELD = re.compile(r"^(password|wachtwoord|passwd|token|access_token|refresh_token|secret|client_secret|api_?key)$", re.I)


def plain(rel: str) -> str:
    """A path as a computer that does not see capitals reads it. Every rule about a path uses this form: `Scripts/A.script` lands on the same file."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", rel).casefold())


def why_left_out(rel: str) -> str | None:
    """'geheim', 'toestemming' or 'tijdelijk' for a file that is never in a backup and never put back, else None."""
    low = plain(rel)
    for why, patterns in (("geheim", SECRET), ("toestemming", PERMISSION), ("tijdelijk", CACHE)):
        if any(fnmatch(low, p) for p in patterns):
            return why
    return None


def _holds_secret(path: Path) -> bool:
    """A JSON file with a filled password or token field, whoever wrote it. Agents and integrations keep theirs apart already."""
    try:
        if path.suffix != ".json" or path.stat().st_size > CHUNK:
            return False
        todo: list[Any] = [safe_loads(path.read_text(encoding="utf-8"))]
    except (OSError, ValueError, RecursionError):
        return False
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            if any(isinstance(k, str) and _SECRET_FIELD.match(k) and isinstance(v, str) and v for k, v in x.items()):
                return True
            todo += x.values()
        elif isinstance(x, list):
            todo += x
    return False


def safe_parts(rel: Any) -> list[str] | None:
    """The folders and file name of a path inside the data folder; None for anything that could leave it or that a computer reads in another way."""
    if not isinstance(rel, str) or not 0 < len(rel) <= 500:
        return None
    parts = rel.split("/")
    return parts if len(parts) <= 12 and all(_PART.match(p) and not _RESERVED.match(p) for p in parts) else None


def walk(home: Path, recordings: bool = True) -> tuple[list[tuple[str, Path, int]], dict[str, list[str]]]:
    """([(path, file, size)], {reason: [paths]}) of the data folder. Links are never followed."""
    take: list[tuple[str, Path, int]] = []
    left: dict[str, list[str]] = {"geheim": [], "toestemming": [], "opnames": [], "onleesbaar": []}
    for folder, dirs, names in os.walk(home, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(folder) / d).is_symlink())
        for name in sorted(names):
            p = Path(folder) / name
            rel = p.relative_to(home).as_posix()
            why = why_left_out(rel)
            if why == "tijdelijk":
                continue
            if why is None and not recordings and rel.startswith("recordings/"):
                why = "opnames"
            try:
                st = p.lstat()
            except OSError:
                why = why or "onleesbaar"
            else:
                if not stat.S_ISREG(st.st_mode) or safe_parts(rel) is None or st.st_size > MAX_FILE:
                    why = why or "onleesbaar"
            if why is None and _holds_secret(p):
                why = "geheim"
            if why:
                left[why].append(rel)
            else:
                take.append((rel, p, st.st_size))
    return take, {k: v for k, v in left.items() if v}


# ---- signatures: which files AutoCAN signed, and how it signs them ------------------------------------------------------------
def _signers(home: Path) -> list[tuple[str, Callable[[Path, dict], str]]]:
    """[(pattern, mac(path, record))]. The mac of a record without its own `mac` field, with the keys of this computer."""
    from ...service.owner_store import PURPOSE as OWN
    from ...session.coding import CodingManager
    from ...tune.flash import FlashBackups
    from ...tune.image import ImageStore
    from ...tune.pro.workshop import PURPOSE as WORKSHOP
    from ...tune.sessions import PURPOSE as SESSION
    images, flash = ImageStore(home), FlashBackups(home)
    coding = CodingManager.__new__(CodingManager)               # only its signing: it needs nothing but the folder
    coding._dir = home / "backups"

    def body(rec: dict) -> dict:
        return {k: v for k, v in rec.items() if k != "mac"}

    def purpose(name: str) -> Callable[[Path, dict], str]:
        return lambda _p, rec: images.sign(name, body(rec))

    return [("tune/images/*.json", lambda _p, rec: images._mac(rec)), ("tune/backups/*.json", lambda _p, rec: flash._mac(rec)),
            ("backups/*.json", lambda _p, rec: coding._mac(rec)), ("tune/sessions/*.json", purpose(SESSION)),
            ("tune/workshop/*.json", purpose(WORKSHOP)), ("functions/learned/*.json", purpose("learned-recipe")),
            ("service/learned/*.json", purpose(OWN)),
            ("tune/defs/*.roles.json", lambda p, rec: images.sign("tune-roles:" + p.name[:-len(".roles.json")], rec.get("roles")))]


def _record(path: Path) -> dict | None:
    try:
        rec = safe_loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("mac"), str) else None


def signed(home: Path, files: Iterator[tuple[str, Path]]) -> list[str]:
    """The paths whose signature is valid with the keys of `home`. Never makes a key just to look."""
    out = []
    rules = None
    for rel, path in files:
        if not rel.endswith(".json") or not rel.startswith(("tune/", "backups/", "functions/", "service/")):
            continue
        rec = _record(path)
        if rec is None:
            continue
        rules = _signers(home) if rules is None else rules
        for pattern, mac in rules:
            if fnmatch(rel, pattern):
                key = home / ("backups.key" if rel.startswith("backups/") else "tune/backups.key" if rel.startswith("tune/backups/") else "tune/images.key")
                try:
                    if key.is_file() and hmac.compare_digest(rec["mac"], mac(path, rec)):
                        out.append(rel)
                except Exception:  # noqa: BLE001 - a record that cannot be checked is simply not signed
                    log.debug("handtekening van %s niet te controleren", rel, exc_info=True)
                break
    return out


def _resign(home: Path, rels: list[str]) -> int:
    rules, n = _signers(home), 0
    for rel in rels:
        path = home / rel
        rec = _record(path)
        rule = next((mac for pattern, mac in rules if fnmatch(rel, pattern)), None)
        if rec is None or rule is None:
            continue
        rec["mac"] = rule(path, rec)
        write_text_durable(path, json.dumps(rec, ensure_ascii=False, indent=1))
        n += 1
    return n


# ---- restore code -------------------------------------------------------------------------------------------------------------
def new_code() -> str:
    raw = base64.b32encode(secrets.token_bytes(10)).decode("ascii")       # 80 random bits
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def _seal(code: str, salt: bytes, manifest: bytes) -> str:
    plain = re.sub(r"[^A-Z2-7]", "", code.upper().replace("0", "O").replace("1", "I").replace("8", "B"))
    key = hashlib.pbkdf2_hmac("sha256", plain.encode("ascii"), salt, 200_000)
    return hmac.new(key, manifest, hashlib.sha256).hexdigest()


# ---- making -------------------------------------------------------------------------------------------------------------------
def _free(folder: Path, need: int) -> None:
    if shutil.disk_usage(folder).free < need + FREE_MARGIN:
        raise BadRequest(_t("Er is te weinig plaats op de schijf: {n} MB nodig.", n=round((need + FREE_MARGIN) / 1e6)))


def overview(home: Path) -> dict:
    """What a backup would hold now, for the screen."""
    take, left = walk(home)
    rec = sum(size for rel, _p, size in take if rel.startswith("recordings/"))
    return {"files": len(take), "bytes": sum(size for *_x, size in take), "recordings_bytes": rec, "left_out": left, "items": listing(home),
            "pending": pending(home)}


def create(home: Path, *, version: str = "", recordings: bool = True, prefix: str = "autocan-reserve", out: Path | None = None,
           progress: Callable[[float], None] = lambda _f: None) -> dict:
    """Write the backup; {name, path, bytes, files, left_out, code}. The code is returned once and is nowhere in the file."""
    take, left = walk(home, recordings)
    if not take:
        raise BadRequest(_t("Er is nog niets om te bewaren."))
    if len(take) > MAX_FILES:
        raise BadRequest(_t("Er zijn te veel bestanden voor een reservekopie ({n}).", n=len(take)))
    folder = home / DIR
    if out is None:
        folder.mkdir(parents=True, exist_ok=True)
        out = _free_name(folder, f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}")
    total = sum(size for *_x, size in take) or 1
    _free(out.parent, total)
    sealed = signed(home, ((rel, p) for rel, p, _s in take))
    tmp = out.with_name(out.name + ".part")
    files, done = [], 0
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)      # customers and chassis numbers are in it: not for other users
        with os.fdopen(fd, "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for rel, p, _size in take:
                try:
                    fh = open(p, "rb")
                except OSError:
                    left.setdefault("onleesbaar", []).append(rel)
                    continue
                h, size = hashlib.sha256(), 0
                entry = zipfile.ZipInfo(DATA + rel, time.localtime()[:6])
                entry.compress_type = zipfile.ZIP_DEFLATED
                with fh, z.open(entry, "w", force_zip64=True) as w:
                    while chunk := fh.read(CHUNK):
                        h.update(chunk)
                        size += len(chunk)
                        w.write(chunk)
                        progress(min(1.0, (done + size) / total))
                done += size
                files.append({"path": rel, "size": size, "sha256": h.hexdigest()})
            names = {f["path"] for f in files}
            manifest = json.dumps({"format": FORMAT, "v": VERSION, "autocan": version, "created": int(time.time()), "files": files,
                                   "left_out": left, "signed": [s for s in sealed if s in names]}, ensure_ascii=False).encode("utf-8")
            code, salt = new_code(), secrets.token_bytes(16)
            z.writestr(MANIFEST, manifest)
            z.writestr(SEAL, json.dumps({"salt": salt.hex(), "hmac": _seal(code, salt, manifest)}))
            z.close()
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(tmp, out)
    except OSError as e:
        raise BadRequest(_t("De reservekopie maken lukte niet: {why}", why=e.strerror or type(e).__name__)) from e
    finally:
        tmp.unlink(missing_ok=True)
    if out.parent == folder:
        _prune(folder, prefix)
    log.info("reservekopie %s gemaakt: %d bestanden", out.name, len(files))
    return {"name": out.name, "path": str(out), "bytes": out.stat().st_size, "files": len(files), "left_out": left, "code": code,
            "signed": len([s for s in sealed if s in names])}


def _free_name(folder: Path, base: str) -> Path:
    p, i = folder / f"{base}.zip", 1
    while p.exists():
        i += 1
        p = folder / f"{base}-{i}.zip"
    return p


def _prune(folder: Path, prefix: str) -> None:
    for old in sorted(folder.glob(f"{prefix}-*.zip"), key=lambda p: p.stat().st_mtime)[:-KEEP]:
        if NAME_RE.match(old.name):
            old.unlink(missing_ok=True)


def listing(home: Path) -> list[dict]:
    out = []
    for p in (home / DIR).glob("*.zip"):
        if NAME_RE.match(p.name) and p.is_file() and not p.is_symlink():
            st = p.stat()
            out.append({"name": p.name, "bytes": st.st_size, "created": st.st_mtime, "auto": p.name.startswith("voor-herstel")})
    return sorted(out, key=lambda x: -x["created"])


def file_path(home: Path, name: Any) -> Path:
    p = home / DIR / str(name)
    if not isinstance(name, str) or not NAME_RE.match(name) or p.is_symlink() or not p.is_file():
        raise NotFound(_t("Deze reservekopie bestaat niet (meer)."))
    return p


def delete(home: Path, name: Any) -> None:
    file_path(home, name).unlink(missing_ok=True)


# ---- checking and putting back ------------------------------------------------------------------------------------------------
def _bad(why: str) -> BadRequest:
    return BadRequest(_t("Dit is geen bruikbare reservekopie van AutoCAN: {why}", why=why))


def _manifest(z: zipfile.ZipFile) -> tuple[dict, bytes, dict[str, zipfile.ZipInfo]]:
    infos = z.infolist()
    if len(infos) > MAX_FILES + 2:
        raise _bad(_t("er zitten te veel bestanden in."))
    by: dict[str, zipfile.ZipInfo] = {}
    for i in infos:
        if i.filename in by:
            raise _bad(_t("een bestand staat er twee keer in."))
        by[i.filename] = i
    for name in (MANIFEST, SEAL):
        if name not in by or by[name].file_size > MAX_MANIFEST:
            raise _bad(_t("de inhoudslijst ontbreekt."))
    raw = z.read(MANIFEST)
    try:
        m = json.loads(raw)
    except (ValueError, RecursionError):
        raise _bad(_t("de inhoudslijst is niet leesbaar.")) from None
    if not isinstance(m, dict) or m.get("format") != FORMAT or not isinstance(m.get("files"), list):
        raise _bad(_t("de inhoudslijst is niet leesbaar."))
    if type(m.get("v")) is not int or m["v"] > VERSION:
        raise _bad(_t("hij komt van een nieuwere versie. Werk AutoCAN eerst bij."))
    return m, raw, by


def check(path: Path) -> tuple[dict, bytes, list[dict]]:
    """(manifest, its raw bytes, files to put back). Every path, size and type is checked before one byte is unpacked."""
    try:
        with zipfile.ZipFile(path) as z:
            m, raw, by = _manifest(z)
    except (zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError) as e:
        raise _bad(_t("het bestand is beschadigd of geen zip.")) from e
    seen: set[str] = set()
    total, files = 0, []
    for f in m["files"]:
        rel, size, sha = (f.get("path"), f.get("size"), f.get("sha256")) if isinstance(f, dict) else (None, None, None)
        if safe_parts(rel) is None:
            raise _bad(_t("er staat een pad in dat niet mag."))
        if type(size) is not int or not 0 <= size <= MAX_FILE or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise _bad(_t("de inhoudslijst is niet leesbaar."))
        if plain(rel) in seen:
            raise _bad(_t("een bestand staat er twee keer in."))
        seen.add(plain(rel))
        info = by.get(DATA + rel)
        if info is None or info.file_size != size or info.flag_bits & 1 or info.is_dir():
            raise _bad(_t("{name} ontbreekt of heeft een andere grootte.", name=rel))
        kind = (info.external_attr >> 16) & 0o170000
        if kind and not stat.S_ISREG(kind):
            raise _bad(_t("er staat een snelkoppeling in."))
        total += size
        if total > MAX_TOTAL:
            raise _bad(_t("de inhoud is te groot."))
        files.append(f)
    if len(files) + 2 != len(by):
        raise _bad(_t("er zitten bestanden in die niet op de inhoudslijst staan."))
    return m, raw, files


def _opened(z: zipfile.ZipFile, name: str) -> BinaryIO:
    return z.open(name, "r")                                              # type: ignore[return-value]


def _sha(p: Path) -> str:
    with open(p, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _other_invoice(dst: Path, rel: str, sha: str) -> bool:
    """A finished invoice or credit note that exists here under the same number with other contents: it may already be with the customer."""
    return bool(_INVOICE.match(plain(rel))) and dst.is_file() and _sha(dst) != sha


def _scripts_off(home: Path, changed: list[str]) -> None:
    """A script whose text came from the backup does not run before somebody switches it on here."""
    path = home / "scripts" / "_state.json"
    try:
        d = safe_loads(path.read_text(encoding="utf-8"))
        d["enabled"] = {k: v is True and plain(k) not in changed for k, v in d["enabled"].items()}
        write_text_durable(path, json.dumps(d, indent=1, sort_keys=True))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        path.unlink(missing_ok=True)                                     # unreadable: then every script is off


def stage(home: Path, path: Path, code: str | None = None, progress: Callable[[float], None] = lambda _f: None) -> dict:
    """Unpack a checked backup into <home>/herstel and leave it ready for the next start. Nothing of the user changes yet."""
    m, raw, files = check(path)
    keep = [f for f in files if why_left_out(f["path"]) is None]
    skipped = [f["path"] for f in files if why_left_out(f["path"]) is not None]
    clash = sorted(Path(f["path"]).stem for f in keep if _other_invoice(home / f["path"], f["path"], f["sha256"]))
    if clash:                                                             # the bookkeeping here stays whole: no half of one and half of the other
        skipped += [f["path"] for f in keep if plain(f["path"]).startswith(WORK)]
        keep = [f for f in keep if not plain(f["path"]).startswith(WORK)]
    total = sum(f["size"] for f in keep) or 1
    _free(home, total * 2)
    target = home / STAGE
    cancel(home)
    data = target / "gegevens"
    data.mkdir(parents=True)
    done = 0
    try:
        with zipfile.ZipFile(path) as z:
            proven = None
            if code and code.strip():
                seal = json.loads(z.read(SEAL))
                if not hmac.compare_digest(str(seal.get("hmac")), _seal(code, bytes.fromhex(str(seal.get("salt"))), raw)):
                    raise BadRequest(_t("Deze herstelcode hoort niet bij dit bestand."))
                proven = True
            for f in keep:
                dst = data.joinpath(*safe_parts(f["path"]))
                dst.parent.mkdir(parents=True, exist_ok=True)
                h, size = hashlib.sha256(), 0
                with _opened(z, DATA + f["path"]) as src, open(dst, "xb") as out:
                    while chunk := src.read(CHUNK):
                        size += len(chunk)
                        if size > f["size"]:                             # a zip may lie about its sizes
                            raise _bad(_t("{name} ontbreekt of heeft een andere grootte.", name=f["path"]))
                        h.update(chunk)
                        out.write(chunk)
                        progress(min(1.0, (done + size) / total))
                done += size
                if size != f["size"] or h.hexdigest() != f["sha256"]:
                    raise _bad(_t("{name} is beschadigd.", name=f["path"]))
        was = [s for s in m.get("signed") or [] if isinstance(s, str)]
        have = {f["path"] for f in keep}
        here = set(signed(home, ((s, data.joinpath(*s.split("/"))) for s in was if s in have)))
        strange = [s for s in was if s in have and s not in here]
        info = {"v": 1, "created": m.get("created"), "autocan": str(m.get("autocan") or "")[:20], "files": [f["path"] for f in keep], "bytes": total,
                "skipped": skipped, "left_out": m.get("left_out") if isinstance(m.get("left_out"), dict) else {},
                "resign": strange if proven else [], "needs_code": len(strange) if not proven else 0, "clash": clash[:20]}
        write_text_durable(target / PENDING, json.dumps(info, ensure_ascii=False))
    except (zipfile.BadZipFile, NotImplementedError, EOFError, ValueError) as e:
        cancel(home)
        raise e if isinstance(e, BadRequest) else _bad(_t("het bestand is beschadigd of geen zip.")) from e
    except OSError as e:
        cancel(home)
        raise BadRequest(_t("Uitpakken lukte niet: {why}", why=e.strerror or type(e).__name__)) from e
    except BaseException:
        cancel(home)
        raise
    return pending(home) or {}


def pending(home: Path) -> dict | None:
    """What is ready to be put back at the next start."""
    try:
        d = safe_loads((home / STAGE / PENDING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("files"), list):
        return None
    return {**{k: d.get(k) for k in ("created", "autocan", "bytes", "needs_code", "left_out", "clash")}, "files": len(d["files"]), "skipped": len(d.get("skipped") or []),
            "resign": len(d.get("resign") or [])}


def cancel(home: Path) -> None:
    target = home / STAGE
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        shutil.rmtree(target)


def _inside(home: Path, parts: list[str]) -> Path | None:
    """The place of a file in the data folder, or None when a link on the way there would lead out of it."""
    p = home
    for part in parts[:-1]:
        p = p / part
        if p.is_symlink() or (p.exists() and not p.is_dir()):
            return None
    dst = p / parts[-1]
    return None if dst.is_symlink() or dst.is_dir() else dst


def _sending_off(path: Path) -> None:
    """A restored link to another server stays off: sending data away is a choice for this computer."""
    try:
        d = safe_loads(path.read_text(encoding="utf-8"))
        for v in [*d.values(), *(d.get("targets") or [])]:
            if isinstance(v, dict) and "enabled" in v:
                v["enabled"] = False
        write_text_durable(path, json.dumps(d, ensure_ascii=False))
    except (OSError, ValueError, AttributeError):
        path.unlink(missing_ok=True)


def apply_pending(home: Path, version: str = "") -> dict | None:
    """At start, before anything is loaded: back up what is here, then swap the files in. Files that are not in the backup stay."""
    target = home / STAGE
    try:
        plan = safe_loads((target / PENDING).read_text(encoding="utf-8"))
        files = [f for f in plan["files"] if safe_parts(f) is not None and why_left_out(f) is None]
    except FileNotFoundError:
        if target.exists():
            cancel(home)                                                 # unpacking was cut off halfway: nothing was promised yet
        return None
    except (OSError, ValueError, KeyError, TypeError):
        log.error("het klaargezette herstel is niet leesbaar en wordt weggegooid")
        cancel(home)
        return None
    try:
        before = create(home, version=version, prefix="voor-herstel")["name"]
    except BadRequest as e:
        if walk(home)[0]:
            log.error("herstellen uitgesteld: eerst bewaren wat er nu staat lukte niet (%s)", e)
            return {"ok": False, "error": str(e)}
        before = None                                                    # a new computer: nothing to keep
    done, failed = [], []
    for rel in files:
        src, dst = target.joinpath("gegevens", *rel.split("/")), _inside(home, rel.split("/"))
        if dst is None:
            failed.append(rel)
            continue
        if not src.is_file():                                            # put back before the power went: this start goes on where that one stopped
            continue
        try:
            new = _sha(src)
            if dst.is_file() and _sha(dst) == new:
                done.append(rel)
                continue
            if _other_invoice(dst, rel, new):
                failed.append(rel)
                continue
            if script := _SCRIPT.match(plain(rel)):
                _scripts_off(home, [script[1]])                           # before the new text is there, also when the power goes in between
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists() and not os.access(dst, os.W_OK):
                os.chmod(dst, 0o600)                                      # Windows does not replace a read-only file
            os.replace(src, dst)
            done.append(rel)
        except OSError:
            failed.append(rel)
    for name in files:
        if plain(name) in ("integrations.json", "meldingen.json"):
            _sending_off(home / name)
    try:
        signed_again = _resign(home, [r for r in plan.get("resign") or [] if r in files])
    except Exception:  # noqa: BLE001 - the files are back; without a signature AutoCAN only refuses to write them to a car
        log.exception("opnieuw ondertekenen lukte niet")
        signed_again = 0
    cancel(home)
    log.warning("reservekopie teruggezet: %d bestanden, %d mislukt; wat er stond zit in %s", len(done), len(failed), before)
    return {"ok": not failed, "files": len(done), "failed": failed[:20], "signed": signed_again, "before": before}
