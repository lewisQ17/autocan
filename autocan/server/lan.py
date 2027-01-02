"""LAN mode (`--lan`, docs/V3.md): the app on a phone over your own wifi, behind a pairing code and a device cookie.

- This computer (a loopback peer) stays exactly as it was. Every other device needs the cookie, for everything except /pair.
- The code is shown on this computer only: the main screen and the terminal/journal. It never goes into the log ring,
  the shared state, or an answer to a paired phone or an agent. It works once; after that a new one is made.
- Guessing is rate limited per device and overall. Enough wrong tries also replace the code.
- The cookie is random; only its SHA-256 is stored, so the file cannot be used to get in.
- Host check: names and plain IP addresses of this machine only, so a DNS name re-pointed here (DNS rebinding) is refused.
  A plain IP is not rebinding: browsers send the name the page was loaded from.
Honest limit: plain HTTP. Anyone able to listen on the same wifi can read the traffic, so the README says: only on a network you trust.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import hashlib
import html
import ipaddress
import json
import logging
import re
import secrets
import socket
import time
import hmac
from pathlib import Path
from typing import Callable

from ..session.durable import quarantine, write_text_durable

log = logging.getLogger("autocan.server.lan")

COOKIE_NAME = "autocan_pair"
COOKIE_MAX_AGE = 180 * 24 * 3600     # s; a phone stays paired for half a year
CODE_DIGITS = 8
MAX_DEVICES = 20
PEER_MAX_FAILS = 5                   # wrong tries from one device before it has to wait
PEER_LOCK_S = 60.0
GLOBAL_MAX_FAILS = 10                # wrong tries overall before everybody has to wait and the code is replaced
GLOBAL_WINDOW_S = 600.0
GLOBAL_MIN_PEERS = 3                 # the overall lock only trips when wrong tries came from at least this many devices
GLOBAL_LOCK_S = 60.0
ADDRESS_CACHE_S = 30.0
MAX_TRACKED_PEERS = 1024
_LOOPBACK_PEERS = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def is_loopback_peer(remote: str | None) -> bool:
    return remote in _LOOPBACK_PEERS


class PairDenied(Exception):
    def __init__(self, message: str, status: int = 403):
        super().__init__(message)
        self.status = status


def _digest(cookie: str) -> str:
    return hashlib.sha256(cookie.encode()).hexdigest()


def local_address() -> str | None:
    """The address other devices reach this machine on. A UDP connect only picks a route; nothing is sent."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        addr = sock.getsockname()[0]
        return None if addr.startswith("127.") or addr == "0.0.0.0" else addr
    except OSError:
        return None
    finally:
        sock.close()


class LanAccess:
    def __init__(self, path: Path, port: int | None, *, names: tuple[str, ...] = (), on_change: Callable[[], None] | None = None,
                 announce: Callable[[str], None] | None = None, clock: Callable[[], float] = time.time):
        self.path = path
        self.port = port
        self._clock = clock
        self._on_change = on_change
        self._announce = announce
        host = socket.gethostname().lower()
        self._names = {n.lower() for n in names} | {host, host.split(".")[0], f"{host.split('.')[0]}.local"}
        self._devices: dict[str, dict] = {}
        self._peer_fails: dict[str, tuple[int, float]] = {}      # peer -> (wrong tries, locked until)
        self._global_fails: list[tuple[float, str]] = []
        self._global_locked_until = 0.0
        self._addr: tuple[float, str | None] = (-1e12, None)
        self._load()
        self._code = ""
        self._new_code()

    # ---- the code ------------------------------------------------------------------------------
    @property
    def code_shown(self) -> str:
        return f"{self._code[:4]} {self._code[4:]}"

    def _new_code(self) -> None:
        self._code = f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
        if self._announce is not None:
            self._announce(self.code_shown)
        if self._on_change is not None:
            self._on_change()

    # ---- pairing -------------------------------------------------------------------------------
    def pair(self, code: object, peer: str) -> str:
        """The cookie value for this device, or PairDenied. Wrong tries count against this device and overall."""
        now = self._clock()
        if now < self._global_locked_until:
            raise PairDenied(_t("Te veel foute pogingen. Wacht een minuut en probeer de nieuwe code van het hoofdscherm."), 429)
        fails, until = self._peer_fails.get(peer, (0, 0.0))
        if now < until:
            raise PairDenied(_t("Te veel foute pogingen vanaf dit toestel. Wacht een minuut."), 429)
        typed = re.sub(r"[\s-]", "", code) if isinstance(code, str) else ""
        if not typed or not hmac.compare_digest(typed.encode(), self._code.encode()):
            self._wrong(peer, fails, now)
            raise PairDenied(_t("Deze code klopt niet. Kijk op het hoofdscherm van AutoCAN."))
        self._peer_fails.pop(peer, None)
        self._global_fails.clear()
        cookie = secrets.token_urlsafe(32)
        self._devices[_digest(cookie)] = {"created": now, "peer": peer}
        self._evict(now)
        self._save()
        log.warning("Nieuw toestel gekoppeld: %s (%d in totaal)", peer, len(self._devices))
        self._new_code()                  # one code, one phone
        return cookie

    def _wrong(self, peer: str, fails: int, now: float) -> None:
        fails += 1
        self._peer_fails[peer] = (0, now + PEER_LOCK_S) if fails >= PEER_MAX_FAILS else (fails, 0.0)
        if len(self._peer_fails) > MAX_TRACKED_PEERS:
            self._peer_fails.pop(next(iter(self._peer_fails)))
        self._global_fails = [f for f in self._global_fails if now - f[0] < GLOBAL_WINDOW_S] + [(now, peer)]
        log.warning("Foute koppelcode van %s", peer)
        # One device is already limited per device; only tries from several devices count as a spread-out attack, so a
        # single stranger on the wifi cannot lock the owner out or keep replacing the code.
        if len(self._global_fails) >= GLOBAL_MAX_FAILS and len({p for _, p in self._global_fails}) >= GLOBAL_MIN_PEERS:
            self._global_fails.clear()
            self._global_locked_until = now + GLOBAL_LOCK_S
            log.warning("Te veel foute koppelcodes: koppelen staat even uit en er is een nieuwe code")
            self._new_code()

    def _evict(self, now: float) -> None:
        self._devices = {k: v for k, v in self._devices.items() if now - float(v.get("created", 0)) < COOKIE_MAX_AGE}
        while len(self._devices) > MAX_DEVICES:
            self._devices.pop(min(self._devices, key=lambda k: self._devices[k].get("created", 0)))

    # ---- devices -------------------------------------------------------------------------------
    def authorized(self, cookie: str | None) -> bool:
        if not isinstance(cookie, str) or not cookie or len(cookie) > 256:
            return False
        rec = self._devices.get(_digest(cookie))
        return rec is not None and self._clock() - float(rec.get("created", 0)) < COOKIE_MAX_AGE

    def forget_all(self) -> None:
        self._devices = {}
        self._save()
        log.warning("Alle gekoppelde toestellen vergeten")
        if self._on_change is not None:
            self._on_change()

    def _load(self) -> None:
        try:
            raw = safe_loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("Lijst met gekoppelde toestellen niet leesbaar (%s); opnieuw koppelen is nodig.", e)
            quarantine(self.path)
            return
        devices = raw.get("devices") if isinstance(raw, dict) else None
        if isinstance(devices, dict):
            self._devices = {k: v for k, v in devices.items() if isinstance(k, str) and isinstance(v, dict)}
            self._evict(self._clock())

    def _save(self) -> None:
        try:
            write_text_durable(self.path, json.dumps({"devices": self._devices}), tmp_suffix=".tmp")
            self.path.chmod(0o600)
        except OSError as e:
            log.error("Gekoppelde toestellen bewaren mislukt: %s", e)

    # ---- what may reach us ---------------------------------------------------------------------
    def host_allowed(self, name: str) -> bool:
        if name in self._names:
            return True
        try:
            return not ipaddress.ip_address(name.strip("[]")).is_global
        except ValueError:
            return False

    def _address(self) -> str | None:
        at, addr = self._addr
        if self._clock() - at > ADDRESS_CACHE_S:
            addr = local_address()
            self._addr = (self._clock(), addr)
        return addr

    def status(self) -> dict:
        """For the shared state: never the code (server.app adds it for the screen of this computer only)."""
        addr = self._address()
        return {"enabled": True, "url": f"http://{addr}:{self.port}/" if addr and self.port else None, "devices": len(self._devices)}


_PAGE = """<!doctype html>
<html lang="nl-BE">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AutoCAN koppelen</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 24px;
         background: #101516; color: #e7eeee; font: 16px/1.5 system-ui, -apple-system, Segoe UI, sans-serif; }}
  main {{ width: 100%; max-width: 380px; }}
  h1 {{ font-size: 22px; margin: 0 0 8px; }}
  p {{ margin: 0 0 16px; color: #a9b7b8; }}
  label {{ display: block; font-size: 14px; margin-bottom: 6px; }}
  input {{ box-sizing: border-box; width: 100%; padding: 12px; font: 22px/1.2 ui-monospace, Menlo, monospace; letter-spacing: 2px;
          color: inherit; background: #182022; border: 1px solid #2c383a; border-radius: 8px; }}
  button {{ width: 100%; margin-top: 12px; padding: 12px; font: inherit; font-weight: 600; color: #06201d; background: #2dd4bf;
           border: 0; border-radius: 8px; }}
  .fout {{ color: #f3a59b; margin: 12px 0 0; }}
</style>
</head>
<body>
<main>
  <h1>Koppel dit toestel</h1>
  <p>Typ de koppelcode die AutoCAN op het hoofdscherm toont, op de computer in de auto. Je hoeft dit maar één keer te doen.</p>
  <form method="post" action="/pair">
    <label for="code">Koppelcode</label>
    <input id="code" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="16" autofocus required>
    <button type="submit">Koppelen</button>
  </form>
  {error}
</main>
</body>
</html>
"""


def pair_page(error: str | None = None) -> str:
    """Self-contained on purpose: nothing else is served to a device that is not paired yet. No script."""
    block = f'<p class="fout" role="alert">{html.escape(error)}</p>' if error else ""
    return _PAGE.format(error=block)
