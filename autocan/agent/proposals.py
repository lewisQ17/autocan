"""Proposals: what an agent gets when it asks for something above the level the human granted.

A proposal is a stored tool call. It does nothing until a human approves it in the Agents screen (UI token), and then it
runs through the same tool and the same Guard as any other call. Safety-relevant coding never becomes a proposal: it is
refused before this store is reached.

States: wacht -> bezig -> goedgekeurd | mislukt; wacht -> afgewezen | verlopen. `claim()` moves wacht to bezig without an
await in between, so a double click cannot run a proposal twice. A proposal found in 'bezig' after a restart is marked
mislukt and never resumed (the car may or may not have received it; a human must look).
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import json
import logging
import secrets
import time
from pathlib import Path
from typing import Any, Callable

from ..core.model import Blocked, Busy
from ..session.durable import write_text_durable
from ..session.errors import NotFound

log = logging.getLogger("autocan.agent.proposals")

TTL = 24 * 3600.0
MAX_PENDING = 50
MAX_KEPT = 200
MAX_PAYLOAD_CHARS = 32_000


class ProposalStore:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = path
        self._clock = clock
        self._items: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            raw = safe_loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                raise ValueError("geen lijst")
        except (OSError, ValueError) as e:
            log.warning("Voorstellen niet leesbaar (%s); de lijst start leeg.", e)
            return
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("tool"), str):
                if item.get("state") == "bezig":
                    item.update(state="mislukt", error="Onderbroken doordat AutoCAN herstartte.", decided=self._clock())
                self._items[item["id"]] = item

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_text_durable(self.path, json.dumps(list(self._items.values()), ensure_ascii=False, default=str))
        except OSError as e:
            log.error("Voorstellen bewaren mislukt: %s", e)

    def _expire(self) -> None:
        now = self._clock()
        changed = False
        for p in self._items.values():
            if p["state"] == "wacht" and now - p["created"] > TTL:
                p.update(state="verlopen", decided=now)
                changed = True
        if changed:
            self._save()

    def pending_count(self) -> int:
        self._expire()
        return sum(1 for p in self._items.values() if p["state"] == "wacht")

    def create(self, tool: str, title: str, args: dict, rationale: str, *, level_needed: int, level_now: int,
               token: str) -> dict:
        self._expire()
        if self.pending_count() >= MAX_PENDING:
            raise Busy(_t("Er wachten al te veel voorstellen op een beslissing. Keur eerst goed of wijs af."))
        if len(json.dumps(args, default=str)) > MAX_PAYLOAD_CHARS:
            raise Blocked(_t("Dit voorstel is te groot."))
        item: dict[str, Any] = {
            "id": secrets.token_hex(8), "tool": tool, "title": title, "rationale": rationale, "args": args,
            "level_needed": level_needed, "level_at_request": level_now, "token": token, "state": "wacht",
            "created": self._clock(), "decided": None, "result": None, "error": None,
        }
        self._items[item["id"]] = item
        for old in sorted((p for p in self._items.values() if p["state"] != "wacht"), key=lambda p: p["created"]):
            if len(self._items) <= MAX_KEPT:
                break
            del self._items[old["id"]]
        self._save()
        return dict(item)

    def list(self) -> list[dict]:
        self._expire()
        return [dict(p) for p in sorted(self._items.values(), key=lambda p: p["created"], reverse=True)]

    def get(self, proposal_id: str) -> dict:
        self._expire()
        p = self._items.get(proposal_id)
        if p is None:
            raise NotFound(_t("Dit voorstel bestaat niet (meer)."))
        return dict(p)

    def _pending(self, proposal_id: str) -> dict:
        self.get(proposal_id)
        p = self._items[proposal_id]
        if p["state"] != "wacht":
            raise Blocked(_t("Dit voorstel is al afgehandeld (status: {v}).", v=p['state']))
        return p

    def claim(self, proposal_id: str) -> dict:
        p = self._pending(proposal_id)
        p["state"] = "bezig"
        self._save()
        return dict(p)

    def finish(self, proposal_id: str, *, result: Any = None, error: str | None = None) -> dict:
        p = self._items[proposal_id]
        p.update(state="mislukt" if error else "goedgekeurd", result=result, error=error, decided=self._clock())
        self._save()
        return dict(p)

    def reject(self, proposal_id: str) -> dict:
        p = self._pending(proposal_id)
        p.update(state="afgewezen", decided=self._clock())
        self._save()
        return dict(p)
