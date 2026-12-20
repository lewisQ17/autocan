"""The owner's own material (docs/V7.md §3-§4, owner policy 2026-12-20): method plug-ins, key files and confirmed checksum
definitions. Backend of the screen "Eigen methode en sleutel" (web/js/screens/v7/owner.js) and of "Checksum zoeken"
(tune/pro/checksums_routes.py). Routes: tune/pro/owner_routes.py.

Trust path, in this order:
- Only the human in the app (`human is True`: UI token + Origin, decided by the route) registers, approves or removes. Agents,
  MCP and scripts never; the routes are also fenced in server/app.py (_UI_ONLY_V7) and agent/policy.V7_HUMAN_ONLY_PATH.
- Registering = copying the owner's file (by path on this computer, or uploaded as base64) into <home> under a name AutoCAN
  makes itself ([a-z0-9_-], no path from the request ever becomes a target path), after checking its size and that its
  sha256 equals the sha256 the human typed. Registering NEVER imports the file: a plug-in is only executed later by
  tune/plugins.py, and only when its exact bytes match the pin, on every load.
- The pin lives in the signed manager state (tune/manager.json, HMAC): `plugin_digests` ("<file>.py" / "keys/<file>.py",
  the same pins tune/plugins.py and service/wiring.py already honour) and `checksum_digests` ("<file>.json").
- A plug-in is program code that runs with all of AutoCAN's (and your user's) rights. AutoCAN ships none for a real
  computer, no key and no key algorithm, and never bypasses a signature.
Nothing here has been tested on a real car or ECU.
"""
from __future__ import annotations

from ..i18n import t as _t
import base64
import binascii
import hashlib
import logging
import os
import re
import stat
import time
from pathlib import Path
from typing import Any

from ..core.model import Blocked
from ..session.errors import BadRequest, NotFound
from . import owner_checksum as oc
from . import plugins as plg

log = logging.getLogger("autocan.tune.owner")

KINDS = ("methods", "key_files", "checksum_defs")
MAX_BYTES = {"methods": 256 * 1024, "key_files": 64 * 1024}
SHA = re.compile(r"^[0-9a-f]{64}$")
ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
NAME_MAX = 60
CODE_WARNING_NL = ("Een plug-in of sleutelbestand is programmacode. Het draait op jouw computer met alle rechten van "
                   "AutoCAN en van jouw gebruiker: het kan bestanden lezen en wijzigen en met de auto praten. Zet alleen "
                   "code aan die je zelf schreef of volledig vertrouwt. AutoCAN laadt het pas na jouw goedkeuring en alleen "
                   "zolang de sha256 exact klopt; verandert het bestand, dan gaat het vanzelf uit.")
HUMAN_NL = "Dit kan alleen een mens, in de AutoCAN-app zelf. Agents, scripts en AI kunnen eigen plug-ins nooit aanzetten."


def _human(human: Any, what: str) -> None:
    if human is not True:
        raise Blocked(f"{what}: {HUMAN_NL}")


def _kind(kind: Any, *, code_only: bool = False) -> str:
    if kind not in KINDS or (code_only and kind == "checksum_defs"):
        raise NotFound(_t("Onbekend onderdeel."))
    return kind


def _id(v: Any) -> str:
    if not isinstance(v, str) or not ID.match(v):
        raise NotFound(_t("Dit onderdeel bestaat niet."))
    return v


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40].strip("_")
    return s or "eigen"


def clean_name(v: Any) -> str:
    if not isinstance(v, str):
        raise BadRequest(_t("Geef een naam."))
    n = "".join(ch for ch in v if ch.isprintable()).strip()[:NAME_MAX]
    if not n:
        raise BadRequest(_t("Geef een naam."))
    return n


def _sha(v: Any) -> str:
    s = str(v or "").strip().lower()
    if not SHA.match(s):
        raise BadRequest(_t("Een sha256 bestaat uit precies 64 tekens (0 tot 9 en a tot f)."))
    return s


def _folder(home: Path, kind: str) -> Path:
    if kind == "methods":
        d = plg.plugin_dir(home)
    elif kind == "key_files":
        d = plg.plugin_dir(home) / plg.KEY_DIR
    else:
        d = oc.checksum_dir(home)
    return d


def _safe_folder(home: Path, kind: str, *, create: bool) -> Path:
    """The folder for `kind` inside <home>: every part from <home> down must be a real directory (no link)."""
    home = Path(home)
    d = _folder(home, kind)
    cur = home
    for part in d.relative_to(home).parts:
        cur = cur / part
        if cur.is_symlink():
            raise Blocked(_t("De map {cur} is een snelkoppeling; AutoCAN bewaart daar niets.", cur=cur))
        if not cur.exists():
            if not create:
                return d
            cur.mkdir(mode=0o700)
        elif not cur.is_dir():
            raise Blocked(_t("{cur} is geen map.", cur=cur))
    return d


def _suffix(kind: str) -> str:
    return ".json" if kind == "checksum_defs" else ".py"


def _pin(kind: str, file: str) -> str:
    return f"{plg.KEY_DIR}/{file}" if kind == "key_files" else file


def _digests(mgr: Any, kind: str) -> dict:
    return mgr._state["checksum_digests" if kind == "checksum_defs" else "plugin_digests"]


def _meta_key(kind: str, file: str) -> str:
    return f"{kind}/{file}"


def _file_digest(path: Path) -> str | None:
    data, _why = plg._read_safe(path)
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _row(mgr: Any, kind: str, path: Path) -> dict:
    file = path.name
    meta = mgr._state["owner_meta"].get(_meta_key(kind, file), {})
    pinned = _digests(mgr, kind).get(_pin(kind, file))
    now = _file_digest(path)
    on = pinned is not None and now == pinned
    if kind != "checksum_defs":
        on = on and mgr._state.get("user_plugins") is True
    state = ("aan" if on else "gewijzigd" if pinned and now != pinned else "uit" if pinned else "niet_goedgekeurd")
    row = {"id": path.stem, "kind": kind, "name": meta.get("name") or path.stem, "file": file, "sha256": now or pinned,
           "pinned_sha256": pinned, "approved": on, "state": state, "added": meta.get("added")}
    if kind == "checksum_defs":
        row["family"] = meta.get("family")
    return row


def listing(mgr: Any) -> dict:
    """Read-only. Lists files and pins; it never imports or executes anything."""
    out: dict[str, Any] = {}
    for kind in KINDS:
        d = _folder(mgr.home, kind)
        files = sorted(p for p in d.glob(f"*{_suffix(kind)}") if ID.match(p.stem)) if d.is_dir() else []
        out[kind] = [_row(mgr, kind, p) for p in files]
    out["enabled"] = mgr._state.get("user_plugins") is True
    out["dir"] = str(plg.plugin_dir(mgr.home))
    out["warning_nl"] = CODE_WARNING_NL
    out["checksum_errors"] = list(getattr(mgr, "owner_checksum_errors", []) or [])
    return out


def _read_source(body: dict, limit: int) -> bytes:
    """The owner's file bytes: from `content_b64` (upload) or from `path` (an absolute path on this computer). Exactly one."""
    has_b64, has_path = body.get("content_b64") not in (None, ""), body.get("path") not in (None, "")
    if has_b64 == has_path:
        raise BadRequest(_t("Geef het pad van het bestand op deze computer, of upload het bestand (precies één van beide)."))
    if has_b64:
        raw = body["content_b64"]
        if not isinstance(raw, str) or len(raw) > (limit * 4) // 3 + 8:
            raise BadRequest(_t("Het bestand is te groot (maximaal {v} KB).", v=limit // 1024))
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise BadRequest(_t("De upload is geen geldige base64.")) from None
    else:
        p = body["path"]
        if not isinstance(p, str) or len(p) > 4096 or "\x00" in p:
            raise BadRequest(_t("Ongeldig pad."))
        path = Path(p).expanduser()
        if not path.is_absolute():
            raise BadRequest(_t("Geef het volledige pad (bijvoorbeeld /Users/jij/methode.py)."))
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        except OSError as e:
            raise BadRequest(_t("Het bestand is niet leesbaar ({v}).", v=e.strerror or type(e).__name__)) from None
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise BadRequest(_t("Dat is geen gewoon bestand."))
            if st.st_size > limit:
                raise BadRequest(_t("Het bestand is te groot (maximaal {v} KB).", v=limit // 1024))
            with os.fdopen(fd, "rb", closefd=False) as f:
                data = f.read(limit + 1)
        finally:
            os.close(fd)
    if not data:
        raise BadRequest(_t("Het bestand is leeg."))
    if len(data) > limit:
        raise BadRequest(_t("Het bestand is te groot (maximaal {v} KB).", v=limit // 1024))
    return data


def _write_new(folder: Path, file: str, data: bytes) -> Path:
    target = folder / file
    if target.name != file or target.parent != folder:
        raise BadRequest(_t("Ongeldige bestandsnaam."))
    if os.path.lexists(target):
        raise BadRequest(_t("Er bestaat al een bestand met die naam ({file}). Verwijder het eerst of kies een andere naam.", file=file))
    tmp = folder / f".{file}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, target)         # fails if the name appeared meanwhile; never overwrites
        except FileExistsError:
            raise BadRequest(_t("Er bestaat al een bestand met die naam ({file}).", file=file)) from None
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return target


def _after_code_change(mgr: Any) -> None:
    mgr._save_state()
    mgr._plugin_cache.clear()
    mgr._job, mgr._job_key = None, None


def register(mgr: Any, kind: Any, body: Any, *, human: Any) -> dict:
    """Copy the owner's method plug-in or key file into <home>, check its sha256 and pin it. Never imports it."""
    _human(human, "Een eigen plug-in of sleutelbestand aanzetten")
    kind = _kind(kind, code_only=True)
    b = body if isinstance(body, dict) else {}
    if b.get("confirm") is not True:
        raise Blocked(_t("Bevestig eerst dat dit bestand van jou is of dat je het volledig vertrouwt (confirm: true)."))
    name = clean_name(b.get("name"))
    want = _sha(b.get("sha256"))
    mgr._refuse_while_writing()
    data = _read_source(b, MAX_BYTES[kind])
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise BadRequest(_t("De sha256 klopt niet met het bestand (berekend {got}). Er is niets bewaard of aangezet.", got=got))
    try:
        text = data.decode("utf-8")
        compile(text, f"<{name}>", "exec")       # syntax only: compiling never runs the code
    except (UnicodeDecodeError, SyntaxError, ValueError) as e:
        raise BadRequest(_t("Dit is geen geldig Python-bestand ({name__}). Er is niets bewaard.", name__=type(e).__name__)) from None
    file = slug(name) + ".py"
    if kind == "key_files" and not plg.valid_key_name(file):
        raise BadRequest(_t("Ongeldige naam voor een sleutelbestand."))
    folder = _safe_folder(mgr.home, kind, create=True)
    path = _write_new(folder, file, data)
    mgr._state["plugin_digests"][_pin(kind, file)] = got
    mgr._state["owner_meta"][_meta_key(kind, file)] = {"name": name, "added": int(time.time()), "by": "mens"}
    mgr._state["user_plugins"] = True            # the human just approved this exact file; unpinned files stay off
    _after_code_change(mgr)
    log.warning("v7 eigen %s vastgepind door de mens: %s (sha256 %s); nog niet geladen", kind, path, got)
    return _row(mgr, kind, path)


def _existing(mgr: Any, kind: str, ident: Any) -> Path:
    file = _id(ident) + _suffix(kind)
    path = _safe_folder(mgr.home, kind, create=False) / file
    if not os.path.lexists(path):
        raise NotFound(_t("Dit onderdeel bestaat niet."))
    return path


def approve(mgr: Any, kind: Any, ident: Any, body: Any, *, human: Any) -> dict:
    """(Re-)pin a file already in <home> (e.g. after it changed): the human types the sha256 he expects."""
    _human(human, "Een eigen bestand goedkeuren")
    kind = _kind(kind)
    b = body if isinstance(body, dict) else {}
    if b.get("confirm") is not True:
        raise Blocked(_t("Bevestig eerst dat je dit bestand vertrouwt (confirm: true)."))
    want = _sha(b.get("sha256"))
    mgr._refuse_while_writing()
    path = _existing(mgr, kind, ident)
    now = _file_digest(path)
    if now is None:
        raise BadRequest(_t("Dit bestand is geen gewoon bestand van jouw gebruiker (of schrijfbaar voor anderen); niet goedgekeurd."))
    if now != want:
        raise BadRequest(_t("De sha256 klopt niet met het bestand (berekend {now}). Niet goedgekeurd.", now=now))
    _digests(mgr, kind)[_pin(kind, path.name)] = now
    mgr._state["owner_meta"].setdefault(_meta_key(kind, path.name), {"name": path.stem, "added": int(time.time())})
    if kind == "checksum_defs":
        mgr._save_state()
        mgr.reload_owner_checksums()
    else:
        mgr._state["user_plugins"] = True
        _after_code_change(mgr)
    log.warning("v7 eigen %s goedgekeurd door de mens: %s (sha256 %s)", kind, path, now)
    return _row(mgr, kind, path)


def remove(mgr: Any, kind: Any, ident: Any, *, human: Any) -> dict:
    _human(human, "Een eigen bestand verwijderen")
    kind = _kind(kind)
    mgr._refuse_while_writing()
    path = _existing(mgr, kind, ident)
    path.unlink()
    _digests(mgr, kind).pop(_pin(kind, path.name), None)
    mgr._state["owner_meta"].pop(_meta_key(kind, path.name), None)
    if kind == "checksum_defs":
        mgr._save_state()
        mgr.reload_owner_checksums()
    else:
        _after_code_change(mgr)
    log.warning("v7 eigen %s verwijderd door de mens: %s", kind, path)
    return {"ok": True, "id": path.stem}


def save_checksum(mgr: Any, defn: dict, *, display_name: str, human: Any) -> dict:
    """Save a confirmed owner checksum definition (owner_checksum.define) and pin + load it. Human-only."""
    _human(human, "Een eigen checksumdefinitie bewaren")
    folder = _safe_folder(mgr.home, "checksum_defs", create=True)
    if os.path.lexists(folder / f"{defn['name']}.json"):
        raise BadRequest(_t("Er bestaat al een eigen definitie '{v}'. Verwijder ze eerst of kies een andere naam.", v=defn['name']))
    saved = oc.save(mgr.home, defn, is_human=True)
    mgr._state["checksum_digests"][saved["file"]] = saved["sha256"]
    mgr._state["owner_meta"][_meta_key("checksum_defs", saved["file"])] = {
        "name": display_name, "added": int(time.time()), "by": "mens", "family": defn.get("family")}
    mgr._save_state()
    mgr.reload_owner_checksums()
    return _row(mgr, "checksum_defs", folder / saved["file"])
