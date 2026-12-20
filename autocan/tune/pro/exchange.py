""".autocan-tune: a signed tuner-to-tuner file package (zip).

Layout: manifest.json, signature.json, images/<name>.bin (one or more), definition/<name> (optional).
The manifest lists every file with its sha256 and size, the (optional) edits, the ECU key, who the sender says they are and
the usual honesty notes. signature.json holds an HMAC-SHA256 over the exact bytes of manifest.json.

Honest limits (no asymmetric-signature library is a dependency of AutoCAN, so ed25519 is not used):
  * The key is derived from a shared passphrase with PBKDF2-HMAC-SHA256 (Python stdlib hashlib/hmac; PBKDF2 per RFC 8018,
    HMAC per RFC 2104 / FIPS 198-1). Sender and receiver must agree on the passphrase out of band.
  * A valid signature proves: whoever made this package knew the passphrase and nothing was changed afterwards. It does not
    prove WHO the sender is (the "sender" field is a claim), and anyone with the passphrase can sign.
  * Nothing here is decrypted or bypassed (T1): the package is AutoCAN's own format, images are opaque bytes.
Importing stores images (never as stock, never applied) and a definition for review; edits stay information only.
"""
from __future__ import annotations

from ...i18n import t as _t
import hashlib
import hmac
import io
import json
import re
import secrets
import time
import zipfile
from typing import Any

from ...session.errors import BadRequest
from ..image import MAX_IMAGE, ImageError, ImageStore

FORMAT = "autocan-tune-exchange"
VERSION = 1
EXT = ".autocan-tune"
ALG = "HMAC-SHA256"
KDF = "PBKDF2-HMAC-SHA256"
ITERATIONS = 200_000
MIN_PASS = 8
MAX_PASS = 200
MAX_FILES = 20
MAX_DEF = 20 * 1024 * 1024
MAX_TOTAL = 96 * 1024 * 1024
MAX_MANIFEST = 2 * 1024 * 1024
MAX_EDITS = 5000
_PATH_RE = re.compile(r"^(images|definition)/[A-Za-z0-9_][A-Za-z0-9_.\-]{0,99}$")
_FIXED = ("manifest.json", "signature.json")
TEST_STATUS = "niet getest op een echte auto"
NOTES_NL = (
    "Dit pakket is ondertekend met een gedeelde wachtzin: het bewijst dat de afzender de wachtzin kent en dat er niets is "
    "gewijzigd, niet wie de afzender is.",
    "De wijzigingen in dit pakket zijn niet door jou gecontroleerd. Importeren past niets toe en maakt geen beeld 'stock'. "
    "Controleer elk beeld met je eigen grenzen voor je iets doet.",
    "AutoCAN Tunen is niet op een echte auto getest.",
)


def _key(passphrase: str, salt: bytes, iterations: int = ITERATIONS) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=32)


def _check_pass(p: Any) -> str:
    if not isinstance(p, str) or len(p) < MIN_PASS:
        raise BadRequest(_t("Kies een wachtzin van minstens {MIN_PASS} tekens en spreek die los van het pakket af met de ontvanger.", MIN_PASS=MIN_PASS))
    if len(p) > MAX_PASS:
        raise BadRequest(_t("De wachtzin is te lang (max {MAX_PASS} tekens).", MAX_PASS=MAX_PASS))
    return p


def _safe(name: str, default: str) -> str:
    n = re.sub(r"[^A-Za-z0-9_.\-]+", "_", name or "").strip("._-")[:60]
    return n or default


def _clean_edits(edits: Any) -> list[dict]:
    if edits in (None, ""):
        return []
    if not isinstance(edits, list) or len(edits) > MAX_EDITS:
        raise BadRequest(_t("De wijzigingen moeten een lijst zijn (max {MAX_EDITS}).", MAX_EDITS=MAX_EDITS))
    out = []
    for e in edits:
        if not isinstance(e, dict) or not isinstance(e.get("table"), str) or len(e["table"]) > 120:
            raise BadRequest(_t("Elke wijziging heeft een tabelnaam nodig."))
        row, col, val = e.get("row"), e.get("col"), e.get("value")
        if any(isinstance(x, bool) or not isinstance(x, int) or x < 0 for x in (row, col)) \
                or isinstance(val, bool) or not isinstance(val, (int, float)) or val != val:
            raise BadRequest(_t("Elke wijziging heeft rij, kolom en een getal als waarde nodig."))
        out.append({"table": e["table"], "row": row, "col": col, "value": val, "reason": str(e.get("reason") or "")[:200]})
    return out


def build_package(*, images: list[dict], passphrase: str, definition: dict | None = None, edits: Any = None,
                  ecu_key: str | None = None, sender: str = "", note: str = "", clock=time.time) -> bytes:
    """images: [{name, data, label?, image_id?}]; definition: {name, data}. Raises BadRequest on bad input."""
    _check_pass(passphrase)
    if not images or len(images) > MAX_FILES - 1:
        raise BadRequest(_t("Kies 1 tot {v} beelden om te delen.", v=MAX_FILES - 1))
    files: list[tuple[str, bytes, dict]] = []
    used: set[str] = set()
    total = 0
    for i, im in enumerate(images, 1):
        data = bytes(im["data"])
        base = _safe(str(im.get("name") or ""), f"beeld{i}")
        path = f"images/{i:02d}_{base}.bin"
        if path in used or not _PATH_RE.match(path):
            raise BadRequest(_t("Ongeldige bestandsnaam voor een beeld."))
        used.add(path)
        total += len(data)
        files.append((path, data, {"role": "image", "label": str(im.get("label") or "")[:120],
                                   "image_id": im.get("image_id")}))
    if definition is not None:
        data = bytes(definition["data"])
        path = f"definition/{_safe(str(definition.get('name') or ''), 'definitie')}"
        if not _PATH_RE.match(path):
            raise BadRequest(_t("Ongeldige bestandsnaam voor de definitie."))
        total += len(data)
        files.append((path, data, {"role": "definition", "label": ""}))
    if total > MAX_TOTAL:
        raise BadRequest(_t("Het pakket wordt te groot."))
    manifest = {
        "format": FORMAT, "version": VERSION,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(clock())),
        "sender": " ".join(str(sender or "").split())[:80], "note": str(note or "").strip()[:1000],
        "ecu_key": (str(ecu_key)[:200] if ecu_key else None),
        "files": [{"path": p, "sha256": hashlib.sha256(d).hexdigest(), "size": len(d), **meta} for p, d, meta in files],
        "edits": _clean_edits(edits), "test_status": TEST_STATUS, "notes_nl": list(NOTES_NL),
    }
    mbytes = json.dumps(manifest, indent=1, ensure_ascii=False, sort_keys=True).encode("utf-8")
    salt = secrets.token_bytes(16)
    mac = hmac.new(_key(passphrase, salt), mbytes, hashlib.sha256).hexdigest()
    sig = {"alg": ALG, "kdf": KDF, "iterations": ITERATIONS, "salt": salt.hex(), "signs": "manifest.json", "mac": mac}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", mbytes)
        z.writestr("signature.json", json.dumps(sig, indent=1))
        for p, d, _ in files:
            z.writestr(p, d)
    return buf.getvalue()


def verify_package(data: bytes, passphrase: str) -> dict:
    """Check a package. Returns {manifest, files: {path: bytes}}. Raises BadRequest with a Dutch reason on anything wrong."""
    _check_pass(passphrase)
    if not isinstance(data, (bytes, bytearray)) or not data or len(data) > MAX_TOTAL:
        raise BadRequest(_t("Dit is geen geldig uitwisselpakket (leeg of te groot)."))
    try:
        z = zipfile.ZipFile(io.BytesIO(bytes(data)))
    except zipfile.BadZipFile:
        raise BadRequest(_t("Dit is geen geldig uitwisselpakket (geen zip).")) from None
    with z:
        infos = z.infolist()
        if len(infos) > MAX_FILES + 2:
            raise BadRequest(_t("Het pakket bevat te veel bestanden."))
        names = [i.filename for i in infos]
        if len(set(names)) != len(names):
            raise BadRequest(_t("Het pakket bevat dubbele bestandsnamen."))
        total = 0
        for i in infos:
            if i.filename not in _FIXED and not _PATH_RE.match(i.filename):
                raise BadRequest(_t("Het pakket bevat een niet toegestane bestandsnaam: {v}.", v=repr(i.filename[:60])))
            cap = MAX_MANIFEST if i.filename in _FIXED else (MAX_IMAGE if i.filename.startswith("images/") else MAX_DEF)
            if i.file_size > cap or i.flag_bits & 0x1:
                raise BadRequest(_t("Het pakket bevat een te groot of versleuteld bestand."))
            total += i.file_size
        if total > MAX_TOTAL:
            raise BadRequest(_t("Het pakket pakt uit tot te veel gegevens."))
        if "manifest.json" not in names or "signature.json" not in names:
            raise BadRequest(_t("Het pakket mist manifest.json of signature.json: het is niet ondertekend."))

        def read(i: zipfile.ZipInfo) -> bytes:
            try:
                with z.open(i) as f:
                    b = f.read(i.file_size + 1)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError):
                raise BadRequest(_t("Een bestand in het pakket is beschadigd.")) from None
            if len(b) != i.file_size:
                raise BadRequest(_t("Een bestand in het pakket is beschadigd."))
            return b

        mbytes = read(z.getinfo("manifest.json"))
        try:
            sig = json.loads(read(z.getinfo("signature.json")))
            salt = bytes.fromhex(sig["salt"])
            ok_fmt = sig["alg"] == ALG and sig["kdf"] == KDF and sig["iterations"] == ITERATIONS and 8 <= len(salt) <= 64 \
                and isinstance(sig["mac"], str)
        except (ValueError, KeyError, TypeError):
            raise BadRequest(_t("De handtekening in het pakket is onleesbaar.")) from None
        if not ok_fmt:
            raise BadRequest(_t("De handtekening gebruikt een onbekend of niet ondersteund algoritme."))
        want = hmac.new(_key(passphrase, salt), mbytes, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want, sig["mac"]):
            raise BadRequest(_t("De handtekening klopt niet: de wachtzin is anders of het pakket is gewijzigd. Importeer niets uit dit pakket."))
        try:
            manifest = json.loads(mbytes)
            listed = manifest["files"]
            if manifest.get("format") != FORMAT or manifest.get("version") != VERSION or not isinstance(listed, list):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise BadRequest(_t("Het manifest is onleesbaar of heeft een onbekende versie.")) from None
        out: dict[str, bytes] = {}
        listed_paths = set()
        for f in listed:
            if not isinstance(f, dict) or f.get("path") not in names or not _PATH_RE.match(str(f.get("path"))):
                raise BadRequest(_t("Het manifest noemt een bestand dat niet in het pakket zit."))
            listed_paths.add(f["path"])
            b = read(z.getinfo(f["path"]))
            if hashlib.sha256(b).hexdigest() != f.get("sha256") or len(b) != f.get("size"):
                raise BadRequest(_t("Het bestand {v} komt niet overeen met het manifest (sha256).", v=f['path']))
            out[f["path"]] = b
        if set(names) - set(_FIXED) != listed_paths:
            raise BadRequest(_t("Het pakket bevat bestanden die niet in het manifest staan."))
    return {"manifest": manifest, "files": out}


def summary(pkg: dict) -> dict:
    m = pkg["manifest"]
    return {"sender_claim": m.get("sender"), "created": m.get("created"), "note": m.get("note"), "ecu_key": m.get("ecu_key"),
            "files": [{k: f.get(k) for k in ("path", "role", "label", "sha256", "size")} for f in m["files"]],
            "edits": len(m.get("edits") or []), "signature_ok": True,
            "signature_nl": NOTES_NL[0], "test_status": m.get("test_status"), "notes_nl": list(NOTES_NL)}


def import_package(pkg: dict, store: ImageStore, defs: Any = None) -> dict:
    """Store the images (source 'import', no ECU attached, never stock) and, when a definition is present and loadable, the def."""
    m = pkg["manifest"]
    imported, warnings = [], []
    sender = m.get("sender") or "onbekende afzender"
    for f in m["files"]:
        if f.get("role") != "image":
            continue
        try:
            label = f"Uitwisseling van {sender}: {f.get('label') or f['path']}"
            img = store.import_image(pkg["files"][f["path"]], ecu=None, source="import", label=label)
        except ImageError as e:
            raise BadRequest(str(e)) from None
        imported.append({"id": img.id, "label": img.label, "size": img.size, "path": f["path"]})
    definition = None
    for f in m["files"]:
        if f.get("role") == "definition" and defs is not None:
            try:
                meta = defs.import_def(pkg["files"][f["path"]], f["path"].split("/", 1)[1])
                definition = {"id": meta.get("id"), "name": meta.get("name"), "warnings": meta.get("warnings", [])}
            except Exception as e:  # noqa: BLE001 - a bad definition must not undo the images
                warnings.append(f"De definitie in het pakket kon niet gelezen worden: {str(e)[:200]}")
    return {"images": imported, "definition": definition, "edits": m.get("edits") or [], "warnings": warnings,
            "applied": False, "notes_nl": list(NOTES_NL)}
