"""Eigen leesmethode (docs/V5.md, v5.2): the owner reads the memory of their OWN engine or gearbox computer, to see which
tables it runs on, without writing a Python method plug-in.

A method here is a form: target computer, session, security level, memory start + size, read regions and read service
(0x35 RequestUpload via flash.UdsMethod.read, or 0x23 ReadMemoryByAddress in chunks). If the computer wants SecurityAccess,
the key comes from an owner-supplied key file <home>/tune/plugins/keys/<name>.py, loaded ONLY through the existing user
plug-in trust path (setting `tune_user_plugins` on + sha256 pinned by the human; plugins.load_key_file). AutoCAN itself has
no key algorithm, no address map and no key for any real computer (docs/V4.md T1).

What it never does
* write, erase or reset: OwnReadMethod.write()/reset() always raise. There is no download, routine or 0x2E here.
* read a startonderbreker, sleutel-, RF-hub-, keyless- or comfort/body-module: refused by name in the form, and at read time
  the target is identified read-only (0x22) and must turn out to be a motor- or versnellingsbakcomputer (known family of that
  kind, or a reported name that says so). Unknown = refused (fail closed).
* log or store a seed or a key. The gateway probe sends only DiagnosticSessionControl and requestSeed (odd sub-function),
  never sendKey, and drops the seed.
* agents: they see the forms (no key-file contents) and the job state; probing and reading are human-only routes.
"""
from __future__ import annotations

from ...safejson import loads as safe_loads
from ...i18n import t as _t
import asyncio
import json
import logging
import re
import secrets
import time
from typing import Any, Callable

from ...core.model import AdapterError, AdapterTimeout, Blocked, Busy, NoData, NotConnected
from ...protocols.uds import Uds, UdsNegative, _nrc_text
from ...session.durable import write_text_durable
from ...session.errors import BadRequest, NotFound
from .. import families as fam
from .. import plugins as plg
from ..flash import MAX_IMAGE, FlashAborted, FlashError, UdsMethod
from ..ident import identify
from ..manager import HUMAN_ONLY_NL, NOT_TESTED_NL, TuneBlocked, image_json
from ..model import EcuIdent

log = logging.getLogger("autocan.tune.pro.ownread")

ID_RE = re.compile(r"^or_[0-9a-f]{12}$")
FIELDS = frozenset({"id", "name", "kind", "tx_id", "rx_id", "extended", "session", "security_level", "key_file",
                    "memory_base", "image_size", "read_regions", "read_service", "alfid", "max_chunk"})
KINDS = {"motor": "Motorcomputer", "versnellingsbak": "Versnellingsbakcomputer"}
READ_SERVICES = (0x35, 0x23)
MAX_REGIONS = 64
MAX_CONFIGS = 20
MAX_CHUNK = 4093                 # ISO-TP payload cap of the classic CAN path, minus the response SID
DEFAULT_CHUNK = 256
READ_MIN_BATTERY_V = 12.0        # a read erases nothing; it still needs a known, healthy voltage for minutes of traffic
SIGN_PURPOSE = "tune-ownread"
TIMEOUT = 2.0

NOTES_NL = [
    "Met een eigen leesmethode lees je het geheugen van je eigen motor- of versnellingsbakcomputer, om te zien welke tabellen "
    "erin staan. Het gelezen beeld komt bij je beelden; zoeken naar tabellen en bekijken werkt daarop zoals op elk ander beeld.",
    "De methode is alleen-lezen: AutoCAN schrijft, wist en herstart met een eigen leesmethode nooit.",
    "Vraagt de computer een beveiligingssleutel, dan komt die uit jouw eigen sleutelbestand in de map tune/plugins/keys. "
    "AutoCAN gebruikt het alleen als jij eigen plug-ins aanzet en het bestand daarmee goedkeurt.",
    NOT_TESTED_NL,
]
CANNOT_NL = [
    "AutoCAN bevat geen sleutels, sleutel-algoritmes of geheugenkaarten van echte motorcomputers en raadt ze niet.",
    "AutoCAN omzeilt geen Security Gateway en geen handtekening. Weigert de gateway, dan stopt het daar.",
    "Startonderbreker, sleutels, RF-hub, keyless en de comfortmodule (BCM) leest AutoCAN nooit met een eigen methode.",
    "Tabellen voor uitstoot, kilometerstand, startonderbreker en chassisnummer (VIN) blijven alleen-lezen en kun je nooit "
    "aanpassen, ook niet in een beeld dat je zelf gelezen hebt.",
    "Een computer die geen 0x35 of 0x23 toelaat in de gekozen sessie, kan AutoCAN niet lezen.",
]

# Names of modules this feature never reads (normalised: lower case, non-alphanumerics -> space).
_DENY = re.compile(r"\b(immo\w*|startonderbre\w*|startblok\w*|wegfahrsperre\w*|wfs|rfh|rf ?hub|bcm|body\w*|key\w*|"
                   r"sleutel\w*|peps|kessy|passive entry|carrosserie\w*|bsi|cas|ews|kvm)\b")
# Names that say "engine or gearbox computer" (used when the family is unknown).
_ENGINE = re.compile(r"\b(motor\w*|engine\w*|ecm|pcm|dme|dde|motronic|einspritz\w*|injection|getriebe\w*|transmission\w*|"
                     r"gearbox\w*|tcm|tcu|egs|versnellingsbak\w*|powertrain)\b")
DENY_NL = ("Een startonderbreker-, sleutel-, RF-hub-, keyless- of comfortmodule (BCM) leest AutoCAN nooit met een eigen "
           "leesmethode.")


class OwnReadError(BadRequest):
    pass


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def deny_reason(text: Any) -> str | None:
    return DENY_NL if _DENY.search(_norm(text)) else None


def kind_problem(ident: EcuIdent) -> str | None:
    """None when the identified computer is an engine or gearbox computer; else a Dutch reason (fail closed)."""
    name = " ".join(str(v) for k, v in (ident.dids or {}).items() if k in ("F197", "F18A") and v)
    if deny_reason(name):
        return DENY_NL
    f = fam.get_family(ident.family) if ident.family else None
    if f is not None and f.kind in KINDS:
        return None
    if _ENGINE.search(_norm(name)):
        return None
    return ("AutoCAN kan niet vaststellen dat op dit adres een motor- of versnellingsbakcomputer antwoordt (de computer meldt "
            "geen gekende familie en geen naam die dat zegt). Een eigen leesmethode wordt dan niet gebruikt.")


# ---- validation ------------------------------------------------------------------------------------------------------
def _int(v: Any, what: str) -> int:
    if isinstance(v, bool):
        raise OwnReadError(_t("{what} moet een getal zijn.", what=what))
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.strip():
        try:
            return int(v.strip(), 0)
        except ValueError:
            pass
    raise OwnReadError(_t("{what} moet een getal zijn (bv. 0x7E0 of 2016).", what=what))


def validate_config(raw: Any) -> dict:
    """The strict, normalised form of one read method, or OwnReadError (Dutch)."""
    if not isinstance(raw, dict):
        raise OwnReadError(_t("Stuur de leesmethode als JSON-object."))
    extra = set(raw) - FIELDS
    if extra:
        raise OwnReadError(_t("Onbekend veld: {v}.", v=sorted(extra)[0]))
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
        raise OwnReadError(_t("Geef de leesmethode een naam (1 tot 60 tekens)."))
    name = name.strip()
    if deny_reason(name):
        raise OwnReadError(DENY_NL)
    kind = raw.get("kind")
    if kind not in KINDS:
        raise OwnReadError(_t("Kies 'motor' of 'versnellingsbak': een eigen leesmethode is alleen voor de motor- of versnellingsbakcomputer."))
    tx = _int(raw.get("tx_id"), "Het diagnose-adres")
    if not 0 <= tx <= 0x1FFFFFFF:
        raise OwnReadError(_t("Het diagnose-adres ligt buiten het bereik van CAN (11 of 29 bit)."))
    if tx == 0x7DF or 0x18DB0000 <= tx <= 0x18DBFFFF:
        raise OwnReadError(_t("Een functioneel adres (alle computers tegelijk) kan niet: kies één computer."))
    rx = raw.get("rx_id")
    rx = None if rx is None else _int(rx, "Het antwoord-adres")
    if rx is not None and not 0 <= rx <= 0x1FFFFFFF:
        raise OwnReadError(_t("Het antwoord-adres ligt buiten het bereik van CAN."))
    extended = raw.get("extended", tx > 0x7FF)
    if not isinstance(extended, bool) or (not extended and tx > 0x7FF):
        raise OwnReadError(_t("'extended' moet true zijn voor een 29-bit adres (en anders true of false)."))
    session = _int(raw.get("session", 0x02), "De sessie")
    if session not in (0x02, 0x03) and not 0x40 <= session <= 0x7F:
        raise OwnReadError(_t("Toegelaten sessie: 0x02 (programmeren), 0x03 (uitgebreid) of fabrikantspecifiek 0x40-0x7F."))
    level = raw.get("security_level")
    level = None if level is None else _int(level, "Het beveiligingsniveau")
    if level is not None and not (0x01 <= level <= 0x41 and level % 2 == 1):
        raise OwnReadError(_t("Het beveiligingsniveau moet oneven zijn, van 0x01 tot 0x41 (of leeg als er geen beveiliging is)."))
    key_file = raw.get("key_file")
    if key_file is not None and not plg.valid_key_name(key_file):
        raise OwnReadError(_t("Ongeldige naam voor het sleutelbestand (bv. mijn_sleutel.py in de map tune/plugins/keys)."))
    if level is not None and key_file is None:
        raise OwnReadError(_t("Met een beveiligingsniveau is een sleutelbestand nodig. AutoCAN heeft zelf geen sleutels; zonder sleutelbestand laat je het beveiligingsniveau leeg."))
    if level is None and key_file is not None:
        raise OwnReadError(_t("Een sleutelbestand zonder beveiligingsniveau heeft geen zin: kies het niveau of laat het sleutelbestand leeg."))
    base = _int(raw.get("memory_base", 0), "Het startadres")
    size = _int(raw.get("image_size"), "De grootte")
    if not 1 <= size <= MAX_IMAGE:
        raise OwnReadError(_t("De grootte van het beeld moet tussen 1 byte en 16 MB liggen."))
    if not 0 <= base <= 0xFFFFFFFF:
        raise OwnReadError(_t("Het startadres ligt buiten het bereik (maximaal 4 bytes)."))
    regions_raw = raw.get("read_regions")
    if regions_raw is None:
        regions = [[0, size]]
    else:
        if not isinstance(regions_raw, list) or not regions_raw or len(regions_raw) > MAX_REGIONS:
            raise OwnReadError(_t("Geef 1 tot {MAX_REGIONS} leesgebieden als [begin, einde].", MAX_REGIONS=MAX_REGIONS))
        regions = []
        for r in regions_raw:
            if not isinstance(r, (list, tuple)) or len(r) != 2:
                raise OwnReadError(_t("Elk leesgebied is [begin, einde] (posities in het beeld)."))
            s, e = _int(r[0], "Het begin van een leesgebied"), _int(r[1], "Het einde van een leesgebied")
            if not 0 <= s < e <= size:
                raise OwnReadError(_t("Een leesgebied ligt buiten het beeld of is leeg."))
            regions.append([s, e])
        ordered = sorted(regions)
        if any(ordered[i][1] > ordered[i + 1][0] for i in range(len(ordered) - 1)):
            raise OwnReadError(_t("Leesgebieden mogen niet overlappen."))
    service = _int(raw.get("read_service", 0x35), "De leesdienst")
    if service not in READ_SERVICES:
        raise OwnReadError(_t("De leesdienst is 0x35 (RequestUpload) of 0x23 (ReadMemoryByAddress)."))
    alfid = _int(raw.get("alfid", 0x44), "De alfid")
    alen, slen = alfid & 0x0F, alfid >> 4
    if not (1 <= alen <= 4 and 1 <= slen <= 4) or alfid > 0xFF:
        raise OwnReadError(_t("De alfid (adres- en lengte-formaat) is ongeldig: lage helft 1-4 adresbytes, hoge helft 1-4 lengtebytes (bv. 0x44)."))
    if base + size - 1 >= 1 << (8 * alen):
        raise OwnReadError(_t("Het hoogste adres past niet in het aantal adresbytes van de alfid."))
    chunk = None
    if service == 0x23:
        chunk = _int(raw.get("max_chunk", DEFAULT_CHUNK), "De blokgrootte")
        if not 1 <= chunk <= MAX_CHUNK:
            raise OwnReadError(_t("De blokgrootte voor 0x23 moet tussen 1 en {MAX_CHUNK} bytes liggen.", MAX_CHUNK=MAX_CHUNK))
        longest = chunk
    else:
        longest = max(e - s for s, e in regions)
    if longest >= 1 << (8 * slen):
        raise OwnReadError(_t("De lengte van een leesopdracht past niet in het aantal lengtebytes van de alfid."))
    out = {"name": name, "kind": kind, "tx_id": tx, "rx_id": rx, "extended": extended, "session": session,
           "security_level": level, "key_file": key_file, "memory_base": base, "image_size": size,
           "read_regions": regions, "read_service": service, "alfid": alfid, "max_chunk": chunk}
    if isinstance(raw.get("id"), str) and ID_RE.match(raw["id"]):
        out["id"] = raw["id"]
    return out


# ---- the read-only method -------------------------------------------------------------------------------------------------
_RO_NL = "De eigen leesmethode is alleen-lezen: schrijven, wissen of herstarten kan ze nooit."


class OwnReadMethod(UdsMethod):
    """A UdsMethod built from a validated form. read() works; write() and reset() always refuse."""

    families: tuple[str, ...] = ()
    source = "eigen leesmethode"
    write_regions = ()
    erase_routine = None
    check_routine = None

    def __init__(self, cfg: dict, key_fn: Callable[[bytes, int], Any] | None = None):
        self.cfg = cfg
        self.name = f"eigen: {cfg['name']}"
        self.image_size = int(cfg["image_size"])
        self.memory_base = int(cfg["memory_base"])
        self.read_regions = tuple((int(s), int(e)) for s, e in cfg["read_regions"])
        self.programming_session = int(cfg["session"])
        self.security_level = cfg["security_level"]
        self.alfid = int(cfg["alfid"])
        self.timeout = TIMEOUT
        self._service = int(cfg["read_service"])
        self._chunk = int(cfg["max_chunk"] or DEFAULT_CHUNK)
        self._key_fn = key_fn

    def check_ready(self) -> None:
        if self.security_level is not None and self._key_fn is None:
            raise OwnReadError(_t("Deze leesmethode vraagt beveiligingstoegang, maar er is geen goedgekeurd sleutelbestand."))

    def declares(self, ident: EcuIdent, adapter_kind: str) -> bool:
        return ident.address == self.cfg["tx_id"] and bool(ident.extended) == bool(self.cfg["extended"])

    def security_key(self, seed: bytes, level: int) -> bytes:
        if self._key_fn is None:
            raise FlashError(_t("Er is geen goedgekeurd sleutelbestand voor deze leesmethode."))
        try:
            key = self._key_fn(bytes(seed), int(level))
        except Exception as e:  # noqa: BLE001 - never echo the exception text: it could contain the seed
            raise FlashError(_t("Het sleutelbestand gaf een fout ({name__}).", name__=type(e).__name__)) from None
        if not isinstance(key, (bytes, bytearray)) or not 1 <= len(key) <= 255:
            raise FlashError(_t("Het sleutelbestand gaf geen geldige sleutel terug (bytes, 1 tot 255 lang)."))
        return bytes(key)

    async def write(self, uds: Any, data: bytes, progress: Any = None) -> None:
        raise FlashError(_RO_NL)

    async def reset(self, uds: Any) -> None:
        raise FlashError(_RO_NL)

    async def read(self, uds: Any, progress: Any = None, *, enter: bool = True, leave: bool = True) -> bytes | None:
        if self._service == 0x35:
            return await super().read(uds, progress, enter=enter, leave=leave)
        progress = progress or (lambda *_a: None)
        regs = self._regions("read")
        if enter:
            await self.enter(uds, progress)
        out = bytearray(b"\xff" * self.image_size)
        total = sum(e - s for s, e in regs)
        done = 0
        alen, slen = self.alfid & 0x0F, self.alfid >> 4
        for s, e in regs:
            pos = s
            while pos < e:
                progress("lezen", done / total, f"Lezen: {done // 1024} van {total // 1024} kB")
                n = min(self._chunk, e - pos)
                r = await self._req(uds, bytes([0x23, self.alfid]) + (self.memory_base + pos).to_bytes(alen, "big")
                                    + n.to_bytes(slen, "big"))
                data = bytes(r[1:])
                if len(data) != n:
                    raise FlashError(_t("De computer stuurde een blok met een onverwachte lengte."))
                out[pos:pos + n] = data
                pos += n
                done += n
        progress("lezen", 1.0, "Lezen klaar")
        if leave:
            try:
                await self._req(uds, b"\x10\x01")
            except AdapterError:
                log.info("terug naar standaardsessie na lezen mislukte (de computer valt vanzelf terug)")
        return bytes(out)


# ---- gateway probe ---------------------------------------------------------------------------------------------------------
_NO_ANSWER = (NoData, AdapterTimeout, TimeoutError, asyncio.TimeoutError)


async def probe(uds: Any, cfg: dict) -> dict:
    """DiagnosticSessionControl to the configured session and, with a security level, ONLY requestSeed (odd sub-function).
    Never sends a key; the seed is dropped. Always tries to return to the default session (10 01)."""
    session, level = int(cfg["session"]), cfg["security_level"]
    sent: list[str] = []

    async def send(payload: bytes) -> bytes:
        sent.append(payload[:2].hex(" ").upper())
        return await uds.request(payload, timeout=TIMEOUT)

    def refused(step: str, e: UdsNegative) -> dict:
        meaning = _nrc_text(e.nrc)
        return {"outcome": "geweigerd", "step": step, "nrc": e.nrc, "nrc_text": meaning,
                "text": f"De gateway of de computer weigert (NRC {e.nrc:02X}: {meaning})."}

    def silent(step: str) -> dict:
        what = "de sessie" if step == "sessie" else "de vraag om een seed"
        return {"outcome": "geen_antwoord", "step": step, "nrc": None, "nrc_text": None,
                "text": f"Geen antwoord van de computer op {what}. Klopt het adres, staat het contact aan?"}

    result: dict
    try:
        try:
            await send(bytes([0x10, session]))
        except UdsNegative as e:
            result = refused("sessie", e)
        except _NO_ANSWER:
            result = silent("sessie")
        else:
            if level is None:
                result = {"outcome": "doorgelaten", "step": "sessie", "nrc": None, "nrc_text": None,
                          "text": f"De gateway laat dit door: de computer opende sessie 0x{session:02X}."}
            else:
                try:
                    r = await send(bytes([0x27, int(level)]))
                except UdsNegative as e:
                    result = refused("beveiliging", e)
                except _NO_ANSWER:
                    result = silent("beveiliging")
                else:
                    unlocked = len(r) > 2 and not any(r[2:])
                    del r
                    result = {"outcome": "doorgelaten", "step": "beveiliging", "nrc": None, "nrc_text": None,
                              "text": (f"De gateway laat dit door: de computer opende sessie 0x{session:02X} en gaf een "
                                       "seed voor beveiligingsniveau " f"0x{int(level):02X}"
                                       + (" (ze was al ontgrendeld)" if unlocked else "")
                                       + ". AutoCAN stuurde geen sleutel en bewaarde de seed niet.")}
    finally:
        try:
            await send(b"\x10\x01")
        except (AdapterError, TimeoutError):
            log.info("terug naar standaardsessie na de proef antwoordde niet (de computer valt vanzelf terug)")
    result["sent"] = sent
    return result


# ---- the service behind the routes --------------------------------------------------------------------------------------
class OwnRead:
    def __init__(self, session: Any, mgr: Any, *, clock: Callable[[], float] = time.time):
        self.session = session
        self.mgr = mgr
        self._clock = clock
        self.path = mgr.home / "tune" / "ownread.json"
        self.configs: list[dict] = []
        self.warning_nl: str | None = None
        self._job: dict = {"state": "idle"}
        self._task: asyncio.Task | None = None
        self._cancel = False
        self.reload()

    # ---- store (HMAC under the image store's key; unsigned or altered = ignored) ----
    def reload(self) -> None:
        self.configs, self.warning_nl = [], None
        try:
            raw = safe_loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            raw = None
        if not isinstance(raw, dict) or not self.mgr.store.check_sig(SIGN_PURPOSE, {"configs": raw.get("configs")},
                                                                       raw.get("mac")):
            self.warning_nl = ("De bewaarde eigen leesmethodes hebben geen geldige handtekening en zijn genegeerd. Maak ze "
                               "opnieuw aan.")
            log.warning("eigen leesmethodes: %s heeft geen geldige handtekening", self.path)
            return
        out = []
        for c in raw.get("configs") or []:
            try:
                v = validate_config({k: c.get(k) for k in FIELDS if k in c})
            except (OwnReadError, AttributeError):
                continue
            if "id" in v:
                v["created"] = c.get("created")
                out.append(v)
        self.configs = out

    def _save(self) -> None:
        body = {"configs": self.configs}
        mac = self.mgr.store.sign(SIGN_PURPOSE, body)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_text_durable(self.path, json.dumps({**body, "mac": mac}, indent=1))
        self.warning_nl = None

    def _cfg(self, cid: Any) -> dict:
        for c in self.configs:
            if c["id"] == cid:
                return c
        raise NotFound(_t("Deze leesmethode bestaat niet (meer)."))

    # ---- reads (agents too) ----
    def _key_files(self) -> list[dict]:
        state = getattr(self.mgr, "_state", {}) or {}
        approved = state.get("plugin_digests") or {}
        enabled = state.get("user_plugins") is True
        now = plg.plugin_digests(self.mgr.home)
        return [{"file": k.split("/", 1)[1], "approved": enabled and approved.get(k) == v}
                for k, v in sorted(now.items()) if k.startswith(plg.KEY_DIR + "/")]

    def status(self) -> dict:
        sgw = None
        brief = getattr(self.session, "_sgw_brief", None)
        if callable(brief):
            try:
                sgw = brief()
            except Exception:  # noqa: BLE001 - the status stays useful without it
                sgw = None
        return {"configs": [dict(c) for c in self.configs], "job": self.job_status(),
                "user_plugins_enabled": (getattr(self.mgr, "_state", {}) or {}).get("user_plugins") is True,
                "key_files": self._key_files(), "keys_dir": str(plg.plugin_dir(self.mgr.home) / plg.KEY_DIR),
                "warning_nl": self.warning_nl, "notes_nl": list(NOTES_NL), "cannot_nl": list(CANNOT_NL), "sgw": sgw,
                "limits": {"max_image": MAX_IMAGE, "max_chunk": MAX_CHUNK, "sessions": "0x02, 0x03, 0x40-0x7F",
                           "security_levels": "oneven 0x01-0x41", "read_services": ["0x35", "0x23"]}}

    def job_status(self) -> dict:
        base = {"state": "idle", "config": None, "name": None, "phase": None, "progress": 0.0, "message": None,
                "image": None}
        return {**base, **self._job}

    # ---- human-only changes ----
    def save_config(self, body: Any, *, human: Any) -> dict:
        if human is not True:
            raise Blocked("Een leesmethode bewaren: " + HUMAN_ONLY_NL)
        self._refuse_while_running()
        cfg = validate_config(body)
        if "id" in cfg:
            old = self._cfg(cfg["id"])
            cfg["created"] = old.get("created")
            self.configs = [cfg if c["id"] == cfg["id"] else c for c in self.configs]
        else:
            if len(self.configs) >= MAX_CONFIGS:
                raise OwnReadError(_t("Je kan hoogstens {MAX_CONFIGS} eigen leesmethodes bewaren.", MAX_CONFIGS=MAX_CONFIGS))
            cfg = {"id": "or_" + secrets.token_hex(6), **cfg, "created": self._clock()}
            self.configs.append(cfg)
        self._save()
        log.info("eigen leesmethode %s bewaard door de mens", cfg["id"])
        return dict(cfg)

    def delete_config(self, cid: Any, *, human: Any) -> dict:
        if human is not True:
            raise Blocked("Een leesmethode verwijderen: " + HUMAN_ONLY_NL)
        self._refuse_while_running()
        self._cfg(cid)
        self.configs = [c for c in self.configs if c["id"] != cid]
        self._save()
        return {"deleted": cid}

    def _running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _refuse_while_running(self) -> None:
        if self._running():
            raise Busy(_t("Er loopt een leesactie: wacht tot die klaar is of breek ze af."))

    # ---- bus access ----
    def _uds(self, ad: Any, cfg: dict) -> Uds:
        return Uds(ad, cfg["tx_id"], cfg["rx_id"], extended=cfg["extended"])

    def _guard(self) -> Any:
        return getattr(self.session, "guard", None)

    def _allow_send(self) -> bool:
        settings = getattr(self.session, "settings", None)
        try:
            return settings is not None and settings.get("allow_send") is True
        except Exception:  # noqa: BLE001
            return False

    def _send_problems(self) -> list[str]:
        out: list[str] = []
        guard = self._guard()
        if guard is None:
            return ["De veiligheidscontrole (guard) ontbreekt; AutoCAN stuurt niets."]
        if guard.estop:
            out.append("De noodstop staat aan: AutoCAN stuurt niets tot je hem zelf vrijgeeft.")
        if not self._allow_send():
            out.append("Zenden staat uit. Zet 'CAN-berichten zenden' aan bij Instellingen: deze proef of leesactie stuurt "
                       "zelf berichten naar de computer.")
        speed = guard.known_speed()
        if speed is None:
            out.append("De snelheid is niet gekend. Lees de snelheid live uit terwijl de auto stilstaat.")
        elif speed != 0:
            out.append(f"Dit kan alleen bij stilstand; de auto rijdt nu {speed:.0f} km/u.")
        return out

    def _read_problems(self, ad: Any, battery: Any) -> list[str]:
        from ...session.guard import ENGINE_RUNNING_RPM
        out = self._send_problems()
        if not self.mgr._wired(ad):
            out.append("Een computer uitlezen via de programmeersessie mag alleen via een adapter met kabel, niet draadloos.")
        guard = self._guard()
        rpm = guard._fresh_rpm() if guard is not None else None
        if rpm is None:
            out.append("Het toerental is niet gekend, dus AutoCAN weet niet of de motor uit staat. Zet het contact aan "
                       "(motor uit) en lees het toerental uit.")
        elif rpm > ENGINE_RUNNING_RPM:
            out.append(f"Zet eerst de motor uit (contact aan laten): hij draait nu ({rpm:.0f} toeren).")
        if isinstance(battery, bool) or not isinstance(battery, (int, float)):
            out.append("De spanning van de accu is niet gekend. Lees ze eerst uit.")
        elif battery < READ_MIN_BATTERY_V:
            out.append(f"De accu staat op {battery:.1f} V; voor een lange leesactie is minstens "
                       f"{READ_MIN_BATTERY_V:.1f} V nodig. Hang een lader aan.".replace(".", ",", 2))
        return out

    async def _identify_target(self, ad: Any, cfg: dict) -> EcuIdent:
        """Read-only identification (0x22) of the configured address; TuneBlocked unless it is an engine or gearbox computer.
        Used before the probe AND before a read, so neither a session nor a seed request reaches any other module."""
        try:
            async with self.mgr._write_lock():
                ident = await identify(lambda a: Uds(ad, a, extended=cfg["extended"]), cfg["tx_id"])
        except NotConnected:
            raise
        except AdapterError:
            why = ("De computer op dit adres antwoordt niet op identificatie, dus AutoCAN weet niet wat er zit. Een eigen "
                   "leesmethode wordt dan niet gebruikt.")
            raise TuneBlocked(why, problems=[why]) from None
        why = kind_problem(ident)
        if why:
            raise TuneBlocked(why, problems=[why])
        return ident

    async def probe_config(self, cid: Any, *, human: Any) -> dict:
        if human is not True:
            raise Blocked("De gateway-proef: " + HUMAN_ONLY_NL)
        cfg = self._cfg(cid)
        self._refuse_while_running()
        self.mgr._refuse_while_writing()
        ad = self.mgr._adapter()
        await self.mgr._refresh()
        problems = self._send_problems()
        if problems:
            raise TuneBlocked(problems[0], problems=problems)
        await self._identify_target(ad, cfg)      # fail closed: no session or seed request to a non-engine computer
        log.warning("eigen leesmethode %s: gateway-proef naar %X (sessie + alleen seed-vraag)", cid, cfg["tx_id"])
        async with self.mgr._write_lock():
            result = await probe(self._uds(ad, cfg), cfg)
        sgw = (self.status().get("sgw") or {}).get("state")
        if result["outcome"] != "doorgelaten" and sgw in ("aanwezig", "waarschijnlijk"):
            result["text"] += " Er zit waarschijnlijk een Security Gateway tussen; AutoCAN omzeilt die niet."
        return {"config": cid, **result}

    async def start_read(self, cid: Any, body: Any, *, human: Any) -> dict:
        if human is not True:
            raise Blocked("Een computer uitlezen: " + HUMAN_ONLY_NL)
        cfg = self._cfg(cid)
        self._refuse_while_running()
        self.mgr._refuse_while_writing()
        ad = self.mgr._adapter()
        problems: list[str] = []
        key_fn = None
        if cfg["security_level"] is not None:
            state = self.mgr._state
            try:
                key_fn = plg.load_key_file(self.mgr.home, cfg["key_file"], enabled=state.get("user_plugins"),
                                           approved=state.get("plugin_digests"))
            except plg.KeyFileError as e:
                problems.append(str(e))
        method = OwnReadMethod(cfg, key_fn)
        await self.mgr._quiet_for_write()
        battery = await self.mgr._refresh()
        problems += self._read_problems(ad, battery)
        if problems:
            raise TuneBlocked(problems[0], problems=problems)
        ident = await self._identify_target(ad, cfg)
        uds = self._uds(ad, cfg)
        self._cancel = False
        self._job = {"state": "running", "config": cid, "name": cfg["name"], "phase": "sessie", "progress": 0.0,
                     "message": None, "image": None, "started": self._clock()}
        log.warning("eigen leesmethode %s: lezen gestart (computer %X, %d bytes)", cid, cfg["tx_id"], cfg["image_size"])

        def progress(phase: str, frac: float, text: str) -> None:
            if self._cancel:
                raise FlashAborted(_t("Afgebroken op jouw verzoek."))
            self._job.update({"phase": phase, "progress": round(max(0.0, min(1.0, frac)), 4), "message": text})

        async def run() -> None:
            try:
                async with self.mgr._write_lock():
                    try:
                        data = await method.read(uds, progress)
                    except (FlashError, AdapterError):
                        try:
                            await uds.request(b"\x10\x01", timeout=TIMEOUT)
                        except (AdapterError, TimeoutError):
                            pass
                        raise
                if not data or len(data) != cfg["image_size"]:
                    raise FlashError(_t("De gelezen gegevens zijn onvolledig."))
                img = self.mgr.store.import_image(bytes(data), ecu=ident, source="autocan_read",
                                                  label=f"Eigen leesmethode: {cfg['name']}"[:200])
                self._job.update({"state": "done", "phase": "lezen", "progress": 1.0, "image": image_json(img),
                                  "sha256": img.id, "message": "Gelezen en bewaard bij je beelden."})
                log.warning("eigen leesmethode %s: gelezen, beeld %s", cid, img.id[:12])
            except FlashAborted as e:
                self._job.update({"state": "cancelled", "message": str(e)})
            except asyncio.CancelledError:
                self._job.update({"state": "cancelled", "message": "De leesactie werd onderbroken."})
                raise
            except Exception as e:  # noqa: BLE001 - every failure ends the job with a Dutch message, never a seed/key
                msg = str(e) if isinstance(e, AdapterError) else f"Er ging iets mis ({type(e).__name__})."
                self._job.update({"state": "failed", "message": msg})
                log.error("eigen leesmethode %s mislukt: %s", cid, type(e).__name__)

        self._task = asyncio.get_running_loop().create_task(run())
        await asyncio.sleep(0)
        return self.job_status()

    def cancel(self, *, human: Any) -> dict:
        if human is not True:
            raise Blocked("Afbreken: " + HUMAN_ONLY_NL)
        if not self._running():
            raise BadRequest(_t("Er loopt geen leesactie."))
        self._cancel = True
        return self.job_status()
