"""Community contribution flow ("Deel wat werkt"), no account, no telemetry, nothing is ever sent by AutoCAN itself.

1. Test report: the owner picks what to share; the report is built LOCALLY, every identifying detail is stripped (`redact`) and the
   owner reads the whole result before copying it or opening a prefilled GitHub issue form in his own browser.
2. Recipe submission: an owner-recipe pack (recipe_share.export_pack) plus instructions to open a pull request.
3. Community recipe updates (opt-in, default OFF): fetch index.json + listed packs over HTTPS only from one fixed host, size limited,
   no redirects, import through recipe_share.check_pack / ImportStore (status "onbevestigd", never runs by itself).
"""
from __future__ import annotations

import asyncio
import getpass
import hashlib
import ipaddress
import json
import platform
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from ..safejson import loads as safe_loads
from ..i18n import t as _t
from ..session.errors import BadRequest

REPO = "lewisQ17/autocan"
ISSUE_BASE = f"https://github.com/{REPO}/issues/new"
INDEX_URL = f"https://raw.githubusercontent.com/{REPO}/main/community/recipes/index.json"
ALLOWED_HOSTS = frozenset({"raw.githubusercontent.com"})
MAX_INDEX_BYTES = 256 * 1024
MAX_PACKS = 1000
MAX_TOTAL_BYTES = 16 * 1024 * 1024
FETCH_AT_ONCE = 8
FETCH_TIMEOUT_S = 10
MAX_URL_LEN = 6000            # GitHub/browsers cope with ~8k; stay well below
_PACK_PATH = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,60}(/[a-z0-9][a-z0-9_.-]{0,80}){0,2}\.autocan-recipes\.json$")

# ---- redaction ----------------------------------------------------------------------------------------------
# UDS identification DIDs whose VALUE identifies one car or one unit: never part of a report.
SECRET_DIDS = frozenset({0xF190, 0xF18C})
_MASK = "[verwijderd]"

_VIN_CHARS = r"A-Za-z0-9*\u2022xX#_?"
_VIN = re.compile(rf"(?<![A-Za-z0-9*\u2022#?])[{_VIN_CHARS}]{{17}}(?![A-Za-z0-9*\u2022#?])")
_STRICT_VIN = re.compile(r"[A-HJ-NPR-Z0-9]{17}")
_HEX_RUN = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}[ :-]?){17,}(?![0-9A-Fa-f])")
_KEYED = re.compile(
    r"(?i)\b(vin(?:[\s-]?(?:nr|no|number|nummer))?|chassis(?:nummer|nr)?|chassisnr|frame(?:\s?(?:no|nr|number))?|serial(?:\s?(?:no|nr|number))?|"
    r"serie(?:nummer|nr)|s/n|sn|ecu\s?serial|hw\s?serial|kenteken|nummerplaat|plate|license\s?plate|licence\s?plate|"
    r"owner|eigenaar|e-?mail|ssid|wi-?fi|telefoon(?:nummer)?|phone|gsm|mobiel|imei|uuid|token|password|wachtwoord|passwd|api[-_ ]?key)\b"
    r"(\s*(?:[:=#]|is)\s*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;|]+)")
_KEYED_SPACE = re.compile(
    r"(?i)\b(vin|s/n|sn|serial(?:\s?(?:no|nr|number))?|serie(?:nummer|nr)|chassis(?:nummer|nr)?)(\s+)(?=[A-Za-z0-9*\u2022-]*\d)([A-Za-z0-9*\u2022-]{5,})")
_DID_SECRET = re.compile(r"(?i)\b(?:0x)?(F190|F18C)\b(\s*[:=]\s*)(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;|]+)")
_MAC = re.compile(r"(?<![0-9A-Fa-f:.-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])")
_MAC_DOT = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}(?![0-9A-Fa-f])")
_MAC_KEYED = re.compile(r"(?i)\b(mac|bssid|bdaddr|bt[-_ ]?addr(?:ess)?|bluetooth(?:\s+address)?|address)\b(\s*[:=]\s*)([0-9A-Fa-f]{12})\b")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6 = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])")
_HOST = re.compile(r"(?i)\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:local|lan|home|internal|localdomain|home\.arpa|fritz\.box|box)\b")
_PLATE = re.compile(r"(?<![A-Za-z0-9-])(?:[1-9]-[A-Z]{3}-\d{3}|[A-Z]{2}-\d{3}-[A-Z]|\d{2}-[A-Z]{3}-\d|\d-[A-Z]{3}-\d{2}|[A-Z]{2}-\d{2}-\d{2}|\d{2}-[A-Z]{2}-\d{2}|\d{2}-\d{2}-[A-Z]{2})(?![A-Za-z0-9-])")
_PHONE = re.compile(r"(?<![\w.:-])(?:(?:\+|00)\d{1,3}[ ./-]?\(?0?\d{1,4}\)?(?:[ ./-]?\d{2,4}){2,4}|0\d{1,3}[ ./-]\d{2,3}(?:[ ./-]\d{2}){2})(?![\w.:-])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_CRED = re.compile(r"(?i)\b(https?|ftp|ssh)://[^\s/@]+:[^\s/@]*@")
_PATHS = (
    re.compile(r"(?i)\b[A-Z]:[\\/]+(?:Users|Documents and Settings)[\\/]+[^\\/\r\n\"'<>|]+(?:[\\/][^\s\"'<>|,;]*)*"),
    re.compile(r"(?i)\\\\[^\s\\]+\\[^\s\"'<>|,;]+"),
    re.compile(r"(?<![\w.])(?:/Users|/home|/root|/var/folders|/private/var|/Volumes|/mnt|/media)(?:/[^\s\"'<>|,;]+)*"),
    re.compile(r"(?<![\w.])~(?:/[^\s\"'<>|,;]*)?"),
)


class Redactor:
    """Collects what was removed (counts per kind, never the removed text itself)."""

    def __init__(self, names: list[str] | None = None):
        self.counts: dict[str, int] = {}
        self.names = [n for n in dict.fromkeys(s.strip() for s in (names or [])) if len(n) >= 3]

    def _hit(self, kind: str, n: int = 1) -> None:
        self.counts[kind] = self.counts.get(kind, 0) + n

    def _sub(self, kind: str, rx: re.Pattern, text: str, repl: Callable | str = _MASK) -> str:
        def f(m: re.Match) -> str:
            new = repl(m) if callable(repl) else repl
            if new != m.group(0):                # looked at and left alone (not a VIN after all) is not "removed"
                self._hit(kind)
            return new
        return rx.sub(f, text)

    def text(self, s: Any) -> str:
        s = "" if s is None else str(s)
        s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", s)
        s = self._sub("pad", _URL_CRED, s, lambda m: f"{m.group(1)}://")
        for rx in _PATHS:
            s = self._sub("pad", rx, s, "<pad>")
        s = self._sub("e-mail", _EMAIL, s)
        s = self._sub("nummerplaat", _PLATE, s)
        s = self._sub("telefoon", _PHONE, s)
        s = self._sub("serienummer", _DID_SECRET, s, lambda m: f"{m.group(1).upper()}{m.group(2)}{_MASK}")
        s = self._sub("sleutelwaarde", _KEYED, s, lambda m: f"{m.group(1)}{m.group(2)}{_MASK}")
        s = self._sub("serienummer", _KEYED_SPACE, s, lambda m: f"{m.group(1)}{m.group(2)}{_MASK}")
        s = self._hex_vins(s)
        s = self._sub("VIN", _VIN, s, lambda m: _MASK if self._vin_like(m.group(0)) else m.group(0))
        s = self._sep_vins(s)
        s = self._sub("MAC", _MAC, s)
        s = self._sub("MAC", _MAC_DOT, s)
        s = self._sub("MAC", _MAC_KEYED, s, lambda m: f"{m.group(1)}{m.group(2)}{_MASK}")
        s = self._sub("IP", _IPV4, s, lambda m: _MASK if self._ipv4(m.group(0)) else m.group(0))
        s = self._sub("IP", _IPV6, s, lambda m: _MASK if self._ipv6(m.group(0)) else m.group(0))
        s = self._sub("hostnaam", _HOST, s)
        for n in self.names:
            s = self._sub("naam", re.compile(rf"(?i)(?<![A-Za-z0-9]){re.escape(n)}(?![A-Za-z0-9])"), s)
        return s

    @staticmethod
    def _vin_like(tok: str) -> bool:
        # needs a digit or a mask character, so a 17 letter word is not eaten; real VINs always have digits
        return any(c.isdigit() or c in "*\u2022#?" for c in tok) or "xxx" in tok.lower()

    @staticmethod
    def _ipv4(tok: str) -> bool:
        try:
            ipaddress.IPv4Address(tok)
            return True
        except ValueError:
            return False

    @staticmethod
    def _ipv6(tok: str) -> bool:
        if tok.count(":") < 3 and "::" not in tok:
            return False                       # 12:30:45 is a time, not an address
        try:
            ipaddress.IPv6Address(tok)
            return True
        except ValueError:
            return False

    def _hex_vins(self, s: str) -> str:
        """A VIN that is written as hex of its ASCII (what a DID read/write shows), also inside a longer response."""
        def f(m: re.Match) -> str:
            raw = re.sub(r"[ :-]", "", m.group(0))
            if len(raw) % 2:
                return m.group(0)
            dec = bytes.fromhex(raw).decode("latin-1").upper()
            if any(re.search(r"\d", w.group(0)) and re.search(r"[A-Z]", w.group(0)) for w in _STRICT_VIN.finditer(dec)):
                self._hit("VIN")
                return _MASK
            return m.group(0)
        return _HEX_RUN.sub(f, s)

    def _sep_vins(self, s: str) -> str:
        """A VIN split by spaces or dashes ("ZAR FAE BN7 J7 123456"): groups of 2+ characters, ONE kind of separator, scanned from
        every start token (not just the leftmost)."""
        toks = list(re.finditer(r"[A-Za-z0-9*\u2022]+|[ \-]", s))
        cuts: list[tuple[int, int]] = []
        i = 0
        while i < len(toks):
            if toks[i].group(0) in " -" or len(toks[i].group(0)) < 2 or not re.search(r"[A-Za-z0-9]", toks[i].group(0)):
                i += 1
                continue
            core, j, sep = toks[i].group(0), i, None
            ok = False
            while j + 2 < len(toks):
                a, b = toks[j + 1], toks[j + 2]
                if a.group(0) not in " -" or a.start() != toks[j].end() or b.start() != a.end() or b.group(0) in " -" or len(b.group(0)) < 2 or not re.search(r"[A-Za-z0-9]", b.group(0)):
                    break
                if sep not in (None, a.group(0)):
                    break
                sep = a.group(0)
                core += b.group(0)
                j += 2
                if len(core) >= 17:
                    ok = len(core) == 17
                    break
            if ok and self._vin_like(core) and re.search(r"[A-Za-z]", core) and re.search(r"\d|[*\u2022]", core):
                cuts.append((toks[i].start(), toks[j].end()))
                self._hit("VIN")
                i = j + 1
            else:
                i += 1
        for a, b in reversed(cuts):
            s = s[:a] + _MASK + s[b:]
        return s


def default_names() -> list[str]:
    """Names of the computer's owner: login name, home folder name, host name (all stripped from a report)."""
    out = []
    for fn in (getpass.getuser, lambda: Path.home().name, socket.gethostname):
        try:
            v = str(fn() or "")
        except Exception:  # noqa: BLE001
            continue
        out.append(v)
        out.append(v.split(".")[0])
    return [n for n in out if n.lower() not in ("", "root", "user", "admin", "localhost", "home", "pi")]


def redact(text: Any, names: list[str] | None = None) -> tuple[str, dict[str, int]]:
    r = Redactor(names)
    return r.text(text), dict(r.counts)


# ---- the report -----------------------------------------------------------------------------------------------
_RESULTS = {"works": "Works", "partly": "Partly", "fails": "Does not work"}
_FIELDS = (("make", 40), ("model", 60), ("year", 4), ("engine", 60), ("adapter", 80), ("adapter_type", 30))
MAX_MODULES = 40
MAX_IDENT = 30
MAX_NOTES = 1500


def app_version() -> str:
    try:
        from importlib.metadata import version
        return version("autocan")
    except Exception:  # noqa: BLE001
        return "unknown"


def os_info() -> str:
    return f"{platform.system()} {platform.release()}".strip()[:60]


def _did_int(v: Any) -> int | None:
    try:
        return int(str(v), 16) if str(v).lower().startswith("0x") or re.fullmatch(r"[0-9A-Fa-f]{4}", str(v)) else int(v)
    except (TypeError, ValueError):
        return None


def build_report(data: dict, names: list[str] | None = None) -> dict:
    """data -> {markdown, json, redactions, fields}. ONLY the listed fields are ever read; everything else in `data` is dropped
    (own tunes, recordings, key files and plug-ins have no field here)."""
    if not isinstance(data, dict):
        raise BadRequest(_t("Het rapport heeft de verkeerde vorm."))
    rd = Redactor(names if names is not None else default_names())
    inc = data.get("include") if isinstance(data.get("include"), dict) else {}
    on = lambda k: inc.get(k, True) is not False   # noqa: E731

    rep: dict[str, Any] = {"schema": 1, "kind": "autocan-test-report"}
    if on("car"):
        rep["car"] = {k: rd.text(str(data.get(k) or "").strip()[:n]) for k, n in _FIELDS[:4]}
    if on("adapter"):
        rep["adapter"] = {"type": rd.text(str(data.get("adapter_type") or "").strip()[:30]),
                          "name": rd.text(str(data.get("adapter") or "").strip()[:80])}
    if on("app"):
        rep["app"] = {"version": rd.text(str(data.get("app_version") or app_version())[:30]), "os": rd.text(str(data.get("os") or os_info())[:60])}
    if on("modules"):
        mods = []
        for m in (data.get("modules") if isinstance(data.get("modules"), list) else [])[:MAX_MODULES]:
            if not isinstance(m, dict):
                continue
            ident = []
            for e in (m.get("ident") if isinstance(m.get("ident"), list) else [])[:MAX_IDENT]:
                if not isinstance(e, dict):
                    continue
                did = _did_int(e.get("did"))
                if did is None or not 0 <= did <= 0xFFFF:
                    continue
                if did in SECRET_DIDS:
                    rd._hit("serienummer")
                    continue                               # value AND entry dropped
                ident.append({"did": f"0x{did:04X}", "value": rd.text(str(e.get("value") or "")[:80])})
            mods.append({"name": rd.text(str(m.get("name") or "")[:60]), "address": rd.text(str(m.get("address") or "")[:12]), "ident": ident})
        rep["modules"] = mods
    if on("result"):
        res = str(data.get("result") or "")
        nrc = str(data.get("nrc") or "").strip()
        nrc = rd.text(nrc[:40]) if nrc else ""   # always redacted: free text after a valid code could carry a VIN/serial
        rep["result"] = {"recipe": rd.text(str(data.get("recipe") or "")[:80]), "outcome": res if res in _RESULTS else "", "nrc": nrc[:40]}
    notes = rd.text(str(data.get("notes") or "")[:MAX_NOTES])
    if notes.strip():
        rep["notes"] = notes
    md = _markdown(rep)
    # safety net over the final text: whatever slipped through a structured field is caught once more
    md2 = Redactor(names if names is not None else default_names())
    md_final = md2.text(md)
    js_final = json.dumps(rep, ensure_ascii=False, indent=1)
    js_final = Redactor(names if names is not None else default_names()).text(js_final)
    for k, v in md2.counts.items():
        rd.counts[k] = rd.counts.get(k, 0) + v
    return {"markdown": md_final, "json": js_final, "redactions": dict(rd.counts), "report": rep,
            "issue": issue_url(rep, md_final)}


def _markdown(rep: dict) -> str:
    L = ["## AutoCAN test report", ""]
    c = rep.get("car")
    if c:
        L += ["**Vehicle:** " + " ".join(x for x in (c["make"], c["model"], c["year"], c["engine"]) if x).strip() or "-"]
    a = rep.get("adapter")
    if a:
        L += ["**Adapter:** " + (" ".join(x for x in (a["type"], a["name"]) if x) or "-")]
    ap = rep.get("app")
    if ap:
        L += [f"**AutoCAN:** {ap['version']}  |  **OS:** {ap['os']}"]
    r = rep.get("result")
    if r:
        L += ["**Recipe:** " + (r["recipe"] or "-"), "**Result:** " + (_RESULTS.get(r["outcome"], "-")) + (f"  |  **NRC:** {r['nrc']}" if r["nrc"] else "")]
    mods = rep.get("modules")
    if mods:
        L += ["", "### Modules"]
        for m in mods:
            L.append(f"- {m['name'] or '?'}" + (f" ({m['address']})" if m["address"] else ""))
            for e in m["ident"]:
                L.append(f"  - {e['did']}: {e['value']}")
    if rep.get("notes"):
        L += ["", "### Notes", rep["notes"]]
    return "\n".join(L) + "\n"


def issue_url(rep: dict, md: str) -> dict:
    """Prefilled GitHub issue-form URL. Dropped in this order when too long: the full report, then the module list."""
    c, a, ap, r = rep.get("car") or {}, rep.get("adapter") or {}, rep.get("app") or {}, rep.get("result") or {}
    car = " ".join(x for x in (c.get("make"), c.get("model"), c.get("year"), c.get("engine")) if x)
    mods = ""
    if rep.get("modules"):
        mods = "\n".join(f"{m['name']}: " + ", ".join(f"{e['did']}={e['value']}" for e in m["ident"]) for m in rep["modules"])
    base = {"template": "test-report.yml",
            "title": f"[Test report] {car or 'vehicle'}"[:100],
            "vehicle": car, "adapter": " ".join(x for x in (a.get("type"), a.get("name")) if x),
            "app_version": ap.get("version", ""), "os": ap.get("os", ""),
            "recipe": r.get("recipe", ""), "result": _RESULTS.get(r.get("outcome", ""), ""), "nrc": r.get("nrc", "")}
    for label, extra in (("complete", {"modules": mods, "notes": rep.get("notes", ""), "report": md}),
                         ("no-report", {"modules": mods, "notes": rep.get("notes", "")}),
                         ("short", {})):
        q = {k: v for k, v in {**base, **extra}.items() if v}
        url = f"{ISSUE_BASE}?{urllib.parse.urlencode(q, quote_via=urllib.parse.quote)}"
        if len(url) <= MAX_URL_LEN:
            return {"url": url, "complete": label == "complete", "length": len(url)}
    q = {k: base[k] for k in ("template", "title")}
    url = f"{ISSUE_BASE}?{urllib.parse.urlencode(q, quote_via=urllib.parse.quote)}"
    return {"url": url, "complete": False, "length": len(url)}


# ---- recipe submission ----------------------------------------------------------------------------------------
def slug(s: Any, default: str = "algemeen") -> str:
    v = re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")[:30]
    return v or default


def submission(recipes: list[dict], make: Any, author: Any = "") -> dict:
    """Pack + the repository path it belongs on. The pull request itself is the owner's own act on GitHub."""
    from .recipe_share import export_pack
    pack = export_pack(recipes, author)
    mk = slug(make)
    fname = f"{slug(recipes[0].get('id') or 'recepten', 'recepten').replace('-', '_')[:40]}.autocan-recipes.json"
    return {"pack": pack, "make": mk, "filename": fname, "repo_path": f"community/recipes/{mk}/{fname}",
            "pr_url": f"https://github.com/{REPO}/compare", "readme_url": f"https://github.com/{REPO}/blob/main/community/recipes/README.md"}


# ---- opt-in setting ---------------------------------------------------------------------------------------------
class Settings:
    def __init__(self, home: Path | str):
        self.path = Path(home) / "community.json"

    def get(self) -> dict:
        try:
            d = safe_loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            d = {}
        return {"community_updates": d.get("community_updates") is True}

    def set(self, value: Any) -> dict:
        if not isinstance(value, bool):
            raise BadRequest(_t("community_updates is aan of uit."))
        from ..session.durable import write_text_durable
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_text_durable(self.path, json.dumps({"community_updates": value}))
        return self.get()


# ---- community recipe fetch --------------------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # noqa: D401
        return None


# Where the system keeps its list of certificate authorities (macOS, Debian, Fedora), for a Python that does not know it.
CA_FILES = ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt")


def tls_context() -> ssl.SSLContext:
    """The normal strict check. python.org's Python on a Mac starts with an empty list, so every address looks unsafe: then read the
    list of the system itself. Never less strict."""
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats()["x509_ca"]:
        for f in CA_FILES:
            if Path(f).is_file():
                ctx.load_verify_locations(cafile=f)
                break
    return ctx


def opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=tls_context()))


class NotThere(BadRequest):
    """The file is not in the repository (404)."""


def http_get(url: str, max_bytes: int, *, allow_test_http: bool = False, timeout: float = FETCH_TIMEOUT_S) -> bytes:
    """Blocking GET. HTTPS only and only from ALLOWED_HOSTS; no redirects; body size capped. (`allow_test_http` exists for the
    fake server of the tests only and is never passed by a route.)"""
    u = urllib.parse.urlsplit(url)
    if not allow_test_http:
        if u.scheme != "https" or u.hostname not in ALLOWED_HOSTS or u.username or u.password:
            raise BadRequest(_t("Alleen https-adressen van GitHub zijn toegestaan."))
    elif u.scheme not in ("http", "https"):
        raise BadRequest(_t("Alleen https-adressen van GitHub zijn toegestaan."))
    req = urllib.request.Request(url, headers={"User-Agent": "AutoCAN-community-recipes", "Accept": "application/json"})
    try:
        with opener().open(req, timeout=timeout) as resp:
            if resp.status != 200:
                raise BadRequest(_t("GitHub antwoordde met een fout ({code}).", code=resp.status))
            n = resp.headers.get("Content-Length")
            if n and n.isdigit() and int(n) > max_bytes:
                raise BadRequest(_t("Een bestand van de gemeenschap is te groot."))
            body = resp.read(max_bytes + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotThere(_t("Dit bestand staat niet (meer) op GitHub.")) from None
        raise BadRequest(_t("GitHub antwoordde met een fout ({code}).", code=e.code)) from None
    except (urllib.error.URLError, OSError, ValueError):
        raise BadRequest(_t("GitHub is nu niet bereikbaar.")) from None
    if len(body) > max_bytes:
        raise BadRequest(_t("Een bestand van de gemeenschap is te groot."))
    return body


def parse_index(raw: bytes) -> list[dict]:
    """index.json -> [{path, sha256?}]. Schema {"schema":1,"packs":[{"path":"vw/golf.autocan-recipes.json","sha256":"..."}]}."""
    try:
        d = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise BadRequest(_t("De lijst van de gemeenschap is geen geldig JSON-bestand.")) from None
    if not isinstance(d, dict) or d.get("schema") != 1 or not isinstance(d.get("packs"), list):
        raise BadRequest(_t("De lijst van de gemeenschap heeft de verkeerde vorm."))
    if len(d["packs"]) > MAX_PACKS:
        raise BadRequest(_t("De lijst van de gemeenschap is te lang."))
    out, seen = [], set()
    for p in d["packs"]:
        path = p.get("path") if isinstance(p, dict) else None
        sha = p.get("sha256") if isinstance(p, dict) else None
        if not isinstance(path, str) or not _PACK_PATH.match(path) or ".." in path or path in seen:
            raise BadRequest(_t("De lijst van de gemeenschap bevat een ongeldig pad."))
        if sha is not None and not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
            raise BadRequest(_t("De lijst van de gemeenschap bevat een ongeldige controlesom."))
        seen.add(path)
        out.append({"path": path, "sha256": sha})
    return out


def _several(fn: Callable, items: list) -> Any:
    """(item, result function) in order, a few at the same time; the result function raises what fn raised."""
    with ThreadPoolExecutor(FETCH_AT_ONCE) as pool:
        for i in range(0, len(items), FETCH_AT_ONCE):
            some = items[i:i + FETCH_AT_ONCE]
            yield from zip(some, [f.result for f in [pool.submit(fn, x) for x in some]])


def fetch_community(base: str | None = None, *, allow_test_http: bool = False, getter: Callable | None = None) -> list[dict]:
    """Fetch + validate every listed pack. Returns [{path, pack, items, error}]; a bad pack is reported, the others stay usable.
    Blocking (run it in a thread)."""
    from .recipe_share import MAX_PACK_BYTES, parse_pack
    get = getter or (lambda u, n: http_get(u, n, allow_test_http=allow_test_http))
    root = (base or INDEX_URL.rsplit("/", 1)[0]).rstrip("/")
    index = parse_index(get(f"{root}/index.json", MAX_INDEX_BYTES))
    total, out = 0, []
    for ent, load in _several(lambda e: get(f"{root}/{e['path']}", MAX_PACK_BYTES), index):
        row: dict[str, Any] = {"path": ent["path"], "pack": None, "error": None}
        try:
            raw = load()
            total += len(raw)
            if total > MAX_TOTAL_BYTES:
                raise BadRequest(_t("De bestanden van de gemeenschap zijn samen te groot."))
            if ent["sha256"] and hashlib.sha256(raw).hexdigest() != ent["sha256"]:
                raise BadRequest(_t("De controlesom van dit bestand klopt niet."))
            row["pack"] = parse_pack(raw)
        except BadRequest as e:
            row["error"] = str(e)
            if "samen te groot" in row["error"]:
                out.append(row)
                break
        out.append(row)
    return out


def plan_import(fetched: list[dict], *, engine_ids: set[str], pending: dict[str, str]) -> list[dict]:
    """Validate the fetched packs (same checks as an import) and say what would change.
    pending = {id: sha256} of recipes already waiting. Adds `items` and per-recipe `change` (new | changed | unchanged)."""
    from .recipe_share import check_pack
    out = []
    for f in fetched:
        row = {"path": f["path"], "error": f["error"], "recipes": [], "items": [], "pack": f["pack"]}
        if f["pack"] is not None and not f["error"]:
            try:
                items = check_pack(f["pack"], taken_ids=engine_ids - set(pending))
                row["items"] = items
                for it in items:
                    ch = "unchanged" if pending.get(it["id"]) == it["sha256"] else ("changed" if it["id"] in pending else "new")
                    r = it["recipe"]
                    row["recipes"].append({"id": it["id"], "name_nl": r.get("name_nl"), "what_nl": r.get("what_nl"), "change": ch, "sha256": it["sha256"]})
            except BadRequest as e:
                row["error"] = str(e)
        out.append(row)
    return out


# ---- HTTP -----------------------------------------------------------------------------------------------------------
def add_routes(app: Any, session: Any, *, fetch_base: str | None = None, allow_test_http: bool = False) -> None:
    """GET info is readable by anyone (no personal data). Everything else is the human's (also enforced by the server fence
    `_UI_ONLY_V7`). Nothing here sends anything anywhere except the opt-in recipe fetch (GET, fixed GitHub host)."""
    from aiohttp import web
    from ..core.model import Blocked
    from ..server.app import body_json, ok, ui_token_ok

    settings = Settings(session.home)
    v6 = session.v6

    def human(r: web.Request) -> None:
        if not ui_token_ok(r) or r.headers.get("Origin") is None:
            raise Blocked(_t("Delen en ophalen kan alleen een mens, in de AutoCAN-app zelf."))

    def need_optin() -> None:
        if not settings.get()["community_updates"]:
            raise Blocked(_t("Ophalen wat anderen leerden staat uit. Zet het eerst aan bij Deel wat werkt."))

    async def h_info(r):
        return ok({**settings.get(), "app_version": app_version(), "os": os_info(), "repo": REPO,
                   "issue_base": ISSUE_BASE, "index_url": INDEX_URL})

    async def h_settings(r):
        human(r)
        body = await body_json(r)
        return ok(settings.set(body.get("community_updates")))

    async def h_report(r):
        human(r)
        body = await body_json(r)
        out = build_report(body)
        out.pop("report", None)
        return ok(out)

    async def h_submit(r):
        human(r)
        body = await body_json(r)
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise BadRequest(_t("ids is een lijst met de id's van je eigen recepten."))
        owner = v6.owner
        if owner is None:
            raise BadRequest(_t("Eigen recepten zijn niet beschikbaar."))
        from ..session.errors import NotFound
        picked = []
        for i in dict.fromkeys(ids):
            rec = owner.get(i)
            if rec is None:
                raise NotFound(_t("Eigen recept {v} bestaat niet.", v=i[:40]))
            picked.append(rec)
        return ok(submission(picked, body.get("make"), body.get("author")))

    async def _plan() -> list[dict]:
        need_optin()
        fetched = await asyncio.to_thread(fetch_community, fetch_base, allow_test_http=allow_test_http)
        store = v6.imports
        pend = {}
        for p in store.list():
            try:
                from .recipe_share import recipe_sha256
                pend[p["id"]] = recipe_sha256(store.get(p["id"]))
            except Exception:  # noqa: BLE001
                continue
        return plan_import(fetched, engine_ids={str(x.get("id")) for x in v6.engine.recipes()}, pending=pend)

    def public(plan: list[dict]) -> list[dict]:
        return [{"path": p["path"], "error": p["error"], "recipes": p["recipes"]} for p in plan]

    async def h_check(r):
        human(r)
        return ok({"packs": public(await _plan()), "note_nl": "Er is niets opgeslagen. Kijk na wat er verandert en kies dan 'Ophalen'."})

    async def h_apply(r):
        human(r)
        body = await body_json(r)
        expect = body.get("expect") if isinstance(body, dict) and isinstance(body.get("expect"), dict) else None
        plan = await _plan()
        added, skipped = [], []
        for p in plan:
            todo = [i for i in p["items"] if next((x for x in p["recipes"] if x["id"] == i["id"]), {}).get("change") != "unchanged"]
            if expect is not None:   # only what the human saw at "check"; anything that changed since stays out
                skipped += [i["id"] for i in todo if expect.get(i["id"]) != i["sha256"]]
                todo = [i for i in todo if expect.get(i["id"]) == i["sha256"]]
            if todo and not p["error"]:
                v6.imports.add_pack(p["pack"], todo)
                added += [{"id": i["id"], "status": "onbevestigd"} for i in todo]
        return ok({"imported": added, "skipped": skipped, "packs": public(plan), "pending": v6.imports.list(),
                   "note_nl": ("Een deel is overgeslagen omdat het veranderd is sinds je controleerde: controleer opnieuw. " if skipped else "") + "Opgehaald als 'onbevestigd'. Niets draait vanzelf: bevestig een recept bij Recepten delen, en elke run vraagt daarna jouw akkoord."})

    p = "/api/v7/community"
    app.router.add_get(f"{p}/info", h_info)
    app.router.add_put(f"{p}/settings", h_settings)
    app.router.add_post(f"{p}/report", h_report)
    app.router.add_post(f"{p}/recipes/submit", h_submit)
    app.router.add_post(f"{p}/recipes/check", h_check)
    app.router.add_post(f"{p}/recipes/apply", h_apply)
