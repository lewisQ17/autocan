"""Agent requests for a service run (docs/V6.md §3.1, V4 T6/T7). An agent can only ASK; approving marks the request and
hands the human the normal preflight. Nothing here ever starts a run."""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from ..session.errors import BadRequest, NotFound

MAX_OPEN = 50
MAX_KEEP = 200


class RequestStore:
    def __init__(self, path: Path, clock=time.time):
        self.path = Path(path)
        self._clock = clock
        self._items: list[dict] = self._load()

    def _load(self) -> list[dict]:
        try:
            data = safe_loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError, OSError):
            return []
        return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self._items[-MAX_KEEP:], fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def create(self, body: Any, *, by: str) -> dict:
        if not isinstance(body, dict):
            raise BadRequest(_t("Verwacht een JSON-object."))
        rid, key, reason = body.get("recipe_id"), body.get("ecu_key"), body.get("reason_nl")
        params = body.get("params") if body.get("params") is not None else {}
        if not isinstance(rid, str) or not 3 <= len(rid) <= 60:
            raise BadRequest(_t("recipe_id ontbreekt."))
        if not isinstance(key, str) or not 1 <= len(key) <= 80:
            raise BadRequest(_t("ecu_key ontbreekt."))
        if not isinstance(params, dict) or len(json.dumps(params)) > 2000:
            raise BadRequest(_t("params moet een klein object zijn."))
        if not isinstance(reason, str) or not reason.strip():
            raise BadRequest(_t("Geef in reason_nl kort aan waarom deze functie nodig is."))
        if sum(1 for i in self._items if i["state"] == "open") >= MAX_OPEN:
            raise BadRequest(_t("Er staan al te veel open verzoeken. Laat de mens eerst beslissen."))
        item = {"id": "rq6_" + secrets.token_hex(6), "recipe_id": rid, "ecu_key": key, "params": params,
                "reason_nl": reason.strip()[:300], "by": str(by)[:60], "created": self._clock(), "state": "open"}
        self._items.append(item)
        self._save()
        return dict(item)

    def list(self) -> list[dict]:
        return [dict(i) for i in reversed(self._items)]

    def get(self, rid: Any) -> dict:
        for i in self._items:
            if i["id"] == rid:
                return i
        raise NotFound(_t("Dit verzoek bestaat niet (meer)."))

    def decide(self, rid: Any, state: str) -> dict:
        item = self.get(rid)
        if item["state"] != "open":
            raise BadRequest(_t("Over dit verzoek is al beslist."))
        item["state"] = state
        item["decided"] = self._clock()
        self._save()
        return dict(item)
