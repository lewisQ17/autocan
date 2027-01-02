"""AgentStore: the agent level, the sharing choice and the access tokens, in one small file next to the settings.

- Tokens are random (192 bits), shown once when created, and stored only as a SHA-256 hash. A token looks like
  `acan_<id>_<secret>`; the id finds the record, the secret is compared in constant time. A stolen state file cannot be
  turned back into a working token.
- The level is only ever set by the Agents screen (routes check the UI token). Nothing in this package calls `set_level`
  on behalf of an agent; tests pin that.
- Fail closed: a state file that is unreadable puts the level on 0 (uit) and is moved aside as `.corrupt`. A missing file
  is a fresh install: level 1 (lezen).
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Callable

from ..core.model import Busy
from ..session.durable import quarantine, write_text_durable
from ..session.errors import BadRequest, NotFound
from .tooldefs import MAX_LEVEL
from .untrusted import clean_text

log = logging.getLogger("autocan.agent.store")

DEFAULT_LEVEL = 1
MAX_TOKENS = 20
MAX_NAME = 60
_TOKEN_RE = re.compile(r"^acan_([0-9a-f]{8})_([A-Za-z0-9_\-]{43})$")


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("ascii", "ignore")).hexdigest()


def parse_level(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_LEVEL:
        raise BadRequest(_t("Het niveau is een geheel getal van 0 tot {MAX_LEVEL}.", MAX_LEVEL=MAX_LEVEL))
    return value


class AgentStore:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = path
        self._clock = clock
        self._level = DEFAULT_LEVEL
        self._share_vin = False
        self._tokens: dict[str, dict] = {}
        self._load()

    # ---- persistence ------------------------------------------------------------------------
    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            raw = safe_loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("geen object")
            level = parse_level(raw.get("level", DEFAULT_LEVEL))
            tokens = raw.get("tokens", [])
            if not isinstance(tokens, list):
                raise ValueError("tokens is geen lijst")
            for t in tokens:
                if isinstance(t, dict) and isinstance(t.get("id"), str) and isinstance(t.get("hash"), str) \
                        and isinstance(t.get("name"), str):
                    self._tokens[t["id"]] = {"id": t["id"], "name": t["name"], "hash": t["hash"],
                                             "created": float(t.get("created") or 0.0),
                                             "last_used": t.get("last_used") if isinstance(t.get("last_used"), (int, float)) else None}
            self._level = level
            self._share_vin = raw.get("share_vin") is True
        except (OSError, ValueError, TypeError, BadRequest) as e:
            log.error("Agentinstellingen onleesbaar (%s): agenttoegang staat nu uit.", type(e).__name__)
            self._level, self._share_vin, self._tokens = 0, False, {}
            try:
                quarantine(self.path)
            except OSError:
                log.exception("Kon het onleesbare agentbestand niet opzij zetten")

    def _save(self) -> None:
        if self.path is None:
            return
        data = {"version": 1, "level": self._level, "share_vin": self._share_vin, "tokens": list(self._tokens.values())}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_text_durable(self.path, json.dumps(data, ensure_ascii=False))
        except OSError as e:
            log.error("Agentinstellingen bewaren mislukt: %s", e)
            raise BadRequest(_t("Het bewaren van de agentinstellingen mislukte (schijf vol of niet schrijfbaar).")) from e

    # ---- level and sharing -------------------------------------------------------------------
    @property
    def level(self) -> int:
        return self._level

    @property
    def share_vin(self) -> bool:
        return self._share_vin

    def set_level(self, value: object, share_vin: object = None) -> int:
        """Only the UI route may call this."""
        level = parse_level(value)
        if share_vin is not None and not isinstance(share_vin, bool):
            raise BadRequest(_t("share_vin moet true of false zijn."))
        old = (self._level, self._share_vin)
        self._level = level
        if share_vin is not None:
            self._share_vin = share_vin
        try:
            self._save()
        except BadRequest:
            self._level, self._share_vin = old
            raise
        return self._level

    # ---- tokens ------------------------------------------------------------------------------
    def create_token(self, name: object) -> tuple[dict, str]:
        """(public record, secret). The secret is returned exactly once and never stored."""
        if not isinstance(name, str) or not name.strip():
            raise BadRequest(_t("Geef de sleutel een naam, bv. 'Claude Code'."))
        name = clean_text(name.strip(), MAX_NAME)
        if len(self._tokens) >= MAX_TOKENS:
            raise Busy(_t("Je hebt al {MAX_TOKENS} sleutels. Verwijder er eerst een.", MAX_TOKENS=MAX_TOKENS))
        tid = secrets.token_hex(4)
        while tid in self._tokens:
            tid = secrets.token_hex(4)
        secret = secrets.token_urlsafe(32)
        self._tokens[tid] = {"id": tid, "name": name, "hash": _hash(secret), "created": self._clock(), "last_used": None}
        try:
            self._save()
        except BadRequest:
            del self._tokens[tid]
            raise
        return self._public(self._tokens[tid]), f"acan_{tid}_{secret}"

    def delete_token(self, token_id: str) -> None:
        if token_id not in self._tokens:
            raise NotFound(_t("Deze sleutel bestaat niet (meer)."))
        old = self._tokens.pop(token_id)
        try:
            self._save()
        except BadRequest:
            self._tokens[token_id] = old
            raise

    def verify(self, token: object) -> dict | None:
        """The public record of a valid token, or None. Constant-time compare on the hash."""
        if not isinstance(token, str) or len(token) > 128:
            return None
        m = _TOKEN_RE.match(token)
        if m is None:
            return None
        rec = self._tokens.get(m.group(1))
        digest = _hash(m.group(2))
        if rec is None:
            hmac.compare_digest(digest, digest)               # keep the work equal
            return None
        return self._public(rec) if hmac.compare_digest(rec["hash"], digest) else None

    def touch(self, token_id: str) -> None:
        rec = self._tokens.get(token_id)
        if rec is not None:
            rec["last_used"] = self._clock()                  # in memory; saved with the next change (no disk write per call)

    @staticmethod
    def _public(rec: dict) -> dict:
        return {"id": rec["id"], "name": rec["name"], "created": rec["created"], "last_used": rec["last_used"]}

    def list_tokens(self) -> list[dict]:
        return sorted((self._public(t) for t in self._tokens.values()), key=lambda t: t["created"])
