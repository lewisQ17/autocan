"""Custom PID store: your own readings (a header, a command and a formula), kept in <home>/vehicles/custom_pids.json.

An entry is `{id, name, header, rax?, init?, command, expression, unit, min, max, source, confidence, note}` (formula in A, B, C ...
see expr.py; `rax` = reply id when it is not request + 8; `init` = AT text kept as written, only ATSH/ATCRA are used and nothing is
ever sent, see atinit.py). Entries with the same header, reply id and command share ONE request on the bus: the profile merges them
into one command that carries every formula. Or, for a signal imported from an OBDb file,
`{id, name, obdb: {hdr, rax, pri, tst, cmd:{"22":"04FE"}, freq, fmt, path}}`.
Every entry is validated by really compiling it, so a stored entry can always be turned into a Command. Imported lists are
community work without a licence in many cases (docs/research/datasources.md section 4): they are the user's own files,
never bundled, and their confidence stays "unverified" until a probe sees the car answer.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from ..safejson import loads as safe_loads
from ..core.model import AdapterError
from ..session.durable import quarantine, write_text_durable
from ..session.errors import BadRequest, NotFound
from .addressing import AddressError
from .commands import (CONFIDENCES, Command, Signal, command_from_expression, command_key, commands_from_signalset,
                       slug)
from .condition import Condition, parse_condition
from .expr import ExprError

log = logging.getLogger("autocan.vehicles.custom")

MAX_ENTRIES = 3000
_EDITABLE = frozenset({"name", "header", "command", "expression", "unit", "min", "max", "source", "confidence", "note", "obdb",
                       "rax", "init", "condition"})
_KEEP = ("name", "header", "command", "expression", "unit", "min", "max", "source", "confidence", "note", "obdb", "rax", "init",
         "condition")
MAX_NAME = 120
_ID_RE = re.compile(r"^[a-z0-9_]{1,64}$")


def _num(v: Any, what: str) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        raise BadRequest(f"{what} moet een getal zijn.")
    try:
        f = float(str(v).replace(",", ".")) if isinstance(v, str) else float(v)
    except (TypeError, ValueError) as e:
        raise BadRequest(f"{what} moet een getal zijn.") from e
    if f != f or f in (float("inf"), float("-inf")):
        raise BadRequest(f"{what} moet een eindig getal zijn.")
    return f


def entry_to_command(entry: dict, *, layer: str = "import", source_default: str = "eigen") -> Command:
    """Build (and thereby validate) the Command of one entry. Raises BadRequest with a Dutch sentence."""
    if not isinstance(entry, dict):
        raise BadRequest("Een PID moet een object zijn.")
    name = str(entry.get("name") or "").strip()
    if not name or len(name) > MAX_NAME:
        raise BadRequest(f"Geef de PID een naam (hoogstens {MAX_NAME} tekens).")
    source = str(entry.get("source") or source_default)[:200]
    conf = entry.get("confidence", "unverified")
    if conf not in CONFIDENCES:
        raise BadRequest(f"Betrouwbaarheid '{conf}' is onbekend (kies uit: {', '.join(CONFIDENCES)}).")
    sig_id = str(entry.get("id") or slug(name))
    when = parse_condition(entry.get("condition"))
    try:
        if isinstance(entry.get("obdb"), dict):
            o = entry["obdb"]
            cmds = commands_from_signalset({"commands": [{**{k: v for k, v in o.items() if k != "fmt"},
                                                          "signals": [{"id": sig_id, "name": name, "fmt": o.get("fmt"),
                                                                       "path": o.get("path", "")}]}]},
                                           year=None, source=source, layer=layer)
            if not cmds:
                raise BadRequest("Dit OBDb-signaal is onvolledig (header, commando en formaat zijn nodig).")
            cmd = cmds[0]
            if cmd.unsupported:
                raise BadRequest(cmd.unsupported)
        else:
            cmd = command_from_expression(header=str(entry.get("header") or ""), command_id=str(entry.get("command") or ""),
                                          expr_text=str(entry.get("expression") or ""), name=name,
                                          unit=str(entry.get("unit") or "")[:16], vmin=_num(entry.get("min"), "Minimum"),
                                          vmax=_num(entry.get("max"), "Maximum"), source=source, layer=layer, sig_id=sig_id,
                                          rax=str(entry.get("rax") or ""), init=str(entry.get("init") or ""), when=when)
    except (ExprError, AddressError) as e:
        raise BadRequest(str(e)) from e
    for s in cmd.signals:
        s.confidence = conf
        s.source = source
        s.reason = str(entry.get("note") or "")[:300]
        s.when = when
    return cmd


def _check_condition(entry: dict, entries: list[dict]) -> None:
    """A condition may not look at the value itself or lead back to it through other custom values (nothing would ever be read)."""
    when = parse_condition(entry.get("condition"))
    if when is None:
        return
    by_key = {"mfr.cp_" + e["id"]: e for e in entries if e.get("id") != entry.get("id")}
    me = "mfr.cp_" + str(entry.get("id") or "")
    seen, key = set(), when.signal
    while key in by_key or key == me:
        if key == me or key in seen:
            raise BadRequest("Een voorwaarde mag niet terugverwijzen naar de waarde zelf, ook niet via een andere eigen waarde.")
        seen.add(key)
        nxt = parse_condition(by_key[key].get("condition"))
        if nxt is None:
            return
        key = nxt.signal


class CustomPidStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._entries: list[dict] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = safe_loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("pids"), list):
                raise ValueError("onverwachte vorm")
        except (OSError, ValueError) as e:
            log.warning("Eigen PID's niet leesbaar (%s); bestand apart gezet.", e)
            quarantine(self.path)
            return
        for e in data["pids"]:
            try:
                entry_to_command(e)
                self._entries.append(e)
            except BadRequest as err:
                log.warning("Eigen PID '%s' genegeerd: %s", e.get("name") if isinstance(e, dict) else e, err)

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_text_durable(self.path, json.dumps({"version": 1, "pids": self._entries}, ensure_ascii=False, indent=1))
        except OSError as e:
            log.error("Eigen PID's bewaren mislukt: %s", e)
            raise AdapterError("De eigen PID's konden niet bewaard worden (schijf vol of niet beschrijfbaar).") from e

    def list(self) -> list[dict]:
        return [dict(e) for e in self._entries]

    def get(self, pid_id: str) -> dict:
        for e in self._entries:
            if e["id"] == pid_id:
                return dict(e)
        raise NotFound("Deze eigen PID bestaat niet (meer).")

    def _unique_id(self, base: str) -> str:
        base = slug(base)
        taken = {e["id"] for e in self._entries}
        cand, n = base, 2
        while cand in taken:
            cand = f"{base}_{n}"
            n += 1
        return cand

    def add(self, entry: dict, *, save: bool = True) -> dict:
        if len(self._entries) >= MAX_ENTRIES:
            raise BadRequest(f"Er zijn al {MAX_ENTRIES} eigen PID's; verwijder er eerst een paar.")
        entry = dict(entry) if isinstance(entry, dict) else entry
        entry_to_command(entry)                                  # validates, raises BadRequest
        clean = {k: v for k, v in entry.items() if k in _KEEP}
        clean["name"] = str(clean["name"]).strip()
        clean["id"] = self._unique_id(str(entry.get("id") or clean["name"]))
        self._normalise_condition(clean)
        clean.setdefault("source", "eigen")
        clean.setdefault("confidence", "unverified")
        clean["added"] = time.strftime("%Y-%m-%d")
        entry_to_command(clean)
        self._entries.append(clean)
        if save:
            self._save()
        return dict(clean)

    def _normalise_condition(self, entry: dict) -> None:
        """Store the condition in its canonical form; no condition = no key."""
        when = parse_condition(entry.get("condition"))
        if when is None:
            entry.pop("condition", None)
            return
        entry["condition"] = when.to_json()
        _check_condition(entry, self._entries)

    def add_many(self, entries: list[dict]) -> tuple[list[dict], list[dict]]:
        added, skipped = [], []
        for e in entries:
            try:
                added.append(self.add(e, save=False))
            except BadRequest as err:
                skipped.append({"name": str(e.get("name", "?")) if isinstance(e, dict) else "?", "reason": str(err)})
        if added:
            self._save()
        return added, skipped

    def update(self, pid_id: str, patch: dict) -> dict:
        for i, e in enumerate(self._entries):
            if e["id"] == pid_id:
                merged = {**e, **{k: v for k, v in (patch or {}).items() if k in _EDITABLE}}
                entry_to_command(merged)
                self._normalise_condition(merged)
                self._entries[i] = merged
                self._save()
                return dict(merged)
        raise NotFound("Deze eigen PID bestaat niet (meer).")

    def delete(self, pid_id: str) -> None:
        n = len(self._entries)
        self._entries = [e for e in self._entries if e["id"] != pid_id]
        if len(self._entries) == n:
            raise NotFound("Deze eigen PID bestaat niet (meer).")
        self._save()

    def commands(self) -> list[Command]:
        out = []
        for e in self._entries:
            try:
                c = entry_to_command(e)
            except BadRequest:
                continue
            for s in c.signals:
                s.id = "cp_" + e["id"]
            out.append(c)
        return out
