"""Persistent user settings (docs/API.md `Settings`), stored as JSON in <home>/settings.json."""
from __future__ import annotations

from ..safejson import loads as safe_loads
from ..i18n import t as _t
import json
import logging
import os
from pathlib import Path
from typing import Any

from .durable import quarantine, write_text_durable
from .errors import BadRequest

log = logging.getLogger("autocan.session.settings")

DEFAULTS: dict[str, Any] = {
    "auto_reconnect": True,
    "live_interval_ms": 250,
    "allow_send": False,
    "allow_write": False,
    "units": "metric",
    "default_bus_bitrate": 500000,
    "theme": "dark",
    "sgw": "auto",                # Security Gateway: auto = detect from what AutoCAN sees; else the user's own statement
    "auto_trip": True,            # record trips automatically once the car moves (needs a diagnostic adapter)
    "brandstofprijs_eur_l": None, # euro per litre; without it a trip's cost stays unknown
    "mode": "eenvoudig",          # eenvoudig = what a car owner understands; expert = CAN, UDS, modules, raw values
}
_CHOICES = {"units": ("metric", "imperial"), "theme": ("auto", "light", "dark"),
            "sgw": ("auto", "aanwezig", "afwezig", "bypass"), "mode": ("eenvoudig", "expert")}
_BOOLS = ("auto_reconnect", "allow_send", "allow_write", "auto_trip")
# Not settings on purpose: the agent level lives in AgentStore and integrations in extras/integrations.py, each with one owner
# (Session.settings_json mirrors them read-only). Keys from older versions are dropped quietly on load.
_RETIRED = ("ai_provider", "ai_model", "ai_base_url", "ai_share_vin", "agent_level", "integrations")
# Permissions for one sitting, never stored: every start of AutoCAN begins with sending and writing off, so a permission
# given for one car on one day is not still on weeks later (another car, an agent, an unattended start).
EPHEMERAL = ("allow_send", "allow_write")


def _validate(key: str, value: Any) -> Any:
    if key not in DEFAULTS:
        raise BadRequest(_t("Onbekende instelling: {key}.", key=key))
    if key in _BOOLS:
        if not isinstance(value, bool):
            raise BadRequest(_t("Instelling {key} moet aan of uit zijn (true/false).", key=key))
        return value
    if key in _CHOICES:
        if value not in _CHOICES[key]:
            raise BadRequest(_t("Instelling {key} moet een van deze zijn: {v}.", key=key, v=', '.join(_CHOICES[key])))
        return value
    if key == "brandstofprijs_eur_l":
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 20:
            raise BadRequest(_t("De brandstofprijs moet tussen 0 en 20 euro per liter liggen."))
        return float(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BadRequest(_t("Instelling {key} moet een getal zijn.", key=key))
    v = int(value)
    if key == "live_interval_ms" and not 50 <= v <= 10000:
        raise BadRequest(_t("Verversingssnelheid moet tussen 50 en 10000 ms liggen."))
    if key == "default_bus_bitrate" and not 10000 <= v <= 8_000_000:
        raise BadRequest(_t("CAN-bitrate moet tussen 10 kbit/s en 8 Mbit/s liggen."))
    return v


class Settings:
    def __init__(self, path: Path):
        self.path = path
        self._v: dict[str, Any] = dict(DEFAULTS)
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = safe_loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError) as e:
            log.warning("Instellingen niet leesbaar (%s); standaardwaarden gebruikt.", e)
            quarantine(self.path)            # keep the damaged file for inspection instead of silently overwriting it
            return
        if not isinstance(raw, dict):
            log.warning("Instellingenbestand heeft een onverwachte vorm; standaardwaarden gebruikt.")
            quarantine(self.path)
            return
        for k, v in raw.items():
            if k in _RETIRED or k in EPHEMERAL:
                continue
            try:
                self._v[k] = _validate(k, v)
            except BadRequest as e:
                log.warning("Instelling genegeerd: %s", e)

    def _save(self) -> None:
        try:
            stored = {k: (DEFAULTS[k] if k in EPHEMERAL else v) for k, v in self._v.items()}
            write_text_durable(self.path, json.dumps(stored, indent=2), tmp_suffix=".tmp")
        except OSError as e:
            log.error("Instellingen bewaren mislukt: %s", e)
            raise BadRequest(_t("Bewaren mislukt: {fout}", fout=e.strerror or str(e))) from None

    def get(self, key: str) -> Any:
        return self._v[key]

    def as_dict(self) -> dict[str, Any]:
        return dict(self._v)

    def update(self, patch: dict) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise BadRequest(_t("Instellingen moeten als JSON-object doorgegeven worden."))
        clean = {k: _validate(k, v) for k, v in patch.items()}
        old = dict(self._v)
        self._v.update(clean)
        if clean.keys() <= set(EPHEMERAL):          # never on disk: switching sending off may not depend on a working disk
            return self.as_dict()
        try:
            self._save()
        except BadRequest:
            self._v = {**old, **{k: v for k, v in clean.items() if k in EPHEMERAL and not v}}
            raise
        return self.as_dict()
