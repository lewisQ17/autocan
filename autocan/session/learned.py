"""Learned signals and actions: persistence, decoding to the SignalBus, guarded sending, DBC export.

Actions enter only through `add_action`, which session/learn.py calls with frames captured from the user's own button
press. There is no way to hand this store arbitrary frames over HTTP, from a script or from AI (V2.md rule 3).
"""
from __future__ import annotations

from ..i18n import t as _t
import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..core.model import Blocked, CanFrame, NotConnected
from .errors import BadRequest, NotFound
from .guard import BLOCKING_FLAGS, MAX_SPEED_CAP_KMH, Guard
from .signals import SignalBus

log = logging.getLogger("autocan.session.learned")

DEFAULT_MAX_SPEED_KMH = 15.0
PUBLISH_MIN_INTERVAL = 0.05     # s per learned signal
MAX_FRAME_DELAY_MS = 500

Send = Callable[[CanFrame], Awaitable[Any]]


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _valid_item(it: Any) -> bool:
    """Strict shape check of a stored item: a hand-edited or damaged file must not crash startup or reach the bus."""
    if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not it["id"]:
        return False
    if not isinstance(it.get("slug"), str) or not isinstance(it.get("name"), str) or not _num(it.get("created")):
        return False
    kind = it.get("kind")
    if kind == "signaal":
        return (isinstance(it.get("key"), str) and isinstance(it.get("bus"), int) and not isinstance(it.get("bus"), bool)
                and isinstance(it.get("arb_id"), int) and not isinstance(it.get("arb_id"), bool)
                and isinstance(it.get("x"), bool) and isinstance(it.get("start_bit"), int)
                and isinstance(it.get("length"), int) and it["length"] > 0
                and it.get("byte_order") in ("little", "big") and _num(it.get("scale")) and _num(it.get("offset"))
                and isinstance(it.get("unit", ""), str))
    if kind == "actie":
        fr = it.get("frames")
        return (isinstance(fr, list) and all(isinstance(f, dict) for f in fr) and isinstance(it.get("flags"), list)
                and all(isinstance(f, str) for f in it["flags"]) and _num(it.get("max_speed_kmh")))
    return False


def extract_field(data: bytes, start_bit: int, length: int, byte_order: str) -> int | None:
    """Unsigned field value using DBC bit numbering, or None when the frame is too short.

    little: start_bit is the least significant bit, byte*8 + bit. big: start_bit is the most significant bit in DBC
    "sawtooth" numbering (byte 0 bit 7 = 7).
    """
    if length <= 0 or start_bit < 0:
        return None
    n_bits = len(data) * 8
    if byte_order == "little":
        if start_bit + length > n_bits:
            return None
        return (int.from_bytes(data, "little") >> start_bit) & ((1 << length) - 1)
    byte, bit = start_bit // 8, start_bit % 8
    seq = byte * 8 + (7 - bit)
    shift = n_bits - seq - length
    if shift < 0:
        return None
    return (int.from_bytes(data, "big") >> shift) & ((1 << length) - 1)


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", str(name).lower()).strip("_")
    return s[:48]


class LearnedStore:
    def __init__(self, path: Path, bus: SignalBus, guard: Guard, clock: Callable[[], float] = time.time,
                 sender: Send | None = None):
        self._sender = sender
        self._path = Path(path)
        self._bus = bus
        self._guard = guard
        self._clock = clock
        self._items: dict[str, dict] = {}
        self._by_frame: dict[tuple[int, int, bool], list[dict]] = {}
        self._last_pub: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._inflight: set[asyncio.Future] = set()
        self._load()

    # ---- persistence -------------------------------------------------------------------------
    def _load(self) -> None:
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError as e:
            log.error("geleerde items niet leesbaar: %s", e)
            return
        try:
            items = json.loads(raw)
            if not isinstance(items, list) or not all(isinstance(i, dict) and "id" in i for i in items):
                raise ValueError("onverwachte vorm")
        except ValueError as e:
            keep = self._path.with_suffix(self._path.suffix + ".corrupt")
            log.error("geleerde items onleesbaar (%s); bewaard als %s", e, keep.name)
            try:
                os.replace(self._path, keep)
            except OSError:
                log.exception("onleesbaar bestand kon niet apart gezet worden")
            return
        good = []
        for i in items:
            if _valid_item(i):
                good.append(i)
            else:
                log.error("geleerd item %r heeft een ongeldige vorm en wordt overgeslagen", i.get("id"))
        self._items = {i["id"]: i for i in good}
        for it in self._items.values():
            # "tested" is a claim that a human fired this exact action once: it only counts when we signed it.
            if it.get("kind") == "actie" and it.get("tested") is True and not self._sig_ok(it):
                log.warning("actie '%s' staat als getest maar de handtekening klopt niet: opnieuw testen nodig", it.get("name"))
                it["tested"], it["tested_at"] = False, None
        self._reindex()

    # ---- integrity of the "tested" claim -------------------------------------------------------
    def _key(self) -> bytes:
        kp = self._path.with_suffix(".key")
        try:
            raw = kp.read_bytes()
            if len(raw) >= 16:
                return raw
        except OSError:
            pass
        raw = os.urandom(32)
        try:
            kp.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(kp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
        except OSError:
            log.exception("sleutel voor geleerde acties kon niet bewaard worden")
        return raw

    def _digest(self, it: dict) -> str:
        body = json.dumps({"id": it.get("id"), "frames": it.get("frames"), "flags": it.get("flags"),
                           "max_speed_kmh": it.get("max_speed_kmh"), "tested": it.get("tested") is True},
                          sort_keys=True, separators=(",", ":"))
        return hmac.new(self._key(), body.encode(), hashlib.sha256).hexdigest()

    def _sig_ok(self, it: dict) -> bool:
        sig = it.get("sig")
        return isinstance(sig, str) and hmac.compare_digest(sig, self._digest(it))

    @staticmethod
    def _public(it: dict) -> dict:
        return {k: v for k, v in it.items() if k != "sig"}

    def _save(self) -> None:
        for it in self._items.values():
            if it.get("kind") == "actie":
                it["sig"] = self._digest(it)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(list(self._items.values()), fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self._path)

    def _reindex(self) -> None:
        idx: dict[tuple[int, int, bool], list[dict]] = {}
        for it in self._items.values():
            if it.get("kind") == "signaal":
                idx.setdefault((it["bus"], it["arb_id"], it["x"]), []).append(it)
        self._by_frame = idx

    # ---- listing -----------------------------------------------------------------------------
    def list(self) -> list[dict]:
        return sorted((self._public(i) for i in self._items.values()), key=lambda i: i["created"])

    def get(self, ident: str) -> dict:
        return self._public(self._find(ident))

    def _find(self, ident: str) -> dict:
        it = self._items.get(ident)
        if it is None:
            wanted = slug(ident)
            it = next((i for i in self._items.values() if i["slug"] == wanted), None) if wanted else None
        if it is None:
            raise NotFound(_t("Geleerd item '{ident}' bestaat niet.", ident=ident))
        return it

    def delete(self, ident: str) -> None:
        it = self._find(ident)
        del self._items[it["id"]]
        self._reindex()
        self._save()

    def _unique(self, name: Any) -> str:
        if not isinstance(name, str) or not (s := slug(name)):
            raise BadRequest(_t("Geef een naam met letters of cijfers."))
        if any(i["slug"] == s for i in self._items.values()):
            raise BadRequest(_t("De naam '{name}' is al in gebruik.", name=name))
        return s

    # ---- adding (called by session/learn.py) -------------------------------------------------
    def add_signal(self, name: str, bus: int, arb_id: int, extended: bool, start_bit: int, length: int, byte_order: str,
                   scale: float = 1.0, offset: float = 0.0, unit: str = "", dlc: int = 8,
                   flags: list[str] | None = None) -> dict:
        s = self._unique(name)
        item = {"id": uuid.uuid4().hex[:12], "name": name, "slug": s, "kind": "signaal", "key": f"geleerd.{s}",
                "bus": bus, "arb_id": arb_id, "x": extended, "start_bit": start_bit, "length": length,
                "byte_order": byte_order, "scale": scale, "offset": offset, "unit": unit, "dlc": dlc,
                "flags": list(flags or []), "created": self._clock()}
        self._items[item["id"]] = item
        self._reindex()
        self._save()
        return self._public(item)

    def add_action(self, name: str, frames: list[dict], flags: list[str], max_speed_kmh: Any = None,
                   explain: str = "") -> dict:
        """Frames must come from a captured button press. Refuses what the guard would never send anyway."""
        hits = BLOCKING_FLAGS.intersection(flags)
        if hits:
            raise Blocked(_t("Dit kan niet als actie bewaard worden: het bericht bevat een teller, een controlegetal of een waarde die steeds verandert (zoals een kilometerstand of snelheid), of er was te weinig data om dat uit te sluiten. Opnieuw afspelen zou fout of onveilig zijn."))
        if not frames:
            raise Blocked(_t("Er zijn geen berichten opgenomen voor deze actie."))
        for fr in frames:
            d = fr.get("delay_ms", 0)
            if isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= MAX_FRAME_DELAY_MS:
                raise Blocked(_t("Een bericht in deze actie heeft een ongeldige wachttijd (0 tot {MAX_FRAME_DELAY_MS} ms).", MAX_FRAME_DELAY_MS=MAX_FRAME_DELAY_MS))
            if self._guard.is_critical_id(fr["id"], fr["bus"]):
                raise Blocked(_t("Bericht {v} hoort bij een rijkritisch systeem of is een diagnose-adres: dat kan nooit een actie worden.", v=format(fr['id'], "X")))
        limit = DEFAULT_MAX_SPEED_KMH if max_speed_kmh is None else max_speed_kmh
        if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 <= limit <= MAX_SPEED_CAP_KMH:
            raise BadRequest(_t("De maximumsnelheid voor een actie ligt tussen 0 en {MAX_SPEED_CAP_KMH} km/u.", MAX_SPEED_CAP_KMH=format(MAX_SPEED_CAP_KMH, ".0f")))
        s = self._unique(name)
        item = {"id": uuid.uuid4().hex[:12], "name": name, "slug": s, "kind": "actie", "frames": frames,
                "flags": list(flags), "max_speed_kmh": float(limit), "tested": False, "tested_at": None,
                "explain": explain, "created": self._clock()}
        self._items[item["id"]] = item
        self._save()
        return self._public(item)

    # ---- learned signals -> bus --------------------------------------------------------------
    def on_frame(self, f: CanFrame) -> None:
        items = self._by_frame.get((f.bus, f.arb_id, f.extended))
        if not items or f.error or not f.rx:
            return
        for it in items:
            last = self._last_pub.get(it["id"], 0.0)
            if f.ts - last < PUBLISH_MIN_INTERVAL:
                continue
            raw = extract_field(f.data, it["start_bit"], it["length"], it["byte_order"])
            if raw is None:
                continue
            self._last_pub[it["id"]] = f.ts
            self._bus.publish(it["key"], round(raw * it["scale"] + it["offset"], 6), it["unit"], "geleerd", it["name"], f.ts)

    # ---- actions -----------------------------------------------------------------------------
    async def test_action(self, ident: str, confirm: Any, send: Send) -> dict:
        """The single human-confirmed test fire. Only the UI route may call this (needs confirm: true)."""
        if confirm is not True:
            raise Blocked(_t("Bevestig de test: de actie wordt dan één keer echt verstuurd."))
        it = self._find(ident)
        if it.get("kind") != "actie":
            raise BadRequest(_t("Alleen een actie kan getest worden."))
        await self._fire(it, send, test_fire=True)
        it["tested"] = True
        it["tested_at"] = self._clock()
        self._save()
        return self._public(it)

    async def send_action(self, ident: str, send: Send) -> dict:
        """Send a learned action that passed its human test. All safety rules are enforced by the guard."""
        it = self._find(ident)
        await self._fire(it, send, test_fire=False)
        return {"ok": True, "id": it["id"], "name": it["name"], "frames": len(it["frames"])}

    # The `actions` collaborator of script.ScriptEngine: lookup / names / send.
    def set_sender(self, sender: Send | None) -> None:
        self._sender = sender

    def names(self) -> list[str]:
        return sorted(i["slug"] for i in self._items.values() if i.get("kind") == "actie")

    def lookup(self, name: str) -> dict | None:
        try:
            it = self._find(name)
        except NotFound:
            return None
        return self._public(it) if it.get("kind") == "actie" else None

    async def send(self, action: dict) -> dict:
        """Send by id only: the frames always come from this store, never from the dict a caller passes in."""
        if self._sender is None:
            raise NotConnected(_t("Er is geen adapter verbonden om deze actie te versturen."))
        return await self.send_action(action["id"], self._sender)

    async def _fire(self, it: dict, send: Send, test_fire: bool) -> None:
        """One action leaves the car as a whole or not at all. Waiting for the send lock may be cancelled (a script
        timing out, being disabled), but once the first frame is on the bus the sequence is shielded from that: a half
        press sequence is worse than a finished one. The noodstop and the speed gate still stop it between frames."""
        state = {"sending": False}
        inner = asyncio.ensure_future(self._fire_locked(it, send, test_fire, state))
        self._inflight.add(inner)
        inner.add_done_callback(self._inflight_done)
        try:
            await asyncio.shield(inner)
        except asyncio.CancelledError:
            if state["sending"]:
                log.warning("actie '%s': wachten afgebroken, de berichten die al onderweg zijn worden afgemaakt", it.get("name"))
            else:
                inner.cancel()                     # still queued: nothing was sent, so cancelling is safe
            raise

    def _inflight_done(self, t: asyncio.Future) -> None:
        self._inflight.discard(t)
        if not t.cancelled() and t.exception() is not None and not isinstance(t.exception(), Blocked):
            log.warning("actie onderbroken: %s", t.exception())

    async def _fire_locked(self, it: dict, send: Send, test_fire: bool, state: dict) -> None:
        async with self._lock:
            self._guard.check_reserved_send(it, test_fire=test_fire)
            state["sending"] = True
            for i, fr in enumerate(it["frames"]):
                if self._guard.estop:
                    raise Blocked(_t("De noodstop werd ingedrukt: de actie is afgebroken."))
                if i:
                    self._guard.recheck_send(it, test_fire=test_fire)     # speed may have risen since the first frame
                delay = min(max(0, int(fr.get("delay_ms") or 0)), MAX_FRAME_DELAY_MS)
                if delay:
                    await asyncio.sleep(delay / 1000)
                    self._guard.recheck_send(it, test_fire=test_fire)
                await send(CanFrame(arb_id=fr["id"], data=bytes.fromhex(fr["d"]), bus=fr["bus"], extended=fr["x"], rx=False))

    # ---- DBC export --------------------------------------------------------------------------
    def to_dbc(self) -> str:
        """Learned signals as a DBC file. Actions are frames, not signals, and are not part of it."""
        msgs: dict[tuple[int, bool], list[dict]] = {}
        for it in self._items.values():
            if it.get("kind") == "signaal":
                msgs.setdefault((it["arb_id"], it["x"]), []).append(it)
        lines = ['VERSION "AutoCAN geleerd"', "", "NS_ :", "", "BS_:", "", "BU_: AUTOCAN", ""]
        for (arb, ext), sigs in sorted(msgs.items()):
            dlc = max(int(s.get("dlc") or 8) for s in sigs)
            lines.append(f"BO_ {arb | 0x80000000 if ext else arb} GELEERD_{arb:X}: {dlc} AUTOCAN")
            for s in sigs:
                order = "1" if s["byte_order"] == "little" else "0"
                hi = ((1 << s["length"]) - 1) * s["scale"] + s["offset"]
                lo, hi = sorted((s["offset"], hi))
                unit = str(s.get("unit") or "").replace('"', "")
                lines.append(f' SG_ {s["slug"]} : {s["start_bit"]}|{s["length"]}@{order}+ ({s["scale"]},{s["offset"]}) '
                             f'[{lo}|{hi}] "{unit}" Vector__XXX')
            lines.append("")
        return "\n".join(lines) + "\n"
