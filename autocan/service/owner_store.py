"""Eigen recepten van de eigenaar (geleerd via de meekijkkabel), ondertekend opgeslagen.

<home>/service/learned/<id>.json. De handtekening (HMAC, zelfde sleutel als functions/learn.py) bewijst dat AutoCAN het bestand
bevestigd heeft opgeslagen; een gewijzigd of onondertekend bestand telt niet mee. Imports van het pakket service.* gebeuren pas
in de functies zodat dit bestand ook alleen kan worden geladen.
"""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import copy
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from ..session.durable import write_text_durable
from ..session.errors import BadRequest, NotFound

log = logging.getLogger("autocan.service.owner_store")

PURPOSE = "service-owner-recipe"
MAX_RECIPES = 100
ID_RE = re.compile(r"^[a-z0-9_]{3,60}$")
_RUN_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class OwnerRecipeStore:
    def __init__(self, home: Path | str, clock=time.time):
        self.dir = Path(home) / "service" / "learned"
        self._home = Path(home)
        self._signer: Any = None
        self._clock = clock

    # ---- signing ------------------------------------------------------------------------------------------
    def _sig(self):
        if self._signer is None:
            from ..tune.image import ImageStore
            self._signer = ImageStore(self._home)
        return self._signer

    def _mac(self, rec: dict) -> str | None:
        try:
            return self._sig().sign(PURPOSE, {k: v for k, v in rec.items() if k != "mac"})
        except Exception:  # noqa: BLE001 - geen sleutel: niet opslaan als bevestigd
            return None

    def _signed_ok(self, rec: dict) -> bool:
        try:
            return bool(self._sig().check_sig(PURPOSE, {k: v for k, v in rec.items() if k != "mac"}, rec.get("mac")))
        except Exception:  # noqa: BLE001
            return False

    def _path(self, rid: str) -> Path:
        if not isinstance(rid, str) or not ID_RE.match(rid):
            raise NotFound(_t("Dit eigen recept bestaat niet."))
        return self.dir / f"{rid}.json"

    def _save(self, rec: dict) -> None:
        rec = {k: v for k, v in rec.items() if k != "mac"}
        mac = self._mac(rec)
        if mac is None:
            raise BadRequest(_t("AutoCAN kan dit recept niet ondertekenen (sleutel onleesbaar). Er is niets opgeslagen."))
        rec["mac"] = mac
        self.dir.mkdir(parents=True, exist_ok=True)
        write_text_durable(self._path(rec["id"]), json.dumps(rec, ensure_ascii=False, indent=1, sort_keys=True))

    # ---- checks -------------------------------------------------------------------------------------------
    @staticmethod
    def _problems(recipe: dict) -> list[str]:
        """Weigeringen voor een eigen recept; leeg = in orde. Valt dicht als de controle zelf niet kan draaien."""
        out: list[str] = []
        try:
            from . import forbidden
            out += list(forbidden.recipe_problems(recipe, learned=True))
        except ImportError:
            out.append("De lijst met verboden handelingen is niet beschikbaar: AutoCAN bewaart dit recept niet.")
        return out

    @staticmethod
    def _validate(recipe: dict) -> dict:
        from . import catalog
        return catalog.validate_recipe(recipe, source="eigen")

    # ---- read ---------------------------------------------------------------------------------------------
    def _load(self, p: Path) -> dict | None:
        try:
            rec = safe_loads(p.read_text("utf-8"))
        except (OSError, ValueError):
            log.warning("eigen recept onleesbaar: %s", p.name)
            return None
        if not isinstance(rec, dict) or not self._signed_ok(rec):
            log.warning("eigen recept zonder geldige handtekening genegeerd: %s", p.name)
            return None
        return rec

    def list_valid(self) -> list[dict]:
        out = []
        if not self.dir.is_dir():
            return out
        for p in sorted(self.dir.glob("*.json")):
            rec = self._load(p)
            if rec is None:
                continue
            try:
                body = {k: v for k, v in rec.items() if k != "mac"}
                if self._problems(body):
                    continue
                out.append(self._validate(body))
            except Exception as e:  # noqa: BLE001 - een kapot recept mag de rest niet meenemen
                log.warning("eigen recept %s ongeldig: %s", p.name, e)
        return out

    def get(self, rid: str) -> dict | None:
        for r in self.list_valid():
            if r.get("id") == rid:
                return r
        return None

    # ---- write --------------------------------------------------------------------------------------------
    def add_confirmed(self, recipe: dict) -> dict:
        """Bewaar een door de mens bevestigd concept. Weigert met Nederlandse redenen."""
        if not isinstance(recipe, dict):
            raise BadRequest(_t("Ongeldig recept."))
        body = copy.deepcopy(recipe)
        body["source"] = "eigen"
        body["confidence"] = "eigen"
        body.setdefault("tested_by_owner", False)
        problems = self._problems(body)
        if problems:
            raise BadRequest("Dit recept wordt niet bewaard: " + " ".join(problems))
        try:
            norm = self._validate(body)
        except Exception as e:  # noqa: BLE001 - RecipeV2Error of ImportError
            raise BadRequest(_t("Dit recept klopt niet: {e}", e=e)) from e
        if not (self.dir / f"{body['id']}.json").exists() and len(list(self.dir.glob("*.json")) if self.dir.is_dir() else []) >= MAX_RECIPES:
            raise BadRequest(_t("Er zijn al veel eigen recepten. Verwijder eerst een oud recept."))
        body["tested_by_owner"] = bool(body.get("tested_by_owner"))
        body["confirmed_at"] = self._clock()
        self._save(body)
        return norm

    def mark_tested(self, rid: str, run_id: str) -> None:
        p = self._path(rid)
        rec = self._load(p) if p.exists() else None
        if rec is None:
            raise NotFound(_t("Dit eigen recept bestaat niet."))
        if not isinstance(run_id, str) or not _RUN_ID.match(run_id):
            raise BadRequest(_t("Ongeldig run-nummer."))
        rec["tested_by_owner"] = True
        rec["tested_run_id"] = run_id
        rec["tested_at"] = self._clock()
        self._save(rec)

    def delete(self, rid: str) -> None:
        p = self._path(rid)
        if not p.exists():
            raise NotFound(_t("Dit eigen recept bestaat niet."))
        p.unlink()
